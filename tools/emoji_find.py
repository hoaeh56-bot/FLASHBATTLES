"""Ищет премиум-эмодзи в наборах Flashgram и сохраняет emoji.json:  python tools/emoji_find.py"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config, emojis, giver
g = giver.Giver(config.load())
if not g.start():
    sys.exit("аккаунт не готов: " + g.error)
try:
    found, n = emojis.discover(g)
    print(f"наборов просмотрено: {n}, найдено эмодзи: {len(found)} из {len(emojis.WANT)} -> {emojis.PATH}")
    print("нет:", [x for x in emojis.WANT if x not in found])
except Exception as ex:
    print("не вышло:", type(ex).__name__, ex)
