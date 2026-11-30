package com.nautilus.pythonprobe;

import android.app.Instrumentation;
import android.content.Context;
import android.content.ContextWrapper;
import android.os.Bundle;
import java.io.DataInputStream;
import java.io.File;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.SocketTimeoutException;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.Map;

/** The probe never creates a model or a chargeable upstream connection. */
public final class StudyGatewayCheck {
    public static void run(Instrumentation test, Bundle report) throws Exception {
        String path = "/api/ai/conversations/probe/messages";
        Map<String,String> headers = new HashMap<>();
        check(!NativeGatewayServer.needsStudyTools("POST", path, headers));
        for (String header : new String[]{"x-nautilus-study-questions", "x-nautilus-study-charts"}) {
            headers.clear(); headers.put(header, "1");
            check(NativeGatewayServer.needsStudyTools("POST", path, headers));
            check(!NativeGatewayServer.needsStudyTools("POST", "/api/ai/runs/old/cancel", headers));
            check(!NativeGatewayServer.needsStudyTools("GET", path, headers));
        }
        Context sandbox = new ContextWrapper(test.getTargetContext()) {
            @Override public Context getApplicationContext() { return this; }
            @Override public File getFilesDir() { return new File(getBaseContext().getCacheDir(), "study-gateway-check"); }
        };
        NativeGatewayServer gateway = new NativeGatewayServer(sandbox);
        try (ServerSocket backend = new ServerSocket(0, 2, InetAddress.getByName("127.0.0.1"));
             Socket client = new Socket("127.0.0.1", gateway.port())) {
            String body = "{\"text\":\"one\"}";
            String request = "POST " + path + " HTTP/1.1\r\nHost: localhost\r\nTransfer-Encoding: chunked\r\n"
                    + "X-Nautilus-Study-Charts: 1\r\nConnection: close\r\n\r\n"
                    + Integer.toHexString(body.length()) + "\r\n" + body + "\r\n0\r\n\r\n";
            client.getOutputStream().write(request.getBytes(StandardCharsets.US_ASCII));
            client.getOutputStream().flush();
            client.setSoTimeout(250);
            try { client.getInputStream().read(); throw new IllegalStateException("cold send returned early"); }
            catch (SocketTimeoutException waiting) {}
            gateway.attachBackend(backend.getLocalPort());
            backend.setSoTimeout(2000);
            try (Socket forwarded = backend.accept()) {
                forwarded.setSoTimeout(2000);
                DataInputStream received = new DataInputStream(forwarded.getInputStream());
                check(received.readLine().equals("POST " + path + " HTTP/1.1"));
                boolean chunked = false, capable = false;
                String line;
                while (!(line = received.readLine()).isEmpty()) {
                    chunked |= line.equalsIgnoreCase("Transfer-Encoding: chunked");
                    capable |= line.equalsIgnoreCase("X-Nautilus-Study-Charts: 1");
                }
                check(chunked && capable && Integer.parseInt(received.readLine(), 16) == body.length());
                byte[] raw = new byte[body.length()]; received.readFully(raw);
                check(body.equals(new String(raw, StandardCharsets.US_ASCII)));
                check(received.readLine().isEmpty() && received.readLine().equals("0") && received.readLine().isEmpty());
                forwarded.getOutputStream().write("HTTP/1.1 201 Created\r\nContent-Length: 0\r\n\r\n".getBytes(StandardCharsets.US_ASCII));
            }
            client.setSoTimeout(2000);
            check(new DataInputStream(client.getInputStream()).readLine().startsWith("HTTP/1.1 201"));
            backend.setSoTimeout(250);
            try (Socket duplicate = backend.accept()) { throw new IllegalStateException("duplicate request"); }
            catch (SocketTimeoutException single) {}
            report.putString("gateway", "capability-bearing cold send forwarded once with original chunks and headers");
        } finally { gateway.close(); }
    }

    private static void check(boolean valid) {
        if (!valid) throw new IllegalStateException("gateway contract failed");
    }
}
