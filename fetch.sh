#!/usr/bin/env bash
# Общие функции скачивания с проверкой sha256 (подключаются из setup.sh и build-apk.sh).

hash_file() {
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum "$1" | awk '{print $1}'
    else
        shasum -a 256 "$1" | awk '{print $1}'
    fi
}

fetch() {
    local url="$1" out="$2" sha="${3:-}"
    if [ -s "$out" ]; then
        if [ -z "$sha" ] || [ "$(hash_file "$out")" = "$sha" ]; then return 0; fi
        echo "Кэш не совпал по sha256, качаю заново: $(basename "$out")"
        rm -f "$out"
    fi
    echo "Скачиваю $(basename "$out") ..."
    if ! curl -L --fail --retry 3 --progress-bar -o "$out.part" "$url"; then
        rm -f "$out.part"
        return 1
    fi
    if [ -n "$sha" ]; then
        local actual
        actual="$(hash_file "$out.part")"
        if [ "$actual" != "$sha" ]; then
            rm -f "$out.part"
            echo "ОШИБКА: sha256 $(basename "$out"): ожидался $sha, получен $actual" >&2
            return 1
        fi
    fi
    mv "$out.part" "$out"
}
