package src.manager;

import java.io.*;
import java.net.URI;
import java.nio.file.*;
import java.security.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.*;
import src.task.DownloadTask;

public final class DownloadManager {
    public static final class Meter {
        public final AtomicLong bytes = new AtomicLong();
        public final long limit;
        public volatile boolean stopped;
        public volatile int workers;
        public volatile long estimate = -1;
        public volatile String stage = "Connecting";
        public Meter(long limit) { this.limit = limit; }
        public void check() throws InterruptedIOException {
            if (stopped || Thread.currentThread().isInterrupted()) throw new InterruptedIOException("Transfer stopped.");
        }
    }

    private final String url;
    private final int threads;
    private final String output;
    public DownloadManager(String url, int numberOfThreads, String outputFileName) {
        this.url = url;
        this.threads = numberOfThreads;
        this.output = outputFileName;
    }

    // Compatibility entry point for the original command-line benchmark.
    public void startDownload() {
        try {
            if (threads < 1 || threads > 16) throw new IOException("Number of threads must be between 1 and 16.");
            URI link = Remote.parse(url);
            Remote.Info info = Remote.inspect(link, false);
            Path dir = Files.createDirectories(Path.of("downloads"));
            Path temp = Files.createTempDirectory(dir, "transfer-");
            long start = System.nanoTime();
            try {
                Path file = temp.resolve("file");
                String hash = fetch(info, threads, temp, file, new Meter(Long.MAX_VALUE), false);
                Files.move(file, dir.resolve(Remote.filename(output)));
                System.out.printf(Locale.ROOT, "Merge Complete!%nDOWNLOAD STATS%n%.3f seconds%nSHA-256 %s%n",
                        (System.nanoTime()-start)/1e9, hash);
            } finally {
                try (var files = Files.list(temp)) {
                    for (Path file : files.toList()) Files.deleteIfExists(file);
                }
                Files.deleteIfExists(temp);
            }
        } catch (Exception e) { System.err.println(e.getMessage()); }
    }

    public static String fetch(Remote.Info info, int count, Path dir, Path file, Meter meter,
                               boolean web) throws IOException {
        if (count < 0 || count > 16) throw new IOException("Choose Auto or 1 to 16 workers.");
        if (info.size() > meter.limit) throw new IOException("This file exceeds the host size limit.");
        meter.check();
        meter.bytes.set(0);
        boolean split = info.ranges() && (web || count != 1);
        if (split) {
            try {
                downloadParts(info, count, dir, file, meter, web);
            } catch (DownloadTask.NoRanges | UnsupportedOperationException ignored) {
                clearRanges(dir);
                split = false;
                meter.bytes.set(0);
            }
        }
        if (!split) {
            meter.workers = 1;
            meter.stage = "Single stream";
            new DownloadTask(info, file, 0, info.size()-1, false, web, meter).call();
        }
        meter.workers = 0;
        meter.stage = "Verifying";
        if (info.size() >= 0 && Files.size(file) != info.size()) throw new IOException("Final size mismatch.");
        return sha256(file, meter);
    }

    public static void clearRanges(Path dir) throws IOException {
        try (var parts = Files.newDirectoryStream(dir,"{chunk-*,range-*.log}")) {
            for (Path path : parts) Files.deleteIfExists(path);
        }
    }

    // Adjust between batches so a thread never has to abandon a partially written range.
    private static void downloadParts(Remote.Info info, int count, Path dir, Path file, Meter meter,
                                      boolean web) throws IOException {
        long size = info.size();
        int pieces = (int) Math.min(size, count == 0 ?
                Math.min(2048, Math.max(1, (size - 1) / 1048576 + 1)) : count);
        int width = count == 0 ? 2 : count;
        long chunk = size / pieces;
        meter.stage = "Downloading";
        if (!Files.exists(file)) {
            // A far-offset write must not reserve the entire file on NTFS.
            Files.newByteChannel(file,StandardOpenOption.CREATE_NEW,StandardOpenOption.WRITE,
                    StandardOpenOption.SPARSE).close();
        }
        AtomicInteger serial = new AtomicInteger();
        ExecutorService pool = Executors.newFixedThreadPool(count == 0 ? 12 : count,
                r -> new Thread(r, "Downloader-" + serial.incrementAndGet()));
        int assigned = 0;
        double previous = 0;
        try {
            while (assigned < pieces) {
                meter.check();
                int n = Math.min(width, pieces - assigned);
                meter.workers = n;
                long start = System.nanoTime();
                long before = meter.bytes.get();
                var completed = new ExecutorCompletionService<Path>(pool);
                for (int i = 0; i < n; i++) {
                    int index = assigned++;
                    long first = index * chunk;
                    long last = index == pieces-1 ? size-1 : first+chunk-1;
                    Path log = dir.resolve("range-" + first + "-" + last + ".log");
                    completed.submit(new DownloadTask(info, file, first, last, true, web, meter, log));
                }
                for (int i = 0; i < n; i++) completed.take().get();
                double rate = (meter.bytes.get()-before) / (double)Math.max(1, System.nanoTime()-start);
                if (count == 0) {
                    if (rate > previous * 1.08) width = Math.min(12, width + 2);
                    else if (rate < previous * .94) width = Math.max(1, width-1);
                    previous = rate;
                }
            }
        } catch (ExecutionException e) {
            if (e.getCause() instanceof IOException io) throw io;
            throw new IOException("A transfer worker stopped.", e.getCause());
        } catch (InterruptedException e) {
            throw new InterruptedIOException("Transfer interrupted.");
        } finally {
            pool.shutdownNow();
            try {
                if (!pool.awaitTermination(40, TimeUnit.SECONDS)) throw new IOException("Workers failed to stop.");
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                throw new InterruptedIOException();
            }
        }
    }

    public static String sha256(Path path, Meter meter) throws IOException {
        try {
            MessageDigest hash = MessageDigest.getInstance("SHA-256");
            try (InputStream in = Files.newInputStream(path)) {
                byte[] buf = new byte[65536];
                for (int n; (n = in.read(buf)) >= 0;) {
                    meter.check();
                    hash.update(buf, 0, n);
                }
            }
            return HexFormat.of().formatHex(hash.digest());
        } catch (NoSuchAlgorithmException impossible) { throw new AssertionError(impossible); }
    }
}
