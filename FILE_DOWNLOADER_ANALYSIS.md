# Multithreaded File Downloader analysis

Tested on 12 December 2026 (IST) from Git commit `77b09a091625c244bd881b2b7596c365a0f66988`. The benchmark compiled the three application source files and exercised `DownloadManager.startDownload()` through a configurable launcher. The application source, checked-in class files, and bundled downloads were unchanged.

## Verified results

<!-- BEGIN RESULT SUMMARY -->

**85 passed and 0 failed among 85 completed performance trials.** The successful trials produced 9.00 GB of SHA-256-verified output. The local reliability suite had 7 passes and 9 failures.

**16 concurrent download workers observed** in one application invocation. The largest SHA-256-verified download was **500 MB**, with successful runs at worker counts 8, 16.

At **10 MB**, **16 workers** had the shortest median time of configurations tested for that size, **19.309 s** at **0.5179 MB/s**. The one-worker median was 259.320 s (0.0386 MB/s). The result was **13.43× speedup**, **92.55% less time** and **1,242.97% higher throughput**.

At **50 MB**, **16 workers** had the shortest median time of configurations tested for that size, **88.984 s** at **0.5619 MB/s**. The one-worker median was 1251.351 s (0.0400 MB/s). The result was **14.06× speedup**, **92.89% less time** and **1,306.26% higher throughput**.

At **100 MB**, **16 workers** had the shortest median time of configurations tested for that size, **166.990 s** at **0.5988 MB/s**. The one-worker median was 2497.335 s (0.0400 MB/s). The result was **14.95× speedup**, **93.31% less time** and **1,395.50% higher throughput**.

At **500 MB**, **16 workers** had the shortest median time of configurations tested for that size, **800.924 s** at **0.6243 MB/s**. Against the same-size 8-worker run, the result was **1.96× speedup**, **49.06% less time** and **96.31% higher throughput**.

<!-- END RESULT SUMMARY -->

All comparative results use the same source implementation and decimal MB. These are Windows loopback measurements of a downloader with a built-in delay. The public HTTPS demo did not complete in this environment because the configured hostname failed local DNS resolution.

### Resume wording

> Built a Java downloader with HTTP byte ranges and up to 16 parallel workers. Verified downloads up to 500 MB with SHA-256 and reduced median 100 MB completion time by 93.31% versus one worker in a controlled loopback benchmark.

## Source-code analysis

### Project structure and technologies

| Component | Responsibility |
|---|---|
| [`src.Main`](src/Main.java#L5) | Standalone entry point. Instantiates the manager with a hard-coded SoundHelix HTTPS URL, 5 workers and `final_audio.mp3`, then calls `startDownload()`. It ignores command-line arguments. |
| [`src.manager.DownloadManager`](src/manager/DownloadManager.java#L12) | Gets the remote length, divides it into inclusive byte ranges, starts and joins workers, merges their files in offset order, deletes parts, and reports elapsed time and average speed. It accepts URL, worker count and output name through the constructor. |
| [`src.task.DownloadTask`](src/task/DownloadTask.java#L9) | Implements `Runnable`. Opens one `HttpURLConnection` per assigned range, streams the response to a part file and prints worker progress or an error. |

The application uses the Java standard library. `java.net.URL` and `HttpURLConnection` provide URL parsing and HTTP/HTTPS connectivity. `java.io.File`, `InputStream`, `FileInputStream`, and `FileOutputStream` provide filesystem and byte-stream operations. Java concepts present include packages, object composition, private fields and methods, interface implementation, platform threads, blocking I/O, try-with-resources, checked and unchecked exceptions, `long` byte counts and offsets, and byte-array buffering. The manager reports elapsed wall time with `System.currentTimeMillis()`.

The repository contains a README, loose compiled artifacts in several layouts and two bundled download files in addition to the three `.java` sources. Several `.class` files declare different package layouts from the current source. The clean build used only those three sources and the separate test launcher. There is no checked-in Maven or Gradle descriptor or application test suite. `src/class.gitignore` is a regular file with that name and Git still tracks the checked-in `.class` files. The bundled files were outside the benchmark evidence.

### Execution flow and HTTP ranges

1. The manager sends `HEAD`, reads `Content-Length` and disconnects. If the length is nonpositive, it sends `Range: bytes=0-0`. For a `206` or `200` probe response it parses the total after the final `/` in `Content-Range`, when present, or uses the response `Content-Length`. It closes the probe stream, and a remaining nonpositive length stops the download. The HEAD path does not validate the HTTP status. [Metadata code](src/manager/DownloadManager.java#L31)
2. For size `S` and configured workers `N`, the manager computes `chunkSize = S / N` with integer division. Worker `i`, counted from zero, starts at `i × chunkSize` and ends at `start + chunkSize − 1`. The final worker ends at `S − 1`, absorbing the remainder. The manager creates `downloads` relative to the working directory. [Range calculation](src/manager/DownloadManager.java#L74)
3. Each worker opens its own connection and sets `Range: bytes=<start>-<end>`. It logs the response status and uses that response's `Content-Length` for progress. It reads up to 4,096 bytes at a time until EOF and writes sequentially to `downloads/part_<start>.tmp`. It logs changed percentage values divisible by 25 when the response length is known. Each successful read/write iteration calls `Thread.sleep(100)`, including the last. [Worker I/O](src/task/DownloadTask.java#L47)
4. The manager joins all workers, then copies the parts into the final file in increasing offset order with a separate 4,096-byte buffer. After closing the output it attempts to delete each part. The reported average speed uses the expected remote byte count divided by 1,024 and elapsed seconds, so the label `KB/s` represents KiB/s. Timing covers metadata discovery, transfer, joining, merging and cleanup. [Join and statistics](src/manager/DownloadManager.java#L138) · [Merge and cleanup](src/manager/DownloadManager.java#L189)

**RandomAccessFile.** The current source never instantiates or imports `RandomAccessFile` and performs no seek or positional write. Each worker owns a forward-only stream to a separate part, followed by a single-threaded merge. A successful run writes approximately `S` bytes of parts, reads `S` bytes to merge, and writes `S` bytes of final output. Part files and final output can occupy about `2 × S` bytes before deletion, excluding an existing output and filesystem overhead.

### Thread management, safety and error handling

| Area | Source observation and consequence |
|---|---|
| Worker lifecycle | The manager starts one named Java platform `Thread` for each range. It retains a `Thread[]` and calls `join()` in index order. Downloads overlap once started. There is no thread pool, reusable executor, task queue, or dynamic load balancing. |
| Publication and synchronization | `Thread.start()` publishes each task's constructor state, and `join()` waits for termination before the manager reads the parts. For one valid invocation, each worker has its own connection, buffer, counters, and offset-specific path. No application lock or shared progress counter is needed for that design. A join does not communicate success. |
| Shared state across downloads | Part filenames use only the range's starting byte. Managers in the same working directory can truncate, overwrite, merge or delete each other's parts. The manager also has mutable per-run state and no guard against overlapping calls on the same instance. Directory creation and file deletion have unchecked return values. |
| Worker failure and interruption | Workers catch generic `Exception`, log its message and return without conveying failure to the manager. An interruption during `sleep()` is swallowed after logging. If a `join()` is interrupted, the manager's catch logs the message and can leave workers running. There is no explicit coordinated cancellation, retry, resume, connect timeout or read timeout. |
| HTTP and integrity | Worker code does not require `206`, compare `Content-Range` with the assigned range, enforce the exact byte count or validate the final hash. It also has no entity validator across requests. Incorrect, incomplete or changed bodies can be merged. Receiving `200` from a range-ignoring server works with one worker if that response contains the complete target. With multiple workers each can save a complete copy. |
| Resource and output handling | Worker streams use try-with-resources. Worker connections have no explicit `disconnect()` or `finally`. Probe disconnect is on the normal path. Merge streams are closed manually, so a merge exception can leave streams open and a partial or empty final file behind. Merge catches its own exceptions and the manager can still print stats. Cleanup runs after the normal merge path and does not check whether `File.delete()` succeeded. |
| Input and API boundaries | The standalone entry point is preset and there is no GUI or CLI configuration parser. The manager accepts any worker count without range checks. Zero causes division by zero, a negative count can cause `NegativeArraySizeException`, and a worker count above the file length produces invalid ranges and repeated part offsets. Zero-byte and indeterminate-length resources are unsupported by the current discovery path. The API returns `void`, reports via stdout and generally exits with status 0 even after a handled error. |

Parallel range transfers, size probing, chunk splitting, per-worker progress, a sequential merge, cleanup on a successful download and end-to-end application statistics are implemented. Multi-download isolation exists when each application uses a separate working directory. The reliability suite below distinguishes successful scenarios from error paths that publish incorrect output.

## Benchmark environment

| Item | Observed setting |
|---|---|
| Platform | ASUS VivoBook K3502ZA, Windows 11 26H2 build 26300.10251, x64 |
| CPU | Intel Core i7-12700H, 14 physical cores and 20 logical processors, verified through the host registry and Windows processor topology API |
| Memory | 15.63 GiB visible to the OS, measured with `GlobalMemoryStatusEx` |
| Storage | Scratch files on C: with NTFS. Windows registry lists a Micron 2450 NVMe device. Host filesystem caching was enabled and untouched. |
| Java | Oracle JDK 25.0.1 LTS, 64-bit HotSpot, `javac` 25.0.1 |
| Harness | Python 3.14.0 standard library HTTP/1.1 server and orchestration, plus a separate Java launcher |
| Transport | IPv4 loopback (`127.0.0.1`), plaintext HTTP, no simulated WAN latency or server rate cap |
| JVM settings | Fresh process for every trial, `-Xms16m -Xmx64m -XX:ActiveProcessorCount=2`. The last flag limits the processor count seen by JVM ergonomics. Worker counts are passed to the manager. The test applies no OS CPU affinity. |
| Run schedule | 07:56–08:38 IST. One shared performance server, all trials launched in seeded shuffled order in the same batch, with at least 75 ms between launches. Overlap reduced total benchmark duration. Trials shared server, host CPU, memory and disk. Each invocation had its own working directory and file names. The reliability suite also ran on the host during part of the batch. |

## Performance methodology

- Generated deterministic pseudorandom binary files and computed the original SHA-256 once per size. Each size used one immutable source file for all worker configurations and repetitions. `1 MB = 1,000,000 bytes` and `1 MiB = 1,048,576 bytes`.
- Before opening benchmark traffic, confirmed `HEAD → 200` with the correct full `Content-Length` and `GET Range: bytes=7-12 → 206` with matching `Content-Range` and six body bytes identical to the source. Each successful benchmark trial also required a valid metadata response, all expected HTTP `206` range requests, exit code 0, complete merge, clean parts, exact output length and matching SHA-256.
- Used the application's supported one-worker mode as the baseline at 10, 50 and 100 MB. It sends a full-span Range request and retains the same sleep, part-file and merge stages. The matrix scheduled 5 repetitions per cell, for 85 trials. At 500 MB the batch ran 8 and 16 workers. The sleep-only lower bounds at 500 MB are 203.5 minutes with 1 worker, 101.7 minutes with 2 and 50.9 minutes with 4. Those cells were outside the practical run budget, so there is no 500 MB single-worker comparison.
- Measured wall time with `System.nanoTime()` immediately around `startDownload()`. This includes the metadata request, worker setup, range transfer, built-in sleeps, joins, merge, deletion and application logging. JVM startup, launcher setup, checksum verification and harness cleanup occur outside the measured interval. An application timing print exists in the logs as a cross-check.
- Calculated each run's average throughput as `MB / elapsed_seconds`. Per-cell throughput is `MB / median_seconds`, which equals the median per-run throughput for five runs. The time reduction is `100 × (T₁ − Tₙ) / T₁`, the speedup is `T₁ / Tₙ` and the throughput increase is `100 × (T₁ / Tₙ − 1)`. Time variability uses the interquartile range (inclusive percentiles, Q3 minus Q1) and the observed minimum and maximum. Speed ratios use full-precision medians.
- Measured the JVM's CPU time via the difference in `OperatingSystemMXBean.getProcessCpuTime()` around the call. `CPU % of one logical core` is `100 × CPU seconds / elapsed seconds`. Dividing by 20 gives the fraction of the host's total logical CPU capacity as a percentage. Both figures describe the client JVM, including overhead from the sampler. They exclude server and orchestrator CPU.
- Recorded the Windows kernel's process `PeakWorkingSetSize` through `GetProcessMemoryInfo` at approximately 500 ms intervals and at completion. The maximum captures the JVM's peak resident working set reported by the kernel at the observation points, including startup and shared resident pages. It measures whole process memory. It does not measure heap alone or include the fixture server, OS file cache or combined batch footprint.
- Sampled Java thread states every 500 ms using `ThreadMXBean`, filtering worker names starting with `Downloader-`. Counted peak live workers and the fraction of live-worker observations in each state. `TIMED_WAITING` is consistent with the worker sleep. `RUNNABLE` may include native I/O and does not measure per-worker CPU or per-socket activity. A sampling boundary can miss brief transitions.

### Reference file fingerprints

| Size / bytes | SHA-256 |
|---:|---|
| 10 MB / 10,000,000 | `5124ed7a82634477ba3d7f89b6b77560ffb07d3345f3a5d798d7f72b0aa3b04e` |
| 50 MB / 50,000,000 | `6882f4cbaa72346e7322dcb7df38d264c9b17a18b2957534965af28be1066cc8` |
| 100 MB / 100,000,000 | `ca3bd2d334d44d00146b32b4f2239f23cf55ded882a36ce68023d6bf15afda3b` |
| 500 MB / 500,000,000 | `c48e4dfea17e26cca6b0915244b8e0e63bea7093b7011b633a8b54013524eb21` |

The per-trial trace includes the requests and status codes, expected and observed SHA-256, bytes, cleanup and timing data. [Range preflight](benchmark/performance/preflight.json) · [Raw trial data](benchmark/performance/raw.jsonl)

## Performance comparisons

<!-- BEGIN COMPARISONS -->

| MB | Workers | Valid / completed | Median s | IQR s | Min–max s | MB/s | Time ↓ | Throughput ↑ | Speedup |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 10 | 1 | 5/5 | 259.320 | 1.104 | 258.088–260.441 | 0.0386 | 0.00% | 0.00% | 1.00× |
| 10 | 2 | 5/5 | 134.501 | 0.232 | 134.054–134.767 | 0.0743 | 48.13% | 92.80% | 1.93× |
| 10 | 4 | 5/5 | 65.480 | 0.233 | 65.390–65.848 | 0.1527 | 74.75% | 296.03% | 3.96× |
| 10 | 8 | 5/5 | 35.314 | 0.910 | 33.877–36.334 | 0.2832 | 86.38% | 634.33% | 7.34× |
| 10 | 16 | 5/5 | 19.309 | 0.667 | 18.774–20.301 | 0.5179 | 92.55% | 1242.97% | 13.43× |
| 50 | 1 | 5/5 | 1251.351 | 0.271 | 1251.070–1253.271 | 0.0400 | 0.00% | 0.00% | 1.00× |
| 50 | 2 | 5/5 | 629.741 | 0.882 | 628.699–630.350 | 0.0794 | 49.68% | 98.71% | 1.99× |
| 50 | 4 | 5/5 | 322.438 | 1.440 | 321.559–324.235 | 0.1551 | 74.23% | 288.09% | 3.88× |
| 50 | 8 | 5/5 | 166.859 | 1.197 | 165.611–167.668 | 0.2997 | 86.67% | 649.94% | 7.50× |
| 50 | 16 | 5/5 | 88.984 | 1.191 | 82.529–90.048 | 0.5619 | 92.89% | 1306.26% | 14.06× |
| 100 | 1 | 5/5 | 2497.335 | 3.617 | 2490.973–2498.198 | 0.0400 | 0.00% | 0.00% | 1.00× |
| 100 | 2 | 5/5 | 1251.342 | 1.146 | 1249.543–1252.131 | 0.0799 | 49.89% | 99.57% | 2.00× |
| 100 | 4 | 5/5 | 631.828 | 0.168 | 630.896–632.180 | 0.1583 | 74.70% | 295.26% | 3.95× |
| 100 | 8 | 5/5 | 322.708 | 0.124 | 321.586–323.387 | 0.3099 | 87.08% | 673.87% | 7.74× |
| 100 | 16 | 5/5 | 166.990 | 0.315 | 166.816–169.128 | 0.5988 | 93.31% | 1395.50% | 14.95× |
| 500 | 8 | 5/5 | 1572.306 | 2.477 | 1562.414–1586.442 | 0.3180 | — | — | — |
| 500 | 16 | 5/5 | 800.924 | 9.877 | 789.430–805.189 | 0.6243 | — | — | — |

### Client process and worker samples

| MB | Workers | CPU % of one logical core | CPU % of host | Median peak WS MiB | Largest peak WS MiB | Peak live workers | Median timed-waiting samples % |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 10 | 1 | 0.55 | 0.03 | 49.93 | 50.00 | 1 | 96.28 |
| 10 | 2 | 1.10 | 0.06 | 50.58 | 50.73 | 2 | 94.30 |
| 10 | 4 | 2.08 | 0.10 | 51.17 | 51.34 | 4 | 97.84 |
| 10 | 8 | 3.98 | 0.20 | 51.73 | 52.56 | 8 | 98.65 |
| 10 | 16 | 8.93 | 0.45 | 53.64 | 53.93 | 16 | 95.62 |
| 50 | 1 | 0.30 | 0.01 | 49.88 | 49.96 | 1 | 98.59 |
| 50 | 2 | 0.52 | 0.03 | 50.63 | 50.77 | 2 | 98.28 |
| 50 | 4 | 1.09 | 0.05 | 51.09 | 51.43 | 4 | 96.59 |
| 50 | 8 | 2.40 | 0.12 | 51.89 | 52.48 | 8 | 95.19 |
| 50 | 16 | 4.41 | 0.22 | 53.47 | 54.16 | 16 | 90.96 |
| 100 | 1 | 0.28 | 0.01 | 49.90 | 49.96 | 1 | 98.79 |
| 100 | 2 | 0.48 | 0.02 | 50.43 | 50.67 | 2 | 98.60 |
| 100 | 4 | 0.91 | 0.05 | 51.00 | 51.34 | 4 | 98.07 |
| 100 | 8 | 1.85 | 0.09 | 52.27 | 52.46 | 8 | 96.64 |
| 100 | 16 | 4.19 | 0.21 | 53.25 | 53.71 | 16 | 95.49 |
| 500 | 8 | 1.43 | 0.07 | 51.80 | 52.50 | 8 | 98.85 |
| 500 | 16 | 2.46 | 0.12 | 53.35 | 53.65 | 16 | 98.26 |

<!-- END COMPARISONS -->

The batch compares fixed code, fixtures, server behavior, machine and JVM flags. Instantaneous load changed as the overlapping trials finished. Repetitions quantify variability within this batch and do not establish isolated-run variance or internet throughput.

## Reliability testing

**7 cases passed, 9 failed.** Each row is one end-to-end scenario. The rejection cases require an appropriate diagnostic where specified, no false success statistics and no invalid final output. A JVM exit code of zero alone was insufficient. R13 is one scenario with two validated outputs. The public demo smoke check is described separately.

| ID | Scenario | Result | Observed behavior |
|---|---|:---:|---|
| R01 | Four normal ranges with a 3-byte remainder | Pass | Server received all expected ranges. The merged 262,147-byte file matched SHA-256 and all parts were removed. |
| R02 | HEAD omits `Content-Length` | Pass | Client used a `bytes=0-0` probe with `206`, then four full chunk ranges. Length, SHA-256 and cleanup matched expectations. |
| R03 | Malformed URL | Pass | Printed `no protocol: not-a-url`. No output or success stats. Exit code 0. |
| R04 | Valid URL, connection refused | Pass | Printed `Connection refused: connect`. No output or success stats. Exit code 0. |
| R05 | HTTP `404` with a 23-byte error representation | Fail | Treated the HEAD error length as a download length, requested four ranges, created a zero-byte final file after the workers failed, and printed download stats. |
| R06 | Server returns `200` to all four Range requests | Fail | Merged four complete bodies, 1,048,588 bytes total for a 262,147-byte fixture. Hash mismatch. Printed merge success and stats. |
| R07 | Server returns `200` to a one-worker Range request | Pass | The one complete response merged into the correct 262,147-byte file. SHA-256 matched. |
| R08 | Connection closed early on the first `206` range | Fail | First range advertised 65,536 bytes but sent 8,192. The worker logged `Premature EOF`. The app merged a 204,803-byte file with the wrong hash, printed success and deleted the parts. |
| R09 | Manual rerun in the same directory after R08 | Pass | Re-requested all four ranges and overwrote the corrupt output with the correct file. Hash matched. Part files were cleared. |
| R10 | Stalled body after valid first-range headers | Fail | The worker did not abort within the 8-second test deadline. The harness terminated the JVM. No final file and four leftover temporary parts. |
| R11 | Misaligned `Content-Range` and a same-size wrong body | Fail | Merged a 262,147-byte file with a wrong hash and printed merge success. Length alone would pass. |
| R12 | Two overlapping managers in one JVM and working directory, distinct output names | Fail | Both outputs had the correct length but had the same incorrect hash. Both logged merge success. Requests targeted different source files of the same length, producing identical part paths. |
| R13 | Two overlapping JVMs in separate working directories | Pass | Both outputs matched their respective original SHA-256 values. Both cleaned their parts. |
| R14 | Zero workers | Fail | Printed `/ by zero` and exited 0. No explicit thread-count validation. |
| R15 | Four workers for a 3-byte input | Fail | Three invalid ranges returned `416`. All four merge iterations read `part_0.tmp`. The final file was 12 bytes with a wrong hash. |
| R16 | Empty resource | Fail | A zero-length HEAD triggered a range probe that returned `416`. No empty output file was produced. |

The normal 262,147-byte reference A hash was `dabe82816325bcc3391497ee384c7b42c5c66a65ab26c566ead1f598495b1fab`. Concurrent reference B used the same length with hash `817729f202b8b1550c1f03a1fe38b7d63d031fc15ad5895130c7cf46f304f583`. Both R12 outputs instead shared hash `0c37d4d00a9e5be3b518cf04a3bd10325def54514c083a1df99ef39ebc726a65`. R11 produced hash `7ac1e7bf84f2049a5be968e3a0ebc99d3ae4ad2444c0d23264c5f5d663c54f52`. [Raw fault observations and checksums](benchmark/reliability/reliability.json)

**Standalone smoke check.** Ran the freshly built `src.Main` in a scratch working directory using its preset URL. It printed `www.soundhelix.com`, returned 0 and produced no file. A separate name lookup from the same execution environment returned Winsock `11001` (`getaddrinfo failed`). The public download has no verified completion, HTTP response, SHA-256 or timing. [Application output](benchmark/reliability/public-main-smoke.log) · [Recorded outcome](benchmark/reliability/public-main-smoke.json)

## Interpretation and possible improvements

**Theoretical expectation from the source.** One worker can transfer at most 4,096 bytes per sleep cycle. At 100 ms per cycle, the sleep-only ceiling is `0.04096 MB/s` per worker, or `0.65536 MB/s` with 16 workers, before socket, disk, startup, scheduler and merge overhead. A read may return fewer bytes. Parallel workers overlap the artificial sleeps, so high speedups here are consistent with the transfer loop. Removing the delay, changing the workload or using a WAN could significantly change the results. Network saturation, server limits and disk throughput were outside the scope of this loopback run.

| Priority | Possible change | Rationale |
|---|---|---|
| 1 | Require matching `206` and `Content-Range` for each partial response, verify exact range lengths and propagate worker errors. Detect a `200` range response and either restart cleanly as a single full-body GET or report the unsupported server. | Prevent the duplicated, truncated and offset-corrupted outputs reproduced above. Explicitly handle empty files and validate the worker limit before splitting. |
| 2 | Stage each download in a unique directory, use try-with-resources throughout and atomically publish a validated staged output when supported by the filesystem. Use a stable validator across chunk requests and, when a trusted digest is supplied, verify it before publishing. | Prevent concurrent collisions and reduce the chance of exposing partial output. Robust cleanup and a structured result would make failures observable to callers. |
| 3 | Add explicit timeouts, bounded retry for transient errors, cancellation and a bounded executor with result propagation. | Avoid indefinite waits and make worker lifecycle, failure and retry visible to the manager. |
| 4 | Remove the unconditional per-read sleep or make throttling explicit, then remeasure. Evaluate larger buffers and positional `FileChannel` writes against the existing staged merge. | Separate transfer performance from the built-in rate cap. Direct-offset writes could remove the merge pass and reduce temporary storage, provided partial files are validated before publication. |

## Reproduction commands

Run from the project root in PowerShell. The Python commands create fresh evidence directories and compile to temporary directories. The benchmark scripts generate fixture files locally, leave the original source and bundled downloads untouched, and remove the fixture and output scratch data after collecting hashes and independent process metrics. The first `javac` equivalent below documents the invocation made by both Python scripts.

```powershell
git rev-parse HEAD
git status --short
$jdkBin = 'C:\Program Files\Java\jdk-25\bin'
& "$jdkBin\java.exe" -version
& "$jdkBin\javac.exe" -version
python -VV

# `javac` was also run against the three application sources alone.
$classes = Join-Path ([System.IO.Path]::GetTempPath()) 'downloader-analysis-classes'
New-Item -ItemType Directory -Path $classes -Force | Out-Null
& "$jdkBin\javac.exe" -Xlint:all -d $classes src/Main.java src/manager/DownloadManager.java src/task/DownloadTask.java

# Equivalent harness build. Each Python runner supplies a fresh classes directory.
& "$jdkBin\javac.exe" -Xlint:all -d $classes src/Main.java src/manager/DownloadManager.java src/task/DownloadTask.java benchmark/BenchmarkLauncher.java

# Use fresh evidence paths when rerunning the commands.
python -u .\benchmark\run_benchmarks.py --jdk $jdkBin --evidence .\benchmark\performance --plan '10:1,2,4,8,16;50:1,2,4,8,16;100:1,2,4,8,16;500:8,16' --repeats 5
python -B -u .\benchmark\run_reliability.py --jdk $jdkBin --evidence .\benchmark\reliability --public-main-smoke
python -B .\benchmark\update_report_metrics.py .\benchmark\performance\raw.jsonl .\FILE_DOWNLOADER_ANALYSIS.md
git diff --exit-code HEAD -- src README.md Class downloads
```

The build succeeded with three warnings under `-Xlint:all`: two uses of the deprecated `URL(String)` constructor and the unused try-with-resources variable in the metadata probe. The launcher invokes `src.Main` directly for the public smoke check and calls `DownloadManager.startDownload()` with the local test URL, worker count and output name for performance and reliability trials. [Python performance harness](benchmark/run_benchmarks.py) · [Java launcher](benchmark/BenchmarkLauncher.java) · [Reliability harness](benchmark/run_reliability.py)

## Raw performance trials

Process metrics below are recorded per completed invocation. The HTTP and hash evidence is available in the raw data file, and the client console logs are under `benchmark/performance`. [Raw JSON Lines](benchmark/performance/raw.jsonl)

<!-- BEGIN RAW TRIALS -->

| MB | Workers | Rep | Time s | MB/s | CPU s | CPU core % | Peak WS MiB | Peak workers | State samples | Runnable % | Timed waiting % | Result |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|:---:|
| 10 | 1 | 1 | 260.441 | 0.0384 | 1.422 | 0.55 | 49.95 | 1 | 515 | 3.30 | 96.70 | PASS |
| 10 | 1 | 2 | 259.320 | 0.0386 | 1.312 | 0.51 | 49.89 | 1 | 513 | 3.90 | 96.10 | PASS |
| 10 | 1 | 3 | 259.226 | 0.0386 | 1.484 | 0.57 | 50.00 | 1 | 516 | 3.68 | 96.32 | PASS |
| 10 | 1 | 4 | 260.330 | 0.0384 | 1.312 | 0.50 | 49.93 | 1 | 517 | 4.64 | 95.36 | PASS |
| 10 | 1 | 5 | 258.088 | 0.0387 | 1.672 | 0.65 | 49.90 | 1 | 511 | 3.72 | 96.28 | PASS |
| 10 | 2 | 1 | 134.679 | 0.0743 | 1.484 | 1.10 | 50.58 | 2 | 530 | 6.23 | 93.77 | PASS |
| 10 | 2 | 2 | 134.767 | 0.0742 | 1.547 | 1.15 | 50.58 | 2 | 524 | 5.53 | 94.47 | PASS |
| 10 | 2 | 3 | 134.501 | 0.0743 | 1.688 | 1.25 | 50.73 | 2 | 527 | 5.88 | 94.12 | PASS |
| 10 | 2 | 4 | 134.054 | 0.0746 | 1.094 | 0.82 | 50.70 | 2 | 526 | 5.70 | 94.30 | PASS |
| 10 | 2 | 5 | 134.446 | 0.0744 | 1.391 | 1.03 | 50.55 | 2 | 528 | 5.68 | 94.32 | PASS |
| 10 | 4 | 1 | 65.848 | 0.1519 | 1.375 | 2.09 | 51.30 | 4 | 508 | 3.15 | 96.85 | PASS |
| 10 | 4 | 2 | 65.684 | 0.1522 | 1.266 | 1.93 | 51.34 | 4 | 508 | 1.57 | 98.43 | PASS |
| 10 | 4 | 3 | 65.480 | 0.1527 | 1.359 | 2.08 | 51.17 | 4 | 508 | 2.36 | 97.64 | PASS |
| 10 | 4 | 4 | 65.390 | 0.1529 | 1.312 | 2.01 | 51.12 | 4 | 511 | 0.78 | 99.22 | PASS |
| 10 | 4 | 5 | 65.451 | 0.1528 | 1.469 | 2.24 | 50.98 | 4 | 510 | 2.16 | 97.84 | PASS |
| 10 | 8 | 1 | 35.543 | 0.2814 | 1.359 | 3.82 | 51.46 | 8 | 520 | 0.96 | 99.04 | PASS |
| 10 | 8 | 2 | 35.314 | 0.2832 | 1.406 | 3.98 | 51.79 | 8 | 518 | 4.63 | 95.37 | PASS |
| 10 | 8 | 3 | 34.632 | 0.2887 | 1.609 | 4.65 | 51.56 | 8 | 520 | 1.35 | 98.65 | PASS |
| 10 | 8 | 4 | 33.877 | 0.2952 | 1.578 | 4.66 | 52.56 | 8 | 517 | 0.19 | 99.81 | PASS |
| 10 | 8 | 5 | 36.334 | 0.2752 | 1.312 | 3.61 | 51.73 | 8 | 517 | 3.48 | 96.52 | PASS |
| 10 | 16 | 1 | 18.774 | 0.5327 | 1.719 | 9.16 | 53.93 | 16 | 542 | 7.56 | 92.44 | PASS |
| 10 | 16 | 2 | 20.301 | 0.4926 | 1.641 | 8.08 | 52.49 | 16 | 531 | 6.21 | 93.79 | PASS |
| 10 | 16 | 3 | 19.569 | 0.5110 | 1.656 | 8.46 | 53.25 | 16 | 548 | 4.38 | 95.62 | PASS |
| 10 | 16 | 4 | 18.901 | 0.5291 | 1.688 | 8.93 | 53.64 | 16 | 544 | 3.12 | 96.88 | PASS |
| 10 | 16 | 5 | 19.309 | 0.5179 | 1.859 | 9.63 | 53.84 | 16 | 525 | 2.10 | 97.90 | PASS |
| 50 | 1 | 1 | 1251.207 | 0.0400 | 3.672 | 0.29 | 49.93 | 1 | 2494 | 1.60 | 98.40 | PASS |
| 50 | 1 | 2 | 1251.070 | 0.0400 | 3.891 | 0.31 | 49.84 | 1 | 2493 | 1.40 | 98.60 | PASS |
| 50 | 1 | 3 | 1251.478 | 0.0400 | 3.750 | 0.30 | 49.88 | 1 | 2494 | 1.52 | 98.48 | PASS |
| 50 | 1 | 4 | 1253.271 | 0.0399 | 3.547 | 0.28 | 49.84 | 1 | 2494 | 1.40 | 98.60 | PASS |
| 50 | 1 | 5 | 1251.351 | 0.0400 | 3.984 | 0.32 | 49.96 | 1 | 2491 | 1.41 | 98.59 | PASS |
| 50 | 2 | 1 | 630.350 | 0.0793 | 3.250 | 0.52 | 50.13 | 2 | 2510 | 1.95 | 98.05 | PASS |
| 50 | 2 | 2 | 629.228 | 0.0795 | 3.188 | 0.51 | 50.77 | 2 | 2506 | 1.72 | 98.28 | PASS |
| 50 | 2 | 3 | 629.741 | 0.0794 | 3.094 | 0.49 | 50.60 | 2 | 2508 | 1.87 | 98.13 | PASS |
| 50 | 2 | 4 | 630.110 | 0.0794 | 3.344 | 0.53 | 50.66 | 2 | 2510 | 1.59 | 98.41 | PASS |
| 50 | 2 | 5 | 628.699 | 0.0795 | 3.281 | 0.52 | 50.63 | 2 | 2503 | 1.64 | 98.36 | PASS |
| 50 | 4 | 1 | 324.235 | 0.1542 | 3.234 | 1.00 | 50.94 | 4 | 2560 | 3.52 | 96.48 | PASS |
| 50 | 4 | 2 | 322.438 | 0.1551 | 3.547 | 1.10 | 51.07 | 4 | 2548 | 3.41 | 96.59 | PASS |
| 50 | 4 | 3 | 323.075 | 0.1548 | 3.578 | 1.11 | 51.43 | 4 | 2551 | 3.18 | 96.82 | PASS |
| 50 | 4 | 4 | 321.635 | 0.1555 | 3.516 | 1.09 | 51.09 | 4 | 2546 | 3.57 | 96.43 | PASS |
| 50 | 4 | 5 | 321.559 | 0.1555 | 3.375 | 1.05 | 51.23 | 4 | 2544 | 3.11 | 96.89 | PASS |
| 50 | 8 | 1 | 167.668 | 0.2982 | 4.266 | 2.54 | 51.89 | 8 | 2600 | 4.81 | 95.19 | PASS |
| 50 | 8 | 2 | 167.285 | 0.2989 | 4.016 | 2.40 | 51.93 | 8 | 2588 | 4.29 | 95.71 | PASS |
| 50 | 8 | 3 | 166.859 | 0.2997 | 3.609 | 2.16 | 51.63 | 8 | 2615 | 5.81 | 94.19 | PASS |
| 50 | 8 | 4 | 165.611 | 0.3019 | 3.688 | 2.23 | 52.48 | 8 | 2608 | 4.98 | 94.98 | PASS |
| 50 | 8 | 5 | 166.088 | 0.3010 | 4.031 | 2.43 | 51.79 | 8 | 2606 | 4.80 | 95.20 | PASS |
| 50 | 16 | 1 | 82.529 | 0.6058 | 3.625 | 4.39 | 53.30 | 16 | 2543 | 0.63 | 99.25 | PASS |
| 50 | 16 | 2 | 88.984 | 0.5619 | 3.859 | 4.34 | 52.82 | 16 | 2720 | 8.97 | 91.03 | PASS |
| 50 | 16 | 3 | 88.592 | 0.5644 | 4.156 | 4.69 | 53.86 | 16 | 2722 | 9.04 | 90.96 | PASS |
| 50 | 16 | 4 | 90.048 | 0.5553 | 3.969 | 4.41 | 54.16 | 16 | 2718 | 9.46 | 90.54 | PASS |
| 50 | 16 | 5 | 89.783 | 0.5569 | 4.109 | 4.58 | 53.47 | 16 | 2735 | 10.05 | 89.87 | PASS |
| 100 | 1 | 1 | 2497.491 | 0.0400 | 6.609 | 0.26 | 49.87 | 1 | 4980 | 1.20 | 98.80 | PASS |
| 100 | 1 | 2 | 2490.973 | 0.0401 | 7.344 | 0.29 | 49.96 | 1 | 4967 | 1.03 | 98.97 | PASS |
| 100 | 1 | 3 | 2497.335 | 0.0400 | 6.875 | 0.28 | 49.91 | 1 | 4979 | 1.27 | 98.73 | PASS |
| 100 | 1 | 4 | 2493.874 | 0.0401 | 7.469 | 0.30 | 49.87 | 1 | 4972 | 1.27 | 98.73 | PASS |
| 100 | 1 | 5 | 2498.198 | 0.0400 | 6.906 | 0.28 | 49.90 | 1 | 4979 | 1.21 | 98.79 | PASS |
| 100 | 2 | 1 | 1251.342 | 0.0799 | 5.438 | 0.43 | 50.09 | 2 | 4988 | 1.50 | 98.50 | PASS |
| 100 | 2 | 2 | 1250.884 | 0.0799 | 5.531 | 0.44 | 50.67 | 2 | 4988 | 1.30 | 98.70 | PASS |
| 100 | 2 | 3 | 1249.543 | 0.0800 | 6.047 | 0.48 | 50.61 | 2 | 4982 | 1.08 | 98.92 | PASS |
| 100 | 2 | 4 | 1252.131 | 0.0799 | 6.125 | 0.49 | 50.43 | 2 | 4988 | 1.40 | 98.60 | PASS |
| 100 | 2 | 5 | 1252.030 | 0.0799 | 5.984 | 0.48 | 50.21 | 2 | 4983 | 1.49 | 98.51 | PASS |
| 100 | 4 | 1 | 632.180 | 0.1582 | 5.297 | 0.84 | 50.91 | 4 | 5024 | 1.93 | 98.07 | PASS |
| 100 | 4 | 2 | 630.896 | 0.1585 | 5.547 | 0.88 | 51.29 | 4 | 5016 | 1.71 | 98.29 | PASS |
| 100 | 4 | 3 | 631.764 | 0.1583 | 5.891 | 0.93 | 51.00 | 4 | 5011 | 1.94 | 98.06 | PASS |
| 100 | 4 | 4 | 631.828 | 0.1583 | 5.844 | 0.92 | 51.34 | 4 | 5012 | 1.98 | 98.02 | PASS |
| 100 | 4 | 5 | 631.932 | 0.1582 | 5.750 | 0.91 | 50.98 | 4 | 5016 | 1.69 | 98.31 | PASS |
| 100 | 8 | 1 | 322.759 | 0.3098 | 6.641 | 2.06 | 51.82 | 8 | 5101 | 3.37 | 96.63 | PASS |
| 100 | 8 | 2 | 323.387 | 0.3092 | 5.984 | 1.85 | 52.27 | 8 | 5112 | 3.76 | 96.24 | PASS |
| 100 | 8 | 3 | 322.634 | 0.3099 | 6.000 | 1.86 | 52.42 | 8 | 5118 | 3.36 | 96.64 | PASS |
| 100 | 8 | 4 | 322.708 | 0.3099 | 5.906 | 1.83 | 52.46 | 8 | 5112 | 3.17 | 96.83 | PASS |
| 100 | 8 | 5 | 321.586 | 0.3110 | 5.797 | 1.80 | 51.77 | 8 | 5088 | 3.07 | 96.93 | PASS |
| 100 | 16 | 1 | 166.990 | 0.5988 | 7.141 | 4.28 | 53.71 | 16 | 5206 | 4.51 | 95.49 | PASS |
| 100 | 16 | 2 | 166.957 | 0.5990 | 7.766 | 4.65 | 53.23 | 16 | 5200 | 4.17 | 95.83 | PASS |
| 100 | 16 | 3 | 167.271 | 0.5978 | 6.656 | 3.98 | 52.45 | 16 | 5224 | 4.88 | 95.12 | PASS |
| 100 | 16 | 4 | 166.816 | 0.5995 | 6.984 | 4.19 | 53.25 | 16 | 5189 | 4.05 | 95.95 | PASS |
| 100 | 16 | 5 | 169.128 | 0.5913 | 6.859 | 4.06 | 53.55 | 16 | 5212 | 5.49 | 94.51 | PASS |
| 500 | 8 | 1 | 1572.059 | 0.3181 | 22.438 | 1.43 | 51.54 | 8 | 24854 | 1.15 | 98.85 | PASS |
| 500 | 8 | 2 | 1572.306 | 0.3180 | 21.969 | 1.40 | 52.50 | 8 | 24861 | 1.19 | 98.81 | PASS |
| 500 | 8 | 3 | 1562.414 | 0.3200 | 21.438 | 1.37 | 52.40 | 8 | 24863 | 1.10 | 98.90 | PASS |
| 500 | 8 | 4 | 1574.536 | 0.3176 | 22.531 | 1.43 | 51.63 | 8 | 24862 | 1.14 | 98.86 | PASS |
| 500 | 8 | 5 | 1586.442 | 0.3152 | 22.734 | 1.43 | 51.80 | 8 | 24881 | 1.21 | 98.79 | PASS |
| 500 | 16 | 1 | 789.430 | 0.6334 | 18.938 | 2.40 | 52.93 | 16 | 25011 | 1.67 | 98.33 | PASS |
| 500 | 16 | 2 | 802.544 | 0.6230 | 21.984 | 2.74 | 53.35 | 16 | 25012 | 1.74 | 98.26 | PASS |
| 500 | 16 | 3 | 805.189 | 0.6210 | 21.734 | 2.70 | 53.65 | 16 | 25006 | 1.74 | 98.26 | PASS |
| 500 | 16 | 4 | 792.667 | 0.6308 | 18.625 | 2.35 | 52.96 | 16 | 25021 | 1.75 | 98.25 | PASS |
| 500 | 16 | 5 | 800.924 | 0.6243 | 19.703 | 2.46 | 53.51 | 16 | 25004 | 1.74 | 98.26 | PASS |

<!-- END RAW TRIALS -->
