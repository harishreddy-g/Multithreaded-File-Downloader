"""Offline interruption, refresh, scratch space and fallback tests. No live URLs."""
import argparse
import http.server
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import time

from integration import Client, ROOT, check, passed

MIB = 1 << 20


class Fixture(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def handle(self):
        try:
            super().handle()
        except ConnectionError:
            pass

    def do_HEAD(self):
        self.do_GET(True)

    def do_GET(self, head=False):
        s = self.server
        path = self.path.partition("?")[0]
        if path == "/expired":
            self.send_error(410)
            return
        data = s.data[path]
        ranged = self.headers.get("Range")
        a, b = map(int, ranged[6:].split("-")) if ranged else (0, len(data) - 1)
        if s.offline.is_set():
            self.close_connection = True
            return
        self.send_response(206 if ranged else 200)
        self.send_header("Content-Length", str(b - a + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("ETag", s.tag)
        if ranged:
            self.send_header("Content-Range", f"bytes {a}-{b}/{len(data)}")
        self.end_headers()
        if not head:
            if b > a:
                s.requests.append((path, a, b))
            for start in range(a, b+1, 65536):
                if s.offline.is_set():
                    self.close_connection = True
                    return
                self.wfile.write(data[start:min(b+1,start+65536)])
                time.sleep(s.delay)


def direct(c, s, home):
    s.data["/file"] = bytes(range(256)) * (MIB//256) * 6
    s.delay = .012
    job = c.start("/file", threads=2)
    root = home/job
    c.job(job, lambda j: j["done"] >= MIB)
    s.offline.set()
    wait = c.job(job, lambda j: j["state"] == "waiting")
    check("Disconnect waits without a worker", wait["workers"] == 0 and wait["done"] >= MIB)
    check("Direct transfer has one data file", (root/"source").exists() and not list(root.glob("chunk-*")))
    s.requests.clear()
    c.stop()
    c.launch()
    s.offline.clear()
    check("Reconnect after restart resumes both incomplete ranges", c.result(job) == s.data["/file"]
          and len(s.requests) == 2 and all(a not in (0, 3*MIB) for _,a,_ in s.requests))
    check("Publication removes transfer journals", not list(root.glob("range-*.log")))
    job = c.start("/file", threads=1)
    c.job(job, lambda j: j["done"] >= 2*MIB)
    s.offline.set()
    c.job(job, lambda j: j["state"] == "waiting")
    c.api("action", id=job, action="pause")
    s.offline.clear()
    s.requests.clear()
    time.sleep(2.5)
    check("Manual pause overrides scheduled retry", c.job(job)["state"] == "paused" and not s.requests)
    with (home/job/"source").open("r+b") as out:
        out.seek(MIB + 10)
        out.write(b"!")
    c.api("action", id=job, action="resume")
    check("Damaged checkpoint resumes at the first damaged block", c.result(job) == s.data["/file"]
          and s.requests[0][1] == MIB)
    job = c.start("/file", threads=1)
    c.job(job, lambda j: j["done"] >= MIB)
    s.offline.set()
    c.job(job, lambda j: j["state"] == "waiting")
    s.tag = '"two"'
    s.data["/file"] = b"z" * len(s.data["/file"])
    s.requests.clear()
    s.offline.clear()
    check("A new version restarts from zero on automatic retry",
          c.result(job) == s.data["/file"] and s.requests[0][1] == 0)


def media(tools, work, s, app, jar):
    ffmpeg = tools/"ffmpeg.exe"
    probe = tools/"ffprobe.exe"
    python = tools/"python/python.exe"
    video, audio = work/"video.mp4", work/"sound.m4a"
    subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25",
                    "-t", "36", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "12", "-g", "50",
                    "-movflags", "+faststart", video], check=True)
    subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "anullsrc", "-t", "36",
                    "-c:a", "aac", audio], check=True)
    s.data.update({"/v": video.read_bytes(), "/a": audio.read_bytes()})
    url = f"http://127.0.0.1:{s.server_port}"
    info = {"id":"AbcdEFgH_01", "title":"test", "extractor":"youtube", "duration":36,
            "extractor_key":"Youtube","formats":[
            {"format_id":"137","ext":"mp4","url":url+"/v?sig=private-test","filesize":len(s.data["/v"]),
             "height":360,"vcodec":"avc1","acodec":"none"},
            {"format_id":"140","ext":"m4a","url":url+"/a","filesize":len(s.data["/a"]),
             "vcodec":"none","acodec":"mp4a.40.2"}]}
    args = [info["id"], "mp4", "360", "3", str(256*MIB), str(ffmpeg)]
    cmd = [python, "-I", "-B", tools/"youtube.py", *args]

    def packets(path, stream):
        output = subprocess.check_output([probe, "-v", "error", "-select_streams", stream,
                "-show_packets", "-show_data_hash", "sha256", "-show_entries", "packet=data_hash",
                "-of", "csv", path])
        hashes = re.findall(rb"SHA256:[0-9a-f]{64}", output)
        assert hashes
        return hashes

    before = [packets(video, "v"), packets(audio, "a")]

    def verify(folder):
        return before == [packets(folder/"ready", t) for t in ("v","a")]

    def launch(folder):
        proc = subprocess.Popen(cmd, cwd=folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True)
        proc.stdin.write(json.dumps(info))
        proc.stdin.close()
        return proc

    case = work/"reconnect"
    case.mkdir()
    s.delay = .01
    p = launch(case)
    refs = case/"streaming.refs"
    try:
        for _ in range(1000):
            if p.poll() is not None:
                raise AssertionError(p.stdout.read())
            if refs.exists() and refs.stat().st_size >= 16*48:
                break
            time.sleep(.02)
        check("Streaming releases at least 2 MiB before completion", refs.stat().st_size >= 16*48)
        s.offline.set()
        p.wait(timeout=30)
        status = p.stdout.read()
        check("Helper signals offline without publishing", "OFFLINE" in status and not (case/"ready").exists())
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
        p.stdout.close()
    check("Transfer metadata contains no signed URLs", all(b"private-test" not in f.read_bytes()
          for f in case.iterdir() if f.suffix in (".json",".ranges",".refs")))
    s.offline.clear()
    s.delay = .002
    s.requests.clear()
    s.tag = '"different"'
    changed = subprocess.run(cmd, cwd=case, input=json.dumps(info), capture_output=True, text=True, timeout=30)
    check("Replaced stream rejected before mixing versions", changed.returncode and "changed" in changed.stdout
          and not s.requests and not (case/"ready").exists())
    s.tag = '"two"'
    info["formats"][0]["url"] = url+"/v?sig=refreshed"
    result = subprocess.run(cmd, cwd=case, input=json.dumps(info), capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout
    check("Only missing ranges fetched on a renewed URL", "CHECKING" in result.stdout
          and s.requests and all(path == "/v" and first > 0 for path,first,_ in s.requests))
    check("Resumed streaming mux preserves every media packet", "STREAMING" in result.stdout
          and "FALLBACK" not in result.stdout and verify(case))

    # Replace only extraction and final validation. The real downloader, network,
    # FFmpeg process and scratch-space reclamation run unchanged.
    code = """
import json, sys
sys.path.append(sys.argv.pop(1))
import youtube, unifetch_mux
fresh = json.loads(sys.stdin.buffer.readline())
youtube.TransferDL.extract_info = lambda *a, **kw: fresh
unifetch_mux.StreamingMerge.valid = lambda self: False
youtube.download(sys.argv[1:])
"""
    fallback = work/"fallback"
    fallback.mkdir()
    stale = json.loads(json.dumps(info))
    stale["formats"][0]["url"] = url+"/expired"
    result = subprocess.run([python, "-I", "-B", "-c", code, tools, *args],
                            input=json.dumps(info)+"\n"+json.dumps(stale), text=True,
                            capture_output=True, cwd=fallback, timeout=60)
    assert result.returncode == 0, (result.stdout, result.stderr)
    check("Expired URL refreshes once through the extractor", result.stdout.count("REFRESH") == 1)
    check("Rejected streaming output restores original tracks for fallback",
          "STREAMING" in result.stdout and "FALLBACK" in result.stdout and verify(fallback))

    # Run the Java host and its actual child/pipe lifecycle. Stub only the
    # extractor so that even the restarted host stays entirely on loopback.
    sandbox = work/"host"
    runtime = sandbox/"tools"
    (runtime/"python").mkdir(parents=True)
    for entry in (tools/"python").iterdir():
        if entry.is_file():
            shutil.copyfile(entry, runtime/"python"/entry.name)
    for name in ("ffmpeg.exe", "ffprobe.exe", "unifetch_resume.py", "unifetch_transfer.py",
                 "unifetch_pool.py", "unifetch_mux.py"):
        shutil.copyfile(tools/name, runtime/name)
    (runtime/"youtube.py").write_text(f"""
import sys, runpy
sys.path.insert(0, {str(tools/"python")!r})
sys.path.insert(0, {str(tools)!r})
from unifetch_transfer import TransferDL
TransferDL.extract_info = lambda *a, **kw: {info!r}
runpy.run_path({str(tools/"youtube.py")!r}, run_name="__main__")
""", encoding="utf-8")
    home = sandbox/"lib"
    c = Client(app/"runtime/bin/java.exe", jar, sandbox, s, home)
    s.delay = .021
    try:
        job = c.api("start", url="https://youtu.be/"+info["id"], name="test.mp4", mode="mp4", threads=2)["id"]
        folder = home/job/"youtube"
        c.job(job, lambda j: j["done"] > 4*MIB and j["stage"] == "Downloading and merging")
        c.api("action", id=job, action="pause")
        c.job(job, lambda j: j["state"] == "paused")
        check("Pausing Java retains YouTube checkpoints", any(folder.glob("*.ranges")))
        c.stop()
        c.launch()
        s.requests.clear()
        c.api("action", id=job, action="resume")
        c.job(job, lambda j: j["workers"] and j["done"] > 6*MIB)
        check("Paused YouTube ranges survive host restart", s.requests and all(a > 0 for _,a,_ in s.requests))
        s.offline.set()
        c.job(job, lambda j: j["state"] == "waiting")
        s.offline.clear()
        s.requests.clear()
        s.delay = .002
        final = work/"published.mp4"
        final.write_bytes(c.result(job))
        check("Java resumes YouTube automatically with both streams intact",
              all(a > 0 for _,a,_ in s.requests) and not folder.exists()
              and before == [packets(final, t) for t in ("v","a")])
        s.delay = .02
        job = c.api("start", url="https://youtu.be/"+info["id"], name="cancel.mp4", mode="mp4", threads=2)["id"]
        c.job(job, lambda j: j["done"] > MIB)
        c.api("action", id=job, action="cancel")
        c.job(job, lambda j: j["state"] == "canceled")
        check("Cancel deletes YouTube scratch data", not (home/job/"youtube").exists())
    finally:
        c.stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--development", action="store_true")
    parser.add_argument("--only", choices=["direct", "media"])
    opt = parser.parse_args()
    app = ROOT/"dist/UniFetch"
    jar = ROOT/"build/UniFetch.jar" if opt.development else app/"UniFetch.jar"
    tools = (ROOT if opt.development else app)/"tools"
    with tempfile.TemporaryDirectory() as d, http.server.ThreadingHTTPServer(("127.0.0.1",0), Fixture) as s:
        s.offline = threading.Event()
        s.data, s.requests, s.tag = {}, [], '"two"'
        home = Path(d)/"library"
        threading.Thread(target=s.serve_forever,daemon=True).start()
        if opt.only != "media":
            s.tag = '"one"'
            c = Client(app/"runtime/bin/java.exe", jar, app, s, home)
            try:
                direct(c, s, home)
            finally:
                c.stop()
        if opt.only != "direct":
            media(tools, Path(d), s, app, jar)
        s.shutdown()
    print(f"{len(passed)} resume checks passed.")
