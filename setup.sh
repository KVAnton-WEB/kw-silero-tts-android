#!/usr/bin/env bash
# Автоматическое развёртывание на подключённом по ADB Android-телефоне.
# Использование: ./setup.sh  (модель можно указать: SILERO_MODEL=/path/to/v5_6_ru.pt ./setup.sh)
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
. "$ROOT/fetch.sh"
ADB="${ADB:-adb}"
CACHE="$ROOT/.cache"
mkdir -p "$CACHE"

TERMUX_URL="https://github.com/termux/termux-app/releases/download/v0.118.3/termux-app_v0.118.3%2Bgithub-debug_arm64-v8a.apk"
TERMUX_SHA="72fdb596045116bf5ba1b5bdf5b26fddb9acc0bd074ad9f2da9eb0ae85e83a4e"
TERMUX_API_URL="https://github.com/termux/termux-api/releases/download/v0.54.1/termux-api-app_v0.54.1%2Bgithub.debug.apk"
TERMUX_API_SHA="9e94ee452f9483ac80bfce2556b54645255a3809455ca044dc98221003be452e"
MODEL_URL="https://models.silero.ai/models/tts/ru/v5_6_ru.pt"
MODEL_SHA="04cc9b1d08ce38bcaa9d02c488d80d3e6806d17f7eaa7c95982f36a3cbf50b2e"
TERMUX_HOME="/data/data/com.termux/files/home"

die() { echo "ОШИБКА: $*" >&2; exit 1; }
step() { echo; echo "=== $* ==="; }

MODE="full"
case "${1:-}" in
    "") ;;
    --update) MODE="update" ;;
    -h|--help) echo "Использование: $0 [--update]"; exit 0 ;;
    *) die "неизвестный аргумент: $1 (см. $0 --help)" ;;
esac

push_termux() {
    local src="$1" dst="$2"
    "$ADB" shell "run-as com.termux sh -c 'cat > $dst'" < "$src"
}

push_scripts() {
    "$ADB" shell "run-as com.termux sh -c 'mkdir -p $TERMUX_HOME/tts $TERMUX_HOME/.termux'"
    for f in speak_share.py share-speak.sh; do
        push_termux "$ROOT/termux/$f" "$TERMUX_HOME/tts/$f"
    done
    "$ADB" shell "run-as com.termux sh -c 'chmod 755 $TERMUX_HOME/tts/share-speak.sh $TERMUX_HOME/tts/speak_share.py; rm -f $TERMUX_HOME/tts/tts_book.py $TERMUX_HOME/tts/tts_prep.py $TERMUX_HOME/tts/__pycache__/tts_book.*.pyc $TERMUX_HOME/tts/__pycache__/tts_prep.*.pyc'"
}

stop_worker() {
    local sock="$TERMUX_HOME/tts/.speak.sock"
    "$ADB" shell "run-as com.termux sh -c 'pkill -f \"[s]peak_share.py --serve\" || true'" || true
    for _ in $(seq 1 15); do
        "$ADB" shell "run-as com.termux sh -c 'test -e $sock'" >/dev/null 2>&1 || return 0
        sleep 1
    done
    "$ADB" shell "run-as com.termux sh -c 'pkill -9 -f \"[s]peak_share.py --serve\" 2>/dev/null || true; rm -f $sock'" || true
}

$ADB get-state >/dev/null 2>&1 || die "Android-устройство не найдено. Включи отладку по USB и подтверди доступ."
[ -f "$ROOT/apk/ozvuchit-termux.apk" ] || die "нет apk/ozvuchit-termux.apk (собери ./build-apk.sh)"

if [ "$MODE" = "update" ]; then
    "$ADB" shell "run-as com.termux sh -c 'test -x files/usr/bin/bash'" >/dev/null 2>&1 || \
        die "Termux не инициализирован: сначала запусти ./setup.sh"

    step "1/4 Устанавливаю APK"
    "$ADB" install -r --no-incremental "$ROOT/apk/ozvuchit-termux.apk" >/dev/null || \
        die "не удалось установить apk/ozvuchit-termux.apk"

    step "2/4 Обновляю скрипты в ~/tts (зависимости и модель не трогаю)"
    push_scripts

    step "3/4 Останавливаю старый TTS-воркер"
    stop_worker
    "$ADB" shell pm grant dev.kwtts.sharespeak com.termux.permission.RUN_COMMAND 2>/dev/null || true
    "$ADB" shell pm grant dev.kwtts.sharespeak android.permission.POST_NOTIFICATIONS 2>/dev/null || true

    step "4/4 Проверка"
    "$ADB" shell "run-as com.termux sha256sum $TERMUX_HOME/tts/speak_share.py $TERMUX_HOME/tts/share-speak.sh"
    "$ADB" shell 'dumpsys package dev.kwtts.sharespeak | grep -E "versionName|RUN_COMMAND" | head -3'
    cat <<'EOF'

Готово (обновление)!
APK и скрипты Termux обновлены, зависимости, модель и настройки Termux не менялись.
EOF
    exit 0
fi

[ -f "$ROOT/termux/install.sh" ] || die "нет termux/install.sh"

step "1/7 Скачиваю Termux, Termux:API и модель"
fetch "$TERMUX_URL" "$CACHE/termux.apk" "$TERMUX_SHA"
fetch "$TERMUX_API_URL" "$CACHE/termux-api.apk" "$TERMUX_API_SHA"

if [ -n "${SILERO_MODEL:-}" ]; then
    MODEL="$SILERO_MODEL"
elif [ -f "$ROOT/model/v5_6_ru.pt" ]; then
    MODEL="$ROOT/model/v5_6_ru.pt"
else
    fetch "$MODEL_URL" "$CACHE/v5_6_ru.pt" "$MODEL_SHA"
    MODEL="$CACHE/v5_6_ru.pt"
fi
[ -f "$MODEL" ] || die "модель Silero не найдена: $MODEL"
MODEL_ACTUAL="$(hash_file "$MODEL")"
[ "$MODEL_ACTUAL" = "$MODEL_SHA" ] || die "sha256 модели не совпадает с ожидаемым $MODEL_SHA (получен $MODEL_ACTUAL)"

step "2/7 Устанавливаю APK (на телефоне при необходимости подтверди установку из неизвестного источника)"
"$ADB" install -r --no-incremental "$CACHE/termux.apk" >/dev/null || die "не удалось установить Termux (если стоит F-Droid-версия с другой подписью — удали её)"
"$ADB" install -r --no-incremental "$CACHE/termux-api.apk" >/dev/null || die "не удалось установить Termux:API (нужна debug-версия с GitHub, совместимая с debug Termux)"
"$ADB" install -r --no-incremental "$ROOT/apk/ozvuchit-termux.apk" >/dev/null || die "не удалось установить apk/ozvuchit-termux.apk"

step "3/7 Инициализирую Termux"
"$ADB" shell am start -n com.termux/.app.TermuxActivity >/dev/null 2>&1 || true
for _ in $(seq 1 60); do
    if "$ADB" shell "run-as com.termux sh -c 'test -x files/usr/bin/bash'" >/dev/null 2>&1; then break; fi
    sleep 1
done
"$ADB" shell "run-as com.termux sh -c 'test -x files/usr/bin/bash'" >/dev/null 2>&1 || \
    die "Termux не инициализировался: открой Termux на телефоне, дождись приглашения и запусти setup.sh снова"

step "4/7 Копирую скрипты и модель в ~/tts"
push_scripts
ACTUAL_DEV="$("$ADB" shell "run-as com.termux sha256sum $TERMUX_HOME/tts/v5_6_ru.pt 2>/dev/null || true" | awk '{print $1}' | tr -d '\r')"
if [ "$ACTUAL_DEV" != "$MODEL_SHA" ]; then
    echo "Копирую модель (~141 МБ)..."
    push_termux "$MODEL" "$TERMUX_HOME/tts/v5_6_ru.pt"
fi

step "5/7 Устанавливаю зависимости внутри Termux (python, torch, ru-normalizr; это несколько минут)"
push_termux "$ROOT/termux/install.sh" "$TERMUX_HOME/install.sh"
"$ADB" shell "run-as com.termux sh -c 'chmod 755 $TERMUX_HOME/install.sh'"
"$ADB" shell "run-as com.termux /data/data/com.termux/files/usr/bin/bash $TERMUX_HOME/install.sh"
"$ADB" shell "run-as com.termux rm -f $TERMUX_HOME/install.sh"

step "6/7 Настраиваю Termux: allow-external-apps и разрешения"
cat > "$CACHE/termux_props.sh" <<'EOF'
#!/data/data/com.termux/files/usr/bin/bash
set -eu
P=/data/data/com.termux/files/home/.termux/termux.properties
mkdir -p "$(dirname "$P")"
touch "$P"
if grep -q '^[[:space:]]*allow-external-apps[[:space:]]*=' "$P"; then
    sed -i 's/^[[:space:]]*allow-external-apps[[:space:]]*=.*/allow-external-apps = true/' "$P"
else
    printf '\nallow-external-apps = true\n' >> "$P"
fi
EOF
push_termux "$CACHE/termux_props.sh" "$TERMUX_HOME/termux_props.sh"
"$ADB" shell "run-as com.termux /data/data/com.termux/files/usr/bin/bash $TERMUX_HOME/termux_props.sh"
"$ADB" shell "run-as com.termux rm -f $TERMUX_HOME/termux_props.sh"
# перезапускаем Termux, чтобы он перечитал termux.properties, и оставляем процесс живым
"$ADB" shell am force-stop com.termux
"$ADB" shell am start -n com.termux/.app.TermuxActivity >/dev/null 2>&1 || true
sleep 2
"$ADB" shell pm grant dev.kwtts.sharespeak com.termux.permission.RUN_COMMAND
"$ADB" shell pm grant dev.kwtts.sharespeak android.permission.POST_NOTIFICATIONS 2>/dev/null || true
"$ADB" shell 'dumpsys deviceidle whitelist +com.termux >/dev/null 2>&1; dumpsys deviceidle whitelist +com.termux.api >/dev/null 2>&1; dumpsys deviceidle whitelist +dev.kwtts.sharespeak >/dev/null 2>&1' || true

step "7/7 Проверка"
"$ADB" shell 'dumpsys package dev.kwtts.sharespeak | grep -E "versionName|RUN_COMMAND" | head -3'
"$ADB" shell 'run-as com.termux ls -lh /data/data/com.termux/files/home/tts'

cat <<'EOF'

Готово!
На телефоне:
  • «Озвучить буфер» — читает буфер обмена и озвучивает (для Telegram и др.)
  • «Озвучить (Termux)» в меню «Поделиться» — для приложений с шарой текста
  • «Стоп озвучка» — остановить звук; также кнопки Пауза/Стоп есть в шторке
Если Termux был принудительно остановлен, открой его один раз.
EOF