# KW Silero TTS Android

Локальный офлайн-синтез речи **Silero v5.6 (`v5_6_ru.pt`)** на Android без Google-сервисов и без облака:

- нативный голос Silero (не Piper и не системный TTS);
- пять голосов Silero (`xenia` по умолчанию, выбор — в ярлыке «Настройки»: `aidar`, `baya`, `kseniya`, `xenia`, `eugene`);
- нормализация русского текста через `ru-normalizr` (числа, даты, единицы, сокращения, телефоны, URL);
- озвучка **буфера обмена** по ярлыку (для Telegram, заметок и т. п.);
- озвучка **расшаренного текста** через «Поделиться → Озвучить (Termux)»;
- **системный TTS-движок**: приложение можно выбрать в настройках Android как движок преобразования текста в речь и использовать из TalkBack, браузеров, читалок и других приложений;
- **потоковая озвучка**: первый чанк — первое предложение (до 120 символов), следующие — крупные (120–450 символов), каждый чанк синтезируется и сразу отправляется в плеер — первый звук не ждёт весь большой текст, чанки играют последовательно;
- системный медиаплеер в шторке: прогресс, пауза/продолжить, заново, стоп, сохранение всех чанков в один Opus в «Загрузки», кнопка на наушниках;
- скорость воспроизведения 0.75/1.0/1.25/1.5× без пересинтеза (выбор в «Настройках»);
- отдельный ярлык **«Стоп озвучка»**;
- современные векторные иконки Material Symbols Rounded (единый стиль для приложения, уведомлений и ярлыков);
- всё работает офлайн (после установки зависимостей), сеть нужна только для первоначальной установки.

Проверено на: HUAWEI KLE-LX9 (Kirin, arm64), Android 12 (API 31), включая системный TTS (`synthesizeToFile`).

## Быстрый старт на новом телефоне

Требования к компьютеру: Linux/macOS для `setup.sh`; для пересборки APK через `build-apk.sh` нужен Linux x86_64. Также нужны `bash`, `adb`, `curl`, `unzip`, `zip`, `sha256sum` (или `shasum` на macOS).

На телефоне: Android 8.0+ (`minSdk 26`), включить «Для разработчиков» → «Отладка по USB», подключить USB-кабель, подтвердить доступ на экране телефона. Экран лучше разблокировать.

```bash
cd kw-silero-tts-android
chmod +x setup.sh build-apk.sh termux/*.sh termux/*.py
./setup.sh
```

`setup.sh` сам:

1. Скачает в `.cache/`: Termux debug arm64 v0.118.3, Termux:API debug v0.54.1, модель Silero `v5_6_ru.pt` (147 664 410 байт); sha256 проверяется у всех скачанных файлов.
2. Установит Termux, Termux:API и готовый APK `apk/ozvuchit-termux.apk`.
3. Запустит Termux для распаковки bootstrap.
4. Скопирует скрипты Termux (`speak_share.py`, `share-speak.sh`) и модель в `/data/data/com.termux/files/home/tts`.
5. Внутри Termux установит `python`, `libopenblas`, `python-numpy`, `termux-api`, `torch==2.15.0` (community wheel), `ru-normalizr==1.3.0` и зависимости; отключит сломанное на Android C-расширение `dawg` (останется pure-Python `dawg_python`).
6. Пропишет `allow-external-apps = true` в `~/.termux/termux.properties`, перезапустит Termux, выдаст приложению разрешения `com.termux.permission.RUN_COMMAND` и `POST_NOTIFICATIONS`, добавит Termux, Termux:API и приложение в whitelist батареи.
7. Проверит установленные версии и содержимое `~/tts`.

Для быстрого обновления без переустановки зависимостей и модели (только APK и скрипты Termux):

```bash
./setup.sh --update
```

Старый TTS-воркер при этом останавливается (скрипт ждёт его завершения до 15 секунд, затем завершает принудительно и удаляет сокет), чтобы новый запуск подхватил обновлённый `speak_share.py`; также обновляются разрешения приложения.

Если модель уже есть локально, можно не скачивать её:

```bash
SILERO_MODEL=/path/to/v5_6_ru.pt ./setup.sh
```

Во время установки на некоторых прошивках (Huawei/Xiaomi и др.) появляются системные окна подтверждения. На Huawei их два: сначала окно PackageInstaller «Внимание» → **«ПРОДОЛЖИТЬ»**, затем проверка безопасности AppGallery «Уведомление системы безопасности / Угрозы не найдены» → **«УСТАНОВИТЬ»**, а после установки — «Установка завершена» → **«ГОТОВО»**. Это относится к каждому APK (Termux, Termux:API, наше приложение) и к режиму `--update`: `adb install` ждёт нажатия на экране телефона.

Если Termux нужной версии уже установлен с другой подписью (например, из F-Droid), `adb install` завершится ошибкой: удали старый Termux и Termux:API (`adb uninstall com.termux`, `adb uninstall com.termux.api`) и повтори `./setup.sh`. Данные Termux при этом пропадут.

## Использование

- **Озвучить буфер обмена**: скопируй текст (например, в Telegram), нажми на главном экране ярлык **«Озвучить буфер»** → текст прочитан, в шторке появился плеер.
- **Поделиться текстом**: выдели текст → «Поделиться» → **«Озвучить (Termux)»** (если приложение поддерживает системную шару текста).
- **Настройки**: ярлык **«Настройки»** — выбор голоса и скорости воспроизведения (скорость применится к следующей озвучке).
- **Системный TTS**: выбери приложение как движок в настройках Android — «Настройки → Система → Языки и ввод → Вывод преобразования текста в речь (Text-to-speech) → предпочитаемый движок» → **«Озвучить (Termux)»**. Доступны голоса `aidar`, `baya`, `kseniya`, `xenia`, `eugene` (`ru-RU`), голос по умолчанию берётся из ярлыка «Настройки». Скорость берётся из системного TTS-запроса (0.5–2.0×), тон (`pitch`) не поддерживается. Для системного TTS нужны Termux, Termux:API и разрешение `com.termux.permission.RUN_COMMAND` (выдаётся `setup.sh`).
- **Стоп**: кнопка «Стоп» в уведомлении/плеере, либо ярлык **«Стоп озвучка»**.
- **Пауза/продолжить**: кнопка в шторке, системные медиа-кнопки/наушники.
- **Заново**: кнопка «Заново» в шторке — воспроизведение с начала.
- **Сохранить в Opus**: кнопка «Сохранить файл» в шторке — собирает все чанки в один Opus и кладёт в «Загрузки» (`Download/ozvuchka_YYYYMMDD_HHMMSS.opus`, Android 10+). Если нажать её до окончания синтеза, сохранение стартует автоматически после готовности всего буфера. Сохранение идёт только через `OpusSaver` (MediaCodec), без ffmpeg. Если нажать «Стоп» во время сохранения, уведомление сменится на «Сохранение в Opus…», а сервис остановится после завершения сохранения.
- После окончания воспроизведения уведомление остаётся с кнопками «Заново», «Сохранить файл» и «Стоп», чтобы можно было сохранить готовый текст.

Пока первые ~5–10 секунд идёт загрузка модели и синтез первого чанка, уведомление показывает «Подготовка…» с кнопками «Сохранить файл» и «Стоп».

### Ручной запуск из Termux

```bash
cd ~/tts

# прочитать файл и воспроизвести (через Termux:API)
./share-speak.sh --voice aidar < article.txt

# проверить нормализацию без синтеза
python3 speak_share.py --dry-run --clipboard

# посмотреть лог фоновых запусков
tail -n 30 ~/tts/speak.log
```

Ключи `speak_share.py`: `--voice aidar|baya|kseniya|xenia|eugene`, `--pause`, `--dry-run`, `--clipboard`, `--android-url` (внутренний режим плеера приложения). Сохранение готового аудио — только из приложения («Сохранить файл» → Opus через `OpusSaver`).

## Как это работает

```
Android Share / ClipboardActivity
        │  (текст)
        ▼
SpeakActivity (наше приложение)
        │  startForegroundService
        ▼
SpeakService (foreground, MediaSession, MediaPlayer, порт 127.0.0.1:38471)
        │  RUN_COMMAND → Termux
        ▼
bash ~/tts/share-speak.sh  ← текст в stdin
        ▼
speak_share.py
   ru-normalizr → чистка текста → транслитерация латиницы
   первый чанк — первое предложение (до 120 символов), дальше чанки 120–450 символов
   Silero v5_6_ru.pt (torch.package.PackageImporter) → WAV 48 кГц mono на каждый чанк
        │  HTTP POST http://127.0.0.1:38471/chunk?gen=N&seq=K
        ▼
SpeakService: очередь чанков → MediaPlayer + MediaSession + MediaStyle-уведомление
        │  POST /done?gen=N
        ▼
кнопка «Сохранить файл»: все WAV-чанки → MediaCodec Opus → MediaStore «Загрузки»
```

- Приложение не читает приватные файлы Termux и наоборот: обмен идёт по loopback-HTTP маленькими WAV-чанками (2–4 МБ), поэтому не нужны разрешения на общую память и нет упора в лимит одного огромного файла.
- Для системного TTS используется отдельный `SileroTtsService`: он принимает запрос `TextToSpeechService`, запускает тот же `share-speak.sh` через Termux `RUN_COMMAND`, принимает WAV-чанки локальным HTTP-приёмником (`TtsAudioReceiver`), извлекает PCM 48 кГц/16 бит/mono, при необходимости ресемплит под системную скорость и отдаёт в `SynthesisCallback`. `onStop` закрывает приёмник и отменяет текущий синтез. Уведомление и `MediaPlayer` при этом не используются — звуком и очередью управляет система.
- Модель загружается один раз в фоновом worker-процессе Termux и остаётся в памяти 20 минут после последнего запроса, затем процесс выгружается (таймаут можно изменить через `TTS_IDLE_SECONDS`).
- Если Termux инициирует сам (ручной запуск из терминала), он играет через `termux-media-player` (Termux:API), без нашего плеера.
- `ru-normalizr` ставится через `install.sh`; если пакета нет или он упал на конкретном тексте, этот текст идёт в синтез без числовой нормализации.
- Тон всегда `c`, `rate`/`pitch` не используются; синтез идёт на 48 кГц в 1 потоке CPU (замеры на Kirin 980: 1 поток стабильно ~0.8 с; 2/4/6/8 потоков без привязки к ядрам дают разброс до 1.2–1.3 с из-за попадания на little-ядра; 24 кГц ускорения не дало).
- `speak.log` автоматически обрезается при размере >256 КБ (остаётся последние 64 КБ).

## Сборка APK

Готовый APK уже лежит в `apk/ozvuchit-termux.apk`. Пересобрать без Android Studio/Gradle:

```bash
./build-apk.sh
```

`build-apk.sh` работает только на Linux x86_64: он скачивает x64 JDK и Linux build-tools. На macOS используй готовый APK из `apk/` и `setup.sh`, а собирать APK нужно на Linux.

Скрипт скачает в `.build/` Temurin JDK 17, Android build-tools 34, `android.jar` (API 31 из Sable/android-platforms), через `aapt2 compile/link` скомпилирует ресурсы `android-app/res/` и сгенерирует `R.java` в `.build/gen/`, скомпилирует `android-app/src/.../*.java`, соберёт dex, подпишет `android-app/debug.keystore` и положит результат в `apk/ozvuchit-termux.apk`. Ключ `debug.keystore` лежит в проекте — не теряй его, если хочешь обновлять установленное приложение без удаления (подпись должна совпадать).

После пересборки:

```bash
adb install -r --no-incremental apk/ozvuchit-termux.apk
adb shell pm grant dev.kwtts.sharespeak com.termux.permission.RUN_COMMAND
```

## Структура проекта

```
kw-silero-tts-android/
├── README.md
├── CREDITS.md
├── fetch.sh                  # общие hash_file/fetch для setup.sh и build-apk.sh
├── setup.sh                  # развёртывание на телефоне через ADB (скачивает зависимости)
├── build-apk.sh              # сборка APK (JDK + build-tools + android.jar в .build/)
├── apk/ozvuchit-termux.apk   # готовое приложение v1.7
├── android-app/
│   ├── AndroidManifest.xml
│   ├── debug.keystore
│   ├── res/                        # векторные иконки Material Symbols Rounded и adaptive icons
│   └── src/dev/kwtts/sharespeak/
│       ├── ShareActivity.java       # ACTION_SEND text/plain → SpeakService
│       ├── SettingsActivity.java    # выбор голоса и скорости (SharedPreferences)
│       ├── ClipboardActivity.java   # ярлык «Озвучить буфер»
│       ├── StopActivity.java        # ярлык «Стоп озвучка»
│       ├── SpeakBaseActivity.java   # проверка разрешения Termux
│       ├── OpusSaver.java           # склейка WAV-чанков и кодирование в Opus
│       ├── CheckVoiceDataActivity.java  # CHECK_TTS_DATA для системных настроек TTS
│       ├── GetSampleTextActivity.java   # GET_SAMPLE_TEXT для системных настроек TTS
│       ├── PcmResampler.java        # ресемплинг PCM под системную скорость TTS
│       ├── SileroTtsService.java    # системный TextToSpeechService (PCM в SynthesisCallback)
│       ├── TtsAudioReceiver.java    # локальный HTTP-приёмник WAV-чанков для системного TTS
│       └── SpeakService.java        # foreground-сервис: HTTP-приём чанков, очередь, MediaPlayer, MediaSession
└── termux/
    ├── install.sh            # apt/pip внутри Termux
    ├── share-speak.sh        # stdin → speak_share.py
    ├── speak_share.py        # нормализация, нарезка, Silero-воркер, отправка чанков/play
    └── test_speak_share.py   # юнит-тесты Python-части
```

## Тесты

```bash
cd termux
python3 -m unittest test_speak_share -v
```

Тестам нужны `python3` и `numpy`; модель Silero и `torch` для них не требуются.

## Зависимости и версии

- Termux GitHub debug `v0.118.3` arm64-v8a (deb-сборка, `run-as` работает, что нужно для `setup.sh`).
- Termux:API GitHub debug `v0.54.1` — **обязательно debug-сборка с GitHub**, совместимая по подписи с debug Termux; F-Droid Termux:API не встанет с GitHub Termux из-за `sharedUserId`.
- Python из Termux `3.14.x`; `torch==2.15.0` (community wheel `cp314-android_24_arm64_v8a`); `numpy` из apt; `libopenblas`; `ru-normalizr==1.3.0` + `pymorphy3`, `num2words`, `phonenumberslite`, `roman`, `eng-to-ipa`, `DAWG2`.
- Модель: `v5_6_ru.pt`, 147 664 410 байт, sha256 `04cc9b1d08ce38bcaa9d02c488d80d3e6806d17f7eaa7c95982f36a3cbf50b2e`, URL `https://models.silero.ai/models/tts/ru/v5_6_ru.pt`.
- Лицензии: см. [CREDITS.md](CREDITS.md). Silero v5_6_ru — **CC BY-NC-SA 4.0** (некоммерческое использование).

## Решение проблем

- **Шара/буфер не реагируют после перезагрузки или «Остановить Termux»** — открой Termux один раз; `allow-external-apps` должно быть `true` в `~/.termux/termux.properties`; приложение должно иметь разрешение `com.termux.permission.RUN_COMMAND` (`adb shell pm grant dev.kwtts.sharespeak com.termux.permission.RUN_COMMAND`).
- **В шторке нет уведомления** — проверь, что у приложения разрешены уведомления (Android 13+ может спросить `POST_NOTIFICATIONS`), и не отключён канал «Озвучивание».
- **`pip install torch` не находит колесо** — нужен именно Termux Python 3.14 (cp314) на arm64; проверь `python -V`, `uname -m`. В `termux/install.sh` версия зафиксирована `torch==2.15.0`; при обновлении Python/Termux колесо придётся обновить.
- **`ru-normalizr` падает `struct.error` в `dawg`** — убери/переименуй `dawg*.so` в `site-packages` (это делает `install.sh`), будет использован pure-Python `dawg_python`.
- **Нет звука/ошибка Termux при шаре** — смотри `~/tts/speak.log`; если Termux принудительно остановлен, открой его; при необходимости `adb shell am force-stop dev.kwtts.sharespeak` и запусти шару заново.
- **Порт 38471 занят** — закрой приложение/сервис и запусти заново (`adb shell am force-stop dev.kwtts.sharespeak`).
- **Долго думает перед первым звуком** — ~5–10 с на загрузку модели и синтез; для коротких фраз это нормально.
- **Троттлинг/нагрев телефона** — длинные тексты синтезируются на CPU; делай паузы или короче текст.

## Ограничения

- Голос и скорость выбираются в ярлыке «Настройки»; скорость применяется к следующей озвучке (текущая доигрывает с прежней).
- Системный TTS поддерживает только русский язык (`ru-RU`); системный `pitch` игнорируется, а системная скорость 0.5–2.0× реализуется линейным ресемплингом PCM и может немного менять тембр. Для работы системного TTS нужны Termux, Termux:API и разрешение `RUN_COMMAND`.
- Системный TTS и ярлыки «Озвучить буфер»/«Поделиться» используют один Termux-воркер: одновременный запуск нового запроса отменяет текущий синтез.
- `ru-normalizr` 1.3.0 из PyPI имеет известные мелкие баги (`к одна треть`, `с сто восьмой`, чтение некоторых латинских слов/URL); исправления из C-порта `linux-tts` не портированы.
- Модель `v5_6_ru.pt` и колесо Torch — сторонние артефакты; проверь лицензию Silero перед распространением и учитывай, что колесо собрано энтузиастом.
- `ClipboardActivity` читает буфер только пока окно на переднем плане (ограничение Android 10+); поэтому и сделан ярлык, а не фоновый `termux-clipboard-get`.
- Текст в шаре ограничен размером Intent (~1 МБ); длинные тексты лучше запускать вручную через `share-speak.sh`/`speak_share.py`.