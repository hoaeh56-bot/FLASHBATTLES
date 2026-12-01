"""Один раз войти в аккаунт выдачи:  python tools/login.py"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config, giver
g = giver.Giver(config.load())
if not g.configured():
    sys.exit("Впиши GB_API_ID и GB_API_HASH в .env")
g.login_interactive()
