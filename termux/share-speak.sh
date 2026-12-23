#!/data/data/com.termux/files/usr/bin/bash
# Входная точка для «Поделиться»: читает текст из stdin, зовёт speak_share.py.
# Работает и из приложения-шары, и из intent, и вручную: cat file.txt | ./share-speak.sh
set -u
export PREFIX=/data/data/com.termux/files/usr
export HOME=/data/data/com.termux/files/home
export PATH="$PREFIX/bin:$PATH"
export LD_LIBRARY_PATH="$PREFIX/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export TMPDIR="${TMPDIR:-$PREFIX/tmp}"
DIR="$(cd "$(dirname "$0")" && pwd)"
TMP="$(mktemp -t speak.XXXXXX.txt)"
PIDFILE="$DIR/.speak.pid"
child=""
cleanup() {
    rm -f "$TMP"
    if [ -n "$child" ] && [ "$(cat "$PIDFILE" 2>/dev/null || true)" = "$child" ]; then
        rm -f "$PIDFILE"
    fi
}
trap cleanup EXIT

if [ ! -t 0 ]; then
    cat > "$TMP"
fi
if [ ! -s "$TMP" ] && [ $# -gt 0 ] && [ "${1#-}" = "$1" ]; then
    printf '%s' "$1" > "$TMP"
    shift
fi

# в фоне (из шары) вывод некуда показать — пишем в лог
if [ ! -t 1 ]; then
    LOG="$DIR/speak.log"
    if [ -f "$LOG" ] && [ "$(wc -c < "$LOG" 2>/dev/null || echo 0)" -gt 262144 ]; then
        if tail -c 65536 "$LOG" > "$LOG.tmp" 2>/dev/null; then
            cat "$LOG.tmp" > "$LOG"
            rm -f "$LOG.tmp"
        fi
    fi
    exec >> "$LOG" 2>&1
    echo "=== $(date '+%F %T') ==="
fi

if [ -f "$PIDFILE" ]; then
    old="$(cat "$PIDFILE" 2>/dev/null || true)"
    case "$old" in
        ''|*[!0-9]*) ;;
        *) if grep -qa speak_share.py "/proc/$old/cmdline" 2>/dev/null; then
               kill "$old" 2>/dev/null || true
           fi ;;
    esac
fi
if [ -s "$TMP" ]; then
    python3 "$DIR/speak_share.py" "$TMP" "$@" &
else
    python3 "$DIR/speak_share.py" "$@" &
fi
child=$!
echo "$child" > "$PIDFILE"
wait "$child"