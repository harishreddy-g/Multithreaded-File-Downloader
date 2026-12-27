package src.web;

import java.io.*;
import java.nio.file.*;
import java.util.*;
import java.net.*;
import java.util.concurrent.*;
import src.manager.*;
import src.manager.DownloadManager.Meter;
import static src.web.Json.fields;

final class Job {
    static final long LIMIT = Long.getLong("unifetch.maxBytes", 100L << 30);
    final Path dir;
    final String id, url, name, expected, host, video;
    final int workers;
    final Media.Options options;
    private final Properties data;
    private final Recovery recovery;
    private final long created;
    private Category category;
    private String storedName = "";
    private long completed;
    private Meter meter = new Meter(LIMIT);
    private String state, hash, error;
    private long total, outputSize;
    private volatile String requested;
    private boolean running;
    private ExecutorService queue;
    private int failures;

    static Job create(Path dir, Map<String,String> params, boolean local, String contentType) throws IOException {
        var data = new Properties();
        for (String key : List.of("name","url","threads","mode","height","bitrate","fallbackBitrate",
                "profile","start","end","sha256"))
            if (!params.getOrDefault(key,"").isBlank()) data.setProperty(key,params.get(key).strip());
        if (local) data.remove("url");
        else {
            String video = YouTube.id(Links.resolve(data.getProperty("url","")));
            if (video != null) {
                if (!YouTube.available()) throw new IOException("YouTube tools are missing from the host.");
                data.setProperty("url","https://www.youtube.com/watch?v="+video);
                data.setProperty("provider","youtube");
                data.putIfAbsent("mode","mp4");
                data.putIfAbsent("name","YouTube-"+video+".mp4");
            }
        }
        data.setProperty("protection",params.getOrDefault("protection","off"));
        data.setProperty("created",String.valueOf(System.currentTimeMillis()));
        Job job = new Job(dir,data);
        if (local && !job.options.convert()) job.category = Category.detect(job.name,contentType);
        return job;
    }

    static Job restore(Path dir) throws IOException {
        Properties p = new Properties();
        try (var in = Files.newInputStream(dir.resolve("job.properties"))) { p.load(in); }
        Job job = new Job(dir,p);
        try { Recovery.cleanup(dir); }
        catch (IOException e) { System.err.println("Could not clear recovery scratch files for " + job.id); }
        // An interrupted migration leaves either the original result or its named copy.
        if (!Files.isRegularFile(dir.resolve("result"),LinkOption.NOFOLLOW_LINKS)) {
            String saved = p.getProperty("storedName","");
            if (!saved.isEmpty() && saved.equals(Remote.filename(saved))) job.storedName = saved;
        }
        Path file = job.file();
        if (Files.isRegularFile(file,LinkOption.NOFOLLOW_LINKS)) {
            job.state = "complete";
            job.outputSize = Long.parseLong(p.getProperty("outputSize", Long.toString(Files.size(file))));
            if (job.hash.isEmpty()) job.hash = DownloadManager.sha256(file, job.meter);
            if (job.completed == 0) job.completed = Files.getLastModifiedTime(file).toMillis();
            job.data.remove("url");
            if (job.storedName.isEmpty()) job.organize();
        } else if (job.state.equals("complete")) {
            job.storedName = "";
            job.state = "failed";
            job.error = "The stored copy is missing.";
            job.persist();
        } else if (Set.of("active","queued","waiting").contains(job.state) && !job.url.isEmpty()) {
            job.state = "waiting";
            job.meter.stage = "Waiting for connection";
        } else if (!Set.of("failed","canceled").contains(job.state)) job.state = "paused";
        else if (job.state.equals("canceled")) job.cleanup();
        return job;
    }

    private Job(Path dir, Properties props) throws IOException {
        this.dir = dir;
        data = props;
        recovery = new Recovery(dir,data);
        id = dir.getFileName().toString();
        url = data.getProperty("url","");
        video = url.isEmpty() ? null : YouTube.id(Remote.parse(url));
        host = data.getProperty("host",url.isEmpty() ? "Imported media" : Remote.host(Remote.parse(url)));
        data.setProperty("host",host);
        workers = Integer.parseInt(data.getProperty("threads","0"));
        expected = data.getProperty("sha256","");
        if (workers < 0 || workers > 16) throw new IOException("Choose Auto or 1–16 workers.");
        if (!expected.isEmpty() && !expected.matches("(?i)[a-f0-9]{64}")) throw new IOException("Expected SHA-256 must contain 64 hexadecimal characters.");
        options = new Media.Options(data.getProperty("mode","original"),
                Integer.parseInt(data.getProperty("height","0")),
                Integer.parseInt(data.getProperty("bitrate",data.getProperty("fallbackBitrate","192"))),
                Double.parseDouble(data.getProperty("start","0")),Double.parseDouble(data.getProperty("end","0")),
                data.containsKey("bitrate"),data.getProperty("profile","smart"));
        String requestedName = Remote.filename(data.getProperty("name","download"));
        if (video != null && (options.image() || !options.convert()))
            throw new IOException("Choose video with sound, video only or an audio format.");
        name = options.convert() ? requestedName.replaceFirst("\\.[^.]+$","") + "." + options.suffix() : requestedName;
        category = Category.valueOf(data.getProperty("category",Category.detect(name,"").name()));
        created = Long.parseLong(data.getProperty("created"));
        completed = Long.parseLong(data.getProperty("completed","0"));
        state = data.getProperty("state","new");
        hash = data.getProperty("hash","");
        total = Long.parseLong(data.getProperty("total","-1"));
        meter.bytes.set(Long.parseLong(data.getProperty("saved","0")));
        meter.estimate = Long.parseLong(data.getProperty("estimate","-1"));
        error = data.getProperty("error","");
    }

    synchronized Path file() throws IOException {
        if (storedName.isEmpty()) return dir.resolve("result");
        Path target = category.directory(dir.getParent()).resolve(storedName);
        if (Files.isSymbolicLink(target)) throw new IOException("Invalid library file.");
        return target;
    }

    private void organize() {
        // Serialize name selection across jobs. Write the mapping first so a crash
        // on either side of the move is recoverable. Never replace an existing file.
        synchronized (Category.class) {
            try {
                Path folder = category.directory(dir.getParent());
                storedName = Category.uniqueName(folder,name);
                persist();
                Files.move(dir.resolve("result"),folder.resolve(storedName));
            } catch (IOException e) {
                storedName = "";
                System.err.println("Kept " + id + " in its original location: " + e.getMessage());
            }
        }
    }
    Path input() { return dir.resolve("source"); }

    private synchronized void persist() throws IOException {
        data.setProperty("state",state.equals("stopping") ? requested : state);
        data.setProperty("saved",Long.toString(meter.bytes.get()));
        data.setProperty("estimate",Long.toString(meter.estimate));
        data.setProperty("hash",hash);
        data.setProperty("total",Long.toString(total));
        if (finished()) data.setProperty("outputSize",Long.toString(outputSize));
        recovery.persist(data);
        data.setProperty("category",category.name());
        data.setProperty("storedName",storedName);
        data.setProperty("completed",Long.toString(completed));
        data.setProperty("error",error);
        Path temp = dir.resolve("job.partial");
        try (var out = Files.newOutputStream(temp)) { data.store(out,"UniFetch"); }
        Files.move(temp,dir.resolve("job.properties"),StandardCopyOption.REPLACE_EXISTING,StandardCopyOption.ATOMIC_MOVE);
    }

    synchronized String displayName() { return storedName.isEmpty() ? name : storedName; }

    synchronized Map<String,Object> view() {
        return fields("id",id,"name",displayName(),"host",host,"state",state,"stage",meter.stage,
                "category",category.key(),"completed",completed,
                "location",storedName.isEmpty() ? "" : "Library/"+category.folder+"/"+storedName,
                "provider",data.getProperty("provider",""),"size",total < 0 ? meter.estimate : total,
                "done",state.equals("complete") ? total : meter.bytes.get(),
                "outputSize",outputSize,"hash",hash,"expected",!expected.isBlank(),"error",error,
                "workers",meter.workers,"threads",workers,"created",created,"mode",options.mode(),
                "processing",data.getProperty("processing",""),
                "recovery",recovery.view());
    }

    synchronized boolean finished() { return state.equals("complete"); }
    synchronized boolean available() { return finished() && recovery.available(); }

    synchronized void recover(Map<String,String> params, ExecutorService queue) throws IOException {
        if (!finished() || running) throw new IOException("Wait for this job to finish.");
        String action = params.getOrDefault("action","");
        if (!Set.of("scan","protect","repair").contains(action)) throw new IOException("Unknown recovery action.");
        String level = params.getOrDefault("protection","");
        if (action.equals("protect")) RecoveryIndex.width(level);
        String link = action.equals("repair") ? params.getOrDefault("url","").strip() : "";
        Path target = file();
        if (!Files.isRegularFile(target,LinkOption.NOFOLLOW_LINKS)) throw new IOException("The library file is missing.");
        running = true;
        recovery.queued();
        try { persist(); } // If the host stops, require a fresh check before serving the file.
        catch (IOException e) {
            recovery.done();
            running = false;
            throw new IOException("Could not record the recovery operation. Check storage on the host.");
        }
        queue.execute(() -> {
            try { recovery.run(target,hash,action,level,link); }
            finally {
                synchronized (this) {
                    recovery.done();
                    running = false;
                    try { persist(); }
                    catch (IOException e) { System.err.println("Could not save recovery status for " + id); }
                }
            }
        });
    }

    synchronized void action(String action, ExecutorService queue) throws IOException {
        switch (action) {
            case "resume" -> {
                if (!Set.of("new","paused","failed","waiting").contains(state) || running) throw new IOException("This task cannot be started now.");
                this.queue = queue;
                requested = null;
                Meter old = meter;
                meter = new Meter(LIMIT);
                meter.bytes.set(old.bytes.get());
                meter.estimate = old.estimate;
                state = "queued";
                error = "";
                persist();
                Meter current = meter;
                queue.execute(() -> runTransfer(current));
            }
            case "pause", "cancel" -> {
                if (finished() || state.equals("canceled")) throw new IOException("This task has already ended.");
                requested = action.equals("pause") ? "paused" : "canceled";
                meter.stopped = true;
                state = running ? "stopping" : requested;
                if (!running && state.equals("canceled")) cleanup();
                persist();
            }
            case "remove" -> {
                if (running || state.equals("queued")) throw new IOException("Stop the job first.");
                if (finished() && !storedName.isEmpty()) Files.deleteIfExists(file());
                discard(dir);
                state = "removed";
            }
            default -> throw new IOException("Unknown action.");
        }
    }

    synchronized void restart(ExecutorService executor) {
        if (state.equals("waiting")) {
            queue = executor;
            retry(1);
        }
    }

    // Never occupy a worker while offline. A new Meter invalidates stale retries.
    private void retry(int seconds) {
        Meter waiting = meter;
        CompletableFuture.delayedExecutor(seconds,TimeUnit.SECONDS,queue).execute(() -> {
            synchronized (this) {
                if (meter != waiting || !state.equals("waiting") || queue.isShutdown()) return;
                try { action("resume",queue); }
                catch (IOException e) {
                    state = "failed";
                    error = "Could not save the job. Check storage on the host.";
                }
            }
        });
    }

    private static boolean interruptedNetwork(Exception failure) {
        for (Throwable e = failure; e != null; e = e.getCause()) {
            if (e instanceof UnknownHostException || e instanceof SocketException ||
                    e instanceof SocketTimeoutException || e instanceof EOFException) return true;
        }
        return false;
    }

    private synchronized void prepare(Remote.Info info) throws IOException {
        total = info.size();
        if (!options.convert()) {
            category = Category.detect(name,info.type());
            if (category == Category.OTHER) category = Category.detect(info.name(),info.type());
        }
        String identity = "v2|" + total + "|" + info.validator();
        if (info.validator().isEmpty() || !identity.equals(data.getProperty("identity")) || !info.ranges())
            clearParts();
        data.setProperty("identity",identity);
        persist();
    }

    private void runTransfer(Meter current) {
        long previous = current.bytes.get();
        synchronized (this) {
            if (meter != current || !state.equals("queued") || running) return;
            running = true;
            state = "active";
        }
        try {
            String sourceHash;
            String cached = data.getProperty("sourceHash","");
            if (!cached.isEmpty() && Files.isRegularFile(input(),LinkOption.NOFOLLOW_LINKS)
                    && Files.size(input()) == total && total <= LIMIT) {
                meter.stage = "Checking saved source";
                if (!cached.equals(DownloadManager.sha256(input(),meter))) cached = "";
            } else cached = "";
            if (!cached.isEmpty()) {
                meter.bytes.set(total);
                sourceHash = cached;
            } else if (url.isEmpty()) {
                synchronized (this) { total = Files.size(input()); }
                meter.stage = "Verifying";
                meter.bytes.set(total);
                sourceHash = DownloadManager.sha256(input(),meter);
            } else if (video != null) {
                synchronized (this) { total = -1; }
                sourceHash = YouTube.download(video,options,workers,input(),meter);
                synchronized (this) { total = Files.size(input()); }
            } else {
                Remote.Info info = Remote.inspect(Links.resolve(url),true);
                if (info.page()) throw new IOException("Choose a direct file from the page before downloading.");
                prepare(info);
                sourceHash = DownloadManager.fetch(info, workers, dir, input(), meter, true);
                synchronized (this) { total = Files.size(input()); }
            }
            if (!expected.isEmpty() && !expected.equalsIgnoreCase(sourceHash)) {
                clearParts();
                throw new IOException("SHA-256 mismatch. The file was not published.");
            }
            if (options.convert() && !url.isEmpty() && cached.isEmpty()) {
                synchronized (this) {
                    data.setProperty("sourceHash",sourceHash);
                    persist();
                }
                if (video != null) YouTube.clean(dir.resolve("youtube"));
            }
            Media.Result result = options.convert()
                    ? Media.convert(input(),dir.resolve("converted"),options,meter)
                    : new Media.Result(input(),"");
            Path ready = result.file();
            String digest = ready.equals(input()) ? sourceHash : DownloadManager.sha256(ready,meter);
            recovery.initialize(ready,digest,meter);
            synchronized (this) {
                meter.check();
                outputSize = Files.size(ready);
                Files.move(ready,dir.resolve("result"),StandardCopyOption.ATOMIC_MOVE);
                hash = digest;
                data.setProperty("processing",result.description());
                state = "complete";
                completed = System.currentTimeMillis();
                data.remove("url");
                organize();
                cleanup();
            }
        } catch (Exception e) {
            synchronized (this) {
                if (requested == null && !state.equals("complete")) {
                    if (!url.isEmpty() && (interruptedNetwork(e) || queue.isShutdown())) {
                        state = "waiting";
                        if (meter.bytes.get() > previous) failures = 0;
                        meter.stage = "Waiting for connection";
                        error = "";
                    } else {
                        state = "failed";
                        error = e.getMessage() == null ? "Transfer failed. Check the source and retry." : e.getMessage();
                    }
                }
            }
        } finally {
            synchronized (this) {
                running = false;
                meter.workers = 0;
                if (requested != null && !finished()) state = requested;
                try {
                    if (state.equals("canceled")) cleanup();
                    persist();
                } catch (IOException e) { System.err.println("Could not save job " + id + ": " + e.getMessage()); }
                if (state.equals("waiting") && !queue.isShutdown()) retry(Math.min(30,2 << Math.min(4,failures++)));
            }
        }
    }

    private void clearParts() throws IOException {
        DownloadManager.clearRanges(dir);
        if (!url.isEmpty()) Files.deleteIfExists(input());
        data.remove("sourceHash");
        YouTube.clean(dir.resolve("youtube"));
    }

    private void cleanup() throws IOException {
        clearParts();
        for (String s : List.of("source","converted","media.log")) Files.deleteIfExists(dir.resolve(s));
        data.remove("url");
    }

    static void discard(Path dir) throws IOException {
        YouTube.clean(dir.resolve("youtube"));
        try (var files = Files.list(dir)) {
            for (Path p : files.toList()) Files.deleteIfExists(p);
        }
        Files.deleteIfExists(dir);
    }
}
