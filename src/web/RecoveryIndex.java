package src.web;

import java.io.*;
import java.nio.ByteBuffer;
import java.nio.channels.FileChannel;
import java.nio.file.*;
import java.security.*;
import java.util.*;
import src.manager.DownloadManager.Meter;
import static java.nio.file.StandardOpenOption.*;
import static java.nio.file.LinkOption.NOFOLLOW_LINKS;

/** A checksummed block map followed by independently verifiable XOR recovery blocks. */
final class RecoveryIndex {
    private static final int MAGIC = 0x55465231; // UFR1
    private static final int HEADER = 48, HASH = 32, WINDOW = 8;
    final long size;
    final int block, count, groups, width;
    private final byte[] index;
    private final MessageDigest sha = digest();

    static int width(String level) {
        return switch (level) {
            case "off" -> 0;
            case "standard" -> 16;
            case "extra" -> 8;
            default -> throw new IllegalArgumentException("Unknown protection level.");
        };
    }

    private RecoveryIndex(long size, int width, String hash) throws IOException {
        if (size < 0 || size > (1L << 40) || (width != 0 && width != 8 && width != 16))
            throw new IOException("Invalid recovery dimensions.");
        this.width = width;
        this.size = size;
        int bytes = 4096;
        while (bytes < 1048576 && size >= 128L * bytes) bytes *= 2;
        block = (int)Math.max(1,Math.min(bytes,size));
        count = (int)((size + block - 1) / block);
        groups = width == 0 ? 0 : (count + width - 1) / width;
        index = new byte[HEADER + (count + groups) * HASH + HASH];
        ByteBuffer.wrap(index).putInt(MAGIC).putInt(width).putLong(size).put(HexFormat.of().parseHex(hash));
    }

    static Path path(Path dir) { return dir.resolve("recovery.uf"); }
    long offset(int i) { return (long)i * block; }
    int length(int i) { return (int)Math.min(block,size-offset(i)); }
    long parityOffset(int g) { return index.length + offset(g); }

    // Interleave adjacent blocks across up to eight groups, bounding RAM even for huge files.
    int group(int i) {
        int base = i / (WINDOW * width) * WINDOW;
        return base + (i - base * width) % Math.min(WINDOW, groups - base);
    }
    int first(int g) { return g / WINDOW * WINDOW * width + g % WINDOW; }
    int stride(int g) { return Math.min(WINDOW, groups - g / WINDOW * WINDOW); }
    int end(int g) { return Math.min(count, (g / WINDOW + 1) * WINDOW * width); }

    static MessageDigest digest() {
        try { return MessageDigest.getInstance("SHA-256"); }
        catch (NoSuchAlgorithmException e) { throw new AssertionError(e); }
    }

    static void xor(byte[] target, byte[] data, int length) {
        for (int j=0; j<length; j++) target[j] ^= data[j];
    }

    static boolean read(FileChannel input, long start, byte[] data, int length) throws IOException {
        ByteBuffer buf = ByteBuffer.wrap(data,0,length);
        while (buf.hasRemaining()) {
            if (input.read(buf,start + buf.position()) < 0) return false;
        }
        return true;
    }

    static void write(FileChannel out, long start, byte[] data, int length) throws IOException {
        ByteBuffer buf = ByteBuffer.wrap(data,0,length);
        while (buf.hasRemaining()) out.write(buf,start + buf.position());
    }

    private void record(int i, byte[] bytes, int length) {
        sha.update(bytes,0,length);
        System.arraycopy(sha.digest(),0,index,HEADER + i*HASH,HASH);
    }

    boolean matches(int i, byte[] bytes, int length) {
        sha.update(bytes,0,length);
        int start = HEADER + i*HASH;
        return Arrays.equals(index,start,start+HASH,sha.digest(),0,HASH);
    }

    private boolean checksum(boolean save) {
        int last = index.length-HASH;
        sha.update(index,0,last);
        if (save) System.arraycopy(sha.digest(),0,index,last,HASH);
        else return Arrays.equals(index,last,index.length,sha.digest(),0,HASH);
        return true;
    }

    static RecoveryIndex load(FileChannel input, String hash) throws IOException {
        byte[] header = new byte[HEADER];
        if (!read(input,0,header,HEADER)) throw new IOException("Incomplete index.");
        ByteBuffer meta = ByteBuffer.wrap(header);
        if (meta.getInt()!=MAGIC) throw new IOException("Unknown index version.");
        int width = meta.getInt();
        RecoveryIndex map = new RecoveryIndex(meta.getLong(),width,hash);
        if (!Arrays.equals(header,0,HEADER,map.index,0,HEADER) ||
                !read(input,0,map.index,map.index.length) || !map.checksum(false))
            throw new IOException("Invalid block index.");
        return map;
    }

    static long build(Path dir, Path file, String hash, String level, Meter meter) throws IOException {
        Path temp = dir.resolve("recovery.partial");
        try {
            try (FileChannel in = FileChannel.open(file,READ,NOFOLLOW_LINKS);
                 FileChannel out = FileChannel.open(temp,WRITE,CREATE_NEW,NOFOLLOW_LINKS)) {
                RecoveryIndex map = new RecoveryIndex(in.size(),width(level),hash);
                map.generate(in,out,hash,meter);
                out.force(true);
            }
            meter.check();
            Files.move(temp,path(dir),StandardCopyOption.ATOMIC_MOVE,StandardCopyOption.REPLACE_EXISTING);
            return Files.size(path(dir));
        } finally { Files.deleteIfExists(temp); }
    }

    private void generate(FileChannel in, FileChannel out, String hash, Meter meter) throws IOException {
        MessageDigest whole = digest();
        byte[] data = new byte[block];
        byte[][] parity = new byte[Math.min(groups,WINDOW)][block];
        for (int i=0; i<count; i++) {
            meter.check();
            int n = length(i);
            if (!read(in,offset(i),data,n)) throw new EOFException("File changed.");
            whole.update(data,0,n);
            record(i,data,n);
            if (width == 0) continue;
            int g = group(i);
            byte[] row = parity[g % WINDOW];
            xor(row,data,n);
            if (i + stride(g) >= end(g)) {
                record(count+g,row,block);
                write(out,parityOffset(g),row,block);
                Arrays.fill(row,(byte)0);
            }
        }
        if (in.size()!=size || !HexFormat.of().formatHex(whole.digest()).equals(hash))
            throw new IOException("Output no longer matches its original checksum.");
        checksum(true);
        write(out,0,index,index.length);
    }
}
