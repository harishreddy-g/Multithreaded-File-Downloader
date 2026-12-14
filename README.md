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

### YouTube behavior

The server validates a single video ID, retrieves the available formats with [yt-dlp](https://github.com/yt-dlp/yt-dlp), then runs FFmpeg to produce the requested file. The selected height is an upper bound. Audio-only mode prefers an audio stream. Clip times trim the host's downloaded file. Only the output is saved to the library after success.

The server holds up to six recent format manifests in memory for two minutes. Starting a transfer consumes the matching manifest. Signed media addresses are kept out of the browser and job history. A pause or retry restarts this provider's transfer. Fragmented sources use yt-dlp's fragment workers, while ordinary file URLs use the Java range engine. A sign-in prompt, unavailable format, expired link or rate limit can prevent a download. YouTube changes can require updating the pinned extractor and runtime versions in `tools/YouTube.ps1`.

## Transfer behavior

- **Auto** splits range-capable sources into up to 2,048 parts, usually near 1 MiB each. Batches start with up to two simultaneous requests. After each batch, an improvement above 8% increases the next width by two, while a drop above 6% lowers it by one. It is a heuristic capped at 12. Fixed mode offers up to 16 connections. Three jobs can run at once.
- **Verification** checks status codes, range boundaries, byte counts and available source validators. A server that ignores ranges triggers a single-stream transfer. A truncated transfer can retry twice. The app calculates the final SHA-256. Supply a trusted expected source SHA-256 under **Verify source checksum** to reject mismatched input before processing.
- **Recovery** stores one directory per job. Active jobs reopen paused. A stable ETag or Last-Modified value and matching length allow ranged transfers to reuse partial data. Single streams, changed sources and unvalidated sources start over. Conversion restarts after a pause. A blocked network operation can delay stopping until its timeout.
- **Storage** uses `.unifetch` beside the launcher and `.unifetch-shared` for shared mode. Pending jobs can store the original link in clear text, including query parameters. The library is limited to 200 jobs and 8 GiB per input by default. Allow room for chunks, assembled files and converted output. Saving to a device creates another copy.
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
python benchmark\run_reliability.py --jdk "C:\Program Files\Java\jdk-25\bin" --evidence build\new-evidence
node --test tests/library.test.mjs
```

The first suite uses a temporary library, local HTTP fixtures and generated media. It exercises the packaged runtime, category folders, migration, restart behavior, source validation, conversion and browser-facing API. The second runs the 16 legacy reliability cases. Choose a fresh evidence directory on each run. Skip the historical public smoke flag, which targets the original hard-coded example. The Node.js tests check sorting, filtering and category counts.

An optional network check, `python tests/youtube_live.py --portable`, downloads a low-resolution copy of Blender's Big Buck Bunny into a temporary library and checks a two-second MP4 output. It requires an available YouTube connection and permission to download the test film.

- `src/manager` and `src/task` contain HTTP inspection, range scheduling, retries and hashing.
- `src/web` contains the server, link resolution, persisted jobs and media processing.
- `web` contains the UI and local SVG artwork.
- `EXECUTION_PLAN.md` describes the work sequence. `FILE_DOWNLOADER_ANALYSIS.md` and existing benchmark logs describe the original prototype with an artificial delay. Their speed figures do not describe this build.
- The source build compiles fresh classes and ignores previously checked-in class files.
  
