package src.manager;

import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.util.Locale;
import java.util.regex.*;

public final class Remote {
    private Remote() {}
    public record Info(URI url, long size, String type, String name, boolean ranges, String validator) {
        public boolean page() {
            return type.equals("text/html") || type.equals("application/xhtml+xml");
        }
    }

    public static URI parse(String input) throws IOException {
        try {
            URI uri = URI.create(input.strip().replace(" ", "%20").split("#", 2)[0]);
            if (uri.getHost() == null || uri.getRawUserInfo() != null ||
                    !("http".equalsIgnoreCase(uri.getScheme()) || "https".equalsIgnoreCase(uri.getScheme())))
                throw new IllegalArgumentException();
            return uri;
        } catch (IllegalArgumentException e) {
            throw new IOException("Invalid link or no protocol. Enter a full http:// or https:// URL.");
        }
    }

    public static String host(URI url) {
        return url.getHost().toLowerCase(Locale.ROOT).replaceFirst("\\.$", "");
    }

    // The web interface can request public web resources only, including on every redirect.
    public static void check(URI url) throws IOException {
        String host = host(url);
        if (host.equals("127.0.0.1") && url.getPort() > 0 &&
                url.getPort() == Integer.getInteger("unifetch.testPort", -1)) return;
        if (url.getPort() != -1 && url.getPort() != 80 && url.getPort() != 443)
            throw new IOException("Only standard HTTP and HTTPS ports are supported.");
        if (host.matches("(.+\\.)?(youtube\\.com|youtu\\.be|youtube-nocookie\\.com|googlevideo\\.com)"))
            throw new IOException("For YouTube, paste the original video or Shorts link directly into UniFetch.");
        for (InetAddress ip : InetAddress.getAllByName(host)) {
            byte[] bytes = ip.getAddress();
            int a = bytes[0] & 255, b = bytes[1] & 255;
            if (ip.isSiteLocalAddress() || ip.isLinkLocalAddress() || ip.isAnyLocalAddress() ||
                ip.isLoopbackAddress() || ip.isMulticastAddress() ||
                (bytes.length == 16 && ((a & 0xe0) != 0x20 || (a == 0x20 && b == 2))) ||
                (bytes.length == 4 && (a == 0 || a >= 224 || (a == 100 && b >= 64 && b <= 127) ||
                 (a == 198 && (b == 18 || b == 19)) || (a == 192 && b == 0) ||
                 ip.getHostAddress().equals("168.63.129.16"))))
                throw new IOException("Private or local network links are not supported.");
        }
    }

    public static HttpURLConnection open(URI url, String method, String range, String validator,
                                         boolean web) throws IOException {
        for (int redirects = 0; redirects <= 6; redirects++) {
            if (web) check(url);
            HttpURLConnection c = (HttpURLConnection) url.toURL().openConnection();
            c.setInstanceFollowRedirects(false);
            c.setRequestMethod(method);
            c.setConnectTimeout(web ? 12000 : 4000);
            c.setReadTimeout(web ? 15000 : 4500);
            c.setRequestProperty("User-Agent", "UniFetch/1.0");
            c.setRequestProperty("Accept-Encoding", "identity");
            if (range != null) c.setRequestProperty("Range", "bytes=" + range);
            if (!validator.isEmpty()) c.setRequestProperty(range == null ?
                    (validator.startsWith("\"") ? "If-Match" : "If-Unmodified-Since") : "If-Range", validator);
            try {
                int code = c.getResponseCode();
                if (code != 301 && code != 302 && code != 303 && code != 307 && code != 308) return c;
                String location = c.getHeaderField("Location");
                if (location == null) throw new IOException("Missing redirect location.");
                URI next = parse(url.resolve(location.replace(" ", "%20")).toASCIIString());
                if ("https".equalsIgnoreCase(url.getScheme()) && !"https".equalsIgnoreCase(next.getScheme()))
                    throw new IOException("Refused an insecure redirect.");
                url = next;
            } catch (IOException | RuntimeException e) {
                c.disconnect();
                throw e;
            }
            c.disconnect();
        }
        throw new IOException("Too many redirects.");
    }

    public static IOException status(int code) {
        String msg = switch (code) {
            case 401, 403 -> "Access denied. Use a permitted direct link that doesn't need sign-in.";
            case 404, 410 -> "File not found. Check the link or request a fresh one.";
            case 429 -> "Too many requests. Wait before trying again.";
            default -> "The source did not return a downloadable file.";
        };
        return new IOException("HTTP " + code + ". " + msg);
    }

    public static String validator(HttpURLConnection c) {
        String tag = c.getHeaderField("ETag");
        if (tag != null && tag.startsWith("\"")) return tag;
        String modified = c.getHeaderField("Last-Modified");
        return modified == null ? "" : modified;
    }

    public static String type(HttpURLConnection c) {
        String value = c.getHeaderField("Content-Type");
        return value == null ? "application/octet-stream" : value.split(";",2)[0].strip().toLowerCase(Locale.ROOT);
    }

    public static String filename(String value) {
        String name = value.replaceAll("[\\p{Cntrl}<>:\"/\\\\|?*\\p{Cf}]", "_")
                .strip().replaceAll("^[. ]+|[. ]+$", "");
        if (name.length() > 150) name = name.substring(0,110) + name.substring(name.length()-40);
        if (name.matches("(?i)(con|prn|aux|nul|com\\d|lpt\\d)(\\..*)?")) name = "_" + name;
        return name.isEmpty() ? "download" : name;
    }

    private static Info describe(HttpURLConnection c, long size, boolean ranged) throws IOException {
        URI target = parse(c.getURL().toString());
        String path = target.getPath();
        String name = path.substring(path.lastIndexOf('/') + 1);
        String header = c.getHeaderField("Content-Disposition");
        if (header != null) {
            Matcher encoded = Pattern.compile("(?i)filename\\*\\s*=\\s*UTF-8''([^;]+)").matcher(header);
            Matcher simple = Pattern.compile("(?i)filename\\s*=\\s*\"?([^\";]+)").matcher(header);
            if (encoded.find()) {
                try { name = URLDecoder.decode(encoded.group(1).replace("+","%2B"), StandardCharsets.UTF_8); }
                catch (IllegalArgumentException ignored) {}
            } else if (simple.find()) name = simple.group(1);
        }
        return new Info(target, size, type(c), filename(name), ranged && size > 0, validator(c));
    }

    public static Info inspect(URI url, boolean web) throws IOException {
        HttpURLConnection c = open(url, "HEAD", null, "", web);
        try {
            int code = c.getResponseCode();
            if (code == 200) {
                long size = c.getContentLengthLong();
                String accept = c.getHeaderField("Accept-Ranges");
                if (size == 0 || (size > 0 && (accept != null || !web)) || type(c).equals("text/html"))
                    return describe(c, size, "bytes".equalsIgnoreCase(accept));
            } else if (code != 405 && code < 500 && code != 403 && code != 400) throw status(code);
        } finally { c.disconnect(); }

        c = open(url, "GET", "0-0", "", web);
        try {
            int code = c.getResponseCode();
            if (code == 200) return describe(c, c.getContentLengthLong(), false);
            String range = c.getHeaderField("Content-Range");
            if (code == 416 && "bytes */0".equalsIgnoreCase(range)) return describe(c, 0, false);
            if (code != 206) throw status(code);
            if (range == null || !range.matches("(?i)bytes 0-0/[0-9]+"))
                throw new IOException("Invalid range metadata.");
            return describe(c, Long.parseLong(range.substring(10)), true);
        } finally { c.disconnect(); }
    }
}
