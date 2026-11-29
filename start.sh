#!/data/data/com.termux/files/usr/bin/bash
# Запуск с авто-перезапуском. Остановить: Ctrl+C
cd "$(dirname "$0")"
termux-wake-lock 2>/dev/null
trap 'exit 0' INT TERM
while true; do
  python bot.py
  echo "Бот остановился, перезапуск через 5 секунд (Ctrl+C чтобы выйти)..."
  sleep 5
done
