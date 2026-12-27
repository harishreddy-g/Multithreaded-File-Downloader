"""Single-video bridge for UniFetch. Only the Java process supplies these arguments."""
import base64
import json
import os
from pathlib import Path
import re
import shutil
import sys
import threading
import time

os.environ["YTDLP_NO_PLUGINS"] = "1"
os.environ["DENO_NO_UPDATE_CHECK"] = "1"
import yt_dlp

# Java launches isolated Python (-I), so explicitly locate the packaged helper.
sys.path.append(str(Path(__file__).resolve().parent))
from unifetch_transfer import AUTO_MAX, TransferDL
from unifetch_resume import Expired, InterruptedSource, SourceError, formats_for_job, pin


class Log:
    # Never forward raw extractor output. It can contain signed media URLs.
    def __init__(self):
        self.network_failure = False

    def debug(self, msg):
        pass

    def warning(self, msg):
        if re.search(r"1005[134]|1006[01]|11001|reset by peer|timed out|network is unreachable|"
                     r"getaddrinfo failed|name resolution|failed to resolve|connection (?:aborted|refused)|"
                     r"remote end closed|incomplete read|incompleteread|no route to host", msg, re.I):
            self.network_failure = True

    def error(self, msg):
        self.warning(msg)


def send(*data):
    print(*data, sep="|", flush=True)


def estimate(fmt):
    return int(fmt.get("filesize") or fmt.get("filesize_approx") or 0)


def selector(mode, height):
    # Limit the source before downloading. FFmpeg applies the precise output settings.
    cap = f"[height<={height}]" if height else ""
    if mode in ("mp3", "m4a", "wav"):
        return "ba/b"
    if mode == "silent":
        return f"bv{cap}/b{cap}/wv/w"
    if mode == "mp4":
        return f"bv{cap}+ba/b{cap}/wv+ba/w"
    raise SourceError("Choose a video or audio output.")


def run(args, saved=b""):
    video, mode, height, count, limit, ffmpeg = args
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video):
        raise SourceError("Invalid video ID.")
    url = "https://www.youtube.com/watch?v=" + video
    limit = int(limit)
    count = int(count)
    if not 0 <= count <= 16:
        raise SourceError("Choose Auto or 1–16 workers.")
    log = Log()
    received = {}
    progress_lock = threading.Lock()
    last_sent = 0

    def progress(update):
        nonlocal last_sent
        if update.get("status") not in ("downloading", "finished"):
            return
        with progress_lock:
            received[update["filename"]] = int(update.get("downloaded_bytes") or 0)
            done = sum(received.values())
            if done > limit:
                raise SourceError("The video exceeds the host size limit.")
            now = time.monotonic()
            if now - last_sent >= .25 or update["status"] == "finished":
                send("BYTES", done, max(1, ydl.window.active))
                last_sent = now

    def selected(info, *, incomplete):
        if not incomplete:
            parts = info.get("requested_formats") or [info]
            sizes = [estimate(f) for f in parts]
            if sum(sizes) > limit:
                raise SourceError("The selected streams exceed the host size limit. Choose a lower resolution.")
            pin(video, parts)
            # The merger uses the selected output extension. Keep MKV as the
            # intermediate for unknown pairs so Java can convert just one track.
            if mode == "mp4" and len(parts) == 2:
                video_codec = (parts[0].get("vcodec") or "").split(".")[0].lower()
                audio_codec = (parts[1].get("acodec") or "").split(".")[0].lower()
                if (video_codec in {"avc1", "h264", "av01", "av1", "vp9", "vp09", "hvc1", "hev1", "hevc"}
                        and audio_codec in {"mp4a", "aac", "opus"}):
                    info["ext"] = "mp4"
            send("SIZE", sum(sizes) if all(sizes) else -1)
        return None

    def postprocess(update):
        if update.get("postprocessor") == "Merger" and update.get("status") == "started":
            send("MERGING")

    deno = Path(__file__).resolve().with_name("deno.exe" if os.name == "nt" else "deno")
    config = {
        "logger": log, "quiet": True, "noprogress": True, "cachedir": False, "unifetch_notify": send,
        "allowed_extractors": ["youtube"], "noplaylist": True, "socket_timeout": 12,
        "retries": 2, "fragment_retries": 2, "extractor_retries": 1,
        "concurrent_fragment_downloads": count or AUTO_MAX,
        "skip_unavailable_fragments": False, "continuedl": False, "overwrites": True,
        "max_filesize": limit, "ffmpeg_location": ffmpeg,
        "js_runtimes": {"deno": {"path": str(deno) if deno.is_file() else shutil.which("deno")}},
        "outtmpl": {"default": "streams.%(ext)s"}, "merge_output_format": "mkv",
        "progress_hooks": [progress], "progress_delta": .4, "match_filter": selected,
        "postprocessor_hooks": [postprocess],
    }
    if mode != "inspect":
        config["format"] = selector(mode, int(height))
    if mode in ("mp4", "silent"):
        # Prefer widely playable codecs only after the source quality, frame
        # rate and dynamic range have been considered.
        config["format_sort"] = ["lang", "res", "fps", "hdr:12", "quality", "vcodec:h264", "channels", "acodec:m4a"]
    try:
        with TransferDL(config, count, lambda: limit - sum(received.values())) as ydl:
            # The parent keeps a short-lived, single-use copy in memory between
            # Analyze and Download. Signed stream URLs never go to the browser.
            info = json.loads(saved) if saved.strip() else ydl.extract_info(url, download=False, process=False)
            if not info or info.get("id") != video or info.get("_type","video") != "video":
                raise SourceError("Choose a single YouTube video or Short.")
            if info.get("live_status") in ("is_live", "is_upcoming", "post_live") or info.get("is_live"):
                raise SourceError("Wait until the stream is available as a finished recording.")
            formats = [f for f in info.get("formats", []) if not f.get("has_drm") and f.get("url")]
            video_tracks = [f for f in formats if f.get("vcodec") not in (None, "none")]
            if not video_tracks:
                raise SourceError("No downloadable video tracks were available for this link.")
            info["formats"] = formats
            if mode == "inspect":
                title = base64.b64encode((info.get("title") or video).encode()).decode()
                heights = sorted({int(f["height"]) for f in video_tracks if f.get("height")})
                send("INFO", title, int(info.get("duration") or 0), ",".join(map(str, heights)))
                keys = ("id", "title", "duration", "formats", "webpage_url", "extractor",
                        "extractor_key", "original_url", "live_status", "http_headers")
                details = ydl.sanitize_info({k: info[k] for k in keys if k in info})
                payload = json.dumps(details, ensure_ascii=True, separators=(",",":"))
                if len(payload) <= 2_000_000:
                    send("CACHE",payload)
                return
            info["formats"] = formats_for_job(video, formats)
            result = ydl.process_ie_result(info, download=True)
            if not result or result.get("id") != video or not result.get("requested_downloads"):
                raise SourceError("YouTube did not deliver a complete file.")
            path = Path(result["requested_downloads"][0].get("filepath", ""))
            if (path.parent.resolve() != Path.cwd() or not re.fullmatch(r"streams\.[a-zA-Z0-9]+",path.name)
                    or not path.is_file() or not 0 < path.stat().st_size <= limit):
                raise SourceError("The source file is missing, empty or exceeds the size limit.")
            path.replace("ready")
            send("DONE")
    except yt_dlp.utils.DownloadError as exc:
        detail = str(exc).lower()
        if any(word in detail for word in ["sign in", "private video", "members-only", "age-restricted"]):
            raise SourceError("YouTube requires sign-in or restricted access. Use an authorized export with Import media.")
        if "403" in detail or "forbidden" in detail:
            raise SourceError("YouTube denied access to the media stream (HTTP 403). Try another available format or import an authorized copy.")
        if "429" in detail:
            raise SourceError("YouTube has temporarily limited requests. Try again later.")
        if "requested format" in detail:
            raise SourceError("This output is unavailable. Try Best available or a different format.")
        if log.network_failure or "timed out" in detail:
            raise InterruptedSource("The YouTube connection was interrupted. Check your connection and retry.")
        raise SourceError("YouTube could not provide this video. Check the link and whether the video is available.")


def watch_parent():
    # Keep the parent's pipe open after the manifest. A killed host must not
    # leave an orphaned downloader writing to the same checkpoint on restart.
    try:
        os.read(0, 1)
    finally:
        os._exit(1)


def download(args):
    saved = sys.stdin.buffer.readline() if args[1] != "inspect" else b""
    if os.environ.get("UNIFETCH_PARENT_PIPE") == "1":
        threading.Thread(target=watch_parent, daemon=True).start()
    last_refresh = 0
    while True:
        try:
            return run(args, saved)
        except Expired:
            now = time.monotonic()
            if last_refresh and now - last_refresh < 60:
                raise SourceError("YouTube could not refresh the selected streams. Try again later.")
            last_refresh = now
            saved = b""
            send("REFRESH")
        except InterruptedSource:
            if args[1] != "inspect":
                raise
            time.sleep(1)
            return run(args)


if __name__ == "__main__":
    try:
        download(sys.argv[1:])
    except InterruptedSource as exc:
        send("OFFLINE")
        send("ERROR", str(exc))
        sys.exit(1)
    except SourceError as exc:
        send("ERROR", str(exc))
        sys.exit(1)
    except Exception:
        send("ERROR", "YouTube processing failed. Check the host tools and try again.")
        sys.exit(1)
