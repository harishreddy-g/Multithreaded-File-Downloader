"""Run success and fault scenarios against the same unmodified application classes."""

import argparse
import json
from pathlib import Path
import socket
import tempfile
import threading
import time

from run_benchmarks import (HTTPServer, compile_classes, expected_ranges, fixture,
                            observe, run_result, spawn)


def wait(*jobs):
    pending = list(jobs)
    while pending:
        pending = [job for job in pending if not observe(job)]
        if pending:
            time.sleep(0.05)


def correct(result, reference):
    return (result["exit_code"] == 0 and not result["timed_out"]
            and result["output_bytes"] == reference["bytes"]
            and result["sha256"] == reference["sha256"] and result["merge_complete"]
            and not result["temp_files"])


def safe_rejection(result):
    return (result["output_bytes"] is None and not result["stats_printed"]
            and not result["temp_files"] and not result["timed_out"])


def run_suite(jdk, classes, scratch, evidence, server, smoke):
    base = f"http://127.0.0.1:{server.server_port}"
    sample = server.fixtures["a"]
    other = server.fixtures["b"]

    def url(mode, case, data="a"):
        return f"{base}/{mode}/{case}/{data}"

    def start(case, target, workers=4, output="out.bin", working=None, timeout=20):
        return spawn(jdk, classes, scratch, evidence, case,
                     ["BenchmarkLauncher", target, str(workers), output], timeout, working)

    def single(case, target, workers=4, working=None, timeout=20):
        job = start(case, target, workers, working=working, timeout=timeout)
        wait(job)
        return run_result(job, "out.bin")

    def gets(case):
        return [request for request in server.requests.get(case, []) if request["method"] == "GET"]

    results = []

    def record(case, expected, passed, outputs, request_ids=None):
        traces = {key: server.requests.get(key, []) for key in request_ids or [case]}
        row = {"id": case, "expectation": expected, "passed": passed,
               "actual": outputs, "requests": traces}
        results.append(row)
        print(f"{case}: {'PASS' if passed else 'FAIL'}", flush=True)

    case = "R01-ranges-remainder-cleanup"
    result = single(case, url("range", case))
    ranges_match = sorted(req["range"] for req in gets(case)) == expected_ranges(sample["bytes"], 4)
    record(case, "SHA-256 and length match, exact ranges including remainder, clean temporary files",
           correct(result, sample) and ranges_match, result)

    case = "R02-head-length-fallback"
    result = single(case, url("probe", case))
    record(case, "HEAD without length, then bytes=0-0/206 probe, then correct download",
           correct(result, sample) and len(gets(case)) == 5
           and gets(case)[0]["range"] == "bytes=0-0" and gets(case)[0]["status"] == 206, result)

    case = "R03-malformed-url"
    result = single(case, "not-a-url")
    log = (evidence / f"{case}.log").read_text()
    record(case, "Reject malformed URL with a diagnostic and leave no output",
           safe_rejection(result) and "no protocol" in log, result)

    case = "R04-connection-refused"
    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        result = single(case, f"http://127.0.0.1:{unused.getsockname()[1]}/unused")
    log = (evidence / f"{case}.log").read_text()
    record(case, "Diagnose refused connection and leave no output",
           safe_rejection(result) and "refused" in log.lower(), result)

    case = "R05-http-404"
    result = single(case, url("missing", case))
    record(case, "Treat 404 as failure, leave no final file or success statistics",
           safe_rejection(result), result)

    case = "R06-no-range-four-workers"
    result = single(case, url("ignore", case))
    record(case, "Download correctly via a whole-file fallback or reject safely",
           correct(result, sample) or safe_rejection(result), result)

    case = "R07-no-range-one-worker"
    result = single(case, url("ignore", case), workers=1)
    record(case, "A single complete body matches length and SHA-256",
           correct(result, sample) and len(gets(case)) == 1 and gets(case)[0]["status"] == 200, result)

    case = "R08-truncated-range"
    result = single(case, url("truncated", case), working="interruption-and-retry")
    record(case, "Incomplete range must not publish a corrupt final file or success statistics",
           safe_rejection(result), result)

    case = "R09-manual-retry"
    result = single(case, url("range", case), working="interruption-and-retry")
    record(case, "Fresh invocation in same directory recovers with all ranges re-requested",
           correct(result, sample) and len(gets(case)) == 4, result)

    case = "R10-stalled-range"
    result = single(case, url("stall", case), timeout=8)
    record(case, "Detect stalled local response and abort within the eight-second test deadline",
           safe_rejection(result), result)

    case = "R11-invalid-content-range"
    result = single(case, url("bad-range", case))
    record(case, "Reject misaligned Content-Range, even when output byte count would match",
           safe_rejection(result), result)

    case = "R12-concurrent-same-jvm"
    keys = [f"{case}-a", f"{case}-b"]
    barrier = threading.Barrier(2)
    server.head_barriers.update(dict.fromkeys(keys, barrier))
    job = spawn(jdk, classes, scratch, evidence, case,
                ["BenchmarkLauncher", url("range", keys[0]), "4", "a.bin",
                 url("range", keys[1], "b"), "b.bin"], timeout=20)
    wait(job)
    first, second = run_result(job, "a.bin"), run_result(job, "b.bin")
    record(case, "Both overlapping managers in one working directory produce the correct files",
           correct(first, sample) and correct(second, other), {"a": first, "b": second}, keys)

    case = "R13-concurrent-isolated"
    keys = [f"{case}-a", f"{case}-b"]
    barrier = threading.Barrier(2)
    server.head_barriers.update(dict.fromkeys(keys, barrier))
    jobs = [start(key, url("range", key, name)) for key, name in zip(keys, ("a", "b"), strict=True)]
    wait(*jobs)
    first, second = (run_result(job, "out.bin") for job in jobs)
    record(case, "Both overlapping JVMs with separate working directories produce correct files",
           correct(first, sample) and correct(second, other), {"a": first, "b": second}, keys)

    case = "R14-zero-workers"
    result = single(case, url("range", case), workers=0)
    record(case, "Reject zero workers with explicit thread-count validation",
           safe_rejection(result) and "threads must" in (evidence / f"{case}.log").read_text(), result)

    case = "R15-more-workers-than-bytes"
    result = single(case, url("range", case, "tiny"))
    record(case, "Three-byte file requested with four workers either downloads correctly or is rejected safely",
           correct(result, server.fixtures["tiny"]) or safe_rejection(result), result)

    case = "R16-empty-object"
    result = single(case, url("range", case, "empty"))
    record(case, "Known empty resource downloads to a zero-byte file",
           correct(result, server.fixtures["empty"]), result)

    payload = {"fixtures": {name: {key: value for key, value in item.items() if key != "path"}
                            for name, item in server.fixtures.items()}, "cases": results}
    output = evidence / "reliability.json"
    output.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    if smoke:
        case = "public-main-smoke"
        job = spawn(jdk, classes, scratch, evidence, case, ["src.Main"], timeout=150)
        wait(job)
        result = run_result(job, "final_audio.mp3")
        (evidence / "public-main-smoke.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(f"{case}: {result}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jdk", required=True, type=Path)
    parser.add_argument("--evidence", required=True, type=Path)
    parser.add_argument("--public-main-smoke", action="store_true")
    args = parser.parse_args()
    evidence = args.evidence.resolve()
    evidence.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="file-downloader-reliability-") as temporary:
        scratch = Path(temporary)
        classes = scratch / "classes"
        classes.mkdir()
        compile_classes(args.jdk, classes)
        fixtures = {name: fixture(scratch / f"{name}.bin", size, seed) for name, size, seed in (
            ("a", 262_147, 11), ("b", 262_147, 12), ("tiny", 3, 13), ("empty", 0, 14),
        )}
        with HTTPServer(fixtures) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                run_suite(args.jdk, classes, scratch, evidence, server, args.public_main_smoke)
            finally:
                server.shutdown()


if __name__ == "__main__":
    main()
