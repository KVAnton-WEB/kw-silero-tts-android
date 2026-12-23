package dev.kwtts.sharespeak;

import android.util.Log;

import java.io.ByteArrayInputStream;
import java.io.DataInputStream;
import java.io.EOFException;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import java.util.concurrent.BlockingQueue;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;

/** Локальный HTTP-приёмник WAV-чанков от Termux-воркера для системного TTS. */
final class TtsAudioReceiver {
    static final int SAMPLE_RATE = 48000;
    private static final String TAG = "TtsAudioReceiver";
    private static final int MAX_BODY = 32 * 1024 * 1024;

    static final class Item {
        enum Kind { ALIVE, AUDIO, DONE, ERROR }

        final Kind kind;
        final byte[] pcm;

        private Item(Kind kind, byte[] pcm) {
            this.kind = kind;
            this.pcm = pcm;
        }
    }

    private final String token;
    private final BlockingQueue<Item> queue = new LinkedBlockingQueue<>();
    private volatile boolean cancelled;
    private volatile ServerSocket server;
    private volatile Socket current;

    TtsAudioReceiver() {
        SecureRandom rnd = new SecureRandom();
        token = Long.toHexString(rnd.nextLong()) + Long.toHexString(rnd.nextLong());
    }

    synchronized String start() throws IOException {
        if (cancelled) throw new IOException("cancelled");
        ServerSocket ss = new ServerSocket();
        ss.setReuseAddress(true);
        ss.bind(new InetSocketAddress(InetAddress.getByName("127.0.0.1"), 0));
        server = ss;
        Thread t = new Thread(() -> acceptLoop(ss), "tts-audio-http");
        t.setDaemon(true);
        t.start();
        return "http://127.0.0.1:" + ss.getLocalPort() + "/audio?gen=1&token=" + token;
    }

    private void acceptLoop(ServerSocket ss) {
        while (!cancelled) {
            Socket s;
            try {
                s = ss.accept();
            } catch (IOException e) {
                break;
            }
            current = s;
            try {
                s.setSoTimeout(60000);
                handle(s);
            } catch (Exception e) {
                if (!cancelled) Log.w(TAG, "HTTP handler failed", e);
            } finally {
                current = null;
                try { s.close(); } catch (Exception ignored) {}
            }
        }
    }

    private void handle(Socket s) throws IOException {
        InputStream in = s.getInputStream();
        java.io.ByteArrayOutputStream head = new java.io.ByteArrayOutputStream();
        int b;
        int match = 0;
        while ((b = in.read()) != -1) {
            head.write(b);
            if (head.size() > 32768) break;
            if (b == '\r') {
                match = (match == 0 || match == 2) ? match + 1 : 1;
            } else if (b == '\n') {
                match = (match == 1 || match == 3) ? match + 1 : 0;
            } else {
                match = 0;
            }
            if (match == 4) break;
        }
        String header = head.toString("ISO-8859-1");
        String[] lines = header.split("\r\n");
        if (lines.length == 0) return;
        String[] reqParts = lines[0].split(" ");
        String method = reqParts.length > 0 ? reqParts[0] : "";
        String target = reqParts.length > 1 ? reqParts[1] : "";
        if (!"POST".equals(method) || !token.equals(param(target, "token"))) {
            respond(s, "400 Bad Request");
            return;
        }
        if (cancelled) {
            respond(s, "409 Conflict");
            return;
        }
        if (target.startsWith("/alive")) {
            queue.offer(new Item(Item.Kind.ALIVE, null));
            respond(s, "200 OK");
            return;
        }
        if (target.startsWith("/done")) {
            queue.offer(new Item(Item.Kind.DONE, null));
            respond(s, "200 OK");
            return;
        }
        if (target.startsWith("/error")) {
            queue.offer(new Item(Item.Kind.ERROR, null));
            respond(s, "200 OK");
            return;
        }
        if (!target.startsWith("/chunk?")) {
            respond(s, "404 Not Found");
            return;
        }
        long length = -1;
        for (String line : lines) {
            int c = line.indexOf(':');
            if (c > 0 && line.substring(0, c).trim().equalsIgnoreCase("Content-Length")) {
                try { length = Long.parseLong(line.substring(c + 1).trim()); }
                catch (NumberFormatException ignored) {}
            }
        }
        if (length <= 0 || length > MAX_BODY) {
            respond(s, "400 Bad Request");
            return;
        }
        byte[] body = new byte[(int) length];
        int off = 0;
        while (off < body.length) {
            int n = in.read(body, off, body.length - off);
            if (n < 0) break;
            off += n;
        }
        if (off != body.length) {
            respond(s, "400 Bad Request");
            return;
        }
        try {
            byte[] pcm = wavToPcm16(body);
            if (cancelled) {
                respond(s, "409 Conflict");
                return;
            }
            queue.offer(new Item(Item.Kind.AUDIO, pcm));
            respond(s, "200 OK");
        } catch (IOException e) {
            Log.w(TAG, "bad wav chunk", e);
            queue.offer(new Item(Item.Kind.ERROR, null));
            respond(s, "400 Bad Request");
        }
    }

    private static String param(String target, String name) {
        int q = target.indexOf('?');
        if (q < 0) return null;
        for (String kv : target.substring(q + 1).split("&")) {
            int eq = kv.indexOf('=');
            if (eq > 0 && kv.substring(0, eq).equals(name)) return kv.substring(eq + 1);
        }
        return null;
    }

    private static void respond(Socket s, String status) {
        try {
            OutputStream o = s.getOutputStream();
            o.write(("HTTP/1.1 " + status + "\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")
                    .getBytes(StandardCharsets.US_ASCII));
            o.flush();
        } catch (Exception ignored) {}
    }

    static byte[] wavToPcm16(byte[] wav) throws IOException {
        DataInputStream in = new DataInputStream(new ByteArrayInputStream(wav));
        byte[] header = new byte[12];
        in.readFully(header);
        if (header[0] != 'R' || header[1] != 'I' || header[2] != 'F' || header[3] != 'F'
                || header[8] != 'W' || header[9] != 'A' || header[10] != 'V' || header[11] != 'E') {
            throw new IOException("не WAV");
        }
        int format = -1, channels = -1, rate = -1, bits = -1;
        while (true) {
            byte[] id = new byte[4];
            in.readFully(id);
            long size = readUInt32LE(in);
            String chunk = new String(id, StandardCharsets.US_ASCII);
            if ("fmt ".equals(chunk)) {
                if (size < 16 || size > 1024) throw new IOException("битый fmt");
                byte[] fmt = new byte[(int) size];
                in.readFully(fmt);
                format = (fmt[0] & 0xff) | ((fmt[1] & 0xff) << 8);
                channels = (fmt[2] & 0xff) | ((fmt[3] & 0xff) << 8);
                rate = (fmt[4] & 0xff) | ((fmt[5] & 0xff) << 8)
                        | ((fmt[6] & 0xff) << 16) | ((fmt[7] & 0xff) << 24);
                bits = (fmt[14] & 0xff) | ((fmt[15] & 0xff) << 8);
                if ((size & 1) != 0) skipFully(in, 1);
            } else if ("data".equals(chunk)) {
                if (format != 1 || channels != 1 || rate != SAMPLE_RATE || bits != 16) {
                    throw new IOException("поддерживается только WAV PCM 48 кГц 16 бит mono");
                }
                if (size > MAX_BODY) throw new IOException("слишком большой WAV");
                byte[] pcm = new byte[(int) size];
                in.readFully(pcm);
                return pcm;
            } else {
                skipFully(in, size + (size & 1));
            }
        }
    }

    private static long readUInt32LE(DataInputStream in) throws IOException {
        byte[] b = new byte[4];
        in.readFully(b);
        return (b[0] & 0xffL) | ((b[1] & 0xffL) << 8)
                | ((b[2] & 0xffL) << 16) | ((b[3] & 0xffL) << 24);
    }

    private static void skipFully(DataInputStream in, long n) throws IOException {
        while (n > 0) {
            long skipped = in.skip(n);
            if (skipped <= 0) {
                if (in.read() < 0) throw new EOFException();
                skipped = 1;
            }
            n -= skipped;
        }
    }

    Item take(long timeoutMs) throws InterruptedException {
        return queue.poll(timeoutMs, TimeUnit.MILLISECONDS);
    }

    boolean isCancelled() {
        return cancelled;
    }

    void close() {
        synchronized (this) {
            if (cancelled) return;
            cancelled = true;
        }
        ServerSocket ss = server;
        if (ss != null) {
            try { ss.close(); } catch (Exception ignored) {}
        }
        Socket s = current;
        if (s != null) {
            try { s.close(); } catch (Exception ignored) {}
        }
    }
}
