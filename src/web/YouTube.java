package src.web;

import java.io.*;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.regex.*;
import src.manager.DownloadManager.Meter;
import src.manager.Remote;
import static src.web.Json.fields;

/** A narrow, single-video provider. The helper never receives a user-controlled URL or file name. */
final class YouTube {
    private static final Path TOOLS = Path.of(System.getProperty("unifetch.tools","tools")).toAbsolutePath();
    private static final Path SCRIPT = TOOLS.resolve("youtube.py");
    private static final Semaphore INSPECTIONS = new Semaphore(3);
    private static final Set<Process> ACTIVE = ConcurrentHashMap.newKeySet();
    private static final Map<String,String> RECENT = new LinkedHashMap<>();
    private static final ScheduledExecutorService EXPIRY = Executors.newSingleThreadScheduledExecutor(r -> {
        Thread t = new Thread(r,"YouTube-expiry");
        t.setDaemon(true);
        return t;
    });
    private static final Pattern SHORT = Pattern.compile("^/([A-Za-z0-9_-]{11})/?$");
    private static final Pattern PATH = Pattern.compile("^/(?:shorts|embed|live)/([A-Za-z0-9_-]{11})/?$");
    private static final Pattern WATCH = Pattern.compile("(?:^|&)v=([A-Za-z0-9_-]{11})(?:&|$)");
    private static final String PYTHON = python();

    private YouTube() {}

    private static String python() {
        Path bundled = TOOLS.resolve("python/python.exe");
        if (File.separatorChar == '\\' && Files.isRegularFile(bundled)) return bundled.toString();
        return Media.find(File.separatorChar == '\\' ? "python" : "python3");
    }

    static boolean available() {
        return Media.available() && Files.isRegularFile(SCRIPT) && PYTHON != null
                && Files.isRegularFile(TOOLS.resolve("unifetch_transfer.py"))
                && Files.isRegularFile(TOOLS.resolve("unifetch_mux.py"))
                && Files.isRegularFile(TOOLS.resolve("unifetch_resume.py"));
    }

    static String id(URI link) throws IOException {
        String host = Remote.host(link);
        boolean shortened = host.equals("youtu.be") || host.equals("www.youtu.be");
        if (!shortened && !Set.of("www.youtube.com","youtube.com","m.youtube.com","music.youtube.com",
                "youtube-nocookie.com","www.youtube-nocookie.com").contains(host)) return null;
        if (link.getPort() != -1 && link.getPort() != 443 && link.getPort() != 80)
            throw new IOException("Use a standard YouTube URL.");
        String path = link.getRawPath();
        Matcher m = (shortened ? SHORT : PATH).matcher(path);
        if (m.matches()) return m.group(1);
        if (!shortened && (path.equals("/watch") || path.equals("/watch/"))) {
            m = WATCH.matcher(Objects.toString(link.getRawQuery(),""));
            if (m.find()) return m.group(1);
        }
        throw new IOException("Paste a single YouTube video or Shorts link. Playlists and channels aren't supported.");
    }

    static Map<String,Object> analyze(String video) throws IOException {
        if (!INSPECTIONS.tryAcquire()) throw new IOException("Other links are being checked. Try again in a moment.");
        try {
            Result result = invoke(video,"inspect",0,1,null,new Meter(Job.LIMIT));
            if (result.title == null) throw new IOException("YouTube did not return video details.");
            if (result.metadata != null) remember(video,result.metadata);
            return fields("name",Remote.filename(result.title)+".mp4","kind","video","provider","youtube",
                    "size",-1,"duration",result.duration,"heights",result.heights,"ranges",false,"resume",false);
        } finally { INSPECTIONS.release(); }
    }

    private static void remember(String video, String metadata) {
        synchronized (RECENT) {
            if (RECENT.size() >= 6) RECENT.remove(RECENT.keySet().iterator().next());
            RECENT.put(video,metadata);
        }
        var reference = new java.lang.ref.WeakReference<>(metadata);
        EXPIRY.schedule(() -> {
            synchronized (RECENT) {
                if (RECENT.get(video) == reference.get()) RECENT.remove(video);
            }
        }, 2,TimeUnit.MINUTES);
    }

    static String download(String video, Media.Options options, int threads, Path input, Meter meter) throws IOException {
        Path work = input.resolveSibling("youtube");
        meter.stage = "Connecting to YouTube";
        meter.check();
        if (!Files.isDirectory(work,LinkOption.NOFOLLOW_LINKS)) Files.createDirectory(work);
        try (var files = Files.list(work)) {
            if (files.anyMatch(p -> !Files.isRegularFile(p,LinkOption.NOFOLLOW_LINKS)))
                throw new IOException("Invalid YouTube working directory.");
        }
        // The helper only renames a completed, checked result to "ready".
        // Keep it there through hashing, including an interrupted verification.
        Path ready = work.resolve("ready");
        Path receipt = work.resolve("received");
        if (!Files.isRegularFile(ready) || !Files.isRegularFile(receipt)
                || !Files.readString(receipt).equals(stamp(ready))) {
            Files.deleteIfExists(receipt);
            Files.deleteIfExists(ready);
            Result result = invoke(video,options.mode(),options.height(),threads,work,meter);
            if (!result.done || !Files.isRegularFile(ready, LinkOption.NOFOLLOW_LINKS))
                throw new IOException("YouTube did not deliver a complete file.");
            Files.writeString(receipt,stamp(ready));
        }
        meter.workers = 0;
        long size = Files.size(ready);
        if (size == 0 || size > meter.limit) throw new IOException("Invalid YouTube file size.");
        meter.estimate = size;
        meter.bytes.set(size);
        meter.stage = "Verifying";
        String digest = src.manager.DownloadManager.sha256(ready,meter);
        if (!Files.readString(receipt).equals(stamp(ready))) throw new IOException("The saved file changed.");
        Files.move(ready,input,StandardCopyOption.REPLACE_EXISTING);
        return digest;
    }

    private static String stamp(Path file) throws IOException {
        return Files.size(file) + "|" + Files.getLastModifiedTime(file);
    }

    static void clean(Path dir) throws IOException {
        if (!Files.isDirectory(dir,LinkOption.NOFOLLOW_LINKS)) return;
        try (var files = Files.list(dir)) {
            for (Path child : files.toList()) Files.deleteIfExists(child);
        }
        Files.delete(dir);
    }

    private static final class Result {
        String title, error, metadata;
        int duration;
        List<Integer> heights = List.of();
        boolean done, offline, streaming;
        void parse(String line, Meter meter) {
            if (line.startsWith("CACHE|")) {
                metadata = line.substring(6);
                return;
            }
            String[] parts = line.split("\\|",-1);
            switch (parts[0]) {
                case "INFO" -> {
                    title = new String(Base64.getDecoder().decode(parts[1]),StandardCharsets.UTF_8);
                    duration = Integer.parseInt(parts[2]);
                    heights = Arrays.stream(parts[3].split(",")).filter(x -> !x.isEmpty()).map(Integer::valueOf).toList();
                }
                case "SIZE" -> meter.estimate = Long.parseLong(parts[1]);
                case "OFFLINE" -> offline = true;
                case "CHECKING" -> meter.stage = "Checking saved chunks";
                case "REFRESH" -> meter.stage = "Refreshing YouTube streams";
                case "STREAMING" -> streaming = true;
                case "FALLBACK" -> streaming = false;
                case "MERGING" -> {
                    meter.workers = 0;
                    meter.stage = "Merging video and audio";
                }
                case "BYTES" -> {
                    meter.stage = streaming ? "Downloading and merging" : "Downloading from YouTube";
                    meter.bytes.set(Long.parseLong(parts[1]));
                    meter.workers = parts.length > 2 ? Math.max(1,Math.min(16,Integer.parseInt(parts[2]))) : 1;
                }
                case "ERROR" -> error = parts[1];
                case "DONE" -> done = true;
                default -> { }
            }
        }
    }

    private static Result invoke(String video, String mode, int height, int count, Path work, Meter meter) throws IOException {
        if (!available()) throw new IOException("YouTube tools are missing. Use the updated portable package or run tools/YouTube.ps1 on the Windows host.");
        ProcessBuilder command = new ProcessBuilder(PYTHON,"-I","-B",SCRIPT.toString(),video,mode,
                Integer.toString(height),Integer.toString(count),Long.toString(meter.limit),Media.FFMPEG);
        if (work != null) {
            command.directory(work.toFile());
            command.environment().put("UNIFETCH_PARENT_PIPE","1");
        }
        command.redirectError(ProcessBuilder.Redirect.DISCARD);
        Process process = command.start();
        ACTIVE.add(process);
        Result result = new Result();
        FutureTask<Void> read = new FutureTask<>(() -> {
            try (var lines = process.inputReader(StandardCharsets.UTF_8)) {
                for (String line; (line = lines.readLine()) != null;) result.parse(line,meter);
            }
            return null;
        });
        Thread reader = new Thread(read,"YouTube-progress");
        reader.setDaemon(true);
        reader.start();
        try {
            if (work != null) {
                String saved;
                synchronized (RECENT) { saved = RECENT.remove(video); }
                var pipe = process.getOutputStream();
                if (saved != null) pipe.write(saved.getBytes(StandardCharsets.UTF_8));
                pipe.write('\n');
                pipe.flush(); // EOF tells the child to stop if the host crashes.
            }
            if (work == null) {
                if (!process.waitFor(80,TimeUnit.SECONDS))
                    throw new IOException("YouTube link analysis timed out. Please try again.");
            } else {
                // Downloads and merges have no overall deadline. Poll so pause
                // and cancel can still stop the helper and its child processes.
                while (!process.waitFor(200,TimeUnit.MILLISECONDS)) {
                    meter.check();
                    if (read.isDone()) read.get();
                }
            }
            read.get(5,TimeUnit.SECONDS);
            if (result.offline) throw new java.net.SocketException("YouTube connection interrupted.");
            if (result.error != null) throw new IOException(result.error);
            if (process.exitValue() != 0) throw new IOException("YouTube tools failed to start. Check the installation or use the updated portable build.");
            return result;
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new InterruptedIOException("YouTube transfer stopped.");
        } catch (ExecutionException | TimeoutException e) {
            throw new IOException("Could not read the YouTube response.",e);
        } finally {
            if (process.isAlive()) stop(process);
            ACTIVE.remove(process);
        }
    }

    private static void stop(Process process) {
        process.descendants().forEach(ProcessHandle::destroyForcibly);
        process.destroyForcibly();
        try { process.waitFor(3,TimeUnit.SECONDS); }
        catch (InterruptedException e) { Thread.currentThread().interrupt(); }
    }

    static void shutdown() { ACTIVE.forEach(YouTube::stop); }
}
