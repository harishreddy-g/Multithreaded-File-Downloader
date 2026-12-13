package src.task;

import java.io.*;
import java.net.HttpURLConnection;
import java.net.SocketTimeoutException;
import java.nio.file.*;
import java.util.concurrent.Callable;
import src.manager.Remote;
import src.manager.DownloadManager.Meter;

public record DownloadTask(Remote.Info source, Path part, long first, long last,
                           boolean ranged, boolean web, Meter meter) implements Callable<Path> {
    public static final class NoRanges extends IOException {
        private static final long serialVersionUID = 1L;
    }

    @Override public Path call() throws IOException {
        long length = ranged ? last - first + 1 : source.size();
        long saved = Files.exists(part) ? Files.size(part) : 0;
        if (saved > 0 && (!ranged || saved > length || source.validator().isEmpty())) {
            Files.delete(part);
            saved = 0;
        }
        meter.bytes.addAndGet(saved);
        for (int attempt = 0; ; attempt++) {
            meter.check();
            if (ranged && saved == length) return part;
            try {
                transfer(saved, length);
                return part;
            } catch (NoRanges e) {
                throw e;
            } catch (IOException e) {
                meter.check();
                if (attempt >= 2 || (!web && e instanceof SocketTimeoutException) || meter.bytes.get() > meter.limit) throw e;
                saved = Files.exists(part) ? Files.size(part) : 0;
                if (!ranged || source.validator().isEmpty() || saved >= length) {
                    Files.deleteIfExists(part);
                    meter.bytes.addAndGet(-saved);
                    saved = 0;
                }
                try { Thread.sleep(250L << attempt); }
                catch (InterruptedException stop) { Thread.currentThread().interrupt(); throw new InterruptedIOException(); }
            }
        }
    }

    private void transfer(long saved, long length) throws IOException {
        long offset = first + saved;
        String request = ranged ? offset + "-" + last : null;
        HttpURLConnection c = Remote.open(source.url(), "GET", request, source.validator(), web);
        try {
            int code = c.getResponseCode();
            String actual = Remote.validator(c);
            if (!actual.isEmpty() && !source.validator().isEmpty() && !source.validator().equals(actual))
                throw new IOException("The source changed during transfer. Retry the download.");
            if (ranged && code == 200) throw new NoRanges();
            if (code != (ranged ? 206 : 200)) throw Remote.status(code);
            if (ranged && !("bytes " + request + "/" + source.size()).equalsIgnoreCase(c.getHeaderField("Content-Range")))
                throw new IOException("The server returned a different byte range.");
            if (web && Remote.type(c).contains("html") && !source.page())
                throw new IOException("The host returned a web page instead of the file.");
            String enc = c.getContentEncoding();
            if (enc != null && !enc.equalsIgnoreCase("identity")) throw new IOException("Unexpected content encoding.");
            long advertised = c.getContentLengthLong();
            if (length >= 0 && advertised >= 0 && advertised != length - saved)
                throw new IOException("The source length changed.");
            if (length < 0) length = advertised;
            try (InputStream in = c.getInputStream();
                 OutputStream out = Files.newOutputStream(part, StandardOpenOption.CREATE,
                         saved == 0 ? StandardOpenOption.TRUNCATE_EXISTING : StandardOpenOption.APPEND)) {
                byte[] buffer = new byte[65536];
                long count = saved;
                for (int n; (n = in.read(buffer)) != -1;) {
                    meter.check();
                    count += n;
                    if (length >= 0 && count > length) throw new IOException("Received too many bytes.");
                    out.write(buffer, 0, n);
                    if (meter.bytes.addAndGet(n) > meter.limit) throw new IOException("This file exceeds the host size limit.");
                }
                if (length >= 0 && count != length) throw new EOFException("The connection closed before the file was complete.");
            }
        } finally { c.disconnect(); }
    }
}
