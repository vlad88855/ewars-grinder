#!/usr/bin/env bash
# Запуск на Linux/macOS. Приклади: ./run.sh --dry-run -v | ./run.sh --live | ./run.sh --login
# Аварійне завершення (код 1) — перезапуск через 60 с; 0 (штатна зупинка) і 2 (налаштування) — вихід.
cd "$(dirname "$0")"
PY=python3
[ -x .venv/bin/python ] && PY=.venv/bin/python
while true; do
  "$PY" -m grinder "$@"
  code=$?
  [ "$code" -eq 1 ] || exit "$code"
  echo "[run.sh] Гріндер аварійно завершився — перезапуск через 60 с (Ctrl+C щоб скасувати)"
  sleep 60
done
