"""Файл сессии -> строка для хоста:  python tools/session_to_string.py ~/flash_battle/gb.session  (секрет!)"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import giver
print(giver.session_string(os.path.expanduser(sys.argv[1] if len(sys.argv) > 1 else "give.session")))
