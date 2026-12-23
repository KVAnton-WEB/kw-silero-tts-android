package dev.kwtts.sharespeak;

import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.media.AudioFormat;
import android.os.SystemClock;
import android.speech.tts.SynthesisCallback;
import android.speech.tts.SynthesisRequest;
import android.speech.tts.TextToSpeech;
import android.speech.tts.TextToSpeechService;
import android.speech.tts.Voice;
import android.util.Log;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Locale;
import java.util.Set;

/** Системный TTS-движок: синтез Silero через Termux-воркер, PCM в SynthesisCallback. */
public class SileroTtsService extends TextToSpeechService {
    private static final String TAG = "SileroTtsService";
    private static final String RUN_COMMAND_PERM = "com.termux.permission.RUN_COMMAND";
    private static final String TERMUX_BASH = "/data/data/com.termux/files/usr/bin/bash";
    private static final String TERMUX_SCRIPT = "/data/data/com.termux/files/home/tts/share-speak.sh";
    private static final String TERMUX_WORKDIR = "/data/data/com.termux/files/home/tts";
    private static final long FIRST_ACTIVITY_TIMEOUT_MS = 30000;
    private static final long IDLE_TIMEOUT_MS = 120000;
    private static final float MIN_SPEED = 0.5f;
    private static final float MAX_SPEED = 2.0f;
    private static final String FEATURE_EMBEDDED_TTS = "embeddedTts";
    private static final Locale LOCALE_RU = Locale.forLanguageTag("ru-RU");

    private volatile TtsAudioReceiver activeReceiver;

    private SharedPreferences prefs() {
        return getSharedPreferences(SpeakService.PREFS, MODE_PRIVATE);
    }

    private static boolean isRu(String lang) {
        return "ru".equalsIgnoreCase(lang) || "rus".equalsIgnoreCase(lang);
    }

    private static boolean isRuCountry(String country) {
        return country == null || country.isEmpty()
                || "ru".equalsIgnoreCase(country) || "rus".equalsIgnoreCase(country);
    }

    private static boolean isKnownVoice(String name) {
        if (name == null) return false;
        for (String v : SpeakService.VOICES) {
            if (v.equals(name)) return true;
        }
        return false;
    }

    private static int availability(String lang, String country, String variant) {
        if (!isRu(lang) || !isRuCountry(country)) return TextToSpeech.LANG_NOT_SUPPORTED;
        if (country == null || country.isEmpty()) return TextToSpeech.LANG_AVAILABLE;
        if (variant == null || variant.isEmpty()) return TextToSpeech.LANG_COUNTRY_AVAILABLE;
        return TextToSpeech.LANG_COUNTRY_VAR_AVAILABLE;
    }

    @Override
    protected int onIsLanguageAvailable(String lang, String country, String variant) {
        return availability(lang, country, variant);
    }

    @Override
    protected String[] onGetLanguage() {
        return new String[]{"rus", "RUS", ""};
    }

    @Override
    protected int onLoadLanguage(String lang, String country, String variant) {
        return availability(lang, country, variant);
    }

    @Override
    public List<Voice> onGetVoices() {
        List<Voice> out = new ArrayList<>();
        for (String name : SpeakService.VOICES) {
            out.add(new Voice(name, LOCALE_RU, Voice.QUALITY_HIGH, Voice.LATENCY_NORMAL,
                    false, Collections.<String>emptySet()));
        }
        return out;
    }

    @Override
    public int onIsValidVoiceName(String voiceName) {
        return isKnownVoice(voiceName) ? TextToSpeech.SUCCESS : TextToSpeech.ERROR;
    }

    @Override
    public int onLoadVoice(String voiceName) {
        return isKnownVoice(voiceName) ? TextToSpeech.SUCCESS : TextToSpeech.ERROR;
    }

    @Override
    public String onGetDefaultVoiceNameFor(String lang, String country, String variant) {
        if (isRu(lang) && isRuCountry(country)) return SpeakService.readVoice(prefs());
        return null;
    }

    @Override
    protected Set<String> onGetFeaturesForLanguage(String lang, String country, String variant) {
        if (isRu(lang) && isRuCountry(country)) {
            return Collections.singleton(FEATURE_EMBEDDED_TTS);
        }
        return Collections.emptySet();
    }

    @Override
    protected void onStop() {
        TtsAudioReceiver receiver = activeReceiver;
        if (receiver != null) receiver.close();
    }

    @Override
    public void onDestroy() {
        onStop();
        super.onDestroy();
    }

    @Override
    protected void onSynthesizeText(SynthesisRequest request, SynthesisCallback callback) {
        CharSequence cs = request.getCharSequenceText();
        String text = cs == null ? "" : cs.toString();
        if (text.trim().isEmpty()) {
            fail(callback, TextToSpeech.ERROR_INVALID_REQUEST);
            return;
        }
        String lang = request.getLanguage();
        if (lang != null && !lang.isEmpty() && !isRu(lang)) {
            fail(callback, TextToSpeech.ERROR_INVALID_REQUEST);
            return;
        }
        if (checkSelfPermission(RUN_COMMAND_PERM) != PackageManager.PERMISSION_GRANTED) {
            Log.w(TAG, "нет разрешения " + RUN_COMMAND_PERM);
            fail(callback, TextToSpeech.ERROR_SERVICE);
            return;
        }
        String voice = isKnownVoice(request.getVoiceName())
                ? request.getVoiceName() : SpeakService.readVoice(prefs());
        float speed = clampSpeed(request.getSpeechRate());
        TtsAudioReceiver receiver = new TtsAudioReceiver();
        activeReceiver = receiver;
        boolean started = false;
        try {
            int startResult = callback.start(TtsAudioReceiver.SAMPLE_RATE,
                    AudioFormat.ENCODING_PCM_16BIT, 1);
            if (startResult != TextToSpeech.SUCCESS) {
                Log.w(TAG, "callback.start -> " + startResult);
                return;
            }
            started = true;
            String url = receiver.start();
            launchTermux(text, voice, url);
            long last = SystemClock.elapsedRealtime();
            boolean gotActivity = false;
            outer:
            while (true) {
                if (receiver.isCancelled()) break;
                TtsAudioReceiver.Item item = receiver.take(200);
                if (item == null) {
                    long now = SystemClock.elapsedRealtime();
                    long limit = gotActivity ? IDLE_TIMEOUT_MS : FIRST_ACTIVITY_TIMEOUT_MS;
                    if (now - last > limit) {
                        Log.w(TAG, "таймаут синтеза");
                        callback.error(TextToSpeech.ERROR_SYNTHESIS);
                        break;
                    }
                    continue;
                }
                gotActivity = true;
                last = SystemClock.elapsedRealtime();
                switch (item.kind) {
                    case ALIVE:
                        continue;
                    case DONE:
                        break outer;
                    case ERROR:
                        Log.w(TAG, "Termux вернул ошибку синтеза");
                        callback.error(TextToSpeech.ERROR_SYNTHESIS);
                        break outer;
                    case AUDIO:
                        byte[] pcm = speed == 1.0f ? item.pcm : PcmResampler.resample(item.pcm, speed);
                        int max = callback.getMaxBufferSize();
                        int step = max - (max & 1);
                        if (step <= 0) step = 4096;
                        for (int off = 0; off < pcm.length; off += step) {
                            int len = Math.min(step, pcm.length - off);
                            if ((len & 1) != 0 && len > 1) len--;
                            int res = callback.audioAvailable(pcm, off, len);
                            if (res != TextToSpeech.SUCCESS) break outer;
                        }
                        break;
                }
            }
        } catch (Throwable e) {
            Log.e(TAG, "синтез не удался", e);
            if (!callback.hasFinished()) {
                try { callback.error(TextToSpeech.ERROR_SYNTHESIS); } catch (Exception ignored) {}
            }
        } finally {
            receiver.close();
            if (activeReceiver == receiver) activeReceiver = null;
            if (started && !callback.hasFinished()) {
                try { callback.done(); } catch (Exception ignored) {}
            }
        }
    }

    private static float clampSpeed(int ratePercent) {
        float speed = ratePercent > 0 ? ratePercent / 100f : 1.0f;
        if (speed < MIN_SPEED) return MIN_SPEED;
        if (speed > MAX_SPEED) return MAX_SPEED;
        return speed;
    }

    private void launchTermux(String text, String voice, String url) {
        Intent i = new Intent();
        i.setClassName("com.termux", "com.termux.app.RunCommandService");
        i.setAction("com.termux.RUN_COMMAND");
        i.putExtra("com.termux.RUN_COMMAND_PATH", TERMUX_BASH);
        i.putExtra("com.termux.RUN_COMMAND_ARGUMENTS", new String[]{
                TERMUX_SCRIPT, "--voice", voice, "--android-url", url});
        i.putExtra("com.termux.RUN_COMMAND_WORKDIR", TERMUX_WORKDIR);
        i.putExtra("com.termux.RUN_COMMAND_BACKGROUND", true);
        i.putExtra("com.termux.RUN_COMMAND_SESSION_ACTION", "0");
        i.putExtra("com.termux.RUN_COMMAND_STDIN", text);
        try {
            startService(i);
        } catch (IllegalStateException e) {
            Log.w(TAG, "startService отклонён, пробую startForegroundService", e);
            startForegroundService(i);
        }
    }

    private static void fail(SynthesisCallback callback, int code) {
        try { callback.error(code); } catch (Exception ignored) {}
        try { callback.done(); } catch (Exception ignored) {}
    }
}
