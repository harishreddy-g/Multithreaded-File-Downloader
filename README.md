# UniFetch

UniFetch is a personal download manager with a Java transfer engine and a responsive web interface. Paste an authorized file link, choose a linked resource from a static page, or import your own media. The host handles the network requests and conversions. A connected phone or tablet only needs a browser.

## Start on Windows x64

1. Extract the entire portable ZIP into a writable folder. Choose a folder outside cloud sync if the downloads or links are private.
2. Double-click **Start UniFetch.cmd**. The portable folder includes Java, FFmpeg, FFprobe and the YouTube tools. Keep the console open and visit [UniFetch](http://127.0.0.1:8765/) if the browser does not open automatically.
3. Select **Try a sample** to generate a four-second sound locally and convert it. Alternatively, paste a link, select **Analyze link**, choose a file and select **Start download**.
4. Use **Save** on a completed job to copy the file to your device. The details button shows the output SHA-256. Removing a job deletes the host's copy and partial data. It leaves your saved copy alone.
5. Use **Settings → Stop local server** or press Ctrl+C in the launcher to exit. Reopen the app to resume interrupted jobs.

The normal launcher binds only to the host computer. To use another device on the same trusted private network, run **Share on Wi-Fi.cmd** in the portable folder. Choose the computer's connected Wi-Fi or Ethernet IPv4 address. Enter the complete printed URL, including the random fragment after #, in the other device's browser. The link changes each time the server starts. The sharing session uses a separate library. Close its console when finished.

**Network privacy** — Shared mode uses plain HTTP. Everyone with the access link can read, add or remove files in the shared library. Use a trusted network only. Never expose this service to the public internet. Firewall and Wi-Fi client isolation settings can prevent devices from connecting.

## Organize downloads

UniFetch places completed files in `.unifetch/Library/` beside the launcher. Wi-Fi sessions use `.unifetch-shared/Library/`. Each file goes into **Audio**, **Videos**, **Images**, **Documents**, **Archives**, **Apps** or **Other** based on the output format. For example, a video converted to MP3 goes into Audio. UniFetch organizes earlier downloads when you open the updated app and adds a number to duplicate filenames.

Choose a category under **Downloads** and combine it with search or a status tab. Sort by date, size, name or category. This browser remembers your sort choice. Completed files use the completion date and final size. Other jobs use the date added and the estimated size if available.

Open **File details** to see the saved path within the library. Use **Save** for a separate copy in the location your browser chooses. Moving or renaming the host's copy outside UniFetch can break the link to it.

## Scan and repair a download

1. Choose **Offline protection** when starting a download or import. Set a browser default in **Settings**. To protect an earlier download, open **Scan & repair**, choose a level and click **Update** while the file is intact.
2. Choose **Scan only** to check the host's copy without changing its contents. **Scan & repair** also reconstructs damaged blocks locally when possible. You can close the panel during a scan. The last result and check time stay with the job. A known damaged file or interrupted repair needs a successful check before **Save** is available again.
3. If more blocks are needed, the panel shows the estimated file bytes required. Supply an authorized direct HTTP(S) link to an identical copy and choose **Repair from link**. UniFetch checks the source and fetches the needed ranges with up to four workers. It discards the repair URL after use. An expired link can be replaced by a mirror serving the same bytes. The server must support byte ranges. A video page or the input to a conversion cannot generally supply the exact converted bytes.

| Level | Data stored on the host | Local recovery |
| --- | --- | --- |
| Checksums only (default) | SHA-256 block index | Detect changes and fetch damaged blocks from a matching source |
| Standard | Index and about 6.25% extra storage | One damaged block per group of up to 16 |
| Extra | Index and about 12.5% extra storage | One damaged block per group of up to 8 |

UniFetch hashes the **final output** and stores a checksummed block index and optional XOR parity in the job's `recovery.uf`. Blocks up to 1 MiB are interleaved across groups to spread adjacent damage. Small files may use proportionally more space. If two blocks in a group are damaged, one intact recovery block lets UniFetch fetch just one of them. The byte counts describe file data and exclude network overhead, probes and retries.

Repair requires room for a temporary copy. UniFetch verifies the reconstructed file against the original SHA-256 before replacing the library file. It treats manual edits as changes, so keep edited copies separately. **Save** copies on other devices are outside the library and can be saved again after repair. Scans run on demand. Protect important files before damage happens and keep separate backups in case the host, file or recovery data is lost.

## Supported workflows

| Source or action | Behavior |
| --- | --- |
| Direct HTTP and HTTPS files | Any file type on public web hosts over standard ports. Redirects are checked. The original bytes are retained unless a conversion is selected. |
| Static webpages | Looks for file links, download attributes, images and media references in the first 1.5 MB. Shows up to 80 distinct candidates. Selecting one checks it separately. |
| Share links | Recognizes common GitHub file views, Dropbox file shares and Google Drive file views. Works when the provider serves the file directly without authentication, confirmation pages or scripts. |
| Video | Original file, MP4 with sound, muted MP4, MP3, M4A or WAV. Set a maximum height from 360p to 2160p. Conversion preserves aspect ratio and avoids increasing the source height. |
| Audio | MP3, M4A or WAV, optional start and end times in seconds, and bitrate choices for compressed audio. The selected tracks must exist. |
| Images | Original bytes or resized JPEG and PNG. Conversion accepts common Java ImageIO formats up to 24 MP. It uses the first frame and a white background for JPEG transparency. |
| YouTube videos and Shorts | Paste a single watch, Shorts, embed or youtu.be link. Select **Analyze link**, choose the output and resolution, then **Start download**. The app ignores playlist and tracking parameters. |

Only download when allowed by the service and the rights holder. Public availability alone does not establish permission. Review [YouTube's terms](https://www.youtube.com/static?template=terms). UniFetch does not sign into sites or read your browser cookies. Protected content, private videos, live broadcasts and whole playlists are unsupported. For your own uploads, an alternative is to export the file in YouTube Studio or Takeout and choose **Import media**.

### Smart merge

**Smart merge** is the default for MP4 downloads and imports. UniFetch checks the actual tracks before processing them. A clean MP4 that already meets the request can pass through unchanged. Otherwise FFmpeg copies compatible tracks into the output without re-encoding. Copying preserves their original quality. File size and container metadata can still change.

- Keep **Audio bitrate** on **Auto** to preserve compatible audio. The bitrate in Settings applies when encoding is necessary. Choosing a specific bitrate for a job requests that rate.
- Muting drops the audio track. A smaller height limit requires video encoding only when the source exceeds it. Precise clips require encoding to preserve the requested start and end times.
- Smart MP4 files can contain codecs such as AV1, VP9, HEVC or Opus. If a player cannot handle them, select **Wider compatibility** for H.264 video and AAC audio. UniFetch converts only the tracks that need changes. Lossy encoding can reduce quality.
- **File details → Processing** shows which tracks were copied or converted. During processing, **Source** refers to the downloaded size. The final size appears on completion.

Merging still takes time to read and write the file, verify checksums and prepare recovery data. A long local encode can continue beyond two hours while the output grows.

### YouTube behavior

YouTube downloads and merges have no overall time limit. Link analysis has an 80-second timeout. Individual network requests still have timeouts and retry limits. You can pause or cancel while downloading or merging.

The server validates a single video ID and retrieves the available formats with [yt-dlp](https://github.com/yt-dlp/yt-dlp). It prefers widely playable tracks at the selected quality and merges supported pairs directly into MP4. Other pairs use an intermediate file for track inspection and selective conversion. The selected height is an upper bound. Audio-only mode prefers an audio stream. Clip times trim the host's downloaded file. Only the output is saved to the library after success.

**Parallel connections** defaults to **Auto**. For eligible YouTube downloads, UniFetch compares the combined download speed at 2, 4, 6, 8, 12 and 16 simultaneous requests. It chooses the lowest count within 5% of the fastest measured speed. A short transfer can finish before all counts are tested. Choose **1 connection** for sequential transfers or a fixed limit of up to 16. This setting leaves format selection and Smart merge unchanged.

When both video and audio are ordinary HTTP or HTTPS tracks, UniFetch downloads them together under one connection limit. As one finishes, its slots become available to the other. The progress display counts both tracks. For native DASH and HLS, UniFetch varies how many fragments yt-dlp fetches at once and leaves fragment boundaries and assembly to yt-dlp.

During longer transfers, Auto periodically tries another connection count and repeats the full comparison after a sustained slowdown. A retry reduces concurrency, sometimes to one request, and pauses exploration for six seconds. Requests already in progress can finish when the limit drops. The worker count shows current activity and can also fall as the track nears completion.

For HTTP tracks, UniFetch checks whether the server supports byte ranges. It adjusts requests between 1 and 32 MiB based on measured throughput, respecting any smaller limit from the extractor. The last range and partial retries can be shorter. Compatible requests reuse open connections to the same server. When one request falls far behind its peers, a matching file validator allows UniFetch to fetch the remaining bytes on another connection.

UniFetch checks each response against the requested offsets, size and available file validators. If the server ignores or rejects ranges, UniFetch discards the partial track and restarts that track as a single stream. Network conditions and server limits still determine the speed.

The server holds up to six recent format manifests in memory for two minutes. Starting a transfer consumes the matching manifest. Signed media addresses are kept out of the browser, checkpoints and job history. When an address expires, UniFetch requests fresh stream information for the original video. It checks the selected format IDs, codecs, resolution, length and available version information. Changed or unavailable streams may require a new job. A sign-in requirement, access denial or rate limit can still stop a download.

### Connection recovery and space savings

- **Waiting for connection** appears after transient network failures exhaust the short retries. The host retries the source after 2, 4, 8, 16 and then 30 seconds between attempts. Waiting leaves all three transfer slots available. **Retry now** requests an immediate attempt. **Pause** suspends automatic retries. **Cancel** discards saved transfer data.
- **Restart** UniFetch from the same folder to continue interrupted downloads. Manual pauses stay paused. Saved ranges must match the original size and version, such as a strong ETag or Last-Modified value. YouTube can also supply a stream modification timestamp. UniFetch checks saved blocks against SHA-256 records and requests missing bytes. Non-range transfers, unvalidated sources and native DASH or HLS downloads can restart from the beginning. A paused conversion can restart from a verified input.
- **Direct files** use one working file. Workers write disjoint ranges at their final offsets. Small journals record which bytes arrived. The length of a sparse working file can exceed the amount actually downloaded. A server that ignores ranges falls back to one stream.
- **YouTube MP4** can show **Downloading and merging**. On a filesystem supporting sparse files, UniFetch can feed an indexed MP4 video of at least 8 MiB to FFmpeg while downloading the remaining ranges, once the audio is available. FFmpeg copies both tracks into fragmented MP4. UniFetch frees video blocks only after matching their bytes in the growing output. It records where to recover them if interrupted. If streaming is unsuitable or validation fails, UniFetch uses the ordinary full-track merger. Space savings depend on the media layout and filesystem.

## Transfer behavior

- **Auto for direct file links** uses the Java downloader to split range-capable sources into up to 2,048 parts, usually near 1 MiB each. Batches start with up to two simultaneous requests. After each batch, an improvement above 8% increases the next width by two, while a drop above 6% lowers it by one. It is a heuristic capped at 12. Fixed mode offers up to 16 connections. Three jobs can run at once.
- **Verification** checks status codes, range boundaries, byte counts and available source validators. A server that ignores ranges triggers a single-stream transfer. A truncated transfer can retry twice. The app calculates the final SHA-256. Supply a trusted expected source SHA-256 under **Verify source checksum** to reject mismatched input before processing.
- **Storage** uses `.unifetch` beside the launcher and `.unifetch-shared` for shared mode. Pending jobs can store the original link in clear text, including query parameters. The library is limited to 200 jobs. The default limit for each download or import is **100 GiB** (107,374,182,400 bytes). For YouTube, the selected video and audio tracks count together. The merged input must also fit the limit.
- **Large files** need a filesystem that supports their size. A direct 100 GiB download uses about 100 GiB plus metadata. A full-track YouTube fallback can still require roughly 200 GiB for 100 GiB of input. Allow additional room for conversion, recovery data and copies saved through the browser.
- **Performance** depends on the server, network, CPU and disk. Parallelism applies between the source and the host. The last transfer to the browser is separate. No universal speed multiplier is claimed.

## Build from source

Use JDK 17 or newer. No external Java libraries, JavaScript build tools or package managers are required.

On Windows, from PowerShell in the repository, run

```powershell
.\Build.ps1
java -jar build\UniFetch.jar --open
```

For Windows source development, run `.\tools\Media.ps1` and `.\tools\YouTube.ps1` before starting the server. They fetch and verify pinned dependencies. To build the portable folder with both sets of tools, close any running build first and run

```powershell
.\Build.ps1 -Portable
```

The Windows builder uses jlink and copies the media binaries with their license and build information into `dist\UniFetch`. The provided local package was built with JDK 25.0.1 and FFmpeg 9.1. See `runtime/legal`, `tools/FFmpeg-LICENSE` and `tools/FFmpeg-README.txt` for third-party notices and source references. Review the applicable distribution terms before publishing a binary package.

YouTube support in the Windows build includes CPython 3.14.11, yt-dlp 2026.12.12, yt-dlp-ejs 0.9.0 and Deno 2.9.9. License files are in `tools/python`, its two dist-info folders and `tools/Deno-LICENSE.md`.

On Linux or macOS, use `sh start.sh` with a JDK. For YouTube, place FFmpeg, FFprobe, Deno and Python 3 on PATH with yt-dlp and yt-dlp-ejs installed in that Python environment. The Windows package is for Windows x64 hosts only. Browser clients do not require those tools.

To change the port, storage or input limit, set JVM properties before `-jar`, for example

```text
java -Dunifetch.port=9000 -Dunifetch.home=library -Dunifetch.maxBytes=536870912 -jar build/UniFetch.jar
```

## Tests and architecture

```powershell
python tests\integration.py --portable
python tests\youtube_transfer.py
python tests\resume.py
python tests\smart_merge.py
python tests\recovery.py --portable
python benchmark\run_reliability.py --jdk "C:\Program Files\Java\jdk-25\bin" --evidence build\new-evidence
node --test tests/library.test.mjs
```

The integration suite uses a temporary library, local HTTP fixtures and generated media. It exercises the packaged runtime, category folders, migration, restart behavior, source validation, conversion and browser-facing API. The resume suite simulates disconnections, changed streams, expired addresses, process restarts and a rejected streaming merge. The recovery suite damages disposable test files and verifies repair. The benchmark runs 16 legacy reliability cases. Choose a fresh evidence directory on each run. Skip the historical public smoke flag, which targets the original hard-coded example. The Node.js tests check sorting, filtering and category counts.

The YouTube transfer suite simulates speed changes and checks Auto, dynamic range sizes, connection reuse, slow requests and dropped connections. A local server verifies 16 simultaneous requests, byte integrity, fragment order, retries, fallback and access errors. The smart merge suite checks simultaneous AV1 and Opus downloads, the shared connection limit and identical compressed packets after merging. An optional network check, `python tests/youtube_live.py --portable`, downloads a low-resolution copy of Blender's Big Buck Bunny into a temporary library and checks a two-second MP4 output. It requires an available YouTube connection and permission to download the test film.

- `src/manager` and `src/task` contain HTTP inspection, range scheduling, retries and hashing.
- `src/web` contains the server, link resolution, persisted jobs and media processing.
- `web` contains the UI and local SVG artwork.
- `EXECUTION_PLAN.md` describes the work sequence. `FILE_DOWNLOADER_ANALYSIS.md` and existing benchmark logs describe the original prototype with an artificial delay. Their speed figures do not describe this build.
- The source build compiles fresh classes and ignores previously checked-in class files.
  
