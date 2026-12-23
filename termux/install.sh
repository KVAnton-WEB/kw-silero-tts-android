#!/data/data/com.termux/files/usr/bin/bash
# Установка зависимостей Silero TTS в Termux (запускается из setup.sh или вручную в Termux).
set -euo pipefail

export PREFIX=/data/data/com.termux/files/usr
export HOME=/data/data/com.termux/files/home
export PATH="$PREFIX/bin:$PATH"
export LD_LIBRARY_PATH="$PREFIX/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export TMPDIR="$PREFIX/tmp"
export DEBIAN_FRONTEND=noninteractive
export PIP_CACHE_DIR="$HOME/.cache/pip"
mkdir -p "$TMPDIR" "$PIP_CACHE_DIR"

echo "[1/4] apt: python, python-pip, ffmpeg, openblas, numpy, termux-api"
apt-get update -qq
# репозиторий Termux новее закреплённого bootstrap (libc++): обновляем базу до установки ffmpeg
apt-get -o Dpkg::Options::=--force-confdef \
        -o Dpkg::Options::=--force-confold upgrade -y
apt-get -o Dpkg::Options::=--force-confdef \
        -o Dpkg::Options::=--force-confold \
        install -y python python-pip ffmpeg libopenblas python-numpy termux-api

echo "[2/4] PyTorch 2.15.0 (community wheel для Termux Android arm64)"
TORCH_URL="https://github.com/nsyhykui/python_wheels_for_termux/releases/download/wheels-torch/torch-2.15.0-cp314-cp314-android_24_arm64_v8a.whl"
TORCH_SHA="3e64e7d6a5ae83aeba40e6b53ce52af76fc27bfc197b7873258c0c6ae3aba8b3"
TORCH_WHEEL="$PIP_CACHE_DIR/torch-2.15.0-cp314-cp314-android_24_arm64_v8a.whl"
if [ ! -f "$TORCH_WHEEL" ] || [ "$(sha256sum "$TORCH_WHEEL" | awk '{print $1}')" != "$TORCH_SHA" ]; then
    rm -f "$TORCH_WHEEL.part"
    python - "$TORCH_URL" "$TORCH_WHEEL.part" <<'PY'
import sys
import urllib.request

urllib.request.urlretrieve(sys.argv[1], sys.argv[2])
PY
    ACTUAL="$(sha256sum "$TORCH_WHEEL.part" | awk '{print $1}')"
    if [ "$ACTUAL" != "$TORCH_SHA" ]; then
        rm -f "$TORCH_WHEEL.part"
        echo "ОШИБКА: sha256 torch: ожидался $TORCH_SHA, получен $ACTUAL" >&2
        exit 1
    fi
    mv "$TORCH_WHEEL.part" "$TORCH_WHEEL"
fi
pip install --disable-pip-version-check --no-cache-dir --no-deps "$TORCH_WHEEL"

echo "[3/4] Python-зависимости и ru-normalizr"
pip install --disable-pip-version-check --no-cache-dir \
    'typing_extensions>=4.13' filelock 'sympy>=1.13.3' networkx fsspec \
    jinja2 'setuptools>=77.0.3' 'ru-normalizr==1.3.0'

echo "[4/4] отключаю C-расширение dawg (на Android/Python 3.14 падает struct.error)"
shopt -s nullglob
for f in "$PREFIX"/lib/python*/site-packages/dawg*.so; do
    mv "$f" "$f.disabled"
    echo "disabled: $f"
done

python - <<'PY'
import time
from ru_normalizr import Normalizer, NormalizeOptions
t0 = time.time()
n = Normalizer(NormalizeOptions.tts())
print("ru-normalizr OK:", n.normalize("01.06.2026, 3 кг 500 г"))
import torch, numpy
print("torch OK:", torch.__version__, "numpy:", numpy.__version__)
PY
echo "Готово."