"""Transfer selected YouTube tracks. yt-dlp still owns extraction and merging."""
from collections import deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import ExitStack
from pathlib import Path
import re
from statistics import median
import threading
import time

try:
    from unifetch_pool import PooledYoutubeDL
except ImportError:
    # External yt-dlp installations may not provide the bundled urllib backend.
    from yt_dlp import YoutubeDL as PooledYoutubeDL
from yt_dlp.downloader import get_suitable_downloader
from yt_dlp.downloader.dash import DashSegmentsFD
from yt_dlp.downloader.hls import HlsFD
from yt_dlp.downloader.http import HttpFD
from yt_dlp.networking import Request
from yt_dlp.networking.exceptions import CertificateVerifyError, HTTPError, TransportError
from yt_dlp.utils.networking import HTTPHeaderDict
from yt_dlp.postprocessor.ffmpeg import FFmpegMergerPP
from unifetch_resume import BLOCK, Expired, InterruptedSource, Journal, SourceError, expired
from unifetch_mux import StreamingMerge, recover_merge

MIB = 1 << 20
AUTO_STEPS = (2, 4, 6, 8, 12, 16)
AUTO_MAX = AUTO_STEPS[-1]
PAIR_PROTOCOL = "unifetch_pair"


class NoRanges(Exception):
    """Discard the partial file and restart through the native downloader."""


class Window:
    """Compare aggregate goodput across all workers sharing a transfer."""

    def __init__(self, count, size=0, clock=time.monotonic):
        self.auto = count == 0
        self.maximum = count or AUTO_MAX
        self.width = count or AUTO_STEPS[0]
        self.active = 0
        self.next_ticket = self.serving = 0
        self.condition = threading.Condition()
        self.clock = clock
        self.set_size(size)
        self.started = None
        self.samples = []
        self.cool_until = 0
        self.recheck = 0
        self.rates = {}
        self.trials = deque(AUTO_STEPS[1:])

    def set_size(self, size):
        # Short tracks need shorter samples to benefit before the transfer ends.
        self.interval = min(3, max(.1, size / (160 * MIB))) if size else 3

    def _set_width(self, width):
        self.width = width
        self.started = None
        self.condition.notify_all()

    def backoff(self):
        with self.condition:
            if self.auto:
                self._set_width(max(1, self.width // 2))
                self.cool_until = self.clock() + 6
                self.rates = {}
                self.trials = deque(n for n in AUTO_STEPS if n > self.width)

    def progress(self, update):
        # Include bytes in flight. Timing just the last finished blocks can credit
        # a new width for data transferred before the extra workers started.
        if not self.auto or update["status"] != "downloading":
            return
        with self.condition:
            now = self.clock()
            if now < self.cool_until or self.active > self.width:
                self.started = None
                return
            if self.active < self.width:
                return
            total = update.get("downloaded_bytes") or 0
            if self.started is None or total < self.base:
                self._reset_sample(now, total)
                return
            elapsed = now - self.started
            if total == self.base:
                # A quiet connection is not evidence that more workers help.
                if elapsed >= 6:
                    self.backoff()
                return
            period = now - self.last_time
            if period >= self.interval / 3:
                self.samples.append((total - self.last_bytes) / period)
                self.last_time, self.last_bytes = now, total
            if elapsed < self.interval:
                return
            rate = (total - self.base) / elapsed
            # A burst of buffered bytes can otherwise win the entire comparison.
            if len(self.samples) >= 3:
                rate = (rate + median(self.samples)) / 2
            self._reset_sample(now, total)
            self._sample(rate, now)

    def _reset_sample(self, now, total):
        self.started = self.last_time = now
        self.base = self.last_bytes = total
        self.samples.clear()

    def _sample(self, rate, now):
        if self.rates is not None:
            # Finish the sweep even when neighboring counts perform similarly.
            self.rates[self.width] = rate
            if self.trials:
                self._set_width(self.trials.popleft())
                return
            fastest = max(self.rates.values())
            winner = min(n for n, speed in self.rates.items() if speed >= .95 * fastest)
            self.baseline = self.rates[winner]
            self.rates = None
            self.slow = 0
            self.next_probe = now + 45
            self._set_width(winner)
            return

        if rate < .8 * self.baseline:
            self.slow += 1
            if self.slow >= 2:
                # The old winner may no longer be appropriate on this network.
                self.rates = {}
                self.trials = deque(AUTO_STEPS[1:])
                self._set_width(AUTO_STEPS[0])
            return
        self.slow = 0
        self.baseline = .75 * self.baseline + .25 * rate
        if now >= self.next_probe:
            # Periodically challenge the winner, including larger counts beyond
            # a plateau. Limit downward probes to the next lower setting.
            lower = [n for n in AUTO_STEPS if n < self.width]
            choices = [n for n in AUTO_STEPS if n > self.width] + lower[-1:]
            self.rates = {self.width: self.baseline}
            self._set_width(choices[self.recheck % len(choices)])
            self.recheck += 1


class FragmentWindow:
    """Gate native fragment requests without replacing ordering, retries or assembly."""

    def _download_fragment(self, ctx, *args, **kwargs):
        window = self.ydl.window
        with window.condition:
            # yt-dlp assembles in order. Don't let later fragments repeatedly
            # take the slots needed by an earlier, waiting request.
            ticket = window.next_ticket
            window.next_ticket += 1
            window.condition.wait_for(lambda: ticket == window.serving and window.active < window.width)
            window.serving += 1
            window.active += 1
            window.condition.notify_all()
        try:
            ok = super()._download_fragment(ctx, *args, **kwargs)
            if not ok:
                window.backoff()
            return ok
        except Exception:
            window.backoff()
            raise
        finally:
            with window.condition:
                window.active -= 1
                window.condition.notify_all()


class AdaptiveDashFD(FragmentWindow, DashSegmentsFD):
    pass


class AdaptiveHlsFD(FragmentWindow, HlsFD):
    pass


class ChunkSizer:
    """Target a few seconds per request without starving other workers."""

    def __init__(self, total, ceiling):
        self.cap = min(32 * MIB, ceiling) if ceiling and ceiling > 0 else 32 * MIB
        self.size = min(self.cap, MIB if total < 64*MIB else 2*MIB if total < 512*MIB else 4*MIB)
        self.rates = deque(maxlen=8)
        self.reference = 0

    def next_size(self, remaining, width):
        # Keep enough independent work for the tail, even after a fast burst.
        fair = max(1, remaining // (2 * width * MIB)) * MIB
        return min(remaining, fair, self.size)

    def record(self, size, elapsed):
        if size < min(self.cap, MIB) or elapsed <= 0:
            return
        self.rates.append(size / elapsed)
        self.reference = median(self.rates)
        target = self.reference * 2
        if target > self.size * 1.5:
            self.size = min(self.cap, self.size * 2)
        elif target < self.size * .65:
            self.shrink()

    def shrink(self):
        self.size = min(self.cap, max(MIB, self.size // 2))

    def slow(self, received, seconds, left, peer_bytes):
        # Check live peers as well as recent completed ranges. A drop shared
        # by all workers calls for a smaller window, not a wave of reconnects.
        return (len(self.rates) >= 3 and seconds >= 3 and left >= MIB
                and peer_bytes > 4 * received and received / seconds < self.reference * .2)


def plain_http(info):
    return (info.get("protocol") in ("http", "https") and info.get("url")
            and "Range" not in HTTPHeaderDict(info.get("http_headers"))
            and info.get("request_data") is None and not info.get("impersonate")
            and not info.get("fragments") and not info.get("is_live"))


class Track:
    """One temporary file and its assigned ranges. The coordinator owns scheduling."""

    def __init__(self, name, temporary, info):
        self.name, self.temporary, self.info = name, Path(temporary), info
        self.headers = HTTPHeaderDict(info.get("http_headers"))
        self.headers["Accept-Encoding"] = "identity"
        self.total = int(info.get("filesize") or 0)
        self.validator = self.chunks = self.out = None
        self.cursor = self.done = self.inflight = 0
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.merge = None
        self.journal = None

    def ready(self):
        if self.stop.is_set():
            return False
        return self.cursor < self.total if self.chunks else self.cursor == 0

    def fallback(self):
        # All outstanding writes to this track must finish before it is restarted.
        if self.merge:
            self.merge.abort()
        self.journal.writer.close()
        self.journal.log.unlink(missing_ok=True)
        self.out.close()
        self.temporary.unlink(missing_ok=True)
        self.chunks = None
        self.cursor = self.done = 0
        self.stop.clear()


class RangedHttpFD(HttpFD):
    """Run one bounded request pool for a single file or a video/audio pair."""

    def real_download(self, filename, info):
        formats = info.get("requested_formats")
        if not formats and not plain_http(info):
            return super().real_download(filename, info)
        tracks = []
        for fmt in formats or [info]:
            name = fmt["filepath"] if formats else filename
            if Path(name).parent != Path(".") or any(t.name == name for t in tracks):
                raise SourceError("Invalid YouTube track path.")
            part = dict(fmt)
            if part.get("http_headers") is None:
                part["http_headers"] = self.ydl._calc_headers(part)
            tracks.append(Track(name, self.temp_name(name), part))

        limit = self.ydl.remaining()
        for track in tracks:
            self.prepare(track)
            if sum(t.total for t in tracks) > limit:
                raise SourceError("The selected streams exceed the host size limit.")

        # Prepare yt-dlp's shared transport before starting concurrent workers.
        _ = self.ydl._request_director
        recover_merge(tracks[0].temporary)
        with ExitStack() as files:
            for track in tracks:
                if track.chunks:
                    track.journal = Journal(track, files, info.get("id"), self.ydl.notify)
                else:
                    track.temporary.unlink(missing_ok=True)
            merge = files.enter_context(StreamingMerge(tracks, info, self.params["ffmpeg_location"],
                                                       self.ydl.notify, limit))
            self.transfer(filename, info, tracks, limit)
            if merge.finish(filename):
                self.ydl.merged = True
                return True

        for track in tracks:
            path = track.temporary if track.chunks else Path(track.name)
            if (not track.done or path.stat().st_size != track.done
                    or (track.total and track.done != track.total)):
                raise SourceError("Incomplete YouTube stream.")
            if track.chunks:
                path.replace(track.name)
        return True

    def prepare(self, track):
        try:
            total, validator = self.probe(track.info["url"], track.headers)
        except NoRanges:
            return
        if track.total and total != track.total:
            raise SourceError("The media size changed. Analyze the link again.")
        track.total, track.validator = total, validator
        if total > 0:
            if validator:
                track.headers["If-Range"] = validator[1]
            options = track.info.get("downloader_options") or {}
            track.chunks = ChunkSizer(total, options.get("http_chunk_size"))

    def request(self, url, headers, first, last):
        if expired(url):
            raise Expired("YouTube stream link expired.")
        request = Request(url, headers=HTTPHeaderDict(headers, {"Range": f"bytes={first}-{last}"}))
        try:
            return self.ydl.urlopen(request)
        except HTTPError as err:
            err.close()
            if err.status in (400, 405, 416, 501):
                raise NoRanges from err
            if err.status == 429:
                raise SourceError("YouTube has temporarily limited requests. Try again later.") from err
            if err.status == 410 or (err.status == 403 and expired(url, 60)):
                raise Expired("YouTube stream link expired.") from err
            if err.status in (401, 403):
                raise SourceError("YouTube denied access to the media stream. Analyze the link again.") from err
            if err.status in (408, 500, 502, 503, 504) and not err.response.headers.get("Retry-After"):
                raise TransportError("Temporary HTTP error") from err
            raise SourceError("YouTube could not deliver this track. Try again later.") from err

    @staticmethod
    def validate(response, first, last):
        headers = response.headers
        match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", headers.get("Content-Range", ""), re.I)
        if (response.status != 206 or not match or int(match[1]) != first or int(match[2]) != last
                or int(match[3]) <= last or headers.get("Content-Encoding", "identity").lower() != "identity"
                or headers.get("Content-Length") not in (None, str(last - first + 1))):
            raise NoRanges
        return int(match[3])

    def probe(self, url, headers):
        try:
            with self.request(url, headers, 0, 0) as response:
                total = self.validate(response, 0, 0)
                if len(response.read(2)) != 1:
                    raise NoRanges
                tag = response.headers.get("ETag")
                modified = response.headers.get("Last-Modified")
                if tag and not tag.startswith("W/"):
                    return total, ("ETag", tag)
                if modified:
                    return total, ("Last-Modified", modified)
                return total, None
        except CertificateVerifyError:
            raise
        except TransportError as err:
            raise InterruptedSource("The YouTube connection was interrupted.") from err

    def fetch(self, track, first, length):
        last = first + length - 1
        credited = 0
        rescued = False
        attempt = 0
        while True:
            if track.stop.is_set():
                return
            started = time.monotonic()
            initial = track.done
            pos = first
            try:
                with self.request(track.info["url"], track.headers, first, last) as response:
                    validator = track.validator
                    if (self.validate(response, first, last) != track.total or
                            (validator and response.headers.get(validator[0]) != validator[1])):
                        raise SourceError("The media changed during download. Analyze the link again.")
                    while pos <= last:
                        if track.stop.is_set():
                            return
                        piece = response.read(min(BLOCK, last - pos + 1))
                        if not piece:
                            raise TransportError("Incomplete range")
                        # Write bounded buffers directly. Large ranges should never
                        # require one full 32 MiB allocation per worker.
                        with track.lock:
                            track.out.seek(pos)
                            if track.out.write(piece) != len(piece):
                                raise OSError("Incomplete disk write")
                            track.journal.record(pos, piece)
                            if track.merge and track is track.merge.video:
                                track.merge.arrived(pos, pos + len(piece))
                            pos += len(piece)
                            received = pos - first
                            if received > credited:
                                track.done += received - credited
                                credited = received
                            peer_bytes = (track.done - initial - received) / max(1, track.inflight - 1)
                        if (not attempt and not rescued and validator and
                                track.chunks.slow(received, time.monotonic() - started, last - pos + 1, peer_bytes)):
                            # The response is much slower than peers. Retire its
                            # socket and continue only the validated missing tail.
                            first, credited, rescued = pos, 0, True
                            break
                    else:
                        if response.headers.get("Content-Length") is None and response.read(1):
                            raise NoRanges
                        return None if attempt or rescued else time.monotonic() - started
                track.chunks.shrink()
            except CertificateVerifyError:
                raise
            except TransportError as err:
                if attempt == self.params["retries"]:
                    raise InterruptedSource("The YouTube connection was interrupted.") from err
                if track.journal.reusable and pos <= last:
                    first, credited = pos, 0
                self.ydl.window.backoff()
                track.chunks.shrink()
                track.stop.wait(.35 * (2 ** attempt))
                attempt += 1

    def single(self, track, limit):
        # A non-ranged track gets exactly one slot, including during retries.
        def update(status):
            if track.stop.is_set():
                raise SourceError("YouTube transfer stopped.")
            track.done = int(status.get("downloaded_bytes") or 0)
            if track.done > limit:
                raise SourceError("The selected streams exceed the host size limit.")

        native = HttpFD(self.ydl, dict(self.params, max_filesize=limit))
        native.add_progress_hook(update)
        options = dict(track.info.get("downloader_options") or {}, http_chunk_size=0)
        if not native.real_download(track.name, dict(track.info, downloader_options=options)):
            raise SourceError("YouTube could not deliver this track.")

    def transfer(self, filename, info, tracks, limit):
        window = self.ydl.window
        total = sum(t.total for t in tracks) if all(t.total for t in tracks) else None
        window.set_size(total)
        tick = min(.25, window.interval) if window.auto else .25
        pending = {}
        last_update = 0
        if any(t.done for t in tracks):
            self._hook_progress({"status": "downloading", "filename": filename,
                                 "downloaded_bytes": sum(t.done for t in tracks),
                                 "total_bytes": total}, info)
        with ThreadPoolExecutor(max_workers=window.maximum) as pool:
            try:
                while True:
                    while len(pending) < window.width:
                        # Start both tracks, then favor the one with more bytes
                        # remaining per assigned worker. Finished slots are shared.
                        candidates = [t for t in tracks if t.ready()]
                        if not candidates:
                            break
                        track = max(candidates, key=lambda t: (
                            not t.inflight, (t.total - t.cursor) / (1 + t.inflight)))
                        if track.chunks:
                            first, end = track.holes.popleft()
                            size = min(end-first, track.chunks.next_size(track.total - track.cursor, window.width))
                            if first + size < end:
                                track.holes.appendleft((first + size, end))
                            future = pool.submit(self.fetch, track, first, size)
                            track.cursor += size
                        else:
                            track.cursor = 1
                            size = 0
                            allowance = limit - sum(t.total for t in tracks if t is not track)
                            future = pool.submit(self.single, track, allowance)
                        track.inflight += 1
                        pending[future] = track, size
                    if not pending:
                        self._hook_progress({"status": "finished", "filename": filename,
                                             "downloaded_bytes": sum(t.done for t in tracks),
                                             "total_bytes": total}, info)
                        break
                    window.active = len(pending)
                    done, _ = wait(pending, timeout=tick, return_when=FIRST_COMPLETED)
                    for task in done:
                        track, size = pending.pop(task)
                        track.inflight -= 1
                        try:
                            elapsed = task.result()
                            if elapsed:
                                track.chunks.record(size, elapsed)
                        except NoRanges:
                            track.stop.set()
                        if track.stop.is_set() and not track.inflight:
                            track.fallback()
                        if track.merge:
                            track.merge.start_if_ready()
                    current = sum(t.done for t in tracks)
                    if current > limit:
                        raise SourceError("The selected streams exceed the host size limit.")
                    now = time.monotonic()
                    finished = not pending and not any(t.ready() for t in tracks)
                    if now - last_update >= tick and not finished:
                        self._hook_progress({"status": "downloading",
                                             "filename": filename, "downloaded_bytes": current,
                                             "total_bytes": total}, info)
                        last_update = now
            finally:
                for track in tracks:
                    track.stop.set()
                for task in pending:
                    task.cancel()


class TransferDL(PooledYoutubeDL):
    """Only replace supported media transfers in this helper instance."""

    def __init__(self, params, count, remaining):
        self.count = count
        self.remaining = remaining
        self.window = Window(count)
        self.notify = params.get("unifetch_notify", lambda *args: None)
        self.merged = False
        super().__init__(params)

    def post_process(self, filename, info, files_to_move=None):
        if self.merged:
            info["__postprocessors"] = [pp for pp in info.get("__postprocessors", [])
                                       if not isinstance(pp, FFmpegMergerPP)]
            info.pop("__files_to_merge", None)
        return super().post_process(filename, info, files_to_move)

    def process_info(self, info_dict):
        parts = info_dict.get("requested_formats")
        if (parts and len(parts) == 2 and all(map(plain_http, parts))
                and get_suitable_downloader(info_dict, self.params) is None):
            # Ask yt-dlp to pass both filenames to one downloader. It still
            # selects the streams, handles availability and runs its native merger.
            info_dict["protocol"] = PAIR_PROTOCOL
        return super().process_info(info_dict)

    def dl(self, name, info, subtitle=False, test=False):
        self.window = Window(self.count, info.get("filesize") or info.get("filesize_approx") or 0)
        if test or subtitle or not info.get("url") or info.get("is_live"):
            return super().dl(name, info, subtitle, test)
        native = get_suitable_downloader(info, self.params)
        downloader = {DashSegmentsFD: AdaptiveDashFD, HlsFD: AdaptiveHlsFD}.get(native)
        if native is HttpFD and info["protocol"] in ("http", "https", PAIR_PROTOCOL):
            downloader = RangedHttpFD
        if not downloader:
            return super().dl(name, info, subtitle, test)
        fd = downloader(self, self.params)
        if self.window.auto:
            fd.add_progress_hook(self.window.progress)
        for hook in self._progress_hooks:
            fd.add_progress_hook(hook)
        track = self._copy_infodict(info)
        if not track.get("requested_formats") and track.get("http_headers") is None:
            track["http_headers"] = self._calc_headers(track)
        return fd.download(name, track, subtitle)
