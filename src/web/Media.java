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

    record Options(String mode, int height, int bitrate, double start, double end,
                   boolean explicitBitrate, String profile) {
        Options {
            if (!Set.of("original","mp4","silent","mp3","m4a","wav","jpg","png").contains(mode) ||
                !Set.of("smart","compatible").contains(profile) ||
                (height != 0 && (height < 2 || height > 4320)) ||
                !Set.of(96,128,192,256,320).contains(bitrate) ||
                !Double.isFinite(start) || !Double.isFinite(end) || start < 0 || end < 0 ||
                (end != 0 && end <= start)) throw new IllegalArgumentException("Invalid media options or clip times.");
        }
        boolean image() { return mode.equals("jpg") || mode.equals("png"); }
        boolean convert() { return !mode.equals("original"); }
        String suffix() { return mode.equals("silent") ? "mp4" : mode; }
        boolean clip() { return start > 0 || end > 0; }
        boolean video() { return suffix().equals("mp4"); }
        boolean sound() { return !mode.equals("silent"); }
    }

    record Result(Path file, String description) {}

    private static final Set<String> MP4_VIDEO = Set.of("h264","hevc","av1","vp9","mpeg4","mpeg2video");
    private static final Set<String> MP4_AUDIO = Set.of("aac","opus","mp3","alac","ac3","eac3","flac");
    private static final Set<String> WAV_AUDIO = Set.of("pcm_u8","pcm_s16le","pcm_s24le","pcm_s32le","pcm_f32le","pcm_f64le");
    private static final List<String> FLAGS = List.of("-v","error","-protocol_whitelist","file","-format_whitelist",FORMATS);

    private static boolean copyVideo(Options opt, MediaProbe.Track video) {
        // A stream-copy cut can start at the previous keyframe. Keep precise clips on the encoder.
        if (opt.clip() || (opt.height > 0 && (video.height() == 0 || video.height() > opt.height))) return false;
        if (opt.profile.equals("compatible"))
            return video.codec().equals("h264") && video.pixelFormat().equals("yuv420p");
        return MP4_VIDEO.contains(video.codec());
    }

    private static boolean copyAudio(Options opt, MediaProbe.Track audio) {
        if (opt.clip()) return false;
        if (opt.explicitBitrate && !opt.mode.equals("wav") && audio.bitrate() != opt.bitrate * 1000L) return false;
        return switch (opt.mode) {
            case "mp4" -> opt.profile.equals("compatible") ? audio.codec().equals("aac") : MP4_AUDIO.contains(audio.codec());
            case "m4a" -> audio.codec().equals("aac") || (!opt.explicitBitrate && audio.codec().equals("alac"));
            case "mp3" -> audio.codec().equals("mp3");
            case "wav" -> WAV_AUDIO.contains(audio.codec());
            default -> false;
        };
    }

    static Result convert(Path input, Path output, Options opt, Meter meter) throws IOException {
        if (opt.image()) {
            meter.stage = "Resizing image";
            resize(input,output,opt);
            return new Result(output,"");
        }
        if (!available()) throw new IOException("FFmpeg is unavailable on this host.");
        Path log = input.resolveSibling("media.log");
        meter.stage = "Inspecting tracks";
        List<String> probe = new ArrayList<>(List.of(FFPROBE));
        probe.addAll(FLAGS);
        probe.addAll(List.of("-show_entries",MediaProbe.ENTRIES,"-of","flat",input.toString()));
        if (!run(probe,log,meter,60,null)) throw new IOException("Unable to inspect the source tracks.");
        MediaProbe tracks = MediaProbe.read(log);
        if (opt.video() && tracks.video == null) throw new IOException("No video track found.");
        if (opt.sound() && tracks.audio == null)
            throw new IOException("No audio track found. Choose video only or original.");
        if (tracks.duration > 0 && opt.start >= tracks.duration)
            throw new IOException("The clip starts after the media ends.");

        boolean encodeVideo = opt.video() && !copyVideo(opt,tracks.video);
        boolean encodeAudio = opt.sound() && !copyAudio(opt,tracks.audio);
        if (opt.video() && !encodeVideo && !encodeAudio && tracks.readyMp4(opt.sound()))
            return new Result(input,"Original MP4 tracks preserved");

        while (true) {
            meter.stage = encodeVideo ? (encodeAudio ? "Converting video and audio" : "Converting video")
                    : encodeAudio ? "Converting audio" : opt.video() ? "Merging MP4 without re-encoding" : "Copying audio";
            if (run(command(input,output,opt,encodeVideo,encodeAudio),log,meter,7200,output)) break;
            // A particular codec variant may be refused by the installed muxer.
            // Retry only that copied track, never on cancellation, disk errors or timeouts.
            if (opt.sound() && !encodeAudio && rejected(log,tracks.audio.codec(),opt.video() ? 1 : 0))
                encodeAudio = true;
            else if (opt.video() && !encodeVideo && rejected(log,tracks.video.codec(),0))
                encodeVideo = true;
            else throw new IOException("Unable to process these tracks. Check the source or choose a different format.");
        }
        if (Files.size(output) == 0) throw new IOException("No media was produced. Check the clip times.");
        String description = opt.video() ? (encodeVideo ? "Video converted" : "Video copied") : "";
        if (opt.sound()) {
            if (opt.video()) description += " · ";
            description += encodeAudio ? "Audio converted" : "Audio copied";
        }
        return new Result(output,description);
    }

    private static boolean rejected(Path log, String codec, int track) throws IOException {
        try (var lines = Files.lines(log)) {
            return lines.limit(80).anyMatch(line ->
                    line.contains("Could not find tag for codec " + codec + " ") ||
                    line.contains("track " + track + ": muxing " + codec + " ") ||
                    (line.contains(codec + " in ") && line.contains("support is experimental")));
        }
    }

    private static List<String> command(Path input, Path output, Options opt, boolean encodeVideo, boolean encodeAudio) {
        List<String> cmd = new ArrayList<>(List.of(FFMPEG,"-nostdin","-y","-hide_banner"));
        cmd.addAll(FLAGS);
        if (opt.start > 0) cmd.addAll(List.of("-ss",Double.toString(opt.start)));
        cmd.addAll(List.of("-i",input.toString(),"-map_metadata","-1","-sn","-dn"));
        if (opt.end > 0) cmd.addAll(List.of("-t",Double.toString(opt.end-opt.start)));
        if (opt.video()) {
            cmd.addAll(List.of("-map","0:V:0","-movflags","+faststart"));
            if (encodeVideo) {
                String scale = opt.height == 0 ? "trunc(ih/2)*2" : "trunc(min(ih\\," + opt.height + ")/2)*2";
                cmd.addAll(List.of("-vf","scale=-2:" + scale,"-c:v","libx264","-threads","4",
                        "-preset","veryfast","-crf","21","-pix_fmt","yuv420p"));
            } else cmd.addAll(List.of("-c:v","copy"));
        }
        if (opt.sound()) {
            String codec = switch(opt.mode) { case "mp3" -> "libmp3lame"; case "wav" -> "pcm_s16le"; default -> "aac"; };
            cmd.addAll(List.of("-map","0:a:0","-c:a",encodeAudio ? codec : "copy"));
            if (encodeAudio && !opt.mode.equals("wav")) cmd.addAll(List.of("-b:a",opt.bitrate+"k"));
        }
        cmd.addAll(List.of("-f", opt.suffix().equals("m4a") ? "ipod" : opt.suffix(),output.toString()));
        return cmd;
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

    private static boolean run(List<String> command, Path log, Meter meter, int timeout, Path output) throws IOException {
        meter.check();
        Process p = new ProcessBuilder(command).redirectErrorStream(true).redirectOutput(log.toFile()).start();
        long interval = TimeUnit.SECONDS.toNanos(timeout);
        long deadline = System.nanoTime() + interval;
        long written = 0;
        try {
            while (!p.waitFor(200, TimeUnit.MILLISECONDS)) {
                meter.check();
                if (System.nanoTime() > deadline) {
                    // A long encode can legitimately exceed two hours. Keep a timeout for stalled jobs.
                    long size = output != null && Files.exists(output) ? Files.size(output) : 0;
                    if (size <= written) throw new IOException("Media processing timed out.");
                    written = size;
                    deadline = System.nanoTime() + interval;
                }
            }
            meter.check();
            return p.exitValue() == 0;
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new InterruptedIOException();
        } finally {
            if (p.isAlive()) p.destroyForcibly();
        }
    }
}
