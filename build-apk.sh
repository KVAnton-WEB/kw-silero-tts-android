#!/usr/bin/env bash
# Сборка Android-приложения без Android Studio/Gradle:
# скачивает JDK 17, build-tools 34 и android.jar в .build и собирает apk/ozvuchit-termux.apk.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
B="$ROOT/.build"
mkdir -p "$B" "$ROOT/apk"

JDK_URL="https://github.com/adoptium/temurin17-binaries/releases/download/jdk-17.0.21.1%2B2/OpenJDK17U-jdk_x64_linux_hotspot_17.0.21.1_2.tar.gz"
BT_URL="https://dl.google.com/android/repository/build-tools_r34-linux.zip"
JAR_URL="https://raw.githubusercontent.com/Sable/android-platforms/master/android-31/android.jar"

fetch() {
    local url="$1" out="$2"
    [ -s "$out" ] && return 0
    echo "Скачиваю $(basename "$out") ..."
    curl -L --fail --retry 3 --progress-bar -o "$out.part" "$url"
    mv "$out.part" "$out"
}

if [ ! -x "$B/jdk/bin/javac" ]; then
    fetch "$JDK_URL" "$B/jdk.tar.gz"
    tar -xzf "$B/jdk.tar.gz" -C "$B"
    mv "$B"/jdk-17* "$B/jdk"
fi
if [ ! -x "$B/android-14/aapt2" ]; then
    fetch "$BT_URL" "$B/bt.zip"
    unzip -q -o "$B/bt.zip" -d "$B"
fi
fetch "$JAR_URL" "$B/android.jar"
chmod +x "$B/android-14/aapt2" "$B/android-14/d8" "$B/android-14/zipalign" "$B/android-14/apksigner"

export JAVA_HOME="$B/jdk"
export PATH="$B/jdk/bin:$PATH"
SRC="$ROOT/android-app/src/dev/kwtts/sharespeak"
MANIFEST="$ROOT/android-app/AndroidManifest.xml"
KEYSTORE="$ROOT/android-app/debug.keystore"

rm -rf "$B/classes" "$B/dexout" "$B/app.unsigned.apk" "$B/app.aligned.apk" "$B/app.apk"
mkdir -p "$B/classes" "$B/dexout"

javac --release 8 -cp "$B/android.jar" -d "$B/classes" "$SRC"/*.java
"$B/android-14/d8" --release --lib "$B/android.jar" --min-api 26 --output "$B/dexout" "$B"/classes/dev/kwtts/sharespeak/*.class
"$B/android-14/aapt2" link -o "$B/app.unsigned.apk" -I "$B/android.jar" --manifest "$MANIFEST"
(cd "$B/dexout" && zip -q "$B/app.unsigned.apk" classes.dex)
"$B/android-14/zipalign" -f 4 "$B/app.unsigned.apk" "$B/app.aligned.apk"
if [ ! -f "$KEYSTORE" ]; then
    keytool -genkeypair -keystore "$KEYSTORE" -storepass android -alias androiddebugkey \
        -keypass android -keyalg RSA -keysize 2048 -validity 10000 \
        -dname 'CN=Android Debug,O=Android,C=US' >/dev/null 2>&1
fi
"$B/android-14/apksigner" sign --ks "$KEYSTORE" --ks-pass pass:android --key-pass pass:android \
    --out "$B/app.apk" "$B/app.aligned.apk"
"$B/android-14/apksigner" verify "$B/app.apk"
cp "$B/app.apk" "$ROOT/apk/ozvuchit-termux.apk"
echo "Готово: $ROOT/apk/ozvuchit-termux.apk"