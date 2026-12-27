package src.web;

import java.io.*;
import java.nio.file.*;
import java.util.*;

/** Read the same first non-artwork video and first audio that FFmpeg will map. */
final class MediaProbe {
    static final String ENTRIES = "stream=codec_type,codec_name,width,height,pix_fmt,bit_rate"
            + ":stream_disposition=attached_pic,timed_thumbnails,still_image:stream_side_data=rotation"
            + ":format=format_name,duration:format_tags:chapter=id";

    record Track(String codec, int height, String pixelFormat, long bitrate) {}
    Track video, audio;
    double duration;
    private int streamCount;
    private boolean mp4, mp4Brand, extraMetadata;

    // Only pass through an actual MP4 with exactly the requested tracks. Other
    // containers, extra tracks and user metadata go through the normal muxer.
    boolean readyMp4(boolean sound) {
        return mp4 && mp4Brand && !extraMetadata && streamCount == (sound ? 2 : 1);
    }

    static MediaProbe read(Path log) throws IOException {
        MediaProbe result = new MediaProbe();
        Map<String,Map<String,String>> streams = new LinkedHashMap<>();
        // Flat output keeps each field on a separate line, including when tags
        // contain newlines. Never feed any probed string back to the shell.
        try (var lines = Files.newBufferedReader(log)) {
            for (String line; (line = lines.readLine()) != null;) {
                int eq = line.indexOf('=');
                if (eq < 0) continue;
                String key = line.substring(0,eq), value = line.substring(eq+1);
                if (value.length() >= 2 && value.startsWith("\"") && value.endsWith("\""))
                    value = value.substring(1,value.length()-1);
                if (key.startsWith("streams.stream.")) {
                    int dot = key.indexOf('.', "streams.stream.".length());
                    if (dot < 0) continue;
                    streams.computeIfAbsent(key.substring(0,dot), k -> new HashMap<>())
                            .put(key.substring(key.lastIndexOf('.')+1),value);
                } else if (key.equals("format.duration") && value.matches("[0-9.]+")) {
                    result.duration = Double.parseDouble(value);
                } else if (key.equals("format.format_name")) {
                    result.mp4 = Arrays.asList(value.split(",")).contains("mp4");
                } else if (key.equals("format.tags.major_brand")) {
                    result.mp4Brand = value.matches("isom|iso[2-9]|mp4[12]|avc1");
                } else if (key.startsWith("chapters.") || (key.startsWith("format.tags.") &&
                        !Set.of("format.tags.encoder","format.tags.minor_version","format.tags.compatible_brands").contains(key))) {
                    result.extraMetadata = true;
                }
            }
        }
        result.streamCount = streams.size();
        for (var fields : streams.values()) {
            String codec = fields.getOrDefault("codec_name","");
            String rate = fields.getOrDefault("bit_rate","");
            if ("audio".equals(fields.get("codec_type")) && result.audio == null) {
                result.audio = new Track(codec,0,"",rate.matches("[0-9]+") ? Long.parseLong(rate) : 0);
            } else if ("video".equals(fields.get("codec_type")) && result.video == null &&
                    !"1".equals(fields.get("attached_pic")) && !"1".equals(fields.get("timed_thumbnails")) &&
                    !"1".equals(fields.get("still_image"))) {
                int rotation = Integer.parseInt(fields.getOrDefault("rotation","0"));
                int height = Integer.parseInt(fields.getOrDefault(rotation % 180 == 0 ? "height" : "width","0"));
                result.video = new Track(codec,height,fields.getOrDefault("pix_fmt",""),0);
            }
        }
        return result;
    }
}
