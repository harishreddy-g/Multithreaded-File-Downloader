"""Optional real-network smoke test using Blender's CC-licensed Big Buck Bunny."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
from integration import Client, ROOT, check

parser = argparse.ArgumentParser()
parser.add_argument("--portable",action="store_true")
args = parser.parse_args()
cwd = ROOT/"dist/UniFetch" if args.portable else ROOT
java = cwd/"runtime/bin/java.exe" if args.portable else (
    Path(os.environ["JAVA_HOME"])/"bin/java" if "JAVA_HOME" in os.environ else "java")
jar = cwd/"UniFetch.jar" if args.portable else ROOT/"build/UniFetch.jar"
probe = cwd/"tools/ffprobe.exe"
with tempfile.TemporaryDirectory() as tmp:
    work = Path(tmp)
    c = Client(java,jar,cwd,argparse.Namespace(server_port=-1),work/"library")
    try:
        info = c.api("analyze",url="https://youtu.be/aqz-KE-bpKQ?si=unused")
        check("YouTube analysis",info["provider"]=="youtube" and info["duration"]>0 and info["heights"])
        print("Source",info["name"],"heights",info["heights"])
        job = c.api("start",url="https://www.youtube.com/watch?v=aqz-KE-bpKQ&list=discard",
                    mode="mp4",name="Bunny.mp4",height=144,end=2)["id"]
        for _ in range(180):
            state = c.job(job)
            if state["state"] in ["complete","failed"]:
                break
            time.sleep(1)
        assert state["state"]=="complete",state
        out = work/"clip.mp4"
        out.write_bytes(c.result(job))
        info = json.loads(subprocess.check_output([str(probe),"-v","error","-show_entries",
            "stream=codec_type,height:format=duration","-of","json",str(out)]))
        check("Saved, hashed MP4 with both tracks", {s["codec_type"] for s in info["streams"]}=={"video","audio"})
        check("Selected resolution and clip times",all(s.get("height",144)==144 for s in info["streams"]) and
              abs(float(info["format"]["duration"])-2)<.15)
    finally:
        if c.p.poll() is None:
            c.api("shutdown")
            c.p.wait(timeout=10)
        c.stop()
