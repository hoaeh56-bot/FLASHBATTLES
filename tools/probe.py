"""Диагностика: python tools/probe.py [gift_id]  -> probe.json (каталог и рынок как их отдаёт сервер). Пришли файл разработчику."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config, market
m = market.Market(config.load())
if not m.start():
    sys.exit("аккаунт не готов: " + m.error)
out = {}
try:
    cat = m.catalog(); out["catalog"] = cat[:30]; out["catalog_total"] = len(cat)
    gid = sys.argv[1] if len(sys.argv) > 1 else (cat[0]["id"] if cat else "")
    out["gift_id"] = gid
    out["listings"] = m.listings(gid, 20) if gid else []
    from telethon import functions
    raw = m.run(m.client(functions.payments.GetStarGiftsRequest(hash=0)))
    out["raw_first"] = str(raw.gifts[0]) if getattr(raw, "gifts", None) else str(raw)[:2000]
    if gid:
        r = m.run(m.client(functions.payments.GetResaleStarGiftsRequest(gift_id=int(gid), offset="", limit=3, sort_by_price=True)))
        out["raw_resale"] = str(r)[:6000]
    out["stars"] = m.stars()
except Exception as e:
    out["error"] = f"{type(e).__name__}: {e}"
json.dump(out, open("probe.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=str)
print("готово: probe.json", out.get("error", ""))
