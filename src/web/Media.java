package src.web;

import java.io.*;
import java.nio.file.*;
import java.util.*;
import java.util.concurrent.TimeUnit;
import src.manager.DownloadManager.Meter;
import java.awt.Color;
import java.awt.RenderingHints;
import java.awt.image.BufferedImage;
import javax.imageio.ImageIO;
import javax.imageio.stream.ImageInputStream;

final class Media {
    // Limit input to ordinary self-contained files. Do not follow remote playlists.
    private static final String FORMATS = "mov,matroska,webm,mp3,flac,wav,ogg,aac,avi,mpeg,mpegts,aiff,asf,m4a,mp4";
    static final String FFMPEG = find("ffmpeg");
    private static final String FFPROBE = find("ffprobe");
    static boolean available() { return FFMPEG != null && FFPROBE != null; }

    static String find(String tool) {
        String exe = tool + (File.separatorChar == '\\' ? ".exe" : "");
        List<String> dirs = new ArrayList<>();
        dirs.add(System.getProperty("unifetch.tools", "tools"));
        dirs.addAll(Arrays.asList(System.getenv().getOrDefault("PATH","").split(File.pathSeparator)));
        for (String dir : dirs) {
            if (dir.isBlank()) continue;
            try {
                Path path = Path.of(dir, exe).toAbsolutePath();
                if (Files.isRegularFile(path) && (File.separatorChar == '\\' || Files.isExecutable(path))) return path.toString();
            } catch (InvalidPathException ignored) { /* Skip a malformed PATH entry. */ }
        }
        return null;
    }

    record Options(String mode, int height, int bitrate, double start, double end) {
        Options {
            if (!Set.of("original","mp4","silent","mp3","m4a","wav","jpg","png").contains(mode) ||
                (height != 0 && (height < 2 || height > 4320)) ||
                !Set.of(96,128,192,256,320).contains(bitrate) ||
                !Double.isFinite(start) || !Double.isFinite(end) || start < 0 || end < 0 ||
                (end != 0 && end <= start)) throw new IllegalArgumentException("Invalid media options or clip times.");
        }
        boolean image() { return mode.equals("jpg") || mode.equals("png"); }
        boolean convert() { return !mode.equals("original"); }
        String suffix() { return mode.equals("silent") ? "mp4" : mode; }
    }

    static void convert(Path input, Path output, Options opt, Meter meter) throws IOException {
        if (opt.image()) {
            meter.stage = "Resizing image";
            resize(input,output,opt);
            return;
        }
        if (!available()) throw new IOException("FFmpeg is unavailable on this host.");
        Path log = input.resolveSibling("media.log");
        meter.stage = "Inspecting tracks";
        List<String> flags = List.of("-v","error","-protocol_whitelist","file","-format_whitelist",FORMATS);
        List<String> probe = new ArrayList<>(List.of(FFPROBE));
        probe.addAll(flags);
        probe.addAll(List.of("-show_entries","stream=codec_type:format=duration","-of","default=nw=1", input.toString()));
        run(probe, log, meter, 60);
        String tracks = Files.readString(log);
        boolean video = opt.suffix().equals("mp4");
        if (video && !tracks.contains("codec_type=video")) throw new IOException("No video track found.");
        if (!opt.mode.equals("silent") && !tracks.contains("codec_type=audio"))
            throw new IOException("No audio track found. Choose video only or original.");
        for (String line : tracks.lines().toList()) {
            if (line.matches("duration=[0-9.]+") && opt.start >= Double.parseDouble(line.substring(9)))
                throw new IOException("The clip starts after the media ends.");
        }
        meter.stage = "Converting";
        List<String> cmd = new ArrayList<>(List.of(FFMPEG,"-nostdin","-y","-hide_banner"));
        cmd.addAll(flags);
        if (opt.start > 0) cmd.addAll(List.of("-ss",Double.toString(opt.start)));
        cmd.addAll(List.of("-i",input.toString(),"-map_metadata","-1","-sn","-dn"));
        if (opt.end > 0) cmd.addAll(List.of("-t",Double.toString(opt.end-opt.start)));
        if (video) {
            String scale = opt.height == 0 ? "trunc(ih/2)*2" : "trunc(min(ih\\," + opt.height + ")/2)*2";
            cmd.addAll(List.of("-map","0:V:0","-vf","scale=-2:" + scale,"-c:v","libx264","-threads","4",
                    "-preset","veryfast","-crf","21","-pix_fmt","yuv420p","-movflags","+faststart"));
        }
        if (!opt.mode.equals("silent")) {
            String codec = switch(opt.mode) { case "mp3" -> "libmp3lame"; case "wav" -> "pcm_s16le"; default -> "aac"; };
            cmd.addAll(List.of("-map","0:a:0","-c:a",codec));
            if (!opt.mode.equals("wav")) cmd.addAll(List.of("-b:a",opt.bitrate+"k"));
        }
        cmd.addAll(List.of("-f", opt.suffix().equals("m4a") ? "ipod" : opt.suffix(),output.toString()));
        run(cmd, log, meter, 7200);
        if (Files.size(output) == 0) throw new IOException("No media was produced. Check the clip times.");
    }

    private static void resize(Path input, Path output, Options opt) throws IOException {
        try (ImageInputStream stream = ImageIO.createImageInputStream(input.toFile())) {
            var readers = ImageIO.getImageReaders(stream);
            if (!readers.hasNext()) throw new IOException("Unsupported image. Choose the original file.");
            var reader = readers.next();
            try {
                reader.setInput(stream);
                int w = reader.getWidth(0), h = reader.getHeight(0);
                if ((long)w*h > 24_000_000) throw new IOException("The image exceeds the 24 megapixel conversion limit.");
                int height = opt.height == 0 ? h : Math.min(h,opt.height);
                int width = Math.max(1,(int)Math.round(w * (double)height / h));
                boolean jpeg = opt.mode.equals("jpg");
                BufferedImage result = new BufferedImage(width,height,
                        jpeg ? BufferedImage.TYPE_INT_RGB : BufferedImage.TYPE_INT_ARGB);
                var g = result.createGraphics();
                try {
                    if (jpeg) {
                        g.setColor(Color.WHITE);
                        g.fillRect(0,0,width,height);
                    }
                    g.setRenderingHint(RenderingHints.KEY_INTERPOLATION,RenderingHints.VALUE_INTERPOLATION_BICUBIC);
                    g.drawImage(reader.read(0),0,0,width,height,null);
                } finally { g.dispose(); }
                if (!ImageIO.write(result,opt.mode,output.toFile())) throw new IOException("Image conversion failed.");
            } finally { reader.dispose(); }
        }
    }

    private static void run(List<String> command, Path log, Meter meter, int timeout) throws IOException {
        meter.check();
        Process p = new ProcessBuilder(command).redirectErrorStream(true).redirectOutput(log.toFile()).start();
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(timeout);
        try {
            while (!p.waitFor(200, TimeUnit.MILLISECONDS)) {
                meter.check();
                if (System.nanoTime() > deadline) throw new IOException("Media processing timed out.");
            }
            if (p.exitValue() != 0) throw new IOException("Unable to process these tracks. Check the source or choose a different format.");
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new InterruptedIOException();
        } finally {
            if (p.isAlive()) p.destroyForcibly();
        }
    }
}
