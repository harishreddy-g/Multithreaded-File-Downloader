package src.web;

import com.sun.net.httpserver.*;
import java.io.*;
import java.net.*;
import java.nio.channels.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;
import java.util.concurrent.*;
import static src.web.Json.fields;

public final class Server {
    private final Map<String,Job> jobs = new ConcurrentHashMap<>();
    private final ExecutorService downloads = Executors.newFixedThreadPool(3);
    private final String secret = UUID.randomUUID().toString();
    private final Path root;
    private final boolean local;
    private final FileChannel lockFile;
    private final FileLock lock;
    private final HttpServer server;
    private final String address;

    public Server() throws IOException {
        root = Files.createDirectories(Path.of(System.getProperty("unifetch.home",".unifetch")).toAbsolutePath());
        lockFile = FileChannel.open(root.resolve(".lock"), StandardOpenOption.WRITE,StandardOpenOption.CREATE);
        lock = lockFile.tryLock();
        if (lock == null) throw new IOException("UniFetch is already using this library.");
        InetAddress ip = InetAddress.getByName(System.getProperty("unifetch.bind","127.0.0.1"));
        local = ip.isLoopbackAddress();
        if (!(ip instanceof Inet4Address) || (!local && !ip.isSiteLocalAddress()))
            throw new IOException("Use a loopback or private IPv4 address.");
        server = HttpServer.create(new InetSocketAddress(ip,Integer.getInteger("unifetch.port",8765)),32);
        address = ip.getHostAddress()+":"+server.getAddress().getPort();
        try (var folders = Files.list(root)) {
            for (Path dir : folders.filter(p -> Files.isDirectory(p,LinkOption.NOFOLLOW_LINKS)).toList()) {
                if (!dir.getFileName().toString().matches("[0-9a-f-]{36}")) continue;
                try {
                    if (!Files.isRegularFile(dir.resolve("job.properties"))) continue;
                    Job job = Job.restore(dir);
                    jobs.put(job.id, job);
                } catch (Exception e) { System.err.println("Skipped job " + dir.getFileName() + ": " + e.getMessage()); }
            }
        }
        server.setExecutor(Executors.newFixedThreadPool(16));
        server.createContext("/",this::handle);
    }

    public String start() {
        server.start();
        jobs.values().forEach(job -> job.restart(downloads));
        Runtime.getRuntime().addShutdownHook(new Thread(() -> {
            server.stop(0);
            downloads.shutdownNow();
            YouTube.shutdown();
            try { lock.release(); lockFile.close(); } catch (IOException ignored) {}
        }));
        return "http://" + address + "/" + (local ? "" : "#"+secret);
    }

    private void handle(HttpExchange x) {
        try (x) {
            Headers res = x.getResponseHeaders();
            Headers req = x.getRequestHeaders();
            res.set("X-Content-Type-Options","nosniff");
            res.set("Referrer-Policy","no-referrer");
            res.set("Cache-Control","no-store");
            res.set("Content-Security-Policy","default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'self'");
            String host = req.getFirst("Host"), origin = req.getFirst("Origin");
            if (!(address.equals(host) || (local && ("localhost:" + server.getAddress().getPort()).equals(host))) ||
                    (origin != null && !origin.equals("http://"+host))) {
                json(x,403,fields("error","Unrecognized origin.")); return;
            }
            String path = x.getRequestURI().getPath();
            String method = x.getRequestMethod();
            if (method.equals("GET") && List.of("/","/app.js","/library.mjs","/style.css","/icons.svg","/mark.svg").contains(path)) {
                asset(x,path.equals("/") ? "/index.html" : path); return;
            }
            if (method.equals("GET") && path.startsWith("/file/")) {
                String cookies = req.getFirst("Cookie");
                if (cookies == null || !Arrays.asList(cookies.split(";\\s*")).contains("uf="+secret)) {
                    json(x,403,fields("error","Reload UniFetch and try again.")); return;
                }
                Job job = jobs.get(path.substring(6));
                if (job == null || !job.finished()) { json(x,404,fields("error","File unavailable.")); return; }
                if (!job.available()) { json(x,409,fields("error","Check file recovery before saving.")); return; }
                String encoded = URLEncoder.encode(job.displayName(), StandardCharsets.UTF_8).replace("+","%20");
                res.set("Content-Disposition","attachment; filename*=UTF-8''"+encoded);
                res.set("Content-Type","application/octet-stream");
                Path file = job.file();
                try (InputStream in = Files.newInputStream(file, LinkOption.NOFOLLOW_LINKS)) {
                    long length = Files.size(file);
                    x.sendResponseHeaders(200,length == 0 ? -1 : length);
                    in.transferTo(x.getResponseBody());
                }
                return;
            }
            if (!method.equals("POST") || !path.startsWith("/api/")) {
                json(x,404,fields("error","Not found.")); return;
            }
            if (!(local ? "local" : secret).equals(req.getFirst("X-UniFetch"))) {
                json(x,403,fields("error","Open the complete access link shown on your UniFetch host.")); return;
            }
            if (path.equals("/api/shutdown") && local) {
                json(x,200,fields("ok",true));
                x.getResponseBody().close();
                new Thread(() -> System.exit(0), "UniFetch-stop").start();
                return;
            }
            try {
                Object response = api(x,path);
                if (path.equals("/api/status")) res.set("Set-Cookie","uf="+secret+"; Path=/file/; HttpOnly; SameSite=Strict");
                json(x,200,response);
            } catch (IllegalArgumentException | IOException e) {
                String error = e instanceof UnknownHostException ? "Host not found. Check the address and connection." : e.getMessage();
                json(x,400,fields("error",error == null ? "Unable to process the request." : error));
            }
        } catch (IOException e) {
            // A tab can close while receiving a response. This doesn't cancel the job.
        }
    }

    private Object api(HttpExchange x, String path) throws IOException {
        if (path.equals("/api/status")) {
            List<Map<String,Object>> list = jobs.values().stream().map(Job::view)
                    .sorted(Comparator.comparingLong((Map<String,Object> j) -> (long)j.get("created")).reversed()).toList();
            var categories = Arrays.stream(Category.values()).map(c -> fields("id",c.key(),"label",c.folder)).toList();
            return fields("jobs",list,"categories",categories,"libraryRoot",Objects.toString(root.getFileName(),""),
                    "media",Media.available(),
                    "youtube",YouTube.available(),"local",local,"limit",Job.LIMIT);
        }
        boolean upload = path.equals("/api/import");
        Map<String,String> params = new HashMap<>();
        String input;
        if (upload) input = x.getRequestURI().getRawQuery();
        else {
            byte[] raw = x.getRequestBody().readNBytes(65537);
            if (raw.length > 65536) throw new IOException("Link too long.");
            input = new String(raw, StandardCharsets.UTF_8);
        }
        if (input != null) for (String item : input.split("&")) {
            String[] kv = item.split("=",2);
            if (kv.length == 2) params.put(URLDecoder.decode(kv[0],StandardCharsets.UTF_8),URLDecoder.decode(kv[1],StandardCharsets.UTF_8));
        }
        if (path.equals("/api/analyze")) return Links.analyze(params.getOrDefault("url",""));
        if (path.equals("/api/recovery") || path.equals("/api/action")) {
            Job job = jobs.get(params.getOrDefault("id",""));
            if (job == null) throw new IOException("Job no longer available.");
            if (path.equals("/api/recovery")) {
                job.recover(params,downloads);
                return fields("ok",true);
            }
            String action = params.getOrDefault("action","");
            job.action(action,downloads);
            if (action.equals("remove")) jobs.remove(job.id);
            return fields("ok",true);
        }
        if (!upload && !path.equals("/api/start")) throw new IOException("Unknown endpoint.");
        if (jobs.size() >= 200) throw new IOException("Library full. Remove old jobs before adding more.");
        Path dir = Files.createDirectory(root.resolve(UUID.randomUUID().toString()));
        try {
            Job job = Job.create(dir,params,upload,x.getRequestHeaders().getFirst("Content-Type"));
            if (upload) {
                long size = Long.parseLong(x.getRequestHeaders().getFirst("Content-Length"));
                if (size < 1 || size > Job.LIMIT) throw new IOException("Empty upload or file exceeds the host limit.");
                if (Files.copy(x.getRequestBody(),job.input()) != size) throw new IOException("Incomplete upload.");
            }
            job.action("resume",downloads);
            jobs.put(job.id, job);
            return fields("id",job.id);
        } catch (Exception e) {
            Job.discard(dir);
            throw e;
        }
    }

    private void asset(HttpExchange x, String path) throws IOException {
        String mime = path.endsWith(".css") ? "text/css" : (path.endsWith(".js") || path.endsWith(".mjs")) ? "text/javascript" :
                path.endsWith(".svg") ? "image/svg+xml" : "text/html";
        try (InputStream in = Server.class.getResourceAsStream("/web" + path)) {
            if (in == null) { x.sendResponseHeaders(404,-1); return; }
            byte[] bytes = in.readAllBytes();
            x.getResponseHeaders().set("Content-Type",mime+"; charset=utf-8");
            x.sendResponseHeaders(200,bytes.length);
            x.getResponseBody().write(bytes);
        }
    }

    private void json(HttpExchange x, int status, Object payload) throws IOException {
        byte[] bytes = Json.encode(payload).getBytes(StandardCharsets.UTF_8);
        x.getResponseHeaders().set("Content-Type","application/json; charset=utf-8");
        x.sendResponseHeaders(status,bytes.length);
        x.getResponseBody().write(bytes);
    }
}
