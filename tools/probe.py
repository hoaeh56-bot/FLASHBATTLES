"""Диагностика: python tools/probe.py -> probe.json (склад NFT, каталог подарков, звёзды). Пришли файл разработчику."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config, giver
g = giver.Giver(config.load())
if not g.start():
    sys.exit("аккаунт не готов: " + g.error)
out = {"who": g.who()}
for name, fn in (("stars", g.stars), ("stock", g.stock), ("catalog", g.catalog)):
    try:
        v = fn()
        out[name] = v[:40] if isinstance(v, list) else v
        if isinstance(v, list):
            out[name + "_total"] = len(v)
    except Exception as e:
        out[name + "_error"] = f"{type(e).__name__}: {e}"
json.dump(out, open("probe.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=str)
print("готово: probe.json")
