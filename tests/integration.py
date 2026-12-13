"""End-to-end checks. Uses only loopback, a temporary library and generated media."""
import argparse
import hashlib
import http.cookiejar
import http.server
import json
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
PAYLOAD = bytes(range(256)) * 16384 + b"end"
SHA = hashlib.sha256(PAYLOAD).hexdigest()
ranges = []
passed = []

def check(test, value):
    assert value, test
    print("PASS", test, flush=True)
    passed.append(test)

class Fixture(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_HEAD(self):
        self.serve(True)

    def do_GET(self):
        self.serve(False)

    def serve(self, head):
        if self.path == "/blocked":
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.1/private")
            self.end_headers()
            return
        if head and self.path == "/probe":
            self.send_error(503)
            return
        page = self.path == "/links"
        data = (b'<html><body><a href="/test.bin">Link</a><img src="/art.png">'
                b'<video src="/film.mp4"></video><a href="/test.bin">Again</a></body></html>') if page else PAYLOAD
        if self.path == "/fixture.mp4":
            data = Fixture.clip
        first, end = 0, len(data)-1
        request = self.headers.get("Range")
        split = request and self.path not in ["/stream", "/ignored", "/unknown"]
        if split:
            first, end = map(int, re.fullmatch(r"bytes=(\d+)-(\d+)",request).groups())
            ranges.append((self.path, first, end))
        self.send_response(206 if split else 200)
        self.send_header("Content-Type", "text/html" if page else "application/octet-stream")
        if self.path != "/unknown":
            self.send_header("Content-Length", str(end-first+1))
        if self.path not in ["/stream", "/unknown"]:
            self.send_header("Accept-Ranges", "bytes")
        if split:
            self.send_header("Content-Range", f"bytes {first}-{end}/{len(data)}")
        if self.path != "/novalidator":
            self.send_header("ETag", '"version-1"')
        self.end_headers()
        if head:
            return
        if self.path == "/retry" and first == 0:
            end = 16383
        try:
            for i in range(first, end+1, 16384):
                self.wfile.write(data[i:min(i+16384,end+1)])
                if self.path in ["/slow", "/novalidator"]:
                    time.sleep(.012)
        except (ConnectionError, OSError):
            pass

class Client:
    def __init__(self, java, jar, cwd, src, storage):
        self.cmd = [str(java),"-Dunifetch.port=0",f"-Dunifetch.testPort={src.server_port}",
                    f"-Dunifetch.home={storage}","-jar",str(jar)]
        self.cwd = cwd
        self.source = f"http://127.0.0.1:{src.server_port}"
        self.open = urllib.request.build_opener(urllib.request.ProxyHandler({}),
                    urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())).open
        self.launch()

    def launch(self):
        self.p = subprocess.Popen(self.cmd, cwd=self.cwd, stdout=subprocess.PIPE, text=True)
        self.url = self.p.stdout.readline().strip().split(" at ")[-1]
        assert self.url.startswith("http://"), self.url
        self.api("status")

    def stop(self):
        self.p.kill()
        self.p.wait(timeout=10)
        self.p.stdout.close()

    def api(self, route, blob=None, reject=0, headers=None, **params):
        values = urllib.parse.urlencode(params)
        path = self.url+"api/"+route
        if blob is not None:
            path += "?"+values
        req = urllib.request.Request(path, blob if blob is not None else values.encode(),
                                     headers={"X-UniFetch":"local",**(headers or {})})
        try:
            with self.open(req,timeout=95 if route=="analyze" else 20) as response:
                assert not reject, route
                return json.load(response)
        except urllib.error.HTTPError as err:
            if err.code != reject:
                raise AssertionError(err.read()) from err
            return json.load(err)["error"]

    def job(self, job_id, test=lambda j: True):
        for _ in range(400):
            j = next(j for j in self.api("status")["jobs"] if j["id"]==job_id)
            if test(j):
                return j
            if j["state"]=="failed":
                raise AssertionError(j)
            time.sleep(.06)
        raise AssertionError(j)

    def start(self, path, **kw):
        return self.api("start",url=self.source+path,name="test.bin",**kw)["id"]

    def result(self, job_id):
        job = self.job(job_id,lambda j:j["state"]=="complete")
        with self.open(self.url+"file/"+job_id,timeout=10) as response:
            result = response.read()
            assert "attachment" in response.headers["Content-Disposition"]
        assert job["hash"] == hashlib.sha256(result).hexdigest()
        return result

def suite(c, work, media):
    check("Private IP blocked", "Private" in c.api("analyze",url="http://127.0.0.1/data",reject=400))
    check("Private redirect blocked", "Private" in c.api("analyze",url=c.source+"/blocked",reject=400))
    check("Invalid YouTube ID rejected", "single YouTube" in c.api("analyze",url="https://youtu.be/sample",reject=400))
    check("YouTube playlists refused", "Playlists" in c.api("analyze",url="https://www.youtube.com/playlist?list=example",reject=400))
    check("YouTube nonstandard ports refused", "standard" in c.api("analyze",url="https://www.youtube.com:1234/watch?v=aqz-KE-bpKQ",reject=400))
    check("Unsupported YouTube outputs refused", "video" in c.api("start",url="https://youtu.be/aqz-KE-bpKQ",mode="jpg",reject=400) or not c.api("status")["youtube"])
    check("Cross-origin request denied",c.api("status",headers={"Origin":"https://example.org"},reject=403))
    check("Missing access key denied",c.api("status",headers={"X-UniFetch":""},reject=403))
    links = c.api("analyze",url=c.source+"/links")["links"]
    check("Page discovery and deduplication", {l["name"] for l in links}=={"test.bin","art.png","film.mp4"} and len(links)==3)
    check("Rejected HEAD fallback",c.api("analyze",url=c.source+"/probe")["size"]==len(PAYLOAD))
    ids = [c.start(path,sha256=SHA) for path in ["/test.bin","/ignored","/stream","/unknown","/retry"]]
    for label,j in zip(["Parallel ranges","Ignored range fallback","Single stream","Unknown size","Interrupted range retry"],ids):
        check(label,c.result(j)==PAYLOAD)
    check("Retry continues at first missing byte",any(path=="/retry" and first==16384 for path,first,_ in ranges))
    failed=c.start("/test.bin",sha256="0"*64)
    check("Digest mismatch fails closed","mismatch" in c.job(failed,lambda j:j["state"]=="failed")["error"])
    try:
        c.open(c.url+"file/"+failed)
        raise AssertionError("unverified download")
    except urllib.error.HTTPError as e:
        check("No published file after mismatch",e.code==404)
    slow=c.start("/slow",threads=2)
    c.job(slow,lambda j:j["done"]>0)
    c.api("action",id=slow,action="pause")
    c.job(slow,lambda j:j["state"]=="paused")
    c.stop()
    c.launch()
    check("Durable queue and correct source after restart",c.job(slow)["state"]=="paused" and c.job(ids[0])["host"]=="127.0.0.1")
    ranges.clear()
    c.api("action",id=slow,action="resume")
    check("Partial resume uses saved offsets",c.result(slow)==PAYLOAD and all(first!=0 for path,first,_ in ranges if path=="/slow"))
    slow=c.start("/novalidator",threads=2)
    c.job(slow,lambda j:j["done"]>0)
    c.stop()
    c.launch()
    ranges.clear()
    c.api("action",id=slow,action="resume")
    check("Crash recovery restarts unvalidated ranges", c.result(slow)==PAYLOAD and any(first==0 for _,first,_ in ranges))
    job=c.start("/slow")
    c.job(job,lambda j:j["done"]>0)
    c.api("action",id=job,action="cancel")
    c.job(job,lambda j:j["state"]=="canceled")
    c.api("action",id=job,action="remove")
    check("Cancel and remove",all(i["id"]!=job for i in c.api("status")["jobs"]))
    if media:
        check("Media tools detected",c.api("status")["media"])
        check("YouTube tools detected",c.api("status")["youtube"])
        ffmpeg = c.cwd/"tools/ffmpeg.exe"
        ffprobe = c.cwd/"tools/ffprobe.exe"
        src = work/"generated.mp4"
        image = work/"generated.png"
        subprocess.run([str(ffmpeg),"-v","error","-f","lavfi","-i","color=c=blue:size=800x600",
                        "-frames:v","1",str(image)],check=True)
        for fmt in ["jpg","png"]:
            j=c.api("import",blob=image.read_bytes(),name="image.png",mode=fmt,height=360)["id"]
            img=work/("output."+fmt)
            img.write_bytes(c.result(j))
            info=json.loads(subprocess.check_output([str(ffprobe),"-v","error","-show_entries",
                "stream=width,height","-of","json",str(img)]))
            check(fmt+" scaled image",info["streams"][0]=={"width":480,"height":360})
        subprocess.run([str(ffmpeg),"-v","error","-f","lavfi","-i","testsrc2=size=854x480:rate=12",
            "-f","lavfi","-i","sine=frequency=440","-t","2","-c:v","libx264","-c:a","aac",str(src)],check=True)
        # Feed the real extractor library a synthetic manifest through the same private
        # pipe Java uses. No network calls to YouTube are needed in the regression suite.
        Fixture.clip = src.read_bytes()
        bridge = work/"bridge"
        bridge.mkdir()
        manifest = {"id":"AbcdEFgH_01","title":"Sample","duration":2,"extractor":"youtube",
            "extractor_key":"Youtube","webpage_url":"https://www.youtube.com/watch?v=AbcdEFgH_01",
            "formats":[{"format_id":"18","url":c.source+"/fixture.mp4","ext":"mp4","height":480,
                        "vcodec":"h264","acodec":"aac","filesize":len(Fixture.clip)}]}
        result = subprocess.run([str(c.cwd/"tools/python/python.exe"),"-I","-B",str(c.cwd/"tools/youtube.py"),
            manifest["id"],"mp4","480","2","10000000",str(ffmpeg)],input=json.dumps(manifest),
            capture_output=True,text=True,cwd=bridge,timeout=30)
        assert result.returncode==0,(result.stdout,result.stderr)
        check("YouTube helper transfers a local manifest", (bridge/"ready").read_bytes()==Fixture.clip
              and "BYTES|" in result.stdout and "DONE" in result.stdout)
        for fmt, expected in [("mp4",{"audio","video"}),("silent",{"video"}),("mp3",{"audio"}),("m4a",{"audio"}),("wav",{"audio"})]:
            j=c.api("import",blob=src.read_bytes(),name="movie.mp4",mode=fmt,height=360,start=.25,end=1.25)["id"]
            out=work/("result."+fmt)
            out.write_bytes(c.result(j))
            info=json.loads(subprocess.check_output([str(ffprobe),"-v","error","-show_entries",
                "stream=codec_type,height:format=duration","-of","json",str(out)]))
            check(fmt+" clip, tracks and dimensions", {s["codec_type"] for s in info["streams"]}==expected and
                all(s.get("height",360)==360 for s in info["streams"]) and abs(float(info["format"]["duration"])-1)<.15)
    c.api("shutdown")
    check("Local server shutdown",c.p.wait(timeout=8)==0)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--portable",action="store_true")
    opt=parser.parse_args()
    cwd=ROOT/"dist/UniFetch" if opt.portable else ROOT
    java=cwd/"runtime/bin/java.exe" if opt.portable else "java"
    jar=cwd/"UniFetch.jar" if opt.portable else ROOT/"build/UniFetch.jar"
    with tempfile.TemporaryDirectory() as temp, http.server.ThreadingHTTPServer(("127.0.0.1",0),Fixture) as src:
        threading.Thread(target=src.serve_forever,daemon=True).start()
        c=Client(java,jar,cwd,src,Path(temp)/"library")
        try:
            suite(c,Path(temp),opt.portable)
            print(f"{len(passed)} checks passed.")
        finally:
            c.stop()
            src.shutdown()
