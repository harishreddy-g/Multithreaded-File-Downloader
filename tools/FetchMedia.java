import java.nio.file.*;
import src.manager.*;

public class FetchMedia {
    public static void main(String[] args) throws Exception {
        var dir = Files.createDirectories(Path.of("build","media-parts"));
        var info = Remote.inspect(Remote.parse(args[0]), true);
        System.out.println("FFmpeg archive " + info.size() + " bytes. Ranges: " + info.ranges());
        var output = Path.of("build","verified-media.zip");
        var meter = new DownloadManager.Meter(256L << 20);
        String digest = DownloadManager.fetch(info,0,dir,output,meter,true);
        if (!digest.equalsIgnoreCase(args[1])) throw new Exception("Archive checksum mismatch: " + digest);
        System.out.println("Verified SHA-256 " + digest);
    }
}
