"""Exercise the packaged YouTube helper against a rate-controlled loopback server."""
import argparse
import http.server
import json
from pathlib import Path
import random
import re
import subprocess
import tempfile
import threading
import time

from integration import ROOT, check, passed


MIB = 1 << 20
DATA = random.Random(37).randbytes(16 * MIB + 113)
SECRET = "private-signature-do-not-log"


class LoopbackServer(http.server.ThreadingHTTPServer):
    request_queue_size = 32


class Fixture(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def handle(self):
        # An invalid or deliberately slow response is abandoned by the client.
        try:
            super().handle()
        except (ConnectionResetError, ConnectionAbortedError):
            pass

    def log_message(self, *args):
        pass

    def do_GET(self):
        path = self.path.split("?")[0]
        data = self.server.data
        req = self.headers.get("Range")
        match = re.fullmatch(r"bytes=(\d+)-(\d+)", req or "")
        first, last = map(int, match.groups()) if match else (0, len(data)-1)
        lag = False
        with self.server.lock:
            self.server.ports.add(self.client_address[1])
            self.server.requests.append((path, req, self.headers.get("If-Range")))
            if path == "/lag" and first >= 4*MIB and last-first+1 >= 2*MIB and not self.server.lag:
                self.server.lag = (first, last)
                lag = True
            attempt = sum(previous == req for _, previous, _ in self.server.requests)
            self.server.active += 1
            self.server.peak = max(self.server.active, self.server.peak)
            if self.server.first is None:
                self.server.first = time.monotonic()
        try:
            if path in ("/denied", "/limited", "/combined"):
                self.send_error(429 if path == "/limited" else 403)
                return
            if path == "/ignore" or (path == "/drop" and first >= MIB):
                match = None
                first, last = 0, len(data)-1
            if path.startswith("/segment/"):
                first = int(path.rsplit("/", 1)[1]) * MIB
                last = min(first+MIB, len(data))-1
            if path == "/busy" and first == MIB and attempt == 1:
                self.send_error(503)
                return
            self.send_response(206 if match else 200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("ETag", '"v2"' if path == "/changed" and first >= MIB else '"v1"')
            self.send_header("Content-Length", str(last-first+1))
            if match:
                reported = first+1 if path == "/bad" and first >= MIB else first
                self.send_header("Content-Range", f"bytes {reported}-{last}/{len(data)}")
            self.end_headers()
            if lag:
                time.sleep(3.2)
            if path == "/stale":
                # Close without notice after the body, like an idle server.
                self.close_connection = True
            if path == "/cut" and first == MIB and attempt == 1:
                last = first + 65535
                self.close_connection = True
            # Each connection has its own fixed bandwidth. Size and ordering are
            # independent checks, without asserting any wall-clock speed threshold.
            for pos in range(first, last+1, 65536):
                if path == "/explore":
                    time.sleep(.05)
                elif path == "/track" or path.startswith("/segment/"):
                    time.sleep(.009)
                self.wfile.write(data[pos:min(pos+65536, last+1)])
        except (ConnectionError, OSError):
            pass
        finally:
            with self.server.lock:
                self.server.last = time.monotonic()
                self.server.active -= 1


def suite(tools, server):
    # Run the deterministic controller tests with the same yt-dlp and Python
    # versions as the helper. A failed assertion stops the suite.
    tests = subprocess.run([tools/"python/python.exe", "-I", "-B",
                            ROOT/"tests/youtube_adaptive.py", tools],
                           check=True, stdout=subprocess.PIPE, text=True, timeout=30)
    for case in tests.stdout.splitlines():
        print("PASS", case, flush=True)
        passed.append(case)

    url = f"http://127.0.0.1:{server.server_port}"
    server.lock = threading.Lock()
    server.active = 0

    def download(path, count=0, *, error=None, unknown=False, limit=64*MIB):
        assert not server.active
        server.data = DATA * 3 if path in ("/explore", "/lag") else DATA
        size = len(server.data)
        server.requests = []
        server.ports = set()
        server.lag = None
        server.first = None
        server.peak = 0
        fmt = {"format_id":"18", "url":url+path+"?signature="+SECRET, "ext":"mp4",
               "height":1080, "vcodec":"h264", "acodec":"aac", "http_headers":{"X-Test":"fixture"}}
        if not unknown:
            fmt["filesize"] = size
        if path in ("/dash", "/hls"):
            segments = [url+f"/segment/{i}" for i in range((size+MIB-1)//MIB)]
            if path == "/dash":
                fmt.update(protocol="http_dash_segments", fragments=[{"url":s} for s in segments])
            else:
                fmt.update(protocol="m3u8_native", hls_media_playlist_data=
                    "#EXTM3U\n#EXT-X-TARGETDURATION:2\n" +
                    "".join(f"#EXTINF:2,\n{s}\n" for s in segments) + "#EXT-X-ENDLIST\n")
        manifest = {"id":"AbcdEFgH_01", "title":"Test", "duration":30, "extractor":"youtube",
                    "extractor_key":"Youtube", "webpage_url":"https://www.youtube.com/watch?v=AbcdEFgH_01",
                    "formats":[fmt]}
        if path in ("/combined", "/combined-over"):
            # Stop at the first probe of the simulated video. Over-limit pairs
            # must be rejected even before that request is made.
            manifest["formats"] = [
                dict(fmt, acodec="none", filesize=99 << 30),
                {"format_id":"140", "url":url+"/audio", "ext":"m4a", "vcodec":"none",
                 "acodec":"mp4a.40.2", "filesize":(1 << 30) + int(path=="/combined-over")}]
        with tempfile.TemporaryDirectory() as work:
            response = subprocess.run([tools/"python/python.exe", "-I", "-B", tools/"youtube.py",
                manifest["id"], "mp4", "1080", str(count), str(limit), tools/"ffmpeg.exe"],
                input=json.dumps(manifest), text=True, capture_output=True, cwd=work, timeout=45)
            output = response.stdout
            assert SECRET not in output + response.stderr
            target = Path(work)/"ready"
            if error:
                check(path+" fails without publishing", response.returncode != 0 and error in output and not target.exists())
                return output
            assert response.returncode == 0, (path, output, response.stderr)
            assert target.read_bytes() == server.data, path
            values = [(int(a),int(b)) for a,b in re.findall(r"BYTES\|(\d+)\|(\d+)",output)]
            assert values and values[-1][0] == size and all(0 <= n <= size for n,_ in values), output
            assert all(1 <= w <= (count or 16) for _,w in values), output
            return server.last - server.first, max(w for _,w in values)

    single, workers = download("/track", 1)
    check("Single connection stays sequential and validates ranges",
          server.peak == workers == 1 and server.requests[0][1] == "bytes=0-0"
          and all(tag == '"v1"' for _,_,tag in server.requests[1:]))
    auto, workers = download("/track")
    check("Auto ramps up validated ranges and reports workers", 2 < server.peak <= 16 and workers > 1
          and all(v == '"v1"' for _,_,v in server.requests[1:]))
    print(f"16 MiB loopback transfer: single {single:.3f}s, auto {auto:.3f}s, peak {server.peak} requests", flush=True)
    _, workers = download("/explore")
    check("Auto reaches 16 simultaneous requests and assembles the exact track",
          server.peak == workers == 16)
    _, workers = download("/track", 3, unknown=True)
    check("Unknown length discovered and manual concurrency honored", server.peak == workers == 3)
    download("/reuse", 2)
    bounds = [map(int, r.removeprefix("bytes=").split("-")) for _,r,_ in server.requests[1:]]
    lengths = [last - first + 1 for first,last in bounds]
    check("Persistent HTTP connections serve multiple validated requests",
          len(server.ports) <= 2 and len(server.requests) > len(server.ports))
    check("The scheduler grows HTTP ranges on fast connections",
          min(lengths) <= MIB < max(lengths) <= 32*MIB)
    print(f"HTTP reuse: {len(server.requests)} requests, {len(server.ports)} TCP connections", flush=True)
    download("/stale", 2)
    check("Closed keep-alive sockets recover without corrupting the track", len(server.ports) > 2)
    download("/lag", 2)
    first, last = server.lag
    check("An isolated slow connection retries only the validated remaining bytes",
          any(r == f"bytes={first+128*1024}-{last}" and tag == '"v1"'
              for _,r,tag in server.requests))
    for protocol in ("DASH", "HLS"):
        _, workers = download("/"+protocol.lower())
        check(protocol+" fragments adapt and assemble in original order", 2 < server.peak <= 16 and workers > 1)
    for path in ("/ignore", "/drop", "/bad"):
        download(path)
        check("Restart cleanly without ranges "+path, server.requests[-1][1] is None)
    for path in ("/cut", "/busy"):
        download(path)
        check("Retry just the missing bytes "+path,
              [req for _,req,_ in server.requests if req.endswith(f"-{2*MIB-1}")] ==
              [f"bytes={MIB}-{2*MIB-1}", f"bytes={MIB + (65536 if path == '/cut' else 0)}-{2*MIB-1}"])
    download("/changed", error="changed")
    download("/denied", error="denied")
    check("No access retries", len(server.requests) == 1)
    download("/limited", error="limited")
    check("No rate limit retries", len(server.requests) == 1)
    download("/oversize", unknown=True, limit=MIB, error="size limit")
    check("Unknown oversize stopped at probe", len(server.requests)==1 and server.requests[0][1]=="bytes=0-0")
    output = download("/combined", limit=100 << 30, error="denied")
    check("YouTube accepts 99 GiB video plus 1 GiB audio for transfer",
          f"SIZE|{100 << 30}" in output and len(server.requests)==1)
    download("/combined-over", limit=100 << 30, error="size limit")
    check("Combined tracks one byte over 100 GiB rejected before transfer", not server.requests)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--tools", type=Path, default=ROOT/"dist/UniFetch/tools")
    with LoopbackServer(("127.0.0.1",0),Fixture) as fixture:
        threading.Thread(target=fixture.serve_forever, daemon=True).start()
        try:
            suite(parser.parse_args().tools.resolve(), fixture)
            print(f"{len(passed)} YouTube transfer checks passed.")
        finally:
            fixture.shutdown()
