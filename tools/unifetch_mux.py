"""Bounded, reversible scratch-space reduction for MP4 stream copy.

FFmpeg consumes the video prefix while the remaining ranges download. MP4
fragments generally contain long contiguous runs of unchanged video bytes.
Only release a block after finding an exact copy in the append-only output.
An offset journal can undo the release on pause, crash or muxer failure.
"""
import ctypes
from hashlib import sha256
import json
import os
from pathlib import Path
import struct
import subprocess
import threading

from unifetch_resume import BLOCK, SourceError

MIB = 1 << 20
OUTPUT = Path("streaming.mp4")
REFS = Path("streaming.refs")
REF = struct.Struct("<QQ32s")


class Sparse:
    """Enable only on filesystems supporting hole punching."""
    def __init__(self, file):
        if os.name == "nt":
            import msvcrt
            self.handle = ctypes.c_void_p(msvcrt.get_osfhandle(file.fileno()))
            self.control = ctypes.windll.kernel32.DeviceIoControl
            self.ioctl(0x900C4, b"")  # FSCTL_SET_SPARSE
        elif os.name == "posix":
            self.handle = file.fileno()
            self.fallocate = ctypes.CDLL(None, use_errno=True).fallocate
            self.fallocate.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_longlong, ctypes.c_longlong]
        else:
            raise OSError("No sparse file support")

    def ioctl(self, code, data):
        count = ctypes.c_ulong()
        if not self.control(self.handle, code, data or None, len(data), None, 0, ctypes.byref(count), None):
            raise ctypes.WinError()

    def release(self, offset, length):
        if os.name == "nt":
            self.ioctl(0x980C8, struct.pack("<qq", offset, offset + length))  # FSCTL_SET_ZERO_DATA
        elif self.fallocate(self.handle, 3, offset, length):  # PUNCH_HOLE | KEEP_SIZE
            raise OSError(ctypes.get_errno(), "Cannot release disk blocks")


def recover_merge(path):
    if REFS.exists() and OUTPUT.exists() and path.is_file():
        with path.open("r+b", buffering=0) as file:
            restore(file, restarting=True)
    else:
        REFS.unlink(missing_ok=True)
        OUTPUT.unlink(missing_ok=True)


def restore(file, restarting=False):
    """Reverse the moves, freeing output space as we go. Restartable itself."""
    if not REFS.exists():
        OUTPUT.unlink(missing_ok=True)
        return
    with REFS.open("r+b") as log, OUTPUT.open("r+b") as merged:
        end = log.seek(0, 2) // REF.size * REF.size
        while end:
            end -= REF.size
            log.seek(end)
            start, offset, digest = REF.unpack(log.read(REF.size))
            if start % BLOCK or start + BLOCK > file.seek(0, 2):
                raise SourceError("Invalid saved video range. Start a new job.")
            merged.seek(offset)
            block = merged.read(BLOCK)
            if len(block) != BLOCK or sha256(struct.pack("<QQ", start, offset) + block).digest() != digest:
                if restarting:
                    # The ordinary range journal rechecks and refetches this hole.
                    log.truncate(end)
                    continue
                raise SourceError("A saved merge block is damaged. Retry the download.")
            file.seek(start)
            if file.write(block) != BLOCK:
                raise OSError("Cannot restore video")
            log.truncate(end)
            # Return space in batches instead of resizing a large file on every write.
            if end % (REF.size * 32) == 0:
                merged.truncate(offset)
    REFS.unlink()
    OUTPUT.unlink()


class StreamingMerge:
    def __init__(self, tracks, info, ffmpeg, notify, limit):
        self.notify, self.limit, self.ffmpeg = notify, limit, ffmpeg
        self.process = self.thread = self.log = self.output = None
        self.enabled = self.success = self.finished = False
        self.condition = threading.Condition()
        self.intervals = {}
        self.prefix = self.scan = self.search = self.sent = 0
        self.duration = info.get("duration")
        if len(tracks) != 2 or info.get("ext") != "mp4":
            return
        self.video, self.audio = tracks
        v = self.video
        if (not v.chunks or v.info.get("ext") != "mp4" or v.total < 8 * MIB
                or not v.journal.reusable or not self.audio.chunks):
            return
        try:
            self.sparse = Sparse(v.out)
        except (OSError, AttributeError):
            return
        self.enabled = True
        v.merge = self.audio.merge = self
        last = 0
        for start, end in v.holes:
            if start > last:
                self.arrived(last, start)
            last = end
        if last < v.total:
            self.arrived(last, v.total)

    def __enter__(self):
        self.start_if_ready()
        return self

    def __exit__(self, *exc):
        if not self.success:
            self.abort()

    def arrived(self, first, end):
        with self.condition:
            self.intervals[first] = end
            while self.prefix in self.intervals:
                self.prefix = self.intervals.pop(self.prefix)
            self.condition.notify_all()

    def start_if_ready(self):
        # Audio is normally much smaller. A complete seekable audio track also
        # supports files with trailing indexes, without exposing a local server.
        if (not self.enabled or self.thread or self.prefix < BLOCK or self.audio.inflight
                or self.audio.done != self.audio.total):
            return
        try:
            with self.video.temporary.open("rb") as src:
                header = src.read(BLOCK)
            if header[4:8] != b"ftyp" or b"moov" not in header:
                self.abort()
                return
            self.output = OUTPUT.open("w+b", buffering=0)
            self.log = REFS.open("wb", buffering=0)
            command = [self.ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-xerror",
                       "-protocol_whitelist", "pipe", "-f", "mov", "-i", "pipe:0",
                       "-protocol_whitelist", "file", "-format_whitelist", "mov,matroska,webm",
                       "-i", str(self.audio.temporary), "-map", "0:v:0", "-map", "1:a:0",
                       "-map_metadata", "-1", "-c", "copy", "-movflags",
                       "+frag_keyframe+delay_moov+default_base_moof", "-frag_duration", "4000000",
                       "-f", "mp4", "pipe:1"]
            self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=self.output,
                                            stderr=subprocess.DEVNULL)
            self.notify("STREAMING")
            self.thread = threading.Thread(target=self.feed, daemon=True)
            self.thread.start()
        except OSError:
            self.abort()

    def reclaim(self, src, merged):
        # FFmpeg owns the output file position. Read via an independent handle.
        if self.output_size() > self.limit:
            raise OSError("Output too large")
        if self.output_size() - self.search < 2 * MIB:
            return
        merged.seek(self.search)
        window = merged.read(4 * MIB)
        base = self.search
        misses = 0
        while self.scan + BLOCK <= self.sent and self.search - base + 2 * BLOCK <= len(window):
            src.seek(self.scan)
            piece = src.read(BLOCK)
            if len(piece) != BLOCK:
                raise OSError("Incomplete video")
            pos = window.find(piece[:64], self.search - base)
            if pos >= 0 and window.startswith(piece, pos):
                offset = base + pos
                header = struct.pack("<QQ", self.scan, offset)
                ref = header + sha256(header + piece).digest()
                if self.log.write(ref) != len(ref):
                    raise OSError("Cannot save merge status")
                self.sparse.release(self.scan, BLOCK)
                self.search = offset + BLOCK
                misses = 0
            else:
                # Keep headers and blocks spanning audio or fragment boundaries.
                misses += 1
                if misses >= 32:
                    raise OSError("Unsuitable packet layout")
            self.scan += BLOCK

    def output_size(self):
        return os.fstat(self.output.fileno()).st_size

    def feed(self):
        try:
            with self.video.temporary.open("rb") as src, OUTPUT.open("rb") as merged, self.process.stdin as pipe:
                while self.sent < self.video.total:
                    end = min(self.sent + MIB, self.video.total)
                    with self.condition:
                        self.condition.wait_for(lambda: self.prefix >= end or not self.enabled or self.finished)
                        if not self.enabled or self.prefix < end:
                            return
                    src.seek(self.sent)
                    piece = src.read(end - self.sent)
                    if len(piece) != end - self.sent:
                        return
                    pipe.write(piece)
                    self.sent = end
                    self.reclaim(src, merged)
            self.finished = self.process.wait() == 0
        except (OSError, ValueError):
            self.finished = False
            self.process.kill()

    def valid(self):
        probe = Path(self.ffmpeg).with_name("ffprobe.exe" if os.name == "nt" else "ffprobe")
        result = subprocess.run([str(probe), "-v", "error", "-protocol_whitelist", "file", "-f", "mov",
                                 "-show_entries", "stream=codec_type,duration:format=duration",
                                 "-of", "json", str(OUTPUT)], capture_output=True, timeout=60)
        if result.returncode or result.stderr:
            return False
        data = json.loads(result.stdout)
        tracks = data["streams"]
        duration = float(data["format"]["duration"])
        return ([t["codec_type"] for t in tracks] == ["video", "audio"]
                and all(float(t["duration"]) > 0 for t in tracks)
                and (not self.duration or abs(duration - float(self.duration)) < 2))

    def finish(self, filename):
        if not self.thread:
            return False
        self.notify("MERGING")
        if self.prefix != self.video.total or self.audio.done != self.audio.total:
            self.abort()
            return False
        self.thread.join()
        try:
            if (self.finished and self.sent == self.video.total and self.audio.done == self.audio.total
                    and 0 < self.output_size() <= self.limit and self.valid()):
                self.log.close()
                self.output.close()
                OUTPUT.replace(filename)
                self.success = True
                REFS.unlink(missing_ok=True)
                return True
        except (KeyError, ValueError, OSError, subprocess.SubprocessError):
            pass
        self.abort()
        return False

    def abort(self):
        if not self.enabled:
            return
        with self.condition:
            self.enabled = False
            self.condition.notify_all()
        if self.process:
            self.process.kill()
            self.process.wait()
        if self.thread:
            self.thread.join()
        if self.log:
            self.log.close()
        if self.output:
            self.output.close()
        with self.video.lock:
            restore(self.video.out)
        self.notify("FALLBACK")
