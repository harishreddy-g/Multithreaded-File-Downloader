# UniFetch execution plan

Build a self-hosted Java download manager with a responsive browser interface. A person can paste an authorized HTTP(S) link, choose a file or media format, track the transfer and save the result without installing Java or FFmpeg on the browsing device.

## Delivery order

1. **Harden the transfer engine.** Retain the Java entry point used by the benchmark. Validate status, offsets and lengths, remove artificial throttling, isolate jobs, retry interrupted chunks and fall back to a single stream. Run the existing 16 local reliability scenarios using fresh evidence.
2. **Add persistent jobs.** Bound parallelism and adapt worker counts to measured throughput. Persist resumable state, pause, retry, cancel, recover after restart and publish only complete files. Calculate SHA-256 and support a user-provided expected digest.
3. **Resolve supported links.** Recognize direct files, follow validated redirects, discover linked resources in static HTML, and handle common share links. Require authorization from the user. Never try to bypass login, DRM or platform rules. Give useful feedback for unsupported links including YouTube watch and Shorts pages.
4. **Process media.** Inspect audio and video tracks. Offer original quality, resolution choices, video with or without sound, audio extraction and optional clip times. Run FFmpeg on the host on isolated local files. Allow local media imports for a creator's own exports.
5. **Deliver the app.** Build a responsive, accessible interface with link analysis, file settings, live queue, history, integrity details and save controls. Bind to loopback by default. Provide a packaged Windows build and documented launch options for other hosts and trusted devices.
6. **Prove it works.** Exercise local deterministic fixtures, concurrent jobs, failed transfers, range fallback, recovery, digest mismatch, permission boundaries, media conversion and the browser workflow. Check the packaged build. Document measured results, limits, and how to reproduce the checks.

## Acceptance criteria

- No duplicated whole-file bodies, invalid ranges or truncated outputs accepted as complete. Original benchmark evidence and user's downloads remain untouched.
- Jobs survive a restart. Reuse partial data only when the source can be matched safely. An unsupported or changed source must not silently corrupt the result.
- All core actions work from a browser, including saving bytes to the browsing device. The host supplies all runtime dependencies for the bundled Windows build.
- A page URL is not permission to copy its contents. Support standard downloadable links and explicitly offered resources. Explain when a provider's export or a direct link is needed.
- No public deployment, ads, analytics, accounts or subscription service. The operator controls the host and storage. Hosting, provider availability and lawful use remain external constraints.

## YouTube extension · 13 December 2026

The later YouTube request extends stage 3 of the original plan. Single watch, Shorts, embed and youtu.be links now open a format selector. UniFetch sends a validated ID to the bundled Python yt-dlp library. The host supplies Deno, FFmpeg and FFprobe. Ordinary HTTP files continue through the Java downloader. Use this feature only with permission from the service and rights holder.

- The updated Windows package passed 33 offline integration checks. A separate live test analyzed a youtu.be link, downloaded audio and video for the Blender Foundation test film, then verified the saved MP4, SHA-256, 144p height and two-second trim.
- The browser showed six resolution options from 144p to 1080p for the supplied trailer. Its download dialog was left open without saving a copy.
- Earlier live attempts encountered intermittent connection resets and a sign-in response. The app retries interrupted analysis once and reuses a successful format lookup for up to two minutes. It does not access an account. Private, sign-in-only and live content remains unsupported.
- The updated ZIP has 1,273 entries. All application files matched the tested package and the user's library was excluded.

## Original delivery record · 13 December 2026

All six stages were implemented. The packaged Windows x64 app was started on loopback. The portable ZIP contains the application, launchers, runtime, FFmpeg, FFprobe, third-party notices and user guide. All 157 archive entries were checked against the packaged files.

| Check | Result |
| --- | --- |
| Original reliability suite | 16 of 16 passed. The previous report recorded 7 of 16. Fresh evidence is in `build/regression-final/reliability.json`. |
| Portable integration suite | 28 of 28 passed, including a forced restart, resumed offsets, a failed checksum, blocked private redirects, file retrieval, image resizing, five media outputs and clean shutdown. |
| External download | The Java engine fetched the FFmpeg archive in 114 ranges. All 119,467,219 bytes assembled into a file matching the published SHA-256 `b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd`. This validates that transfer without claiming a speedup. |
| Browser | Checked the desktop and 390 × 844 layouts and converted a generated WAV to MP3. The packaged app successfully identified a public checksum link after a metadata fallback fix. |

Physical phone networking, Linux and macOS hosts, and live share links for each provider were not tested. The Windows package and test results apply to this workspace. The README explains the source limits and reproduction commands.
