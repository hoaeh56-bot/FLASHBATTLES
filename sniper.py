"""Секретный снайпер владельца: каждую секунду обходит рынок и сразу покупает дешёвые лоты за звёзды аккаунта-покупателя."""
import threading
import time
import traceback

import db


class Sniper:
    def __init__(self, market, notify, admin, cfg):
        self.m, self.notify, self.admin = market, notify, admin
        self.interval = float(cfg.get("SNIPE_INTERVAL") or 1.0)
        self.on = True                      # общий выключатель
        self.ticks = 0
        self.last_err = ""
        self.last_tick = 0.0
        self._cat_ts = 0.0
        self._cat = []
        self._err_ts = 0.0

    def collections(self, rules):
        if any(r["gift_id"] == "*" for r in rules):
            if time.time() - self._cat_ts > 120:
                self._cat = [g for g in self.m.catalog()]
                self._cat_ts = time.time()
            pool = [g["id"] for g in self._cat if g.get("upgrade") or g.get("resell_min")] or [g["id"] for g in self._cat]
            return set(pool) | {r["gift_id"] for r in rules if r["gift_id"] != "*"}
        return {r["gift_id"] for r in rules}

    def tick(self):
        rules = db.snipes_active()
        if not rules or not self.on:
            return
        gids = sorted(self.collections(rules))
        res = self.m.listings_many(gids, 10)
        hits = []
        for gid, items in res.items():
            if isinstance(items, Exception):
                self.last_err = f"{gid}: {type(items).__name__}: {items}"
                continue
            for it in items:
                for r in rules:
                    if r["gift_id"] not in ("*", str(gid)):
                        continue
                    if it["price"] > r["pmax"] or (r["pmin"] and it["price"] < r["pmin"]):
                        continue
                    hits.append((it["price"], it, r))
                    break
        hits.sort(key=lambda h: h[0])                                  # самые дешёвые первыми
        for price, it, r in hits:
            r2 = db.snipe_get(r["id"])
            if not r2 or not r2["on_"] or (r2["qty"] and r2["got"] >= r2["qty"]):
                continue
            if not db.seen_add(f"S:{it['slug']}"):                     # уже пробовали этот лот
                continue
            self.grab(it, r2)

    def grab(self, it, r):
        t0 = time.time()
        try:
            paid = self.m.buy(it["slug"], self.admin, "", it["price"], self_ok=True)
        except Exception as e:
            self.last_err = f"{it['slug']}: {type(e).__name__}: {e}"
            print("снайпер: не купил", self.last_err)
            if time.time() - self._err_ts > 20:                         # не заваливаем сообщениями
                self._err_ts = time.time()
                self.notify(self.admin, f"⚠️ Не смог купить {it['title']} #{it['num']} за {it['price']}⭐: {e}")
            return
        db.snipe_got(r["id"])
        parts = [f"⚡ <b>Поймал!</b> {it['title']} #{it['num']} — {paid}⭐ ({time.time() - t0:.1f} с)"]
        for k, n in (("model", "Модель"), ("backdrop", "Фон"), ("symbol", "Узор")):
            if it.get(k):
                parts.append(f"{n}: {it[k]}")
        self.notify(self.admin, "\n".join(parts))

    def loop(self):
        while True:
            t = time.time()
            try:
                self.tick()
                self.ticks += 1
                self.last_tick = time.time()
            except Exception as e:
                self.last_err = f"{type(e).__name__}: {e}"
                traceback.print_exc()
                time.sleep(3)
            time.sleep(max(0.05, self.interval - (time.time() - t)))

    def start(self):
        threading.Thread(target=self.loop, daemon=True).start()
