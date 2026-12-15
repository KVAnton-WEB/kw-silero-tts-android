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
trap 'rm -f "$TMP"' EXIT

if [ ! -t 0 ]; then
    cat > "$TMP"
fi
if [ ! -s "$TMP" ] && [ $# -gt 0 ] && [ "${1#-}" = "$1" ]; then
    printf '%s' "$1" > "$TMP"
    shift
fi

# в фоне (из шары) вывод некуда показать — пишем в лог
if [ ! -t 1 ]; then
    exec >> "$DIR/speak.log" 2>&1
    echo "=== $(date '+%F %T') ==="
fi

if [ -s "$TMP" ]; then
    python3 "$DIR/speak_share.py" "$TMP" "$@"
else
    python3 "$DIR/speak_share.py" "$@"
fi