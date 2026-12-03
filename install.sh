#!/usr/bin/env bash
# Встановлення на Linux/macOS (VPS, Raspberry Pi, ноутбук): віртуальне середовище + залежності.
set -euo pipefail
cd "$(dirname "$0")"
python3 -m venv .venv
.venv/bin/pip install --upgrade pip -q
.venv/bin/pip install -r requirements.txt -q
[ -f config.yaml ] || cp config.example.yaml config.yaml
[ -f .env ] || { cp .env.example .env; chmod 600 .env; }
echo "Готово. Далі: впишіть TG_API_ID/TG_API_HASH у .env, потім ./run.sh --login і ./run.sh --dry-run -v"
