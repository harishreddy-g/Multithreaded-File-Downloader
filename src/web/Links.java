package src.web;

import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.regex.*;
import javax.swing.text.*;
import javax.swing.text.html.*;
import javax.swing.text.html.parser.ParserDelegator;
import src.manager.Remote;
import static src.web.Json.fields;

final class Links {
    private Links() {}

    static URI resolve(String text) throws IOException {
        URI link = Remote.parse(text);
        String host = Remote.host(link);
        String path = link.getRawPath();
        if (host.equals("github.com") && path.matches("/[^/]+/[^/]+/blob/.+"))
            return Remote.parse("https://raw.githubusercontent.com" + path.replaceFirst("/blob/", "/"));
        if (host.equals("drive.google.com")) {
            Matcher m = Pattern.compile("^/file/d/([a-zA-Z0-9_-]+)(?:/.*)?$").matcher(path);
            if (m.matches()) return Remote.parse("https://drive.google.com/uc?export=download&id=" + m.group(1));
        }
        if ((host.equals("www.dropbox.com") || host.equals("dropbox.com")) &&
            (path.startsWith("/s/") || path.startsWith("/scl/fi/"))) {
            String query = link.getRawQuery();
            return Remote.parse("https://www.dropbox.com" + path + "?" +
                    (query == null ? "" : query.replaceAll("(^|&)dl=[01](&|$)", "$1") + "&") + "dl=1");
        }
        return link;
    }

    static String kind(String name, String type) {
        String ext = name.toLowerCase(Locale.ROOT);
        if (type.startsWith("video/") || ext.matches(".*\\.(mp4|mov|mkv|avi|webm|m4v|ogv|mpeg|mpg)")) return "video";
        if (type.startsWith("audio/") || ext.matches(".*\\.(mp3|wav|m4a|aac|flac|ogg|opus|aiff)")) return "audio";
        if (type.startsWith("image/") || ext.matches(".*\\.(png|jpg|jpeg|gif|bmp|webp|avif|svg|heic)")) return "image";
        return "file";
    }

    static Map<String,Object> analyze(String input) throws IOException {
        URI link = resolve(input);
        String video = YouTube.id(link);
        if (video != null) return YouTube.analyze(video);
        Remote.Info info = Remote.inspect(link, true);
        if (info.page()) {
            List<Map<String,Object>> list = links(info.url());
            if (list.isEmpty()) throw new IOException("No downloadable files found on this page. Paste a direct file link or use the site's export option.");
            return fields("kind","page","links",list,"host",Remote.host(info.url()));
        }
        return fields("name",info.name(),"type",info.type(),"kind",kind(info.name(),info.type()),
                "size",info.size(),"ranges",info.ranges(),"resume",info.ranges() && !info.validator().isEmpty());
    }

    // Read references only. No scripts, cookies, recursive crawling or automatic downloads.
    private static List<Map<String,Object>> links(URI page) throws IOException {
        HttpURLConnection c = Remote.open(page, "GET", null, "", true);
        Set<String> seen = new LinkedHashSet<>();
        List<Map<String,Object>> results = new ArrayList<>();
        try {
            if (c.getResponseCode() != 200) throw Remote.status(c.getResponseCode());
            String html;
            try (var stream = c.getInputStream()) {
                html = new String(stream.readNBytes(1_500_000), StandardCharsets.UTF_8);
            }
            new ParserDelegator().parse(new StringReader(html), new HTMLEditorKit.ParserCallback() {
                URI base = page;
                @Override public void handleStartTag(HTML.Tag tag, MutableAttributeSet a, int pos) { visit(tag,a); }
                @Override public void handleSimpleTag(HTML.Tag tag, MutableAttributeSet a, int pos) { visit(tag,a); }
                private void visit(HTML.Tag tag, MutableAttributeSet attrs) {
                    if (results.size() >= 80) return;
                    String t = tag.toString();
                    boolean anchor = tag == HTML.Tag.A || tag == HTML.Tag.BASE;
                    if (!anchor && !Set.of("audio","video","source","img").contains(t)) return;
                    Object attr = attrs.getAttribute(anchor ? HTML.Attribute.HREF : HTML.Attribute.SRC);
                    if (attr == null || attr.toString().isBlank() || attr.toString().startsWith("#")) return;
                    try {
                        URI link = Remote.parse(base.resolve(attr.toString().replace(" ", "%20")).toASCIIString());
                        if (tag == HTML.Tag.BASE) { base = link; return; }
                        String path = link.getPath();
                        String name = Remote.filename(path.substring(path.lastIndexOf('/') + 1));
                        String kind = kind(name, "");
                        if (anchor && !attrs.isDefined("download") && kind.equals("file") &&
                                !name.matches("(?i).*\\.(pdf|zip|rar|7z|tar|gz|bz2|xz|iso|dmg|exe|msi|apk|epub|txt|csv|docx?|xlsx?|pptx?|json|xml|bin|jar|odt|rtf|md)")) return;
                        if (seen.add(link.toString())) results.add(fields("url",link,"name",name,"kind",kind,"host",Remote.host(link)));
                    } catch (IllegalArgumentException | IOException ignored) {}
                }
            }, true);
            return results;
        } finally { c.disconnect(); }
    }
}
