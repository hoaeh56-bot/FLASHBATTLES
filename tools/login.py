"""Один раз войти в аккаунт-покупатель:  python tools/login.py  (код придёт в Flashgram)"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config, market
m = market.Market(config.load())
if not m.configured():
    sys.exit("Впиши GB_API_ID и GB_API_HASH в .env")
m.login_interactive()
