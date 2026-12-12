"""Reproduce the measurements on Windows with Python 3.14 and JDK 25."""

import argparse
import ctypes
from ctypes import wintypes
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import random
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parent.parent
SOURCES = [ROOT / name for name in (
    "src/Main.java", "src/manager/DownloadManager.java", "src/task/DownloadTask.java",
    "benchmark/BenchmarkLauncher.java",
)]
CHUNK = 1_000_000


class MemoryCounters(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
        (field, ctypes.c_size_t) for field in (
            "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
            "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage",
            "PagefileUsage", "PeakPagefileUsage",
        )
    ]


def peak_working_set(process):
    query = ctypes.windll.psapi.GetProcessMemoryInfo
    query.argtypes = [wintypes.HANDLE, ctypes.POINTER(MemoryCounters), wintypes.DWORD]
    query.restype = wintypes.BOOL
    counters = MemoryCounters()
    counters.cb = ctypes.sizeof(counters)
    if query(int(process._handle), ctypes.byref(counters), counters.cb):
        return counters.PeakWorkingSetSize
    return 0


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fixture(path, size, seed):
    rng = random.Random(seed)
    with path.open("wb") as stream:
        for offset in range(0, size, CHUNK):
            stream.write(rng.randbytes(min(CHUNK, size - offset)))
    return {"path": path, "bytes": size, "sha256": digest(path), "seed": seed}


class HTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 512

    def __init__(self, fixtures):
        super().__init__(("127.0.0.1", 0), RangeHandler)
        self.fixtures = fixtures
        self.requests = {}
        self.trace_lock = threading.Lock()
        self.head_barriers = {}

    def trace(self, key, method, received, response, content_range, advertised):
        with self.trace_lock:
            self.requests.setdefault(key, []).append({
                "method": method, "range": received, "status": response,
                "content_range": content_range, "advertised_bytes": advertised,
            })


class RangeHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        pass

    def do_HEAD(self):
        self.serve_file(head=True)

    def do_GET(self):
        self.serve_file(head=False)

    def serve_file(self, head):
        mode, key, name = self.path.strip("/").split("/", 2)
        item = self.server.fixtures[name]
        size = item["bytes"]
        requested = self.headers.get("Range")
        match = re.fullmatch(r"bytes=(\d+)-(\d+)", requested or "")
        first, last, status = 0, size - 1, 200
        if mode == "missing":
            status = 404
        elif requested and mode != "ignore":
            if match:
                first, last = (int(value) for value in match.groups())
            if not match or first > last or first >= size:
                status = 416
            else:
                last = min(last, size - 1)
                status = 206
        advertised = last - first + 1 if status < 400 else (23 if mode == "missing" else 0)
        if head and mode == "probe":
            advertised = None
        content_range = None
        if status == 206:
            offset = int(mode == "bad-range")
            content_range = f"bytes {first + offset}-{last + offset}/{size}"
        elif status == 416:
            content_range = f"bytes */{size}"
        self.server.trace(key, self.command, requested, status, content_range, advertised)
        if head and key in self.server.head_barriers:
            self.server.head_barriers[key].wait(timeout=10)
        self.send_response(status)
        if advertised is not None:
            self.send_header("Content-Length", str(advertised))
        if mode != "ignore":
            self.send_header("Accept-Ranges", "bytes")
        if content_range:
            self.send_header("Content-Range", content_range)
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        if head:
            return
        if status >= 400:
            if mode == "missing":
                self.wfile.write(b"requested file missing\n")
            return

        try:
            if mode == "truncated" and first == 0:
                self.copy_bytes(item, first, min(8192, advertised))
                self.connection.shutdown(socket.SHUT_WR)
            elif mode == "stall" and first == 0:
                time.sleep(30)
            elif mode == "bad-range":
                available = min(advertised, size - first - 1)
                self.copy_bytes(item, first + 1, available)
                self.copy_bytes(item, 0, advertised - available)
            else:
                self.copy_bytes(item, first, advertised)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def copy_bytes(self, item, offset, count):
        with item["path"].open("rb") as source:
            source.seek(offset)
            while count:
                data = source.read(min(count, 131_072))
                if not data:
                    return
                self.wfile.write(data)
                count -= len(data)


def compile_classes(jdk, classes):
    command = [str(jdk / "javac.exe"), "-Xlint:all", "-d", str(classes), *map(str, SOURCES)]
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
    print(result.stdout + result.stderr, flush=True)
    result.check_returncode()


def base_command(jdk, classes):
    return [str(jdk / "java.exe"), "-Xms16m", "-Xmx64m", "-XX:ActiveProcessorCount=2",
            "-cp", str(classes)]


def spawn(jdk, classes, scratch, evidence, run_id, args, timeout, working_id=None):
    working = scratch / (working_id or run_id)
    working.mkdir(exist_ok=True)
    log = evidence / (run_id + ".log")
    start = time.perf_counter()
    with log.open("wb") as stream:
        process = subprocess.Popen(base_command(jdk, classes) + args, cwd=working,
                                   stdout=stream, stderr=subprocess.STDOUT)
    return {"process": process, "working": working, "log": log,
            "deadline": start + timeout, "peak_ws": 0}


def observe(job):
    process = job["process"]
    job["peak_ws"] = max(job["peak_ws"], peak_working_set(process))
    if process.poll() is not None:
        return True
    if time.perf_counter() >= job["deadline"]:
        process.kill()
        process.wait()
        job["timed_out"] = True
        return True
    return False


def run_result(job, name):
    log = job["log"].read_text(encoding="utf-8", errors="replace")
    metrics = re.search(r"^BENCH ((?:-?\d+ ?){6})$", log, re.MULTILINE)
    output = job["working"] / "downloads" / name
    result = {
        "exit_code": job["process"].returncode, "timed_out": job.get("timed_out", False),
        "peak_working_set_bytes": job["peak_ws"] or None,
        "output_bytes": output.stat().st_size if output.is_file() else None,
        "sha256": digest(output) if output.is_file() else None,
        "temp_files": sorted(path.name for path in output.parent.glob("part_*.tmp")),
        "stats_printed": "DOWNLOAD STATS" in log, "merge_complete": "Merge Complete!" in log,
    }
    if metrics:
        keys = ("elapsed_ns", "process_cpu_ns", "peak_workers", "worker_samples",
                "worker_runnable_samples", "worker_timed_waiting_samples")
        result.update(zip(keys, map(int, metrics.group(1).split()), strict=True))
    return result


def expected_ranges(size, workers):
    chunk = size // workers
    return sorted(f"bytes={i * chunk}-{(i + 1) * chunk - 1 if i < workers - 1 else size - 1}"
                  for i in range(workers))


def preflight(server, sizes):
    base = f"http://127.0.0.1:{server.server_port}"
    checks = []
    for mb in sizes:
        item = server.fixtures[str(mb)]
        url = f"{base}/range/preflight-{mb}/{mb}"
        with urlopen(Request(url, method="HEAD"), timeout=5) as response:
            assert response.status == 200
            assert int(response.headers["Content-Length"]) == item["bytes"]
        with urlopen(Request(url, headers={"Range": "bytes=7-12"}), timeout=5) as response:
            assert response.status == 206
            assert response.headers["Content-Range"] == f"bytes 7-12/{item['bytes']}"
            with item["path"].open("rb") as original:
                original.seek(7)
                assert response.read() == original.read(6)
        checks.append({**{k: v for k, v in item.items() if k != "path"},
                       "requests": server.requests[f"preflight-{mb}"]})
    return checks


def benchmarks(jdk, classes, scratch, evidence, server, plan, repeats):
    sizes = sorted({mb for mb, _ in plan})
    checks = preflight(server, sizes)
    (evidence / "preflight.json").write_text(json.dumps(checks, indent=2), encoding="utf-8")
    base = f"http://127.0.0.1:{server.server_port}"
    jobs = []
    rng = random.Random(20261212)
    for mb, workers in plan:
        for replicate in range(1, repeats + 1):
            jobs.append((mb, workers, replicate))
    rng.shuffle(jobs)
    running = []
    with (evidence / "raw.jsonl").open("w", encoding="utf-8", buffering=1) as results:
        for mb, workers, replicate in jobs:
            run_id = f"{mb}mb-{workers}t-r{replicate}"
            timeout = mb * 1_000_000 / 4096 * 0.1 / workers * 1.35 + 40
            job = spawn(jdk, classes, scratch, evidence, run_id,
                        ["BenchmarkLauncher", f"{base}/range/{run_id}/{mb}", str(workers), "out.bin"],
                        timeout)
            running.append((mb, workers, replicate, run_id, job))
            time.sleep(0.075)
        print(f"Launched {len(jobs)} trials, logs in {evidence}", flush=True)
        while running:
            remaining = []
            for mb, workers, replicate, run_id, job in running:
                if not observe(job):
                    remaining.append((mb, workers, replicate, run_id, job))
                    continue
                item = server.fixtures[str(mb)]
                requests = server.requests.get(run_id, [])
                result = run_result(job, "out.bin")
                gets = [request for request in requests if request["method"] == "GET"]
                ranges_ok = (len(requests) == workers + 1
                             and requests[0]["method"] == "HEAD" and requests[0]["status"] == 200
                             and all(request["status"] == 206 for request in gets)
                             and sorted(request["range"] for request in gets)
                             == expected_ranges(item["bytes"], workers))
                passed = (result["exit_code"] == 0 and not result["timed_out"] and ranges_ok
                          and result["merge_complete"] and not result["temp_files"]
                          and result["output_bytes"] == item["bytes"]
                          and result["sha256"] == item["sha256"] and "elapsed_ns" in result)
                row = {"id": run_id, "size_mb": mb, "threads": workers, "replicate": replicate,
                       "passed": passed, "expected_sha256": item["sha256"],
                       "ranges_ok": ranges_ok, "requests": requests, **result}
                results.write(json.dumps(row) + "\n")
                print(f"{run_id}: {'PASS' if passed else 'FAIL'} ({result.get('elapsed_ns', 0) / 1e9:.3f} s)",
                      flush=True)
                working = job["working"].resolve()
                if working.parent != scratch.resolve():
                    raise RuntimeError(f"Trial directory is outside the scratch directory: {working}")
                shutil.rmtree(working)
            running = remaining
            time.sleep(0.5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jdk", required=True, type=Path, help="JDK bin directory")
    parser.add_argument("--evidence", required=True, type=Path)
    parser.add_argument("--plan", required=True, help="Groups size:threads, e.g. 10:1,2;50:4,8,16")
    parser.add_argument("--repeats", default=5, type=int)
    args = parser.parse_args()
    plan = [(int(mb), int(workers)) for group in args.plan.split(";")
            for mb, config in [group.split(":")] for workers in config.split(",")]
    evidence = args.evidence.resolve()
    evidence.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="file-downloader-bench-") as temporary:
        scratch = Path(temporary)
        classes = scratch / "classes"
        classes.mkdir()
        compile_classes(args.jdk, classes)
        fixtures = {str(mb): fixture(scratch / f"{mb}.bin", mb * 1_000_000, 20261212 + mb)
                    for mb in sorted({mb for mb, _ in plan})}
        with HTTPServer(fixtures) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                benchmarks(args.jdk, classes, scratch, evidence, server, plan, args.repeats)
            finally:
                server.shutdown()


if __name__ == "__main__":
    main()
