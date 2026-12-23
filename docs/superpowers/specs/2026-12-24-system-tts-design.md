# Системный TTS-движок Silero (Termux)

## Цель

Сделать приложение доступным в системных настройках Android как TTS-движок, чтобы им могли
пользоваться TalkBack, браузеры, читалки и другие приложения. Существующие ярлыки
«Озвучить буфер», «Поделиться» и плеер с уведомлением не меняются.

## Не цели

- не менять текущий streaming в `SpeakService`;
- не поддерживать языки кроме русского (`ru-RU`);
- не поддерживать системный `pitch` (тон);
- не дублировать плеер и уведомление для системного TTS.

## Подход

Новый `SileroTtsService extends TextToSpeechService` объявляется в манифесте с
`android.intent.action.TTS_SERVICE` и разрешением `BIND_TTS_SERVICE`.
`onSynthesizeText` запускает `share-speak.sh` через Termux `RUN_COMMAND` с локальным
loopback HTTP-приёмником (`TtsAudioReceiver`), получает WAV-чанки, извлекает PCM
48 кГц / 16 бит / mono, при необходимости ресемплит под `request.getSpeechRate()` и
синхронно передаёт в `SynthesisCallback.start/audioAvailable/done`. `onStop` закрывает
приёмник и отменяет текущий запрос.

## Голоса и язык

- Язык: `ru`/`rus`, страна `RU`/`RUS`.
- Голоса: `aidar`, `baya`, `kseniya`, `xenia`, `eugene` как `android.speech.tts.Voice`
  с локалью `ru-RU`; имена совпадают с именами Silero.
- Голос по умолчанию при пустом/неизвестном `request.getVoiceName()` берётся из
  `SharedPreferences` `tts_prefs` (`SpeakService.readVoice`).
- `onGetFeaturesForLanguage` сообщает `embeddedTts`.

## Ограничения и риски

- `getSpeechRate()`: 100 = 1.0×, ограничение 0.5–2.0×; реализуется линейным ресемплингом
  PCM (может слегка менять тембр). `getPitch()` игнорируется.
- Запуск Termux из фонового TTS-сервиса зависит от разрешения `RUN_COMMAND`, установленного
  Termux и фоновых ограничений Android; при ошибке — `callback.error(...)`, без зависания.
  Проверить на Huawei.
- Один запрос синтеза за раз (синтез идёт на synthesis thread `TextToSpeechService`);
  `onStop` потокобезопасно закрывает приёмник.
- Поддерживается только WAV PCM 16-bit mono 48 кГц; иначе ошибка синтеза.
