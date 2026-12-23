package dev.kwtts.sharespeak;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.drawable.Icon;
import android.media.AudioAttributes;
import android.media.MediaMetadata;
import android.media.MediaPlayer;
import android.media.PlaybackParams;
import android.media.session.MediaSession;
import android.media.session.PlaybackState;
import android.os.Bundle;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;
import android.os.SystemClock;
import android.util.Log;
import android.widget.Toast;

import java.io.BufferedInputStream;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Date;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.TreeMap;
import java.util.concurrent.Semaphore;

public class SpeakService extends Service {
    public static final String ACTION_START = "dev.kwtts.sharespeak.START";
    public static final String ACTION_TOGGLE = "dev.kwtts.sharespeak.TOGGLE";
    public static final String ACTION_STOP = "dev.kwtts.sharespeak.STOP";
    public static final String ACTION_RESTART = "dev.kwtts.sharespeak.RESTART";
    public static final String ACTION_SAVE = "dev.kwtts.sharespeak.SAVE";
    public static final String EXTRA_TEXT = "text";

    private static final String TAG = "SpeakService";
    private static final int PORT = 38471;
    private static final int NOTIF_ID = 4250;
    private static final String CHANNEL = "speak_playback";
    static final String PREFS = "tts_prefs";
    static final String PREF_VOICE = "voice";
    static final String PREF_SPEED = "speed";
    static final String DEFAULT_VOICE = "xenia";
    static final float DEFAULT_SPEED = 1.0f;
    static final String[] VOICES = {"aidar", "baya", "kseniya", "xenia", "eugene"};
    static final String[] SPEED_LABELS = {"0.75×", "1.0×", "1.25×", "1.5×"};
    static final float[] SPEEDS = {0.75f, 1.0f, 1.25f, 1.5f};
    private static final int REQ_TOGGLE = 1;
    private static final int REQ_STOP = 2;
    private static final int REQ_RESTART = 3;
    private static final int REQ_SAVE = 4;
    private static final String CUSTOM_RESTART = "restart";
    private static final String CUSTOM_SAVE = "save";
    private static final String CUSTOM_STOP = "stop";
    private static final long MAX_CHUNK = 32L * 1024 * 1024;
    private static final Set<File> ACTIVE_SAVES =
            Collections.synchronizedSet(new HashSet<File>());

    private final Handler main = new Handler(Looper.getMainLooper());
    private NotificationManager nm;
    private MediaPlayer player;
    private MediaSession session;
    private ServerSocket server;
    private int port = PORT;
    private volatile boolean serverRunning = true;
    private volatile int generation = 0;
    private volatile String token = "";
    private volatile int serverContactGen = -1;
    private volatile int readyGen = -1;
    private volatile long lastContactMs = 0;
    private PowerManager.WakeLock wakeLock;
    private final Semaphore clientSlots = new Semaphore(4);
    private String currentText = "";
    private String snippetText = "";
    private boolean foreground = false;
    private boolean saving = false;
    private boolean stopPending = false;
    private volatile File chunkDir;
    private File savingDir;
    private final TreeMap<Integer, File> chunks = new TreeMap<>();
    private int nextPlaySeq = 0;
    private boolean synthesisDone = false;
    private boolean saveRequested = false;
    private float playbackSpeed = DEFAULT_SPEED;

    private final Runnable progressTick = new Runnable() {
        @Override
        public void run() {
            if (player != null && player.isPlaying()) {
                updatePlayingState(PlaybackState.STATE_PLAYING);
                main.postDelayed(this, 1000);
            }
        }
    };

    @Override
    public void onCreate() {
        super.onCreate();
        nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        NotificationChannel ch = new NotificationChannel(
                CHANNEL, "Озвучивание", NotificationManager.IMPORTANCE_LOW);
        ch.setDescription("Плеер Silero TTS");
        ch.setShowBadge(false);
        nm.createNotificationChannel(ch);
        SecureRandom rnd = new SecureRandom();
        token = Long.toHexString(rnd.nextLong()) + Long.toHexString(rnd.nextLong());
        purgeChunkDirs();
        startServer();
    }

    private void startServer() {
        // Биндим сокет синхронно в onCreate: если сервис успеют остановить до старта
        // фонового потока, не останется «висящего» LISTEN-сокета без accept-цикла.
        try {
            server = new ServerSocket();
            server.setReuseAddress(true);
            server.bind(new InetSocketAddress(InetAddress.getByName("127.0.0.1"), PORT));
            port = PORT;
        } catch (IOException e) {
            Log.w(TAG, "bind " + PORT + " failed, using ephemeral port", e);
            try {
                server = new ServerSocket(0, 50, InetAddress.getByName("127.0.0.1"));
                port = server.getLocalPort();
            } catch (IOException e2) {
                Log.e(TAG, "server bind failed", e2);
                server = null;
                return;
            }
        }
        final ServerSocket srv = server;
        new Thread(() -> {
            while (serverRunning) {
                Socket s;
                try {
                    s = srv.accept();
                } catch (IOException e) {
                    if (!serverRunning) break;
                    continue;
                }
                if (!clientSlots.tryAcquire()) {
                    try { s.close(); } catch (Exception ignored) {}
                    continue;
                }
                new Thread(() -> {
                    try { handleClient(s); } finally { clientSlots.release(); }
                }).start();
            }
        }).start();
    }

    private String param(String requestLine, String name) {
        try {
            String[] parts = requestLine.split(" ");
            if (parts.length < 2) return null;
            String target = parts[1];
            int q = target.indexOf('?');
            if (q < 0) return null;
            for (String kv : target.substring(q + 1).split("&")) {
                int eq = kv.indexOf('=');
                if (eq > 0 && kv.substring(0, eq).equals(name)) return kv.substring(eq + 1);
            }
        } catch (Exception ignored) {}
        return null;
    }

    private int parseIntParam(String requestLine, String name) {
        try {
            String v = param(requestLine, name);
            return v == null ? -1 : Integer.parseInt(v);
        } catch (Exception e) {
            return -1;
        }
    }

    private void handleClient(Socket s) {
        File tmp = null;
        try {
            s.setSoTimeout(60000);
            BufferedInputStream in = new BufferedInputStream(s.getInputStream());
            ByteArrayOutputStream head = new ByteArrayOutputStream();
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
            int gen = parseIntParam(lines[0], "gen");
            if (gen < 0 || !token.equals(param(lines[0], "token"))) {
                respond(s, "400 Bad Request");
                return;
            }
            if (target.startsWith("/alive") || target.startsWith("/error")) {
                if (!"POST".equals(method)) {
                    respond(s, "400 Bad Request");
                    return;
                }
                if (gen != generation) {
                    respond(s, "409 Conflict");
                    return;
                }
                final int g = gen;
                if (target.startsWith("/error")) {
                    main.post(() -> {
                        if (g == generation) {
                            Toast.makeText(getApplicationContext(), "Ошибка синтеза", Toast.LENGTH_SHORT).show();
                            stopEverything();
                        }
                    });
                } else {
                    main.post(() -> touchGen(g));
                }
                respond(s, "200 OK");
                return;
            }
            if (target.startsWith("/done")) {
                if (!"POST".equals(method)) {
                    respond(s, "400 Bad Request");
                    return;
                }
                if (gen != generation) {
                    respond(s, "409 Conflict");
                    return;
                }
                final int g = gen;
                main.post(() -> {
                    if (g == generation) handleDone(g);
                });
                respond(s, "200 OK");
                return;
            }
            if (!"POST".equals(method) || !target.startsWith("/chunk?")) {
                respond(s, "404 Not Found");
                return;
            }
            int seq = parseIntParam(lines[0], "seq");
            if (seq < 0) {
                respond(s, "400 Bad Request");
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
            if (length <= 0 || length > MAX_CHUNK) {
                respond(s, "400 Bad Request");
                return;
            }
            if (gen != generation) {
                respond(s, "409 Conflict");
                return;
            }
            File dir = chunkDir;
            if (dir == null || !dir.exists()) {
                respond(s, "409 Conflict");
                return;
            }
            tmp = new File(dir, String.format(Locale.US, "chunk_%06d.wav", seq));
            try (FileOutputStream out = new FileOutputStream(tmp)) {
                byte[] buf = new byte[16384];
                long left = length;
                while (left > 0) {
                    int n = in.read(buf, 0, (int) Math.min(buf.length, left));
                    if (n < 0) break;
                    out.write(buf, 0, n);
                    left -= n;
                }
                if (left != 0) {
                    tmp.delete();
                    respond(s, "400 Bad Request");
                    return;
                }
            }
            final File done = tmp;
            tmp = null;
            final int g = gen;
            final int chunkSeq = seq;
            main.post(() -> {
                if (g == generation) {
                    touchGen(g);
                    acceptChunk(chunkSeq, done);
                } else {
                    done.delete();
                }
            });
            respond(s, "200 OK");
        } catch (Exception e) {
            if (tmp != null) tmp.delete();
        } finally {
            try { s.close(); } catch (Exception ignored) {}
        }
    }

    private void respond(Socket s, String status) {
        try {
            OutputStream o = s.getOutputStream();
            o.write(("HTTP/1.1 " + status + "\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")
                    .getBytes(StandardCharsets.US_ASCII));
            o.flush();
        } catch (Exception ignored) {}
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        String action = intent == null ? ACTION_START : intent.getAction();
        if (ACTION_STOP.equals(action)) {
            stopEverything();
            return START_NOT_STICKY;
        }
        if (ACTION_TOGGLE.equals(action)) {
            togglePlayback();
            return START_NOT_STICKY;
        }
        if (ACTION_RESTART.equals(action)) {
            restartPlayback();
            return START_NOT_STICKY;
        }
        if (ACTION_SAVE.equals(action)) {
            saveCurrent();
            return START_NOT_STICKY;
        }
        String text = intent == null ? null : intent.getStringExtra(EXTRA_TEXT);
        if (text == null || text.trim().isEmpty()) {
            stopEverything();
            return START_NOT_STICKY;
        }
        generation++;
        stopPending = false;
        int gen = generation;
        currentText = text.trim();
        snippetText = makeSnippet(currentText);
        SharedPreferences prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        String voice = readVoice(prefs);
        playbackSpeed = readSpeed(prefs);
        releasePlayer();
        resetChunks(gen);
        Notification n = buildPreparingNotification();
        if (!foreground) {
            startForeground(NOTIF_ID, n);
            foreground = true;
        } else {
            nm.notify(NOTIF_ID, n);
        }
        serverContactGen = -1;
        readyGen = -1;
        lastContactMs = SystemClock.elapsedRealtime();
        acquireWakeLock();
        scheduleWatchdog(gen);
        startTermux(currentText, gen, voice);
        return START_NOT_STICKY;
    }

    private void touchGen(int g) {
        if (g == generation) {
            serverContactGen = g;
            lastContactMs = SystemClock.elapsedRealtime();
            acquireWakeLock();
        }
    }

    private void acquireWakeLock() {
        if (wakeLock == null) {
            PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
            wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "kwtts:tts");
            wakeLock.setReferenceCounted(false);
        }
        wakeLock.acquire(30L * 60 * 1000);
    }

    private void releaseWakeLock() {
        if (wakeLock != null && wakeLock.isHeld()) wakeLock.release();
    }

    private void scheduleWatchdog(final int watchGen) {
        main.postDelayed(new Runnable() {
            @Override
            public void run() {
                if (watchGen != generation || readyGen == watchGen) return;
                long now = SystemClock.elapsedRealtime();
                long limit = serverContactGen == watchGen ? 180000L : 20000L;
                if (now - lastContactMs >= limit) {
                    Toast.makeText(getApplicationContext(), "Нет связи с Termux", Toast.LENGTH_LONG).show();
                    stopEverything();
                    return;
                }
                main.postDelayed(this, 10000);
            }
        }, 10000);
    }

    private static String makeSnippet(String text) {
        String s = text.replaceAll("\\s+", " ").trim();
        if (s.length() > 90) s = s.substring(0, 90) + "…";
        return s;
    }

    private PendingIntent serviceIntent(String action, int req) {
        Intent i = new Intent(this, SpeakService.class).setAction(action);
        return PendingIntent.getService(this, req, i,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }

    private Notification buildPreparingNotification() {
        Notification.Builder b = new Notification.Builder(this, CHANNEL)
                .setSmallIcon(R.drawable.ic_record_voice_over)
                .setContentTitle("Озвучивание")
                .setContentText("Подготовка…")
                .setOnlyAlertOnce(true)
                .setOngoing(true)
                .setVisibility(Notification.VISIBILITY_PRIVATE)
                .addAction(new Notification.Action.Builder(
                        Icon.createWithResource(this, R.drawable.ic_download),
                        "Сохранить файл", serviceIntent(ACTION_SAVE, REQ_SAVE)).build())
                .addAction(new Notification.Action.Builder(
                        Icon.createWithResource(this, R.drawable.ic_stop),
                        "Стоп", serviceIntent(ACTION_STOP, REQ_STOP)).build());
        return b.build();
    }

    private Notification buildSavingNotification() {
        return new Notification.Builder(this, CHANNEL)
                .setSmallIcon(R.drawable.ic_record_voice_over)
                .setContentTitle("Озвучивание")
                .setContentText("Сохранение в Opus…")
                .setOnlyAlertOnce(true)
                .setOngoing(true)
                .setVisibility(Notification.VISIBILITY_PRIVATE)
                .build();
    }

    static String readVoice(SharedPreferences prefs) {
        String v = prefs.getString(PREF_VOICE, DEFAULT_VOICE);
        for (String s : VOICES) if (s.equals(v)) return v;
        return DEFAULT_VOICE;
    }

    static float readSpeed(SharedPreferences prefs) {
        float v = prefs.getFloat(PREF_SPEED, DEFAULT_SPEED);
        for (float allowed : SPEEDS) if (Math.abs(allowed - v) < 0.001f) return allowed;
        return DEFAULT_SPEED;
    }

    private void startTermux(String text, int gen, String voice) {
        Intent i = new Intent();
        i.setClassName("com.termux", "com.termux.app.RunCommandService");
        i.setAction("com.termux.RUN_COMMAND");
        i.putExtra("com.termux.RUN_COMMAND_PATH", "/data/data/com.termux/files/usr/bin/bash");
        i.putExtra("com.termux.RUN_COMMAND_ARGUMENTS", new String[]{
                "/data/data/com.termux/files/home/tts/share-speak.sh",
                "--voice", voice,
                "--android-url", "http://127.0.0.1:" + port + "/audio?gen=" + gen + "&token=" + token});
        i.putExtra("com.termux.RUN_COMMAND_WORKDIR", "/data/data/com.termux/files/home/tts");
        i.putExtra("com.termux.RUN_COMMAND_BACKGROUND", true);
        i.putExtra("com.termux.RUN_COMMAND_SESSION_ACTION", "0");
        i.putExtra("com.termux.RUN_COMMAND_STDIN", text);
        try {
            startService(i);
        } catch (Exception e) {
            Toast.makeText(getApplicationContext(),
                    "Ошибка Termux: " + e.getMessage(), Toast.LENGTH_LONG).show();
            stopEverything();
        }
    }

    private void resetChunks(int gen) {
        chunks.clear();
        nextPlaySeq = 0;
        synthesisDone = false;
        saveRequested = false;
        File dir = new File(getCacheDir(), "speak_" + gen);
        dir.mkdirs();
        chunkDir = dir;
        purgeChunkDirs();
    }

    private void purgeChunkDirs() {
        File base = getCacheDir();
        File[] files = base == null ? null : base.listFiles();
        if (files == null) return;
        File current = chunkDir;
        File saving = savingDir;
        for (File f : files) {
            String name = f.getName();
            if (!name.startsWith("speak_")) continue;
            if (f.equals(current) || f.equals(saving) || ACTIVE_SAVES.contains(f)) continue;
            deleteRec(f);
        }
    }

    private void deleteRec(File f) {
        if (f == null) return;
        if (f.isDirectory()) {
            File[] children = f.listFiles();
            if (children != null) {
                for (File child : children) deleteRec(child);
            }
        }
        f.delete();
    }

    private void clearChunks() {
        chunks.clear();
        nextPlaySeq = 0;
        synthesisDone = false;
        saveRequested = false;
        File dir = chunkDir;
        chunkDir = null;
        if (dir != null && !dir.equals(savingDir) && !ACTIVE_SAVES.contains(dir)) deleteRec(dir);
        purgeChunkDirs();
    }

    private void acceptChunk(int seq, File file) {
        chunks.put(seq, file);
        if (player == null) playCurrentOrNext();
    }

    private void handleDone(int g) {
        if (g != generation) return;
        touchGen(g);
        synthesisDone = true;
        readyGen = g;
        if (saveRequested) {
            saveRequested = false;
            startSaveInternal();
        }
        if (player == null) playCurrentOrNext();
    }

    private void ensureSession() {
        if (session != null) return;
        MediaSession s = new MediaSession(this, "SpeakService");
        session = s;
        s.setCallback(new MediaSession.Callback() {
            @Override public void onPlay() {
                if (player != null && !player.isPlaying()) {
                    player.start();
                    updatePlayingState(PlaybackState.STATE_PLAYING);
                    main.removeCallbacks(progressTick);
                    main.postDelayed(progressTick, 1000);
                } else if (player == null && synthesisDone && !chunks.isEmpty()) {
                    restartPlayback();
                }
            }
            @Override public void onPause() {
                if (player != null && player.isPlaying()) {
                    player.pause();
                    main.removeCallbacks(progressTick);
                    updatePlayingState(PlaybackState.STATE_PAUSED);
                }
            }
            @Override public void onStop() { stopEverything(); }
            @Override public void onCustomAction(String action, Bundle extras) {
                if (CUSTOM_RESTART.equals(action)) {
                    restartPlayback();
                } else if (CUSTOM_SAVE.equals(action)) {
                    saveCurrent();
                } else if (CUSTOM_STOP.equals(action)) {
                    stopEverything();
                }
            }
            @Override public void onSeekTo(long pos) {
                if (player != null) {
                    player.seekTo((int) pos);
                    updatePlayingState(player.isPlaying()
                            ? PlaybackState.STATE_PLAYING : PlaybackState.STATE_PAUSED);
                }
            }
        });
        s.setActive(true);
    }

    private void playCurrentOrNext() {
        if (player != null) return;
        File file = chunks.get(nextPlaySeq);
        if (file == null) {
            if (synthesisDone) {
                finishQueue();
            } else {
                updatePlayingState(PlaybackState.STATE_BUFFERING);
            }
            return;
        }
        if (!file.exists()) {
            nextPlaySeq++;
            main.post(this::playCurrentOrNext);
            return;
        }
        MediaPlayer mp = new MediaPlayer();
        try {
            ensureSession();
            mp.setAudioAttributes(new AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                    .build());
            mp.setDataSource(file.getAbsolutePath());
            mp.prepare();
            final int seq = nextPlaySeq;
            player = mp;
            final int dur = mp.getDuration();
            mp.setOnCompletionListener(m -> {
                if (player != m) return;
                releasePlayerOnly();
                nextPlaySeq = seq + 1;
                playCurrentOrNext();
            });
            mp.setOnErrorListener((m, what, extra) -> {
                Log.e(TAG, "player error " + what + "/" + extra + " seq=" + seq);
                if (player == m) {
                    releasePlayerOnly();
                    nextPlaySeq = seq + 1;
                    main.post(this::playCurrentOrNext);
                }
                return true;
            });
            session.setMetadata(new MediaMetadata.Builder()
                    .putString(MediaMetadata.METADATA_KEY_TITLE, "Озвучивание")
                    .putString(MediaMetadata.METADATA_KEY_ARTIST, "Silero TTS")
                    .putLong(MediaMetadata.METADATA_KEY_DURATION, dur)
                    .build());
            mp.start();
            applySpeed(mp);
            updatePlayingState(PlaybackState.STATE_PLAYING);
            main.removeCallbacks(progressTick);
            main.postDelayed(progressTick, 1000);
        } catch (Exception e) {
            Log.e(TAG, "play chunk failed seq=" + nextPlaySeq, e);
            try { mp.release(); } catch (Exception ignored) {}
            player = null;
            nextPlaySeq++;
            main.post(this::playCurrentOrNext);
        }
    }

    private void applySpeed(MediaPlayer mp) {
        if (playbackSpeed == 1.0f) return;
        try {
            PlaybackParams params = mp.getPlaybackParams();
            if (params == null) params = new PlaybackParams();
            mp.setPlaybackParams(params.setSpeed(playbackSpeed));
        } catch (Exception e) {
            Log.w(TAG, "setPlaybackParams failed", e);
        }
    }

    private void finishQueue() {
        releasePlayerOnly();
        releaseWakeLock();
        if (saveRequested) {
            saveRequested = false;
            startSaveInternal();
        }
        updatePlayingState(PlaybackState.STATE_NONE);
    }

    private void updatePlayingState(int state) {
        ensureSession();
        int pos = 0, dur = 0;
        if (player != null) {
            try {
                pos = player.getCurrentPosition();
                dur = player.getDuration();
            } catch (Exception ignored) {}
        }
        boolean playing = state == PlaybackState.STATE_PLAYING;
        boolean hasPlayer = player != null;
        long actions = PlaybackState.ACTION_PLAY | PlaybackState.ACTION_PAUSE
                | PlaybackState.ACTION_PLAY_PAUSE | PlaybackState.ACTION_STOP;
        if (hasPlayer) actions |= PlaybackState.ACTION_SEEK_TO;
        PlaybackState.Builder pb = new PlaybackState.Builder()
                .setActions(actions)
                .addCustomAction(new PlaybackState.CustomAction.Builder(
                        CUSTOM_RESTART, "Заново", R.drawable.ic_replay).build())
                .addCustomAction(new PlaybackState.CustomAction.Builder(
                        CUSTOM_SAVE, "Сохранить файл", R.drawable.ic_download).build())
                .addCustomAction(new PlaybackState.CustomAction.Builder(
                        CUSTOM_STOP, "Стоп", R.drawable.ic_stop).build())
                .setState(state, pos, playing ? playbackSpeed : 0.0f);
        session.setPlaybackState(pb.build());

        PendingIntent toggle = serviceIntent(ACTION_TOGGLE, REQ_TOGGLE);
        PendingIntent stop = serviceIntent(ACTION_STOP, REQ_STOP);
        PendingIntent restart = serviceIntent(ACTION_RESTART, REQ_RESTART);
        PendingIntent save = serviceIntent(ACTION_SAVE, REQ_SAVE);
        boolean done = synthesisDone && !hasPlayer;
        String title = done ? "Озвучено" : "Озвучивание";
        String text;
        if (hasPlayer) text = snippetText;
        else if (done) text = "Сохранить в Opus или закрыть";
        else text = "Ожидание синтеза…";

        Notification.Builder b = new Notification.Builder(this, CHANNEL)
                .setSmallIcon(R.drawable.ic_record_voice_over)
                .setContentTitle(title)
                .setContentText(text)
                .setOnlyAlertOnce(true)
                .setOngoing(true)
                .setVisibility(Notification.VISIBILITY_PRIVATE)
                .setDeleteIntent(stop);
        if (hasPlayer) {
            b.addAction(new Notification.Action.Builder(
                    Icon.createWithResource(this, playing
                            ? R.drawable.ic_pause
                            : R.drawable.ic_play_arrow),
                    playing ? "Пауза" : "Продолжить", toggle).build());
        }
        b.addAction(new Notification.Action.Builder(
                Icon.createWithResource(this, R.drawable.ic_replay),
                "Заново", restart).build())
                .addAction(new Notification.Action.Builder(
                        Icon.createWithResource(this, R.drawable.ic_download),
                        "Сохранить файл", save).build())
                .addAction(new Notification.Action.Builder(
                        Icon.createWithResource(this, R.drawable.ic_stop),
                        "Стоп", stop).build())
                .setStyle(new Notification.MediaStyle()
                        .setMediaSession(session.getSessionToken())
                        .setShowActionsInCompactView(0, 1, 2));
        if (hasPlayer && dur > 0) {
            b.setProgress(dur, pos, false);
        }
        Notification n = b.build();
        if (!foreground) {
            startForeground(NOTIF_ID, n);
            foreground = true;
        } else {
            nm.notify(NOTIF_ID, n);
        }
    }

    private void togglePlayback() {
        if (player == null) return;
        if (player.isPlaying()) {
            player.pause();
            main.removeCallbacks(progressTick);
            updatePlayingState(PlaybackState.STATE_PAUSED);
        } else {
            player.start();
            updatePlayingState(PlaybackState.STATE_PLAYING);
            main.removeCallbacks(progressTick);
            main.postDelayed(progressTick, 1000);
        }
    }

    private void restartPlayback() {
        if (chunks.isEmpty()) return;
        releasePlayerOnly();
        nextPlaySeq = 0;
        playCurrentOrNext();
    }

    private void saveCurrent() {
        if (saving) {
            Toast.makeText(getApplicationContext(), "Уже сохраняю…", Toast.LENGTH_SHORT).show();
            return;
        }
        if (chunkDir == null) {
            Toast.makeText(getApplicationContext(), "Нет файла для сохранения", Toast.LENGTH_SHORT).show();
            return;
        }
        if (!synthesisDone) {
            saveRequested = true;
            Toast.makeText(getApplicationContext(), "Сохраню, когда озвучится весь буфер", Toast.LENGTH_SHORT).show();
            return;
        }
        startSaveInternal();
    }

    private void startSaveInternal() {
        if (saving) return;
        List<File> files = new ArrayList<>(chunks.values());
        if (files.isEmpty()) {
            Toast.makeText(getApplicationContext(), "Нет файла для сохранения", Toast.LENGTH_SHORT).show();
            return;
        }
        final List<File> snapshot = new ArrayList<>(files);
        saving = true;
        final File dirForSave = chunkDir;
        savingDir = dirForSave;
        if (dirForSave != null) ACTIVE_SAVES.add(dirForSave);
        final Context app = getApplicationContext();
        final String name = "ozvuchka_" + new SimpleDateFormat("yyyyMMdd_HHmmss", Locale.US)
                .format(new Date()) + ".opus";
        Toast.makeText(app, "Сохраняю в Opus…", Toast.LENGTH_SHORT).show();
        new Thread(() -> {
            String msg;
            try {
                OpusSaver.save(app, snapshot, name);
                msg = "Сохранено в Загрузки: " + name;
            } catch (Exception e) {
                Log.e(TAG, "save opus failed", e);
                msg = "Не удалось сохранить: " + e.getMessage();
            }
            final String result = msg;
            main.post(() -> {
                saving = false;
                File dir = savingDir;
                savingDir = null;
                if (dir != null) {
                    ACTIVE_SAVES.remove(dir);
                    if (!dir.equals(chunkDir)) deleteRec(dir);
                }
                Toast.makeText(app, result, Toast.LENGTH_LONG).show();
                if (stopPending) {
                    stopPending = false;
                    releaseWakeLock();
                    stopServiceNow();
                }
            });
        }, "opus-save").start();
    }

    private void releasePlayerOnly() {
        main.removeCallbacks(progressTick);
        if (player != null) {
            try { player.stop(); } catch (Exception ignored) {}
            try { player.release(); } catch (Exception ignored) {}
            player = null;
        }
    }

    private void releasePlayer() {
        releasePlayerOnly();
        if (session != null) {
            try { session.setActive(false); } catch (Exception ignored) {}
            try { session.release(); } catch (Exception ignored) {}
            session = null;
        }
    }

    private void stopEverything() {
        generation++;
        releasePlayer();
        clearChunks();
        if (saving) {
            stopPending = true;
            Notification n = buildSavingNotification();
            if (!foreground) {
                startForeground(NOTIF_ID, n);
                foreground = true;
            } else {
                nm.notify(NOTIF_ID, n);
            }
            return;
        }
        releaseWakeLock();
        stopServiceNow();
    }

    private void stopServiceNow() {
        foreground = false;
        stopForeground(true);
        nm.cancel(NOTIF_ID);
        stopSelf();
    }

    @Override
    public void onDestroy() {
        serverRunning = false;
        main.removeCallbacksAndMessages(null);
        try { if (server != null) server.close(); } catch (Exception ignored) {}
        releasePlayer();
        releaseWakeLock();
        clearChunks();
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
