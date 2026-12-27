package src.task;

import java.io.*;
import java.nio.ByteBuffer;
import java.nio.channels.FileChannel;
import java.nio.file.*;
import java.security.*;
import java.util.Arrays;
import src.manager.DownloadManager.Meter;

/** One writer per disjoint interval. The length of a sparse file says nothing
 * about which bytes have arrived. Only complete, verified journal entries count. */
final class RangeFile extends OutputStream {
    private static final int BLOCK = 1 << 20;
    private final FileChannel file;
    private final RandomAccessFile log;
    private final MessageDigest digest;
    private int pending;
    private long credited;

    RangeFile(Path path, Path journal) throws IOException {
        try { digest = MessageDigest.getInstance("SHA-256"); }
        catch (NoSuchAlgorithmException e) { throw new AssertionError(e); }
        file = FileChannel.open(path, StandardOpenOption.READ, StandardOpenOption.WRITE);
        try { log = new RandomAccessFile(journal.toFile(), "rw"); }
        catch (IOException e) { file.close(); throw e; }
    }

    long restore(long first, long length, Meter meter) throws IOException {
        file.position(first);
        long valid = 0, saved = 0;
        if (log.length() > 0) {
            byte[] hash = new byte[32];
            ByteBuffer buffer = ByteBuffer.allocate((int)Math.min(BLOCK, length));
            while (log.length() - valid >= 36) {
                meter.check();
                int n = log.readInt();
                if (n <= 0 || n > BLOCK || n > length - saved) break;
                log.readFully(hash);
                buffer.clear().limit(n);
                while (buffer.hasRemaining() && file.read(buffer) >= 0) meter.check();
                if (buffer.hasRemaining()) break;
                digest.update(buffer.flip());
                if (!Arrays.equals(digest.digest(), hash)) break;
                saved += n;
                valid += 36;
            }
        }
        log.setLength(valid); // Discard torn records and any unverifiable suffix.
        log.seek(valid);
        file.position(first + saved);
        credited = saved;
        return saved;
    }

    long credited() { return credited; }

    @Override public void write(int value) throws IOException { write(new byte[]{(byte)value},0,1); }

    @Override public void write(byte[] bytes, int offset, int length) throws IOException {
        int initial = length;
        while (length > 0) {
            int n = Math.min(length, BLOCK - pending);
            ByteBuffer buffer = ByteBuffer.wrap(bytes,offset,n);
            while (buffer.hasRemaining()) file.write(buffer);
            digest.update(bytes,offset,n);
            pending += n;
            offset += n;
            length -= n;
            if (pending == BLOCK) flush();
        }
        credited += initial;
    }

    @Override public void flush() throws IOException {
        if (pending == 0) return;
        log.write(ByteBuffer.allocate(36).putInt(pending).put(digest.digest()).array());
        pending = 0;
    }

    @Override public void close() throws IOException {
        try (file; log) { flush(); }
    }
}
