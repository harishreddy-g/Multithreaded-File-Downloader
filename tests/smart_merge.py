"""Offline smart merge tests using the real portable tools and temporary files."""
import argparse
import hashlib
import http.server
import json
from pathlib import Path
import re
import subprocess
import tempfile
import threading

from integration import Client, ROOT, check, passed


class TrackRequests:
    """Count concurrent payload requests, excluding single-byte range probes."""

    def __init__(self, connections):
        self.lock = threading.Lock()
        self.active = {"/v.webm": 0, "/a.webm": 0}
        self.peak = 0
        self.overlap = False
        self.ranges = []
        self.audio_ranges = []
        self.release = threading.Event()
        if connections == 1:
            self.release.set()

    def send(self, path, stream, payload, bounds):
        with self.lock:
            if path == "/v.webm" and bounds:
                self.ranges.append(bounds)
            if path == "/a.webm" and bounds:
                self.audio_ranges.append(bounds)
            self.active[path] += 1
            self.peak = max(self.peak, sum(self.active.values()))
            if all(self.active.values()):
                self.overlap = True
                self.release.set()
        try:
            # Hold the first body until the other track starts. A sequential
            # regression must finish the test rather than leave requests blocked.
            if not self.release.wait(timeout=3):
                self.release.set()
            stream.write(payload)
        finally:
            with self.lock:
                self.active[path] -= 1


class Streams(http.server.BaseHTTPRequestHandler):
    files = {}
    pair = None

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path not in self.files:
            self.send_error(404)
            return
        payload = self.files[self.path]
        match = re.fullmatch(r"bytes=(\d+)-(\d+)", self.headers.get("Range", ""))
        bounds = tuple(map(int, match.groups())) if match else None
        if self.path in ("/v.webm", "/a.webm") and match:
            first, last = bounds
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {first}-{last}/{len(payload)}")
            payload = payload[first:last + 1]
        else:
            self.send_response(200)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        if self.pair and self.path in self.pair.active and bounds != (0, 0):
            self.pair.send(self.path, self.wfile, payload, bounds)
        else:
            self.wfile.write(payload)


def suite(c, work):
    tools = c.cwd / "tools"
    ffmpeg = tools / "ffmpeg.exe"
    probe = tools / "ffprobe.exe"

    def make(filename, *args):
        out = work / filename
        subprocess.run([ffmpeg, "-v", "error", "-nostdin", *args, out], check=True, timeout=30)
        return out

    def packets(path, track):
        # Compare every compressed packet, independent of timestamps and container headers.
        result = subprocess.check_output([probe, "-v", "error", "-select_streams", track,
            "-show_packets", "-show_data_hash", "sha256", "-show_entries", "packet=data_hash",
            "-of", "json", path])
        hashes = [p["data_hash"] for p in json.loads(result)["packets"]]
        assert len(hashes) > 1
        return hashes

    def streams(path):
        result = subprocess.check_output([probe, "-v", "error", "-show_entries",
            "stream=codec_name,height:format=format_name,duration", "-of", "json", path])
        return json.loads(result)

    def process(path, mode="mp4", **params):
        job = c.api("import", blob=path.read_bytes(), name=path.name, mode=mode, **params)["id"]
        out = work / job
        out.write_bytes(c.result(job))
        return out, c.job(job)

    inputs = ["-f", "lavfi", "-i", "testsrc2=size=320x180:rate=12",
              "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", "2"]
    original = make("clean.mp4", *inputs, "-c:v", "libx264", "-c:a", "aac", "-movflags", "+faststart")
    data = original.read_bytes()
    exact, job = process(original, height=180, protection="standard", sha256=hashlib.sha256(data).hexdigest())
    check("Existing MP4 passes through with hash and recovery intact",
          exact.read_bytes() == data and job["recovery"]["health"] == "healthy"
          and "preserved" in job["processing"])
    Streams.files["/video.mp4"] = data
    direct = c.api("start", url=c.source + "/video.mp4", name="direct.mp4", mode="mp4")["id"]
    check("Direct MP4 uses the same fast path", c.result(direct) == data)
    silent, _ = process(original, "silent")
    check("Mute only removes audio", len(streams(silent)["streams"]) == 1
          and packets(silent, "v") == packets(original, "v"))
    resized, _ = process(original, height=90)
    check("Downscale leaves audio unchanged", streams(resized)["streams"][0]["height"] == 90
          and packets(resized, "a") == packets(original, "a"))
    audio, _ = process(original, "m4a")
    check("M4A extracts AAC without re-encoding", packets(audio, "a") == packets(original, "a"))
    changed, job = process(original, bitrate=96)
    check("Explicit bitrate only encodes audio", packets(changed, "v") == packets(original, "v")
          and job["processing"] == "Video copied · Audio converted")
    clip, job = process(original, start=.37, end=1.22)
    check("A precise clip cannot be bypassed by the fast path",
          abs(float(streams(clip)["format"]["duration"]) - .85) < .12
          and job["processing"] == "Video converted · Audio converted")

    source = make("recording.mkv", *inputs, "-c:v", "libaom-av1", "-cpu-used", "8", "-c:a", "libopus")
    remux, job = process(source, height=1080, fallbackBitrate=320)
    check("AV1 and Opus remux to MP4 with identical packets", "mp4" in streams(remux)["format"]["format_name"]
          and all(packets(source, t) == packets(remux, t) for t in ("v", "a"))
          and job["processing"] == "Video copied · Audio copied")
    compat, _ = process(source, profile="compatible")
    check("Wider compatibility still produces H.264 and AAC",
          [t["codec_name"] for t in streams(compat)["streams"]] == ["h264", "aac"])
    incompatible = make("mixed.mkv", "-i", original, "-c:v", "copy", "-c:a", "pcm_s16le")
    mixed, _ = process(incompatible)
    check("Incompatible audio leaves H.264 untouched", packets(mixed, "v") == packets(incompatible, "v")
          and streams(mixed)["streams"][1]["codec_name"] == "aac")
    low_rate = make("low-rate.mkv", "-i", original, "-c:v", "copy", "-c:a", "libmp3lame", "-ar", "8000")
    retried, _ = process(low_rate)
    check("MP4 muxer rejection of 8 kHz MP3 retries only the audio track",
          packets(retried, "v") == packets(low_rate, "v") and streams(retried)["streams"][1]["codec_name"] == "aac")
    lossless = make("ffv1.mkv", "-i", original, "-c:v", "ffv1", "-c:a", "copy")
    converted, _ = process(lossless)
    check("Incompatible video leaves AAC untouched", packets(converted, "a") == packets(lossless, "a")
          and streams(converted)["streams"][0]["codec_name"] == "h264")
    missing = c.api("import", blob=silent.read_bytes(), name="silent.mp4", mode="mp4")["id"]
    check("Missing required audio rejected", "No audio track" in c.job(missing, lambda j: j["state"] == "failed")["error"])
    tagged = make("tags.mp4", "-i", original, "-metadata", "title=Private title", "-c", "copy")
    cleaned, _ = process(tagged)
    check("Extra metadata is stripped without re-encoding", b"Private title" not in cleaned.read_bytes()
          and all(packets(tagged, t) == packets(cleaned, t) for t in ("v", "a")))
    pcm = make("audio.wav", "-i", original, "-vn", "-c:a", "pcm_s24le")
    wav, _ = process(pcm, "wav")
    check("WAV retains 24-bit PCM", streams(wav)["streams"][0]["codec_name"] == "pcm_s24le")

    # Exercise the real yt-dlp bridge with only loopback URLs, including a lower
    # resolution H.264 alternative which must not displace the original AV1.
    # Repeat the same packets so the video exercises the parallel transfer path.
    repeats = 4 * 1024 * 1024 // source.stat().st_size
    loop = ["-stream_loop", str(repeats), "-i", source]
    video = make("part.webm", *loop, "-an", "-c:v", "copy")
    sound = make("sound.webm", *loop, "-vn", "-c:a", "copy")
    video_size, audio_size = video.stat().st_size, sound.stat().st_size
    assert audio_size < 2 * 1024 * 1024 <= video_size
    Streams.files.update({"/v.webm": video.read_bytes(), "/a.webm": sound.read_bytes()})
    manifest = {"id":"AbcdEFgH_01", "title":"Test", "duration":2*(repeats+1), "extractor":"youtube",
        "extractor_key":"Youtube", "webpage_url":"https://www.youtube.com/watch?v=AbcdEFgH_01",
        "formats":[
            {"format_id":"1","url":c.source+"/lower.mp4","ext":"mp4","height":90,
             "vcodec":"avc1.4d401e","acodec":"none"},
            {"format_id":"2","url":c.source+"/v.webm","ext":"webm","height":180,
             "vcodec":"av01.0.08M.08","acodec":"none","filesize":video_size},
            {"format_id":"3","url":c.source+"/a.webm","ext":"webm",
             "vcodec":"none","acodec":"opus","filesize":audio_size}]}

    def download(count, large_audio=False):
        label = "Auto" if not count else f"Manual {count}"
        bridge = work / f"bridge-{count}-{large_audio}"
        bridge.mkdir()
        Streams.pair = pair = TrackRequests(count)
        result = subprocess.run([tools/"python/python.exe", "-I", "-B", tools/"youtube.py",
            manifest["id"], "mp4", "180", str(count), "10000000", ffmpeg], input=json.dumps(manifest),
            capture_output=True, text=True, cwd=bridge, timeout=40)
        assert result.returncode == 0, (result.stdout, result.stderr)
        progress = [(int(n), int(w)) for n,w in re.findall(r"BYTES\|(\d+)\|(\d+)", result.stdout)]
        total = video_size + audio_size
        check(label+" counts both tracks once and merges once",
              progress and progress[-1][0] == total and result.stdout.count("MERGING") == 1
              and all(0 <= n <= total and 1 <= w <= (count or 16) for n,w in progress)
              and (bridge/"ready").is_file())
        if count == 1:
            check("One connection downloads both tracks sequentially", pair.peak == 1 and not pair.overlap)
        else:
            check(label+" overlaps video and audio within one connection budget",
                  pair.overlap and 2 <= pair.peak <= (count or 16))
            ranges = sorted(pair.ranges)
            check(label+" covers the video with disjoint ranges",
                  len(ranges) >= 2 and ranges[0][0] == 0 and ranges[-1][1] == video_size-1
                  and all(a[1]+1 == b[0] for a,b in zip(ranges, ranges[1:])))
            if large_audio:
                audio_ranges = sorted(pair.audio_ranges)
                check(label+" covers the audio with disjoint ranges",
                      len(audio_ranges) >= 2 and audio_ranges[0][0] == 0 and audio_ranges[-1][1] == audio_size-1
                      and all(a[1]+1 == b[0] for a,b in zip(audio_ranges, audio_ranges[1:])))
        return bridge / "ready"

    merged = download(0)
    check("YouTube helper merges split tracks directly to MP4 at full resolution",
          "mp4" in streams(merged)["format"]["format_name"]
          and packets(merged, "v") == packets(video, "v") and packets(merged, "a") == packets(sound, "a"))
    final, _ = process(merged)
    check("Merged file needs no second FFmpeg pass", merged.read_bytes() == final.read_bytes())
    download(2)
    download(1)
    # Fixed-rate silence makes the audio large enough to require multiple ranges.
    sound = make("large-sound.webm", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
                 "-t", "100", "-c:a", "libopus", "-b:a", "192k", "-vbr", "off")
    audio_size = sound.stat().st_size
    assert 2 * 1024 * 1024 < audio_size
    Streams.files["/a.webm"] = sound.read_bytes()
    manifest["formats"][2]["filesize"] = audio_size
    large = download(4, large_audio=True)
    check("Two ranged tracks retain every video and audio packet",
          packets(large, "v") == packets(video, "v") and packets(large, "a") == packets(sound, "a"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--portable", type=Path, default=ROOT/"dist/UniFetch")
    cwd = parser.parse_args().portable.resolve()
    with tempfile.TemporaryDirectory() as temp, http.server.ThreadingHTTPServer(("127.0.0.1", 0), Streams) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        client = Client(cwd/"runtime/bin/java.exe", cwd/"UniFetch.jar", cwd, server, Path(temp)/"library")
        try:
            suite(client, Path(temp))
            print(f"{len(passed)} smart merge checks passed.")
        finally:
            client.stop()
            server.shutdown()
