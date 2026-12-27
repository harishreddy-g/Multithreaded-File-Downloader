package src.web;

import java.io.*;
import java.nio.channels.FileChannel;
import java.nio.file.*;
import java.nio.file.attribute.BasicFileAttributes;
import java.security.MessageDigest;
import java.util.*;
import java.util.concurrent.*;
import src.manager.DownloadManager;
import src.manager.DownloadManager.Meter;
import src.manager.Remote;
import src.task.DownloadTask;
import static java.nio.file.StandardOpenOption.*;
import static java.nio.file.LinkOption.NOFOLLOW_LINKS;
import static src.web.Json.fields;
import static src.web.RecoveryIndex.*;

/** One recovery operation at a time per job. No network I/O without an explicit repair URL. */
final class Recovery {
    private final Path dir;
    private volatile String level, health, message, stage = "";
    private volatile long storage, checked, needed, localBytes, networkBytes;
    private volatile int damagedBlocks;
    private volatile boolean failed;
    private final Meter meter = new Meter(Job.LIMIT);

    Recovery(Path dir, Properties data) {
        this.dir = dir;
        level = data.getProperty("protection","off");
        width(level);
        health = data.getProperty("health","unchecked");
        message = data.getProperty("recoveryMessage","");
        checked = Long.parseLong(data.getProperty("checked","0"));
        needed = Long.parseLong(data.getProperty("needed","-1"));
        localBytes = Long.parseLong(data.getProperty("localBytes","0"));
        networkBytes = Long.parseLong(data.getProperty("networkBytes","0"));
        damagedBlocks = Integer.parseInt(data.getProperty("damagedBlocks","0"));
        failed = Boolean.parseBoolean(data.getProperty("recoveryFailed","false"));
        if (Boolean.parseBoolean(data.getProperty("recoveryBusy","false"))) {
            health = "interrupted";
            failed = true;
            message = "The host stopped during recovery. Scan the file again before saving.";
        }
        try {
            if (Files.isRegularFile(path(dir),NOFOLLOW_LINKS)) storage = Files.size(path(dir));
        } catch (IOException ignored) { /* A scan can rebuild a missing index. */ }
    }

    void persist(Properties data) {
        data.setProperty("protection",level);
        data.setProperty("health",health);
        data.setProperty("checked",Long.toString(checked));
        data.setProperty("needed",Long.toString(needed));
        data.setProperty("localBytes",Long.toString(localBytes));
        data.setProperty("networkBytes",Long.toString(networkBytes));
        data.setProperty("damagedBlocks",Integer.toString(damagedBlocks));
        data.setProperty("recoveryMessage",message);
        data.setProperty("recoveryBusy",Boolean.toString(!stage.isEmpty()));
        data.setProperty("recoveryFailed",Boolean.toString(failed));
    }

    boolean available() { return stage.isEmpty() && !health.equals("damaged") && !health.equals("interrupted"); }
    void queued() { stage = "Queued"; }
    void done() { stage = ""; }

    Map<String,Object> view() {
        return fields("level",level,"health",health,"stage",stage,"message",message,"storage",storage,
                "checked",checked,"damagedBlocks",damagedBlocks,"needed",needed,
                "localBytes",localBytes,"networkBytes",networkBytes,"failed",failed);
    }

    static void cleanup(Path dir) throws IOException {
        Files.deleteIfExists(dir.resolve("recovery.partial"));
        Files.deleteIfExists(dir.resolve("repair.partial"));
        try (var parts = Files.newDirectoryStream(dir,"heal-*.part")) {
            for (Path p : parts) Files.deleteIfExists(p);
        }
    }

    void initialize(Path file, String hash, Meter transfer) throws IOException {
        transfer.stage = "Preparing recovery";
        try {
            storage = RecoveryIndex.build(dir,file,hash,level,transfer);
            health = "healthy";
            checked = System.currentTimeMillis();
            message = "Original checksum recorded.";
        } catch (IOException e) {
            transfer.check();
            if (!DownloadManager.sha256(file,transfer).equals(hash)) throw new IOException("Output checksum changed.");
            failed = true;
            message = "File saved without recovery data. Check free space and try again.";
        }
    }

    private void protect(Path file, String hash, String requested) throws IOException {
        stage = "Building recovery data";
        storage = RecoveryIndex.build(dir,file,hash,requested,meter);
        level = requested;
        message = level.equals("off") ? "Block checksums saved. Offline protection is off."
                : "Offline recovery data saved and verified against the original file.";
    }

    void run(Path file, String hash, String action, String requested, String link) {
        stage = "Checking file";
        failed = false;
        message = "";
        networkBytes = localBytes = 0;
        needed = -1;
        damagedBlocks = 0;
        meter.bytes.set(0);
        try {
            BasicFileAttributes before = attributes(file);
            RecoveryIndex map = null;
            BitSet bad = new BitSet(), unusable = new BitSet();
            if (Files.isRegularFile(path(dir),NOFOLLOW_LINKS)) {
                try (var index = FileChannel.open(path(dir),READ,NOFOLLOW_LINKS)) {
                    map = RecoveryIndex.load(index,hash);
                    storage = index.size();
                    level = switch(map.width) { case 16 -> "standard"; case 8 -> "extra"; default -> "off"; };
                    byte[] buf = new byte[map.block];
                    for (int g=0; g<map.groups; g++) {
                        meter.check();
                        if (!read(index,map.parityOffset(g),buf,map.block) || !map.matches(map.count+g,buf,map.block))
                            unusable.set(g);
                    }
                } catch (IOException invalidIndex) { map = null; }
            }
            boolean intact = map == null ? DownloadManager.sha256(file,meter).equals(hash) : scan(file,map,hash,bad);
            unchanged(file,before);
            checked = System.currentTimeMillis();
            health = intact ? "healthy" : "damaged";
            if (intact) {
                if (action.equals("protect") || map == null || !unusable.isEmpty())
                    protect(file,hash,action.equals("protect") ? requested : level);
                else message = "The file matches its original SHA-256. No repairs needed.";
                return;
            }
            if (map == null) {
                storage = 0;
                message = "The file changed and its block index is missing or invalid. Restore a known good copy.";
                return;
            }
            damagedBlocks = bad.cardinality();
            BitSet online = (BitSet)bad.clone();
            // Leave one block per usable group for XOR. Download only the excess damage.
            for (int g=0; g<map.groups; g++) {
                if (unusable.get(g)) continue;
                for (int i=map.first(g); i<map.end(g); i+=map.stride(g)) {
                    if (bad.get(i)) { online.clear(i); break; }
                }
            }
            long required = 0;
            for (int i=online.nextSetBit(0); i>=0; i=online.nextSetBit(i+1)) required += map.length(i);
            needed = required;
            if (!action.equals("repair") || (required>0 && link.isBlank())) {
                message = required>0 ? "A matching direct link is needed for the remaining damage."
                        : "The file can be repaired offline.";
                return;
            }
            repair(file,before,hash,map,bad,online,link);
            health = "repaired";
            checked = System.currentTimeMillis();
            needed = 0;
            message = "File restored. The original SHA-256 matches.";
            if (!unusable.isEmpty()) {
                try { storage = RecoveryIndex.build(dir,file,hash,level,meter); }
                catch (IOException e) {
                    failed = true;
                    message += " Refresh offline protection before relying on it again.";
                }
            }
        } catch (DownloadTask.NoRanges e) {
            failed = true;
            message = "The server ignored the byte range. Try another direct link.";
        } catch (IOException | RuntimeException e) {
            failed = true;
            message = e instanceof Problem ? e.getMessage()
                    : "Could not finish. Check the file, free space and source, then try again.";
        } finally {
            try { cleanup(dir); } catch (IOException ignored) { /* Retry at startup. */ }
        }
    }

    private static final class Problem extends IOException {
        private static final long serialVersionUID = 1L;
        Problem(String message) { super(message); }
    }

    private static BasicFileAttributes attributes(Path file) throws IOException {
        var current = Files.readAttributes(file,BasicFileAttributes.class,NOFOLLOW_LINKS);
        if (!current.isRegularFile()) throw new Problem("The library file is unavailable.");
        return current;
    }

    private static void unchanged(Path file, BasicFileAttributes before) throws IOException {
        var now = attributes(file);
        if (before.size()!=now.size() || !before.lastModifiedTime().equals(now.lastModifiedTime()) ||
                !Objects.equals(before.fileKey(),now.fileKey()))
            throw new Problem("The file changed during recovery. Scan it again.");
    }

    private boolean scan(Path file, RecoveryIndex map, String hash, BitSet bad) throws IOException {
        MessageDigest whole = digest();
        byte[] buf = new byte[map.block];
        try (var in = FileChannel.open(file,READ,NOFOLLOW_LINKS)) {
            for (int i=0; i<map.count; i++) {
                meter.check();
                int n = map.length(i);
                if (!read(in,map.offset(i),buf,n) || !map.matches(i,buf,n)) bad.set(i);
                else whole.update(buf,0,n);
            }
            return in.size()==map.size && bad.isEmpty() && HexFormat.of().formatHex(whole.digest()).equals(hash);
        }
    }

    private void repair(Path file, BasicFileAttributes before, String hash, RecoveryIndex map,
                        BitSet bad, BitSet online, String link) throws IOException {
        Path temp = dir.resolve("repair.partial");
        stage = "Preparing a repair copy";
        byte[] buf = new byte[map.block];
        long bytes = 0;
        try (var copy = FileChannel.open(temp,READ,WRITE,CREATE_NEW,NOFOLLOW_LINKS)) {
            try (var original = FileChannel.open(file,READ,NOFOLLOW_LINKS)) {
                for (int i=0; i<map.count; i++) {
                    meter.check();
                    if (bad.get(i)) continue;
                    int n = map.length(i);
                    if (!read(original,map.offset(i),buf,n)) throw new Problem("File changed. Scan it again.");
                    write(copy,map.offset(i),buf,n);
                }
            }
            if (!online.isEmpty()) fetch(link,map,online,copy,buf);
            stage = "Reconstructing blocks";
            BitSet offline = (BitSet)bad.clone();
            offline.andNot(online);
            try (var parity = FileChannel.open(path(dir),READ,NOFOLLOW_LINKS)) {
                byte[] row = new byte[map.block];
                for (int i=offline.nextSetBit(0); i>=0; i=offline.nextSetBit(i+1)) {
                    meter.check();
                    int g = map.group(i);
                    if (!read(parity,map.parityOffset(g),row,map.block)) throw new Problem("Recovery data changed.");
                    for (int j=map.first(g); j<map.end(g); j+=map.stride(g)) {
                        if (i==j) continue;
                        if (!read(copy,map.offset(j),buf,map.length(j))) throw new EOFException();
                        xor(row,buf,map.length(j));
                    }
                    if (!map.matches(i,row,map.length(i))) throw new Problem("Recovery block failed verification.");
                    write(copy,map.offset(i),row,map.length(i));
                    bytes += map.length(i);
                }
            }
            copy.force(true);
        }
        stage = "Verifying repaired file";
        if (!DownloadManager.sha256(temp,meter).equals(hash)) throw new Problem("Final checksum mismatch. Original kept.");
        unchanged(file,before);
        meter.check();
        Files.move(temp,file,StandardCopyOption.ATOMIC_MOVE,StandardCopyOption.REPLACE_EXISTING);
        localBytes = bytes;
    }

    private void fetch(String link, RecoveryIndex map, BitSet online, FileChannel copy, byte[] buf) throws IOException {
        stage = "Checking repair source";
        Remote.Info source;
        try { source = Remote.inspect(Links.resolve(link),true); }
        catch (IOException e) { throw new Problem("Cannot use this link. Supply an accessible public file URL."); }
        if (source.page() || !source.ranges() || source.size()!=map.size || source.size()>Job.LIMIT)
            throw new Problem("Use the same file on a server that supports byte ranges.");
        stage = "Fetching damaged blocks";
        ExecutorService pool = Executors.newFixedThreadPool(Math.min(4,online.cardinality()));
        try {
            int i = online.nextSetBit(0);
            while (i>=0) {
                List<DownloadTask> tasks = new ArrayList<>();
                List<Integer> indices = new ArrayList<>();
                for (; i>=0 && tasks.size()<4; i=online.nextSetBit(i+1)) {
                    Path part = Files.createTempFile(dir,"heal-",".part");
                    tasks.add(new DownloadTask(source,part,map.offset(i),map.offset(i)+map.length(i)-1,true,true,meter));
                    indices.add(i);
                }
                var results = pool.invokeAll(tasks);
                for (int k=0; k<results.size(); k++) {
                    int block = indices.get(k), length = map.length(block);
                    Path part = results.get(k).get();
                    try (var input = FileChannel.open(part,READ,NOFOLLOW_LINKS)) {
                        if (!read(input,0,buf,length) || !map.matches(block,buf,length))
                            throw new Problem("Source bytes differ from the original. Try another link.");
                        write(copy,map.offset(block),buf,length);
                    }
                    Files.delete(part);
                    networkBytes += length;
                }
            }
        } catch (ExecutionException e) {
            if (e.getCause() instanceof DownloadTask.NoRanges noRanges) throw noRanges;
            throw new Problem("Could not retrieve the exact byte range. Check the source and retry.");
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new InterruptedIOException();
        } finally { pool.shutdownNow(); }
    }
}
