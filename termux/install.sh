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
apt-get -o Dpkg::Options::=--force-confdef \
        -o Dpkg::Options::=--force-confold \
        install -y python python-pip ffmpeg libopenblas python-numpy termux-api

echo "[2/4] PyTorch 2.15.0 (community wheel для Termux Android arm64)"
# ВАЖНО: с этого стороннего индекса берём только torch и без зависимостей.
pip install --disable-pip-version-check --no-cache-dir \
    --index-url https://nsyhykui.github.io/python_wheels_for_termux/simple/ \
    --no-deps 'torch==2.15.0'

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