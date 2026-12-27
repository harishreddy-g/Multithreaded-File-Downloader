"""Crash-safe checkpoints for validated, randomly addressed YouTube tracks."""
from collections import deque
from hashlib import sha256
import json
import re
from pathlib import Path
import struct
import time
from urllib.parse import parse_qs, urlsplit

BLOCK = 128 * 1024
RECORD = struct.Struct("<QI32s")
SELECTION = Path("selection.json")


class SourceError(Exception):
    """Only messages safe for the Java bridge may be sent to the UI."""


class InterruptedSource(SourceError):
    pass


class Expired(SourceError):
    pass


def timestamp(url, key):
    value = parse_qs(urlsplit(url).query).get(key, [""])[0]
    return int(value) if re.fullmatch(r"[0-9]{1,20}", value) else 0


def expired(url, margin=0):
    expiry = timestamp(url, "expire")
    return expiry and expiry <= time.time() + margin


def formats_for_job(video, formats):
    if not SELECTION.exists():
        return formats
    try:
        saved = json.loads(SELECTION.read_text("utf-8"))
        if saved["video"] == video:
            ids = [part[0] for part in saved["tracks"]]
            choices = [f for f in formats if f.get("format_id") in ids]
            if len(choices) == len(ids):
                return choices
    except (KeyError, IndexError, ValueError, TypeError):
        pass
    raise SourceError("The original YouTube streams are unavailable. Start a new job to choose another format.")


def pin(video, parts):
    # Persist only stable, non-secret selection metadata, never signed links or headers.
    keys = ("format_id", "ext", "vcodec", "acodec", "height", "fps", "language")
    selection = {"video": video, "tracks": [[f.get(k) for k in keys] for f in parts]}
    if SELECTION.exists():
        if selection != json.loads(SELECTION.read_text("utf-8")):
            raise SourceError("The selected YouTube streams changed. Start a new download.")
    else:
        temp = SELECTION.with_suffix(".new")
        temp.write_text(json.dumps(selection), encoding="utf-8")
        temp.replace(SELECTION)
    if any(expired(f.get("url", "")) for f in parts):
        raise Expired("YouTube stream link expired.")


class Journal:
    """Each complete record describes a write, including a short final read.
    Recheck the bytes themselves after a crash, even if the file has its full size.
    """

    def __init__(self, track, files, video, notify):
        path = track.temporary
        self.log = path.with_suffix(".ranges")
        lmt = timestamp(track.info["url"], "lmt")
        validator = track.validator or (("lmt", lmt) if lmt else None)
        identity = [video, track.info.get("format_id"), track.total, validator, lmt]
        key = sha256(json.dumps(identity).encode()).digest()
        self.reusable = bool(validator)
        if self.log.exists() and self.reusable:
            with self.log.open("rb") as old:
                if old.read(32) != key:
                    raise SourceError("The YouTube stream version changed. Start a new download.")
            if not path.exists() and Path(track.name).exists():
                Path(track.name).replace(path)
        else:
            path.unlink(missing_ok=True)
            self.log.unlink(missing_ok=True)

        track.out = files.enter_context(path.open("r+b" if path.exists() else "w+b", buffering=0))
        if track.out.seek(0, 2) > track.total:
            track.out.truncate(track.total)
        track.holes = deque()
        if self.log.exists():
            notify("CHECKING")
            self.restore(track, key)
        else:
            self.log.write_bytes(key)
            track.holes.append((0, track.total))
        self.writer = files.enter_context(self.log.open("ab", buffering=0))
        track.cursor = track.done  # Total saved or assigned, independent of file offsets.

    def restore(self, track, key):
        # Validate in write order. Sort and coalesce only the verified intervals
        # to schedule the complement. Ignore a torn last entry or damaged bytes.
        temp = self.log.with_suffix(".checking")
        spans = []
        with self.log.open("rb") as old, temp.open("wb") as checked:
            old.read(32)
            checked.write(key)
            while len(raw := old.read(RECORD.size)) == RECORD.size:
                start, length, digest = RECORD.unpack(raw)
                if not 0 < length <= BLOCK or start + length > track.total:
                    continue
                track.out.seek(start)
                piece = track.out.read(length)
                if len(piece) == length and sha256(raw[:12] + piece).digest() == digest:
                    checked.write(raw)
                    if spans and spans[-1][1] == start:
                        spans[-1] = (spans[-1][0], start + length)
                    else:
                        spans.append((start, start + length))
        temp.replace(self.log)
        end = 0
        for first, last in sorted(spans):
            if first > end:
                track.holes.append((end, first))
            end = max(end, last)
        if end < track.total:
            track.holes.append((end, track.total))
        track.done = track.total - sum(b-a for a,b in track.holes)

    def record(self, start, piece):
        header = struct.pack("<QI", start, len(piece))
        record = header + sha256(header + piece).digest()
        if self.writer.write(record) != len(record):
            raise OSError("Cannot save transfer status")
