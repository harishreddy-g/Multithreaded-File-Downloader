"""Exercise recovery in an isolated library. Never damage any user files."""
import argparse
import hashlib
import http.server
from pathlib import Path
import tempfile
import threading
import urllib.error

from integration import Client, Fixture, PAYLOAD, ROOT, check, passed, ranges

BLOCK = 65536  # 65 data blocks and 5 standard parity groups, including a three-byte tail.
requests = []
waiting = threading.Event()
release = threading.Event()


class RepairFixture(Fixture):
    def serve(self, head):
        requests.append((self.command,self.path))
        if not head and self.path == "/wait":
            waiting.set()
            release.wait(timeout=10)
        if self.path == "/changed":
            a,b = map(int,self.headers["Range"][6:].split("-")) if not head else (0,len(PAYLOAD)-1)
            self.send_response(200 if head else 206)
            self.send_header("Accept-Ranges","bytes")
            self.send_header("Content-Length",str(b-a+1))
            self.send_header("Content-Range",f"bytes {a}-{b}/{len(PAYLOAD)}")
            self.end_headers()
            if not head:
                self.wfile.write(b"x"*(b-a+1))
            return
        try:
            super().serve(head)
        except ConnectionError:
            pass  # An interruption test stops the client while the fixture is waiting.


def flip(file, *positions):
    with file.open("r+b") as out:
        for pos in positions:
            out.seek(pos)
            v = out.read(1)[0]
            out.seek(pos)
            out.write(bytes([v ^ 0x55]))


def suite(c, root):
    job_id = c.start("/source.bin",protection="standard")
    assert c.result(job_id)==PAYLOAD
    job = c.job(job_id)
    file, folder = root/job["location"], root/job_id
    index = folder/"recovery.uf"
    check("Protected download creates a compact index", job["recovery"]["storage"]==index.stat().st_size
          and 5*BLOCK < index.stat().st_size < 6*BLOCK)
    check("Original URL forgotten at completion", b"/source.bin" not in (folder/"job.properties").read_bytes())
    c.api("recovery",id=job_id,action="protect",protection="invalid",reject=400)
    c.api("recovery",id=job_id,action="unknown",reject=400)

    def run(action="repair", jid=job_id, **params):
        c.api("recovery",id=jid,action=action,**params)
        return c.job(jid,lambda j:not j["recovery"]["stage"])["recovery"]

    def blocked():
        try:
            c.open(c.url+"file/"+job_id)
        except urllib.error.HTTPError as err:
            return err.code==409
        return False

    requests.clear()
    flip(file,0,BLOCK+3,BLOCK*2+1,len(PAYLOAD)-1)
    broken = file.read_bytes()
    r = run("scan")
    check("Scan detects 4 damaged blocks and preserves bytes", r["damagedBlocks"]==4
          and r["health"]=="damaged" and r["needed"]==0 and file.read_bytes()==broken and blocked())
    c.stop()
    (folder/"repair.partial").write_bytes(b"interrupted")
    (folder/"heal-1.part").write_bytes(b"stale")
    c.launch()
    check("Restart preserves damaged state and removes scratch files",
          blocked() and not (folder/"repair.partial").exists() and not list(folder.glob("heal-*.part")))
    r = run()
    check("Adjacent and final blocks repaired without any source requests",
          not requests and c.result(job_id)==PAYLOAD and r["localBytes"]==3*BLOCK+3 and r["networkBytes"]==0)
    file.write_bytes(PAYLOAD[:-300])
    check("Truncation repaired offline", run()["health"]=="repaired" and file.read_bytes()==PAYLOAD)
    file.write_bytes(PAYLOAD+b"trailing")
    check("Extra bytes removed after verification", run()["health"]=="repaired" and file.read_bytes()==PAYLOAD)

    flip(file,0,5*BLOCK,10*BLOCK)
    broken = file.read_bytes()
    r = run()
    check("Excess damage has a precise network budget", r["needed"]==2*BLOCK and r["health"]=="damaged"
          and file.read_bytes()==broken and not requests)
    saved = index.read_bytes()
    check("Cannot redefine a damaged baseline", run("protect",protection="off")["health"]=="damaged"
          and index.read_bytes()==saved)
    for route in ["/stream","/ignored","/changed","/blocked","/links"]:
        r=run(url=c.source+route)
        check("Reject unsafe or incompatible source "+route, r["health"]=="damaged"
              and file.read_bytes()==broken and not (folder/"repair.partial").exists()
              and not list(folder.glob("heal-*.part")))
    ranges.clear()
    c.api("recovery",id=job_id,action="repair",url=c.source+"/wait")
    assert waiting.wait(timeout=8)
    try:
        check("Cannot save, remove or race a repair", blocked()
              and c.api("action",id=job_id,action="remove",reject=400)
              and c.api("recovery",id=job_id,action="scan",reject=400))
    finally:
        release.set()
    r=c.job(job_id,lambda j:not j["recovery"]["stage"])["recovery"]
    check("Hybrid repair fetched exactly two blocks", c.result(job_id)==PAYLOAD and r["localBytes"]==BLOCK
          and r["networkBytes"]==2*BLOCK and sorted(ranges)==[("/wait",i*BLOCK,(i+1)*BLOCK-1) for i in [5,10]])
    check("No repair URL saved", b"/wait" not in (folder/"job.properties").read_bytes())

    flip(index,index.stat().st_size-1)
    flip(file,4*BLOCK)
    check("Corrupt parity cannot corrupt the output",run()["needed"]==BLOCK and file.read_bytes()!=PAYLOAD)
    check("Online repair restores damaged protection",run(url=c.source+"/fresh")["health"]=="repaired"
          and file.read_bytes()==PAYLOAD and index.read_bytes()==saved)
    flip(index,100)
    flip(file,5)
    check("Broken index plus damaged file fails closed",run()["needed"]==-1 and blocked())
    file.write_bytes(PAYLOAD)
    check("Intact file restores the index", run("scan")["health"]=="healthy" and index.read_bytes()==saved)
    index.unlink()
    check("Older verified result can opt into extra protection",
          run("protect",protection="extra")["level"]=="extra" and index.stat().st_size>9*BLOCK)
    flip(file,0,5*BLOCK)
    check("Extra protection recovers two previously conflicting blocks",run()["health"]=="repaired"
          and file.read_bytes()==PAYLOAD)
    check("Can turn protection off but retain checksums",run("protect",protection="off")["storage"]<4096)
    flip(file,BLOCK+1)
    ranges.clear()
    check("Checksum-only mode requests just the affected block",run(url=c.source+"/mirror")["networkBytes"]==BLOCK
          and ranges==[("/mirror",BLOCK,2*BLOCK-1)] and file.read_bytes()==PAYLOAD)
    flip(file,0)
    broken=file.read_bytes()
    waiting.clear()
    release.clear()
    c.api("recovery",id=job_id,action="repair",url=c.source+"/wait")
    assert waiting.wait(timeout=8)
    c.stop()
    release.set()
    c.launch()
    check("Crash mid-repair leaves the original untouched and requires a new scan",
          c.job(job_id)["recovery"]["health"]=="interrupted" and file.read_bytes()==broken
          and blocked() and not (folder/"repair.partial").exists() and not list(folder.glob("heal-*.part")))
    waiting.clear()
    release.clear()
    c.api("recovery",id=job_id,action="repair",url=c.source+"/wait")
    assert waiting.wait(timeout=8)
    with file.open("ab") as out:
        out.write(b"external edit")
    release.set()
    r=c.job(job_id,lambda j:not j["recovery"]["stage"])["recovery"]
    check("Concurrent external edit prevents replacement",
          r["failed"] and file.read_bytes()==broken+b"external edit" and blocked())
    check("New scan and repair succeeds after interruption",
          run(url=c.source+"/mirror")["health"]=="repaired" and c.result(job_id)==PAYLOAD)
    c.api("action",id=job_id,action="remove")
    check("Remove cleans the recovery data",not file.exists() and not folder.exists())

    for length in [1,4095,4096,4097,128*4096+7,129*4096-1,255*4096]:
        payload=PAYLOAD[:length]
        jid=c.api("import",name="sample.bin",mode="original",blob=payload,protection="extra")["id"]
        assert c.result(jid)==payload
        item=root/c.job(jid)["location"]
        flip(item,length-1)
        assert run(jid=jid)["health"]=="repaired" and item.read_bytes()==payload
    check("Tiny files and short blocks are recoverable",c.result(jid)==payload)

    if (c.cwd/"tools/ffmpeg.exe").exists():
        import io, wave
        buf=io.BytesIO()
        with wave.open(buf,"wb") as wav:
            wav.setparams((1,2,44100,0,"NONE","NONE"))
            wav.writeframes(bytes(88200))
        jid=c.api("import",name="demo.wav",mode="mp3",blob=buf.getvalue(),protection="standard")["id"]
        encoded=c.result(jid)
        item=root/c.job(jid)["location"]
        flip(item,3)
        check("Conversion protects final MP3 output",run(jid=jid)["health"]=="repaired"
              and item.read_bytes()==encoded and hashlib.sha256(encoded).hexdigest()==c.job(jid)["hash"])


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--portable",action="store_true")
    parser.add_argument("--jar",type=Path)
    opt=parser.parse_args()
    cwd=ROOT/"dist/UniFetch" if opt.portable else ROOT
    java=cwd/"runtime/bin/java.exe" if opt.portable else "java"
    jar=opt.jar.resolve() if opt.jar else (cwd/"UniFetch.jar" if opt.portable else ROOT/"build/UniFetch.jar")
    with tempfile.TemporaryDirectory() as temp, http.server.ThreadingHTTPServer(("127.0.0.1",0),RepairFixture) as src:
        threading.Thread(target=src.serve_forever,daemon=True).start()
        root=Path(temp)/"library"
        c=Client(java,jar,cwd,src,root)
        try:
            suite(c,root)
            print(f"{len(passed)} recovery checks passed.")
        finally:
            c.stop()
            src.shutdown()
