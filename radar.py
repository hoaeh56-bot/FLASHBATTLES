"""Фоновый опрос: новые подарки в каталоге + рынок по фильтрам пользователей + автопокупка."""
import threading
import time
import traceback

import db
import market as mk

PER_POLL_CAP = 3            # не больше стольких уведомлений по одному фильтру за проход (чтобы не завалить)


class Radar:
    def __init__(self, market, notify, cfg):
        self.market, self.notify = market, notify
        self.new_poll = int(cfg.get("NEW_POLL") or 30)
        self.mk_poll = int(cfg.get("MARKET_POLL") or 12)
        self.buy_lock = threading.Lock()
        self.last_err = ""

    # ---------- форматирование ----------
    @staticmethod
    def gift_line(g):
        tag = "💎 КОЛЛЕКЦИОННЫЙ" if g.get("upgrade") else "🎁"
        left = ""
        if g.get("limited") and g.get("total"):
            left = f"\nОсталось: {g.get('remains')} из {g['total']}"
        return f"{tag}\n<b>{g['title']}</b> — {g['stars']}⭐{left}"

    @staticmethod
    def item_line(it):
        parts = [f"<b>{it['title']} #{it['num']}</b> — {it['price']}⭐"]
        for k, n in (("model", "Модель"), ("backdrop", "Фон"), ("symbol", "Узор")):
            if it.get(k):
                parts.append(f"{n}: {it[k]}")
        return "\n".join(parts)

    # ---------- новые подарки ----------
    def poll_catalog(self):
        cat = self.market.catalog()
        first = db.seen_count("G:") == 0
        for g in cat:
            if db.seen_add(f"G:{g['id']}") and not first:
                text = "🆕 <b>Новый подарок в магазине!</b>\n" + self.gift_line(g)
                for uid in db.users_notify_new():
                    self.notify(uid, text)

    # ---------- рынок ----------
    @staticmethod
    def match(f, it):
        if str(f["gift_id"]) != str(it["gift_id"]):
            return False
        for k in ("model", "backdrop", "symbol"):
            if f[k] and f[k].strip().lower() != (it.get(k) or "").strip().lower():
                return False
        if f["pmin"] and it["price"] < f["pmin"]:
            return False
        if f["pmax"] and it["price"] > f["pmax"]:
            return False
        return True

    def poll_market(self):
        groups = {}
        for f in db.active_filters():
            groups.setdefault(str(f["gift_id"]), []).append(f)
        for gid, fs in groups.items():
            try:
                items = self.market.listings(gid, 100)
            except Exception as e:
                self.last_err = f"рынок {gid}: {type(e).__name__}: {e}"
                print(self.last_err)
                continue
            for f in fs:
                sent = 0
                for it in items:                                   # от дешёвых к дорогим
                    if sent >= PER_POLL_CAP:
                        break
                    if not self.match(f, it):
                        continue
                    if not db.seen_add(f"L:{f['id']}:{it['slug']}:{it['price']}"):
                        continue
                    sent += 1
                    self.on_hit(f, it)

    def on_hit(self, f, it):
        uid = f["uid"]
        if f["auto"]:
            self.buy(uid, f, it["slug"], it["title"], it["price"], auto=True, desc=self.item_line(it))
        else:
            self.notify(uid, "🔔 <b>Появился подарок по фильтру</b>\n" + self.item_line(it),
                        buy=(f["id"], it["slug"], it["price"]))

    # ---------- покупка (авто и по кнопке) ----------
    def buy(self, uid, f, slug, title, price, auto=False, desc=""):
        """Списывает звёзды пользователя, покупает на него, при любой ошибке возвращает звёзды. Возвращает True/False."""
        u = db.get_user(uid)
        with self.buy_lock:                                       # покупки по одной: баланс аккаунта общий
            if not db.debit(uid, price, "buy", f"b:{uid}:{slug}:{time.time()}"):
                self.notify(uid, f"❌ Не хватает звёзд на покупку {title} за {price}⭐. Баланс: {db.bal(uid)}⭐ — пополни в разделе «Баланс».")
                return False
            bid = db.buy_new(uid, f["id"] if f else 0, slug, title, price)
            try:
                paid = self.market.buy(slug, uid, (u["uname"] if u else ""), price)
            except Exception as e:
                db.credit(uid, price, "refund", f"r:{bid}")
                db.buy_set(bid, "fail", err=f"{type(e).__name__}: {e}")
                print(f"покупка {slug} для {uid} не удалась: {type(e).__name__}: {e}")
                self.notify(uid, f"❌ Не удалось купить {title} за {price}⭐: {e}\nЗвёзды вернулись на баланс.")
                return False
            if paid < price:
                db.credit(uid, price - paid, "refund", f"d:{bid}")
            db.buy_set(bid, "done", price=paid)
            self.notify(uid, f"✅ <b>Куплено{' автоматически' if auto else ''}!</b>\n{desc or title}\nСписано: {paid}⭐. Подарок уже у тебя. Баланс: {db.bal(uid)}⭐")
            return True

    # ---------- цикл ----------
    def loop(self):
        t_new = t_clean = 0.0
        while True:
            try:
                now = time.time()
                if now - t_new >= self.new_poll:
                    t_new = now
                    self.poll_catalog()
                self.poll_market()
                if now - t_clean > 3600:
                    t_clean = now
                    db.seen_cleanup()
                self.last_err = ""
            except Exception as e:
                self.last_err = f"{type(e).__name__}: {e}"
                traceback.print_exc()
            time.sleep(self.mk_poll)

    def start(self):
        threading.Thread(target=self.loop, daemon=True).start()
