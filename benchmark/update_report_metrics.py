"""Update the generated Markdown sections using the recorded benchmark trials."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import statistics


PLAN = {10: (1, 2, 4, 8, 16), 50: (1, 2, 4, 8, 16),
        100: (1, 2, 4, 8, 16), 500: (8, 16)}
REPEATS = 5
LOGICAL_PROCESSORS = 20


def seconds(row):
    return row["elapsed_ns"] / 1e9


def core_percent(row):
    return 100 * row["process_cpu_ns"] / row["elapsed_ns"]


def working_set(row):
    return row["peak_working_set_bytes"] / 2**20


def timed_wait_percent(row):
    return 100 * row["worker_timed_waiting_samples"] / row["worker_samples"]


def median_metric(rows, field, metric):
    values = [metric(row) for row in rows if row.get(field)]
    return f"{statistics.median(values):.2f}" if values else "—"


def render_summary(groups, rows):
    complete = {key: statistics.median(map(seconds, trials))
                for key, trials in groups.items() if len(trials) == REPEATS}
    passed = sum(row["passed"] for row in rows)
    successes = [row for row in rows if row["passed"]]
    total_gb = sum(row["output_bytes"] for row in successes) / 1e9
    lines = [f"**{passed} passed and {len(rows) - passed} failed among {len(rows)} completed performance trials.** "
             f"The successful trials produced {total_gb:.2f} GB of SHA-256-verified output. "
             "The local reliability suite had 7 passes and 9 failures."]
    if successes:
        largest = max(row["size_mb"] for row in successes)
        max_workers = max(row["peak_workers"] for row in successes)
        counts = sorted({row["threads"] for row in successes if row["size_mb"] == largest})
        configs = ", ".join(str(count) for count in counts)
        lines.append(f"**{max_workers} concurrent download workers observed** in one application invocation. "
                     f"The largest SHA-256-verified download was **{largest} MB**, with successful runs at "
                     f"worker count{'s' if len(counts) != 1 else ''} {configs}.")
    for mb, configs in PLAN.items():
        sizes = [(complete[mb, workers], workers) for workers in configs if (mb, workers) in complete]
        if len(sizes) != len(configs):
            continue
        fastest, workers = min(sizes)
        baseline = complete.get((mb, 1))
        text = (f"At **{mb} MB**, **{workers} workers** had the shortest median time of configurations tested "
                f"for that size, **{fastest:.3f} s** at **{mb / fastest:.4f} MB/s**.")
        if baseline is not None:
            ratio = baseline / fastest
            text += (f" The one-worker median was {baseline:.3f} s ({mb / baseline:.4f} MB/s). "
                     f"The result was **{ratio:.2f}× speedup**, **{100 * (1 - 1 / ratio):.2f}% less time** "
                     f"and **{100 * (ratio - 1):,.2f}% higher throughput**.")
        elif (mb, 8) in complete and workers == 16:
            ratio = complete[mb, 8] / fastest
            text += (f" Against the same-size 8-worker run, the result was **{ratio:.2f}× speedup**, "
                     f"**{100 * (1 - 1 / ratio):.2f}% less time** and "
                     f"**{100 * (ratio - 1):.2f}% higher throughput**.")
        lines.append(text)
    return "\n\n".join(lines)


def render_comparisons(groups, totals):
    lines = ["| MB | Workers | Valid / completed | Median s | IQR s | Min–max s | MB/s | Time ↓ | Throughput ↑ | Speedup |",
             "|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    resources = ["| MB | Workers | CPU % of one logical core | CPU % of host | Median peak WS MiB | Largest peak WS MiB | Peak live workers | Median timed-waiting samples % |",
                 "|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for mb, configs in PLAN.items():
        baseline = groups[mb, 1]
        for workers in configs:
            valid = groups[mb, workers]
            count = len(valid)
            total = totals[mb, workers]
            if not valid:
                lines.append(f"| {mb} | {workers} | {count}/{total} | — | — | — | — | — | — | — |")
                continue
            times = list(map(seconds, valid))
            time = statistics.median(times)
            if len(times) >= 2:
                p25, _, p75 = statistics.quantiles(times, n=4, method="inclusive")
                iqr = f"{p75 - p25:.3f}"
            else:
                iqr = "—"
            comparisons = ["—"] * 3
            if count == REPEATS and len(baseline) == REPEATS:
                ratio = statistics.median(map(seconds, baseline)) / time
                comparisons = [f"{100 * (1 - 1 / ratio):.2f}%", f"{100 * (ratio - 1):.2f}%", f"{ratio:.2f}×"]
            lines.append("| " + " | ".join([str(mb), str(workers), f"{count}/{total}", f"{time:.3f}", iqr,
                                            f"{min(times):.3f}–{max(times):.3f}", f"{mb / time:.4f}",
                                            *comparisons]) + " |")
            memory = [working_set(row) for row in valid if row.get("peak_working_set_bytes")]
            mem = f"{statistics.median(memory):.2f} | {max(memory):.2f}" if memory else "— | —"
            cpu = median_metric(valid, "process_cpu_ns", core_percent)
            host_cpu = median_metric(valid, "process_cpu_ns", lambda row: core_percent(row) / LOGICAL_PROCESSORS)
            timed_wait = median_metric(valid, "worker_samples", timed_wait_percent)
            live = max(row["peak_workers"] for row in valid)
            resources.append(f"| {mb} | {workers} | {cpu} | {host_cpu} | {mem} | {live} | {timed_wait} |")
    return "\n".join(lines) + "\n\n### Client process and worker samples\n\n" + "\n".join(resources)


def render_trials(rows):
    lines = ["| MB | Workers | Rep | Time s | MB/s | CPU s | CPU core % | Peak WS MiB | Peak workers | State samples | Runnable % | Timed waiting % | Result |",
             "|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|:---:|"]
    order = lambda row: (row["size_mb"], row["threads"], row["replicate"])
    for row in sorted(rows, key=order):
        mb, workers, rep = order(row)
        if "elapsed_ns" in row:
            time = seconds(row)
            sample_count = row["worker_samples"]
            throughput = f"{mb / time:.4f}" if row["passed"] else "—"
            cpu_time = f"{row['process_cpu_ns'] / 1e9:.3f}"
            runnable = f"{100 * row['worker_runnable_samples'] / sample_count:.2f}" if sample_count else "—"
            timed_wait = f"{timed_wait_percent(row):.2f}" if sample_count else "—"
            metrics = (f"{time:.3f} | {throughput} | {cpu_time} | {core_percent(row):.2f} | "
                       f"{{mem}} | {row['peak_workers']} | {sample_count} | {runnable} | {timed_wait}")
        else:
            metrics = "— | — | — | — | {mem} | — | — | — | —"
        mem = f"{working_set(row):.2f}" if row.get("peak_working_set_bytes") else "—"
        result = "PASS" if row["passed"] else "FAIL"
        lines.append(f"| {mb} | {workers} | {rep} | {metrics.format(mem=mem)} | {result} |")
    return "\n".join(lines)


def replace_section(text, name, content):
    begin, end = f"<!-- BEGIN {name} -->", f"<!-- END {name} -->"
    head, remaining = text.split(begin, 1)
    _, tail = remaining.split(end, 1)
    return f"{head}{begin}\n\n{content}\n\n{end}{tail}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw", type=Path)
    parser.add_argument("report", type=Path)
    args = parser.parse_args()
    rows = [json.loads(line) for line in args.raw.read_text(encoding="utf-8").splitlines()]
    groups = defaultdict(list)
    totals = defaultdict(int)
    for row in rows:
        key = row["size_mb"], row["threads"]
        totals[key] += 1
        if row["passed"]:
            groups[key].append(row)
    report = args.report.read_text(encoding="utf-8")
    report = replace_section(report, "RESULT SUMMARY", render_summary(groups, rows))
    report = replace_section(report, "COMPARISONS", render_comparisons(groups, totals))
    report = replace_section(report, "RAW TRIALS", render_trials(rows))
    args.report.write_text(report, encoding="utf-8")


if __name__ == "__main__":
    main()
