package src.web;

import java.io.IOException;
import java.nio.file.*;
import java.util.*;
import src.manager.Remote;

/** File types and folder names shared by link inspection and the download library. */
enum Category {
    AUDIO("Audio", "mp3 m4a aac wav flac ogg oga opus aiff aif wma alac mid midi amr mka weba"),
    VIDEO("Videos", "mp4 mov mkv avi webm m4v ogv mpeg mpg wmv flv 3gp mts m2ts vob"),
    IMAGE("Images", "png jpg jpeg jfif gif bmp webp avif svg heic heif ico tif tiff raw dng"),
    DOCUMENT("Documents", "pdf txt md rtf doc docx xls xlsx ppt pptx csv tsv odt ods odp epub mobi pages numbers key json xml html htm log srt vtt"),
    ARCHIVE("Archives", "zip 7z rar tar gz bz2 xz tgz tbz2 txz zst iso cab"),
    APP("Apps", "exe msi msix apk aab ipa dmg pkg deb rpm appimage jar"),
    OTHER("Other", "");

    final String folder;
    private final Set<String> extensions;

    Category(String folder, String extensions) {
        this.folder = folder;
        this.extensions = Set.of(extensions.split(" "));
    }

    String key() { return name().toLowerCase(Locale.ROOT); }

    static Category detect(String name, String contentType) {
        String type = Objects.toString(contentType,"").split(";",2)[0].strip().toLowerCase(Locale.ROOT);
        int dot = name.lastIndexOf('.');
        if (dot >= 0 && dot < name.length() - 1) {
            String ext = name.substring(dot+1).toLowerCase(Locale.ROOT);
            // These containers can carry a standalone audio track or a video.
            if (Set.of("webm","mp4","ogg").contains(ext)) {
                if (type.startsWith("audio/")) return AUDIO;
                if (type.startsWith("video/")) return VIDEO;
            }
            for (Category c : values()) if (c.extensions.contains(ext)) return c;
        }
        if (type.startsWith("audio/")) return AUDIO;
        if (type.startsWith("video/")) return VIDEO;
        if (type.startsWith("image/")) return IMAGE;
        if (type.startsWith("text/") || type.startsWith("application/vnd.openxmlformats-") ||
            type.startsWith("application/vnd.oasis.opendocument.") || type.startsWith("application/vnd.ms-")) return DOCUMENT;
        return switch(type) {
            case "application/pdf","application/msword","application/rtf","application/epub+zip",
                 "application/json","application/xml" -> DOCUMENT;
            case "application/zip","application/x-zip-compressed","application/x-tar","application/gzip",
                 "application/x-7z-compressed","application/vnd.rar","application/x-rar-compressed" -> ARCHIVE;
            case "application/vnd.android.package-archive","application/java-archive",
                 "application/x-msdownload","application/x-msdos-program" -> APP;
            default -> OTHER;
        };
    }

    Path directory(Path root) throws IOException {
        Path library = root.resolve("Library");
        Path target = library.resolve(folder);
        for (Path part : List.of(library,target)) {
            if (!Files.exists(part, LinkOption.NOFOLLOW_LINKS)) Files.createDirectory(part);
            if (!Files.isDirectory(part, LinkOption.NOFOLLOW_LINKS) ||
                    !part.toRealPath().equals(root.toRealPath().resolve(root.relativize(part))))
                throw new IOException("Unsafe library folder.");
        }
        return target;
    }

    // Keep the extension, even when a long Unicode name would exceed a filesystem limit.
    static String uniqueName(Path directory, String name) throws IOException {
        String safe = Remote.filename(name);
        int dot = safe.lastIndexOf('.');
        if (dot < 1 || safe.length()-dot > 20) dot = safe.length();
        String base = safe.substring(0,dot), ext = safe.substring(dot);
        while ((base+ext).length() > 142 || (base+ext).getBytes(java.nio.charset.StandardCharsets.UTF_8).length > 240)
            base = base.substring(0,base.offsetByCodePoints(base.length(),-1));
        for (int n = 1; n <= 10000; n++) {
            String candidate = Remote.filename(base + (n == 1 ? "" : " ("+n+")") + ext);
            if (!Files.exists(directory.resolve(candidate),LinkOption.NOFOLLOW_LINKS)) return candidate;
        }
        throw new IOException("Unable to allocate a library filename.");
    }
}
