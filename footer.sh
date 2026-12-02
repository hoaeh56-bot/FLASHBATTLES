#!/data/data/com.termux/files/usr/bin/bash
# Плагин подписи под постами. Первый раз:  python footer_plugin.py login
cd "$(dirname "$0")"
termux-wake-lock 2>/dev/null
trap 'exit 0' INT TERM
while true; do
  python footer_plugin.py
  echo "Плагин остановился, перезапуск через 5 секунд (Ctrl+C чтобы выйти)..."
  sleep 5
done
