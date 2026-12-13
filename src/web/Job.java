package src.web;

import java.io.*;
import java.nio.file.*;
import java.util.*;
import java.util.concurrent.ExecutorService;
import src.manager.*;
import src.manager.DownloadManager.Meter;
import static src.web.Json.fields;

final class Job implements Runnable {
    static final long LIMIT = Long.getLong("unifetch.maxBytes", 8L << 30);
    final Path dir;
    final String id, url, name, expected, host, video;
    final int workers;
    final Media.Options options;
    private final Properties data;
    private final long created;
    private Meter meter = new Meter(LIMIT);
    private String state, hash, error;
    private long total, outputSize;
    private volatile String requested;
    private boolean running;

    static Job create(Path dir, Map<String,String> params, boolean local) throws IOException {
        var data = new Properties();
        for (String key : List.of("name","url","threads","mode","height","bitrate","start","end","sha256"))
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
        data.setProperty("created",String.valueOf(System.currentTimeMillis()));
        return new Job(dir,data);
    }

    static Job restore(Path dir) throws IOException {
        Properties p = new Properties();
        try (var in = Files.newInputStream(dir.resolve("job.properties"))) { p.load(in); }
        Job job = new Job(dir,p);
        if (Files.isRegularFile(job.file())) {
            job.state = "complete";
            job.outputSize = Files.size(job.file());
            if (job.hash.isEmpty()) job.hash = DownloadManager.sha256(job.file(), job.meter);
        } else if (job.state.equals("complete")) {
            job.state = "failed";
            job.error = "The stored copy is missing.";
        } else if (!Set.of("failed","canceled").contains(job.state)) job.state = "paused";
        return job;
    }

    private Job(Path dir, Properties props) throws IOException {
        this.dir = dir;
        data = props;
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
                Integer.parseInt(data.getProperty("height","0")),Integer.parseInt(data.getProperty("bitrate","192")),
                Double.parseDouble(data.getProperty("start","0")),Double.parseDouble(data.getProperty("end","0")));
        String requestedName = Remote.filename(data.getProperty("name","download"));
        if (video != null && (options.image() || !options.convert()))
            throw new IOException("Choose video with sound, video only or an audio format.");
        name = options.convert() ? requestedName.replaceFirst("\\.[^.]+$","") + "." + options.suffix() : requestedName;
        created = Long.parseLong(data.getProperty("created"));
        state = data.getProperty("state","new");
        hash = data.getProperty("hash","");
        total = Long.parseLong(data.getProperty("total","-1"));
        error = data.getProperty("error","");
    }

    Path file() { return dir.resolve("result"); }
    Path input() { return dir.resolve("source"); }

    private synchronized void persist() throws IOException {
        data.setProperty("state",state);
        data.setProperty("hash",hash);
        data.setProperty("total",Long.toString(total));
        data.setProperty("error",error);
        Path temp = dir.resolve("job.partial");
        try (var out = Files.newOutputStream(temp)) { data.store(out,"UniFetch"); }
        Files.move(temp,dir.resolve("job.properties"),StandardCopyOption.REPLACE_EXISTING,StandardCopyOption.ATOMIC_MOVE);
    }

    synchronized Map<String,Object> view() {
        return fields("id",id,"name",name,"host",host,"state",state,"stage",meter.stage,
                "provider",data.getProperty("provider",""),"size",total < 0 ? meter.estimate : total,
                "done",state.equals("complete") ? total : meter.bytes.get(),
                "outputSize",outputSize,"hash",hash,"expected",!expected.isBlank(),"error",error,
                "workers",meter.workers,"threads",workers,"created",created,"mode",options.mode());
    }

    synchronized boolean finished() { return state.equals("complete"); }

    synchronized void action(String action, ExecutorService queue) throws IOException {
        switch (action) {
            case "resume" -> {
                if (!Set.of("new","paused","failed").contains(state) || running) throw new IOException("This task cannot be started now.");
                requested = null;
                meter = new Meter(LIMIT);
                state = "queued";
                error = "";
                persist();
                queue.execute(this);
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
                discard(dir);
                state = "removed";
            }
            default -> throw new IOException("Unknown action.");
        }
    }

    private synchronized void prepare(Remote.Info info) throws IOException {
        total = info.size();
        String identity = total + "|" + info.validator();
        if (info.validator().isEmpty() || !identity.equals(data.getProperty("identity")) || !info.ranges())
            clearParts();
        data.setProperty("identity",identity);
        persist();
    }

    @Override public void run() {
        synchronized (this) {
            if (!state.equals("queued") || running) return;
            running = true;
            state = "active";
        }
        try {
            String sourceHash;
            if (url.isEmpty()) {
                synchronized (this) { total = Files.size(input()); }
                meter.stage = "Verifying";
                meter.bytes.set(total);
                sourceHash = DownloadManager.sha256(input(),meter);
            } else if (video != null) {
                synchronized (this) { total = -1; }
                YouTube.download(video,options,workers,input(),meter);
                synchronized (this) { total = Files.size(input()); }
                meter.stage = "Verifying";
                sourceHash = DownloadManager.sha256(input(),meter);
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
            Path ready = input();
            if (options.convert()) {
                ready = dir.resolve("converted");
                Media.convert(input(),ready,options,meter);
            }
            String digest = options.convert() ? DownloadManager.sha256(ready,meter) : sourceHash;
            synchronized (this) {
                meter.check();
                outputSize = Files.size(ready);
                Files.move(ready,file(),StandardCopyOption.ATOMIC_MOVE);
                hash = digest;
                state = "complete";
                data.remove("url");
                cleanup();
            }
        } catch (Exception e) {
            synchronized (this) {
                if (requested == null && !state.equals("complete")) {
                    state = "failed";
                    error = e.getMessage() == null ? "Transfer failed. Check the source and retry." : e.getMessage();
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
            }
        }
    }

    private void clearParts() throws IOException {
        try (DirectoryStream<Path> parts = Files.newDirectoryStream(dir,"chunk-*")) {
            for (Path p : parts) Files.deleteIfExists(p);
        }
    }

    private void cleanup() throws IOException {
        clearParts();
        for (String s : List.of("source","converted","media.log")) Files.deleteIfExists(dir.resolve(s));
        data.remove("url");
    }

    static void discard(Path dir) throws IOException {
        try (var files = Files.list(dir)) {
            for (Path p : files.toList()) Files.deleteIfExists(p);
        }
        Files.deleteIfExists(dir);
    }
}
