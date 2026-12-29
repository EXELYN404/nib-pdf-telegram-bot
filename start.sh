#!/usr/bin/env bash
# Launcher Termux: wake-lock, bersihkan temp, auto-restart saat jaringan putus.
set -u

cd "$(dirname "$0")" || exit 1

trap 'echo "[start.sh] dihentikan."; exit 0' INT TERM

if command -v termux-wake-lock >/dev/null 2>&1; then
  termux-wake-lock && echo "[start.sh] termux-wake-lock aktif"
else
  echo "[start.sh] termux-wake-lock tidak ditemukan (bukan Termux?) - dilewati"
fi

mkdir -p temp
find temp -mindepth 1 -delete 2>/dev/null

if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  . ./.env
  set +a
fi

while true; do
  echo "[start.sh] $(date '+%Y-%m-%d %H:%M:%S') menjalankan bot..."
  python bot.py
  code=$?
  echo "[start.sh] bot berhenti (exit $code). Restart dalam 5 detik... (Ctrl+C untuk keluar)"
  sleep 5
done
