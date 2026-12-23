# Системный TTS-движок Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Добавить системный TTS-движок Silero, доступный в настройках Android и отдающий PCM в `SynthesisCallback`.

**Architecture:** `SileroTtsService extends TextToSpeechService` принимает запросы системы, поднимает локальный `TtsAudioReceiver` (loopback HTTP), запускает `share-speak.sh` через Termux `RUN_COMMAND`, получает WAV-чанки от `speak_share.py`, извлекает PCM 48 кГц/16 бит/mono, ресемплит под `getSpeechRate()` при необходимости и синхронно пишет в `SynthesisCallback`. `onStop` закрывает приёмник.

**Tech Stack:** Java (Android SDK API 31 build, minSdk 26), существующий `speak_share.py`/`share-speak.sh`, Termux `RUN_COMMAND`.

**Spec:** `docs/superpowers/specs/2026-12-24-system-tts-design.md`

## Global Constraints

- Язык только `ru`/`rus`, локаль `ru-RU`.
- Голоса: `aidar`, `baya`, `kseniya`, `xenia`, `eugene`; дефолт из `tts_prefs` через `SpeakService.readVoice`.
- Скорость: `getSpeechRate()` / 100, clamp `0.5..2.0`; pitch игнорируется.
- `onSynthesizeText` синхронный; callback используется только на synthesis thread.
- Существующие `SpeakService`/ярлыки/плеер не менять функционально.

## Review Focus

- Запуск Termux из фонового TTS-сервиса при заблокированном экране/фоне — должен вернуть `callback.error`, а не зависнуть.
- Отмена `onStop` во время синтеза/передачи чанка — синтез должен завершиться, не оставляя висящий HTTP-сервер.
- Некорректный/пустой голос или язык — fallback на голос из настроек / `ERROR_INVALID_REQUEST`, без падения.
- WAV от Termux нестандартный/битый — `ERROR_SYNTHESIS`, callback `done` вызван.
- Системный `speechRate` на границах 0.5×/2.0× — длина PCM не нулевая, без выхода за границы.

---

### Task 1: PCM-ресемплер

**Files:**
- Create: `android-app/src/dev/kwtts/sharespeak/PcmResampler.java`

**Interfaces:**
- Produces: `static byte[] PcmResampler.resample(byte[] pcm16leMono, float speed)`

- [ ] **Step 1: Реализовать `PcmResampler.resample`**

Линейная интерполяция 16-bit little-endian mono PCM; `speed == 1.0f` возвращает исходный массив; `speed <= 0` трактуется как 1.0; выход не пустой для непустого входа.

- [ ] **Step 2: Проверить компиляцию вместе с APK**

Run: `./build-apk.sh`
Expected: сборка без ошибок javac/d8.

- [ ] **Step 3: Commit**

```bash
git add android-app/src/dev/kwtts/sharespeak/PcmResampler.java
git commit -m "Add PCM resampler for system TTS speech rate"
```

### Task 2: Локальный HTTP/WAV-приёмник

**Files:**
- Create: `android-app/src/dev/kwtts/sharespeak/TtsAudioReceiver.java`

**Interfaces:**
- Produces: `TtsAudioReceiver.start() -> String url`, `Item take(long timeoutMs)`, `void close()`, `boolean isCancelled()`
- `Item.Kind`: `ALIVE`, `AUDIO` (с `byte[] pcm`), `DONE`, `ERROR`
- `static byte[] wavToPcm16(byte[] wav)` (package-private)

- [ ] **Step 1: Реализовать HTTP-сервер на `127.0.0.1:0` с random token**

Обрабатывать `/alive`, `/chunk?seq=...`, `/done`, `/error`; проверять `token`; читать `Content-Length`; на `/chunk` парсить WAV (PCM 16-bit mono 48 кГц) и класть PCM в очередь; на `/done`/`/error` класть маркер; отвечать `200 OK` (или `409` после отмены/неверный токен `400`). `close()` закрывает сервер и текущий сокет, помечает `cancelled`.

- [ ] **Step 2: Проверить компиляцию**

Run: `./build-apk.sh`
Expected: успешная сборка.

- [ ] **Step 3: Commit**

```bash
git add android-app/src/dev/kwtts/sharespeak/TtsAudioReceiver.java
git commit -m "Add loopback HTTP receiver for system TTS audio chunks"
```

### Task 3: `SileroTtsService` и манифест

**Files:**
- Create: `android-app/src/dev/kwtts/sharespeak/SileroTtsService.java`
- Modify: `android-app/AndroidManifest.xml`

**Interfaces:**
- Consumes: `PcmResampler.resample`, `TtsAudioReceiver`, `SpeakService.VOICES`, `SpeakService.readVoice`
- Produces: системный сервис `dev.kwtts.sharespeak/.SileroTtsService` в `android.intent.action.TTS_SERVICE`

- [ ] **Step 1: Реализовать язык/голоса**

`onIsLanguageAvailable`/`onLoadLanguage`/`onGetLanguage` для `ru`/`rus`/`RU`/`RUS`; `onGetVoices` — 5 голосов; `onIsValidVoiceName`/`onLoadVoice`; `onGetDefaultVoiceNameFor` — голос из `tts_prefs`; `onGetFeaturesForLanguage` — `embeddedTts`.

- [ ] **Step 2: Реализовать `onSynthesizeText` и `onStop`**

Проверить текст/язык/разрешение `RUN_COMMAND`; поднять `TtsAudioReceiver`, вызвать `callback.start(48000, ENCODING_PCM_16BIT, 1)`, запустить Termux `RUN_COMMAND` (`share-speak.sh --voice <voice> --android-url <url>`, текст в `RUN_COMMAND_STDIN`), в цикле забирать чанки, ресемплировать при `speed != 1`, отдавать порциями не больше `callback.getMaxBufferSize()`. По `DONE` — `done()`; по `ERROR`/таймауту/исключению — `error(ERROR_SYNTHESIS)` и `done()`. `onStop` закрывает активный receiver. Таймаут без активности 60 с.

- [ ] **Step 3: Добавить service в манифест и поднять версию**

```xml
<service
    android:name=".SileroTtsService"
    android:exported="true"
    android:label="Озвучить (Termux)"
    android:permission="android.permission.BIND_TTS_SERVICE">
    <intent-filter>
        <action android:name="android.intent.action.TTS_SERVICE" />
    </intent-filter>
</service>
```

`versionCode=8`, `versionName=1.7`.

- [ ] **Step 4: Собрать APK**

Run: `./build-apk.sh`
Expected: `apk/ozvuchit-termux.apk` собран, подпись verify успешна.

- [ ] **Step 5: Commit**

```bash
git add android-app/src/dev/kwtts/sharespeak/SileroTtsService.java android-app/AndroidManifest.xml apk/ozvuchit-termux.apk
git commit -m "Add system TextToSpeech engine backed by Silero worker"
```

### Task 4: Проверка на Huawei и README

**Files:**
- Modify: `README.md`
- Test: временный тестовый APK/`adb` на устройстве

- [ ] **Step 1: Установить APK на Huawei**

Run: `bash ~/.config/opencode/skills/huawei-adb-install/scripts/install.sh apk/ozvuchit-termux.apk dev.kwtts.sharespeak`
Expected: установка без ручных нажатий, `versionName=1.7`.

- [ ] **Step 2: Проверить движок на устройстве**

Проверить, что пакет отдаёт service с `android.intent.action.TTS_SERVICE`; временным тестовым приложением (TextToSpeech с engine package `dev.kwtts.sharespeak`) вызвать `synthesizeToFile` для русского текста и убедиться в `onDone` и непустом аудиофайле; проверить `onStop`/повторный вызов.

- [ ] **Step 3: Обновить README**

Добавить системный TTS в возможности, инструкцию выбора движка в настройках Android, голоса, ограничения по скорости/pitch/языку, `SileroTtsService`/`TtsAudioReceiver`/`PcmResampler` в структуру и версию APK 1.7.

- [ ] **Step 4: Финальная проверка и commit**

Run: `python3 -m unittest test_speak_share -v` (в `termux/`) и `git diff --check`.
Expected: все тесты проходят, рабочее дерево без ошибок; commit README и docs.
