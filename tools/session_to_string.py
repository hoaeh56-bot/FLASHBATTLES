"""Файл сессии -> строка для хоста:  python tools/session_to_string.py ~/flash_battle/gb.session
Результат вставь в переменную GB_SESSION_STRING на хосте. Это секрет: кто её знает, управляет аккаунтом."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import market
p = sys.argv[1] if len(sys.argv) > 1 else "acc.session"
print(market.session_string(os.path.expanduser(p)))
