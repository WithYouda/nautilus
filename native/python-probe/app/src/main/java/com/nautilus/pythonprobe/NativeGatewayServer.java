package com.nautilus.pythonprobe;

import android.content.Context;
import android.content.res.AssetManager;
import android.os.SystemClock;
import java.io.BufferedInputStream;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

/**
 * Single-origin loopback HTTP/1.1 gateway for Android Route B.
 *
 * Binds 127.0.0.1:<saved_port> in <5ms, serves static React assets directly from
 * APK AssetManager (zero disk copy), handles fast-path /api/* requests via
 * NativeFastApi while Python boots asynchronously, and transparently proxies
 * HTTP/SSE/WebSocket traffic to Python's internal ephemeral port once attached.
 */
final class NativeGatewayServer {
    private static final int MAX_HEADER_BYTES = 64 * 1024;
    private static final int MAX_NATIVE_BODY_BYTES = 2 * 1024 * 1024;

    private final Context context;
    private final AssetManager assets;
    private final NativeFastApi fastApi;
    private final ServerSocket server;
    private final int port;
    private final String origin;
    private final ExecutorService workers = Executors.newCachedThreadPool(r -> {
        Thread t = new Thread(r, "nautilus-gateway");
        t.setDaemon(true);
        return t;
    });

    private volatile boolean stopped;
    private volatile int backendPort;
    private volatile CountDownLatch backendReady = new CountDownLatch(1);
    private volatile String backendFailure;

    NativeGatewayServer(Context context) throws IOException {
        this.context = context.getApplicationContext();
        this.assets = this.context.getAssets();
        this.fastApi = new NativeFastApi(this.context);
        long started = SystemClock.elapsedRealtime();

        File portFile = locatePortFile(this.context);
        int savedPort = readSavedPort(portFile);
        InetAddress loopback4 = InetAddress.getByAddress(new byte[]{127, 0, 0, 1});
        ServerSocket bound;
        try {
            bound = new ServerSocket(savedPort, 64, loopback4);
        } catch (IOException inUse) {
            bound = new ServerSocket(0, 64, loopback4);
        }
        this.server = bound;
        this.port = bound.getLocalPort();
        this.origin = "http://127.0.0.1:" + this.port;
        writeSavedPort(portFile, this.port);
        LocalRuntimeService.recordHostTime("gateway-ready", SystemClock.elapsedRealtime() - started);
        workers.execute(this::acceptLoop);
    }

    String origin() { return origin; }
    int port() { return port; }
    boolean isRunning() { return !stopped && !server.isClosed(); }
    boolean hasBackendFailure() { return backendFailure != null; }
    int backendPort() { return backendPort; }

    synchronized void prepareRetry() {
        if (backendFailure != null) {
            backendFailure = null;
            if (backendPort <= 0) backendReady = new CountDownLatch(1);
        }
    }

    boolean isBackendAttached() { return backendPort > 0; }

    synchronized void attachBackend(int internalPort) {
        this.backendFailure = null;
        this.backendPort = internalPort;
        this.backendReady.countDown();
    }

    synchronized void detachBackend() {
        this.backendPort = 0;
        this.backendFailure = null;
        this.backendReady = new CountDownLatch(1);
    }

    synchronized void markBackendFailed(String message) {
        this.backendFailure = message;
        this.backendReady.countDown();
    }

    void close() {
        stopped = true;
        backendReady.countDown();
        try { server.close(); } catch (IOException ignored) {}
        workers.shutdownNow();
    }

    private void acceptLoop() {
        while (!stopped) {
            try {
                Socket client = server.accept();
                client.setTcpNoDelay(true);
                workers.execute(() -> handleClient(client));
            } catch (IOException e) {
                if (!stopped) android.util.Log.w("NautilusGateway", "accept error: " + e.getMessage());
            }
        }
    }

    private static final class RawRequest {
        String method;
        String target;
        String path;
        String query;
        String httpVersion;
        List<String[]> rawHeaders = new ArrayList<>();
        Map<String, String> headers = new LinkedHashMap<>();
        boolean isWebSocket;
        long contentLength = -1;
        boolean chunked;
    }

    // These clients need the Python model tool journal even if a cold native chat can accept plain text.
    static boolean needsStudyTools(String method, String path, Map<String, String> headers) {
        return "POST".equals(method) && path.startsWith("/api/ai/conversations/") && path.endsWith("/messages")
                && ("1".equals(headers.get("x-nautilus-study-questions")) || "1".equals(headers.get("x-nautilus-study-charts")));
    }

    private void handleClient(Socket client) {
        try (Socket sock = client) {
            sock.setSoTimeout(30000);
            BufferedInputStream in = new BufferedInputStream(sock.getInputStream(), 16384);
            OutputStream out = sock.getOutputStream();

            RawRequest req = parseRequestHeaders(in);
            if (req == null) return;

            // 1. Static web UI from APK assets (never needs Python!)
            if (("GET".equals(req.method) || "HEAD".equals(req.method))
                    && !req.path.equals("/api") && !req.path.startsWith("/api/")) {
                serveStaticAsset(req, out);
                return;
            }

            // 2. Active native fast-run stream / cancel / uncommitted detail
            if (NativeFastApi.ownsFastRunRoute(req.method, req.path)) {
                byte[] body = readBodyLimited(in, req, MAX_NATIVE_BODY_BYTES);
                NativeFastApi.ApiResponse res = fastApi.handle(req.method, req.path, req.query, req.headers, body);
                if (res != null) {
                    writeApiResponse(req.method, res, out, sock);
                    return;
                }
            }

            // 3. If Python is already attached, proxy directly with zero extra buffering
            int pyPort = backendPort;
            if (pyPort > 0) {
                proxyToBackend(pyPort, req, in, out, sock);
                return;
            }

            // 4. Before Python attaches: try NativeFastApi first (for non-huge, non-WS requests)
            byte[] bufferedBody = null;
            if (!req.isWebSocket && req.contentLength <= MAX_NATIVE_BODY_BYTES && !needsStudyTools(req.method, req.path, req.headers)) {
                bufferedBody = readBodyLimited(in, req, MAX_NATIVE_BODY_BYTES);
                NativeFastApi.ApiResponse res = fastApi.handle(req.method, req.path, req.query, req.headers, bufferedBody);
                if (res != null) {
                    writeApiResponse(req.method, res, out, sock);
                    return;
                }
            }

            // 5. Unhandled route before Python is ready -> wait cleanly for Python and proxy!
            CountDownLatch latch = backendReady;
            boolean awaited;
            try { awaited = latch.await(60, TimeUnit.SECONDS); }
            catch (InterruptedException e) { return; }
            pyPort = backendPort;
            if (!awaited || pyPort <= 0) {
                String detail = backendFailure != null ? backendFailure : "本机服务仍在启动，请稍后重试。";
                writeApiResponse(req.method, NativeFastApi.ApiResponse.error(503, detail), out, sock);
                return;
            }
            if (bufferedBody != null) {
                proxyBufferedToBackend(pyPort, req, bufferedBody, out, sock);
            } else {
                proxyToBackend(pyPort, req, in, out, sock);
            }
        } catch (Throwable ignored) {
            // Client closed connection or aborted request.
        }
    }

    private RawRequest parseRequestHeaders(BufferedInputStream in) throws IOException {
        String requestLine = readLine(in);
        if (requestLine == null || requestLine.isEmpty()) return null;
        String[] parts = requestLine.split(" ");
        if (parts.length < 2) return null;
        RawRequest req = new RawRequest();
        req.method = parts[0].toUpperCase(Locale.ROOT);
        req.target = parts[1];
        req.httpVersion = parts.length >= 3 ? parts[2] : "HTTP/1.1";
        int q = req.target.indexOf('?');
        req.path = q >= 0 ? req.target.substring(0, q) : req.target;
        req.query = q >= 0 ? req.target.substring(q + 1) : "";

        int total = requestLine.length();
        String line;
        while ((line = readLine(in)) != null && !line.isEmpty()) {
            total += line.length() + 2;
            if (total > MAX_HEADER_BYTES) throw new IOException("Headers too large");
            int colon = line.indexOf(':');
            if (colon <= 0) continue;
            String name = line.substring(0, colon).trim();
            String value = line.substring(colon + 1).trim();
            req.rawHeaders.add(new String[]{name, value});
            String lower = name.toLowerCase(Locale.ROOT);
            if (req.headers.containsKey(lower)) {
                String sep = "cookie".equals(lower) ? "; " : ", ";
                req.headers.put(lower, req.headers.get(lower) + sep + value);
            } else {
                req.headers.put(lower, value);
            }
        }
        String upgrade = req.headers.get("upgrade");
        req.isWebSocket = upgrade != null && "websocket".equalsIgnoreCase(upgrade.trim());
        String cl = req.headers.get("content-length");
        if (cl != null) {
            try { req.contentLength = Long.parseLong(cl.trim()); } catch (NumberFormatException ignored) {}
        }
        String te = req.headers.get("transfer-encoding");
        req.chunked = te != null && te.toLowerCase(Locale.ROOT).contains("chunked");
        return req;
    }

    private void serveStaticAsset(RawRequest req, OutputStream out) throws IOException {
        String path = req.path;
        if (path == null || path.isEmpty() || "/".equals(path)) path = "/index.html";
        if (path.contains("..") || path.contains("\\")) {
            writeSimpleResponse(400, "Bad Request", "text/plain", new byte[0], null, out, "HEAD".equals(req.method));
            return;
        }
        String assetPath = "web" + path;
        byte[] bytes = readAssetBytes(assetPath);
        boolean isHtml = path.endsWith(".html");
        if (bytes == null && !path.contains(".")) {
            // SPA client-side route fallback
            bytes = readAssetBytes("web/index.html");
            path = "/index.html";
            isHtml = true;
        }
        if (bytes == null) {
            writeSimpleResponse(404, "Not Found", "text/plain", "Not Found".getBytes(StandardCharsets.UTF_8), null, out, "HEAD".equals(req.method));
            return;
        }
        if (isHtml && "/index.html".equals(path) && backendPort == 0 && !"HEAD".equals(req.method)) {
            bytes = injectColdBootPayload(bytes, req.headers);
        }
        String mime = mimeType(path);
        Map<String, String> extra = new LinkedHashMap<>();
        if (isHtml) {
            extra.put("Cache-Control", "no-store");
            extra.put("Content-Security-Policy", "frame-src 'self'; object-src 'none'; frame-ancestors 'none'");
        } else if (path.startsWith("/assets/")) {
            extra.put("Cache-Control", "public, max-age=31536000, immutable");
        } else {
            extra.put("Cache-Control", "no-cache");
        }
        writeSimpleResponse(200, "OK", mime, bytes, extra, out, "HEAD".equals(req.method));
    }

    private byte[] injectColdBootPayload(byte[] htmlBytes, Map<String, String> headers) {
        try {
            String bootJson = fastApi.buildBootPayload(headers);
            if (bootJson == null || bootJson.isEmpty()) return htmlBytes;
            String safeJson = bootJson
                .replace("</", "<\\/")
                .replace("<!--", "<\\!--")
                .replace("\u2028", "\\u2028")
                .replace("\u2029", "\\u2029");
            String html = new String(htmlBytes, StandardCharsets.UTF_8);
            int idx = html.indexOf("</head>");
            if (idx < 0) return htmlBytes;
            String injected = html.substring(0, idx)
                + "<script>window.__NAUTILUS_BOOT__=" + safeJson + ";</script>"
                + html.substring(idx);
            return injected.getBytes(StandardCharsets.UTF_8);
        } catch (Throwable ignored) {
            return htmlBytes;
        }
    }

    private byte[] readAssetBytes(String assetPath) {
        try (InputStream is = assets.open(assetPath)) {
            ByteArrayOutputStream bos = new ByteArrayOutputStream();
            byte[] buf = new byte[16384];
            int n;
            while ((n = is.read(buf)) != -1) bos.write(buf, 0, n);
            return bos.toByteArray();
        } catch (IOException e) {
            return null;
        }
    }

    private void writeApiResponse(String method, NativeFastApi.ApiResponse res, OutputStream out, Socket sock) throws IOException {
        if (res.sse != null) {
            sock.setSoTimeout(0);
            StringBuilder sb = new StringBuilder();
            sb.append("HTTP/1.1 200 OK\r\n");
            sb.append("Content-Type: ").append(res.contentType).append("\r\n");
            for (Map.Entry<String, String> h : res.headers.entrySet()) {
                sb.append(h.getKey()).append(": ").append(h.getValue()).append("\r\n");
            }
            sb.append("\r\n");
            out.write(sb.toString().getBytes(StandardCharsets.US_ASCII));
            out.flush();
            res.sse.stream(out);
            return;
        }
        byte[] body = res.body == null ? new byte[0] : res.body;
        writeSimpleResponse(res.status, reasonPhrase(res.status), res.contentType, body, res.headers, out, "HEAD".equals(method));
    }

    private void writeSimpleResponse(int status, String reason, String contentType, byte[] body,
                                     Map<String, String> extraHeaders, OutputStream out, boolean headOnly) throws IOException {
        StringBuilder sb = new StringBuilder();
        sb.append("HTTP/1.1 ").append(status).append(' ').append(reason).append("\r\n");
        sb.append("Content-Type: ").append(contentType).append("\r\n");
        sb.append("Content-Length: ").append(body.length).append("\r\n");
        sb.append("Connection: close\r\n");
        if (extraHeaders != null) {
            for (Map.Entry<String, String> h : extraHeaders.entrySet()) {
                if (!"connection".equalsIgnoreCase(h.getKey()) && !"content-length".equalsIgnoreCase(h.getKey())) {
                    sb.append(h.getKey()).append(": ").append(h.getValue()).append("\r\n");
                }
            }
        }
        sb.append("\r\n");
        out.write(sb.toString().getBytes(StandardCharsets.US_ASCII));
        if (!headOnly && body.length > 0) out.write(body);
        out.flush();
    }

    private void proxyBufferedToBackend(int pyPort, RawRequest req, byte[] body, OutputStream clientOut, Socket clientSock) throws IOException {
        try (Socket backend = new Socket("127.0.0.1", pyPort)) {
            backend.setTcpNoDelay(true);
            clientSock.setSoTimeout(0);
            OutputStream backOut = backend.getOutputStream();
            StringBuilder hdr = new StringBuilder();
            hdr.append(req.method).append(' ').append(req.target).append(" HTTP/1.1\r\n");
            for (String[] h : req.rawHeaders) {
                String low = h[0].toLowerCase(Locale.ROOT);
                if ("connection".equals(low) || "content-length".equals(low) || "transfer-encoding".equals(low)) continue;
                hdr.append(h[0]).append(": ").append(h[1]).append("\r\n");
            }
            hdr.append("Content-Length: ").append(body.length).append("\r\n");
            hdr.append("Connection: close\r\n\r\n");
            backOut.write(hdr.toString().getBytes(StandardCharsets.US_ASCII));
            if (body.length > 0) backOut.write(body);
            backOut.flush();
            pumpWithFlush(backend.getInputStream(), clientOut);
        }
    }

    private void proxyToBackend(int pyPort, RawRequest req, InputStream clientIn, OutputStream clientOut, Socket clientSock) throws IOException {
        try (Socket backend = new Socket("127.0.0.1", pyPort)) {
            backend.setTcpNoDelay(true);
            clientSock.setSoTimeout(0);
            OutputStream backOut = backend.getOutputStream();
            StringBuilder hdr = new StringBuilder();
            hdr.append(req.method).append(' ').append(req.target).append(" HTTP/1.1\r\n");
            for (String[] h : req.rawHeaders) {
                String low = h[0].toLowerCase(Locale.ROOT);
                if (!req.isWebSocket && "connection".equals(low)) continue;
                hdr.append(h[0]).append(": ").append(h[1]).append("\r\n");
            }
            if (!req.isWebSocket) hdr.append("Connection: close\r\n");
            hdr.append("\r\n");
            backOut.write(hdr.toString().getBytes(StandardCharsets.US_ASCII));
            backOut.flush();

            if (req.isWebSocket) {
                Thread up = new Thread(() -> {
                    try { pumpWithFlush(clientIn, backOut); } catch (IOException ignored) {}
                    try { backend.shutdownOutput(); } catch (IOException ignored) {}
                }, "nautilus-ws-up");
                up.setDaemon(true);
                up.start();
                pumpWithFlush(backend.getInputStream(), clientOut);
                try { clientSock.shutdownOutput(); } catch (IOException ignored) {}
                try { up.join(1000); } catch (InterruptedException ignored) {}
                return;
            }

            if (req.chunked) {
                forwardChunkedBody(clientIn, backOut);
            } else if (req.contentLength > 0) {
                copyExact(clientIn, backOut, req.contentLength);
            }
            backOut.flush();
            pumpWithFlush(backend.getInputStream(), clientOut);
        }
    }

    private static void pumpWithFlush(InputStream in, OutputStream out) throws IOException {
        byte[] buf = new byte[8192];
        int n;
        while ((n = in.read(buf)) != -1) {
            out.write(buf, 0, n);
            out.flush();
        }
    }

    private static void copyExact(InputStream in, OutputStream out, long count) throws IOException {
        byte[] buf = new byte[16384];
        long remaining = count;
        while (remaining > 0) {
            int n = in.read(buf, 0, (int) Math.min(buf.length, remaining));
            if (n < 0) break;
            out.write(buf, 0, n);
            remaining -= n;
        }
    }

    private static void forwardChunkedBody(InputStream in, OutputStream out) throws IOException {
        while (true) {
            String sizeLine = readLine(in);
            if (sizeLine == null) break;
            out.write((sizeLine + "\r\n").getBytes(StandardCharsets.US_ASCII));
            int semi = sizeLine.indexOf(';');
            String hex = (semi >= 0 ? sizeLine.substring(0, semi) : sizeLine).trim();
            long size = hex.isEmpty() ? 0 : Long.parseLong(hex, 16);
            if (size == 0) {
                String trailer;
                while ((trailer = readLine(in)) != null) {
                    out.write((trailer + "\r\n").getBytes(StandardCharsets.US_ASCII));
                    if (trailer.isEmpty()) break;
                }
                break;
            }
            copyExact(in, out, size);
            String crlf = readLine(in);
            out.write("\r\n".getBytes(StandardCharsets.US_ASCII));
            if (crlf == null) break;
        }
    }

    private static byte[] readBodyLimited(InputStream in, RawRequest req, int limit) throws IOException {
        if (req.chunked) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            while (true) {
                String sizeLine = readLine(in);
                if (sizeLine == null) break;
                int semi = sizeLine.indexOf(';');
                String hex = (semi >= 0 ? sizeLine.substring(0, semi) : sizeLine).trim();
                int size = hex.isEmpty() ? 0 : Integer.parseInt(hex, 16);
                if (size == 0) {
                    String t;
                    while ((t = readLine(in)) != null && !t.isEmpty()) {}
                    break;
                }
                if (out.size() + size > limit) throw new IOException("Body too large");
                byte[] chunk = new byte[size];
                int off = 0;
                while (off < size) {
                    int n = in.read(chunk, off, size - off);
                    if (n < 0) break;
                    off += n;
                }
                out.write(chunk, 0, off);
                readLine(in);
            }
            return out.toByteArray();
        }
        if (req.contentLength <= 0) return new byte[0];
        if (req.contentLength > limit) throw new IOException("Body too large");
        int len = (int) req.contentLength;
        byte[] buf = new byte[len];
        int off = 0;
        while (off < len) {
            int n = in.read(buf, off, len - off);
            if (n < 0) break;
            off += n;
        }
        return off == len ? buf : java.util.Arrays.copyOf(buf, off);
    }

    private static String readLine(InputStream in) throws IOException {
        ByteArrayOutputStream line = new ByteArrayOutputStream(128);
        int b;
        boolean sawAny = false;
        while ((b = in.read()) != -1) {
            sawAny = true;
            if (b == '\n') break;
            if (b != '\r') line.write(b);
            if (line.size() > 16384) throw new IOException("Line too long");
        }
        if (!sawAny) return null;
        return new String(line.toByteArray(), StandardCharsets.ISO_8859_1);
    }

    private static File locatePortFile(Context context) {
        return new File(new File(context.getFilesDir(), "business-workspace"), "runtime/local-port");
    }

    private static int readSavedPort(File portFile) {
        try {
            if (portFile.isFile()) {
                int p = Integer.parseInt(new String(Files.readAllBytes(portFile.toPath()), StandardCharsets.UTF_8).trim());
                if (p >= 1024 && p <= 65535) return p;
            }
        } catch (Throwable ignored) {}
        return 0;
    }

    private static void writeSavedPort(File portFile, int port) {
        try {
            File parent = portFile.getParentFile();
            if (parent != null) Files.createDirectories(parent.toPath());
            Files.write(portFile.toPath(), Integer.toString(port).getBytes(StandardCharsets.UTF_8));
        } catch (Throwable ignored) {}
    }

    private static String mimeType(String path) {
        String low = path.toLowerCase(Locale.ROOT);
        if (low.endsWith(".html")) return "text/html; charset=utf-8";
        if (low.endsWith(".js") || low.endsWith(".mjs")) return "application/javascript; charset=utf-8";
        if (low.endsWith(".css")) return "text/css; charset=utf-8";
        if (low.endsWith(".svg")) return "image/svg+xml";
        if (low.endsWith(".png")) return "image/png";
        if (low.endsWith(".webp")) return "image/webp";
        if (low.endsWith(".jpg") || low.endsWith(".jpeg")) return "image/jpeg";
        if (low.endsWith(".woff2")) return "font/woff2";
        if (low.endsWith(".woff")) return "font/woff";
        if (low.endsWith(".ttf")) return "font/ttf";
        if (low.endsWith(".json")) return "application/json; charset=utf-8";
        if (low.endsWith(".wasm")) return "application/wasm";
        return "application/octet-stream";
    }

    private static String reasonPhrase(int status) {
        switch (status) {
            case 200: return "OK";
            case 201: return "Created";
            case 202: return "Accepted";
            case 204: return "No Content";
            case 400: return "Bad Request";
            case 401: return "Unauthorized";
            case 403: return "Forbidden";
            case 404: return "Not Found";
            case 409: return "Conflict";
            case 422: return "Unprocessable Entity";
            case 503: return "Service Unavailable";
            default: return "OK";
        }
    }
}
