"""Separate UniFetch-only control. Run from the repository root with Python 3.11+."""
import argparse
import hashlib
import itertools
import json
import random
import statistics
import tempfile
import threading
import time
from pathlib import Path

from compare import Client, M, Origin, ROOT, ThreadingHTTPServer, digest, wait


def measure(client, server, library, expected, endpoint, workers):
    server.trace = []
    start = time.perf_counter()
    job_id = client.start(endpoint, threads=workers, sha256=expected)
    job = wait(client, job_id)
    elapsed = time.perf_counter() - start
    actual = digest(library / job["location"])
    if actual != expected or job["hash"] != expected:
        raise ValueError("Unexpected file digest.")
    gets = [r for r in server.trace if r["method"] == "GET"]
    if sum(r["sent"] for r in gets) != 32*M or len(gets) != (workers or 32):
        raise ValueError("Unexpected transfer.")
    client.api("action", id=job_id, action="remove")
    return dict(workers=workers, seconds=elapsed, get_count=len(gets), sha256=actual)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--jar", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    original = json.loads(Path(__file__).with_name("measured.json").read_text("utf-8"))
    binary = digest(args.jar)
    with tempfile.TemporaryDirectory() as work, ThreadingHTTPServer(("127.0.0.1", 0), Origin) as server:
        server.socket.listen(128)
        server.payload = memoryview(random.Random(982).randbytes(128*M))
        sha = hashlib.sha256(server.payload[:32*M]).hexdigest()
        if sha != original["test32_sha256"]:
            raise ValueError("Test payload does not match the comparison.")
        library = Path(work) / "library"
        threading.Thread(target=server.serve_forever, daemon=True).start()
        client = Client(ROOT/"dist/UniFetch/runtime/bin/java.exe", args.jar.resolve(), ROOT, server, library)
        try:
            modes = (0, 1, 12)
            for workers in modes:
                measure(client, server, library, sha, "/plain.bin", workers)
            rows = []
            for n, order in enumerate(itertools.permutations(modes), 1):
                for workers in order:
                    row = measure(client, server, library, sha, "/paced.bin", workers)
                    rows.append(dict(round=n, **row))
                    print(n, workers, round(row["seconds"], 4), flush=True)
            medians = {str(w): statistics.median(r["seconds"] for r in rows if r["workers"] == w)
                       for w in modes}
            result = dict(jar_sha256=binary, same_jar=binary == original["jar_sha256"],
                          fixture="/paced.bin", size_MiB=32, per_connection_MiB_s=8,
                          workers={"0": "Auto", "1": "single stream", "12": "fixed 12"},
                          medians=medians, runs=rows)
            with args.output.open("x", encoding="utf-8") as out:
                json.dump(result, out, indent=2)
            print("Same JAR", result["same_jar"], medians)
        finally:
            client.stop()
            server.shutdown()


if __name__ == "__main__":
    main()
