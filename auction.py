"""Эвент «перебив»: цена сообщения в чате растёт на 1⭐ с каждой ставкой (сообщением). Когда никто не перебивает idle секунд,
побеждает последний — получает NFT. Цена сообщения ставится аккаунтом выдачи (ему нужны права админа в чате)."""
import json
import re
import threading
import time
import traceback

import db


def slug_from_link(text):
    t = (text or "").strip().split("?")[0].rstrip("/")
    return t.split("/")[-1].strip() if t else ""


def fmt_t(sec):
    sec = int(sec)
    return f"{sec // 60} мин {sec % 60} сек" if sec % 60 and sec >= 60 else (f"{sec // 60} мин." if sec >= 60 else f"{sec} сек.")


def parse_time(tok, default=600):
    """'10' = минуты, '90с'/'90s' = секунды, '2м' = минуты, '1.5' = полторы минуты. Возвращает секунды."""
    t = (tok or "").strip().lower().replace(",", ".")
    if not t:
        return default
    unit = 60
    if t[-1] in "сs":
        unit, t = 1, t[:-1]
    elif t[-1] in "мm":
        t = t[:-1]
    return max(10, int(float(t) * unit))


def _who(uid, uname):
    return f"@{uname}" if uname else f'<a href="tg://user?id={int(uid)}">игрок</a>'


class Auction:
    def __init__(self, acc, say, pic=None, post=None, delete=None):
        self.acc, self.say = acc, say
        self.post, self.delete = post, delete       # post(chat, text)->message_id, delete(chat, message_id): живое табло
        self.pic = pic or say                # pic(chat, text): сообщение с картинкой (старт эвента и победа)
        self.lock = threading.RLock()
        self.st = None
        self.after_price = lambda: 20         # цена сообщения после эвента (бот.py подставляет настройку AFTER_PRICE)
        self.payouts = None                   # очередь призов (payouts.py): финиш выдаёт приз через неё, с запасными вариантами и повторами
        self.notify_admin = lambda t: None
        self._ev = threading.Event()
        self.maxmid = {}                      # chat -> самый большой id сообщения, который видел бот (для отсева старых/запоздавших)
        try:
            self.st = json.loads(db.get("auction") or "null")
        except ValueError:
            self.st = None

    def _save(self):
        db.put("auction", json.dumps(self.st) if self.st else "null")

    def active(self, chat=None):
        return bool(self.st) and (chat is None or int(chat) == int(self.st["chat"]))

    def start(self, chat, link, start_price=20, idle=600, step=1):
        slug = slug_from_link(link)
        if not slug:
            raise ValueError("не вижу ссылку на NFT")
        with self.lock:
            if self.st:
                raise RuntimeError("эвент уже идёт: /per stop — остановить")
            nft = None
            for g in self.acc.stock(max_age=0):
                if (g.get("slug") or "").lower() == slug.lower():
                    nft = g
                    break
            if not nft:
                raise LookupError(f"NFT «{slug}» нет на складе аккаунта выдачи")
            warn = ""
            if nft.get("can_at") and nft["can_at"] > time.time():
                warn = ("⚠️ Этот NFT нельзя передавать до " + time.strftime("%H:%M", time.localtime(nft["can_at"])) + " (ограничение сервера). "
                        "Если эвент закончится раньше, победитель получит запасной NFT или подарок за звёзды.\n")
            try:
                self.acc.set_paid_price(chat, start_price)
            except Exception as e:                              # нет прав админа у аккаунта: эвент идёт без платных сообщений, ставка = сообщение
                print("цена сообщения не поставлена:", type(e).__name__, e)
                virtual = True
                warn += ("⚠️ Аккаунту выдачи нужны права админа в чате (изменение платных сообщений) — сообщения остаются бесплатными, "
                        "перебив идёт «виртуально»: ставка = любое сообщение, цена растёт на табло.")
            else:
                virtual = False
            self.st = {"chat": int(chat), "slug": nft["slug"], "title": f"{nft['title']} #{nft['num']}", "price": int(start_price),
                       "start": int(start_price), "leader": None, "uname": "", "bids": 0, "last": time.time(), "idle": int(idle),
                       "began": time.time(), "step": int(step), "income": 0, "virtual": virtual, "base_mid": self.maxmid.get(int(chat), 0), "last_mid": 0}
            self._save()
        self.pic(chat, f"🔥 <b>Эвент «Перебив»!</b>\nПриз: 💎 <b>{self.st['title']}</b>\n{'Каждое сообщение в чате — ставка, она растёт' if virtual else 'Каждое сообщение в чате стоит ⭐ и дорожает'} на {step}⭐ с каждой ставкой.\n"
                       f"Сейчас: <b>{start_price}⭐</b>. Если никто не перебьёт {fmt_t(idle)} — побеждает последний!\n🚫 Админы чата в эвенте не участвуют.")
        self.board(chat)
        return warn

    def on_message(self, uid, uname, chat, mid, text):
        """True, если сообщение учтено как ставка."""
        with self.lock:
            st = self.st
            if not st or int(chat) != st["chat"]:
                return False
            mid = int(mid or 0)
            if mid and (mid <= st.get("base_mid", 0) or mid <= st.get("last_mid", 0)):
                return False                       # сообщение старее начала эвента или старее текущей ставки — не ставка
            st["last_mid"] = max(mid, st.get("last_mid", 0))
            if st["leader"] and int(uid) == int(st["leader"]):
                return True                        # лидер пишет ещё раз: не ставка, таймер и цена не меняются, пока его не перебили
            paid = st["price"]
            prev = (st["leader"], st["uname"])
            st["leader"], st["uname"] = int(uid), uname or ""
            st["bids"] += 1
            st["price"] = paid + st.get("step", 1)
            st["income"] = st.get("income", 0) + paid
            try:
                db.inc_add("auction", paid, chat)
            except Exception:
                pass
            st["last"] = time.time()
            self._save()
            nxt = st["price"]
        head = f"⚔️ {_who(uid, uname)} перебил {_who(*prev)}!" if prev[0] and prev[0] != int(uid) else f"⚡ {_who(uid, uname)} делает ставку!"
        self.st["head"] = head
        self._ev.set()                              # цена и табло обновит фоновый поток — ставка регистрируется мгновенно
        return True

    def _worker(self):
        while True:
            self._ev.wait()
            self._ev.clear()
            try:
                st = self.st
                if not st:
                    continue
                chat = st["chat"]
                if not st.get("virtual"):
                    try:
                        self.acc.set_paid_price(chat, st["price"])
                    except Exception as e:
                        print("не поднял цену:", type(e).__name__, e)
                head = st.pop("head", "") if self.st is st else ""
                self.board(chat, head)
            except Exception:
                traceback.print_exc()

    def board(self, chat, head=""):
        """Табло: удаляет прошлое сообщение и ставит новое с лидером и временем до конца."""
        st = self.st
        if not st:
            return
        with self.lock:
            old = st.get("board")
            left = max(0, st["idle"] - (time.time() - st["last"]))
            shown = max(0, int(round(left / 10.0)) * 10) if left > 10 else int(left)     # табло тикает: 60 → 50 → 40 …
            mm, ss = divmod(shown, 60)
            tail = "\n🚨 <b>Последние секунды! Перебей, иначе победит лидер!</b>" if left <= 10 else "\n💬 Любое сообщение — ставка: таймер начнётся заново."
            lead = _who(st["leader"], st["uname"]) if st["leader"] else "пока никого"
            txt = ((head + "\n\n") if head else "") + (f"🔥 <b>Перебив</b> · 💎 {st['title']}\n👑 Лидер: {lead}\n💰 " + (f"Ставка: {st['price'] - st.get('step', 1)}⭐ · следующая {st['price']}⭐" if st["leader"] else f"Цена сообщения: {st['price']}⭐") + "\n"
                                                 f"⏳ До победы лидера: <b>{mm}:{ss:02d}</b>" + tail)
        if True:
            if old and self.delete:
                try:
                    self.delete(chat, old)
                except Exception:
                    pass
            new = None
            try:
                new = self.post(chat, txt) if self.post else self.say(chat, txt)
            except Exception as e:
                print("табло:", type(e).__name__, e)
            if self.st is not st:                      # эвент закончился, пока табло отправлялось — убираем лишнее
                if new and self.delete:
                    try:
                        self.delete(chat, new)
                    except Exception:
                        pass
                return
            st["board"] = new
            st["board_t"] = time.time()
            self._save()

    def stop(self, reason="Эвент остановлен"):
        with self.lock:
            st, self.st = self.st, None
            self._save()
        if st and st.get("board") and self.delete:
            try:
                self.delete(st["chat"], st["board"])
            except Exception:
                pass
        if st:
            try:
                self.acc.set_paid_price(st["chat"], self.after_price())
            except Exception as e:
                print("не сбросил цену:", type(e).__name__, e)
            self.say(st["chat"], "⛔ " + reason + f". Цена сообщения теперь {self.after_price()}⭐.")
        return st

    def status(self):
        st = self.st
        if not st:
            return "Эвент «Перебив» не идёт."
        left = max(0, int(st["idle"] - (time.time() - st["last"])))
        who = (f"@{st['uname']}" if st["uname"] else (f"id{st['leader']}" if st["leader"] else "—"))
        return (f"Перебив: {st['title']}, цена {st['price']}⭐, ставок {st['bids']}, лидер {who}, до конца без ставок {left} с")

    def finish(self):
        with self.lock:
            st, self.st = self.st, None
            self._save()
        if not st:
            return
        chat = st["chat"]
        if st.get("board") and self.delete:
            try:
                self.delete(chat, st["board"])
            except Exception:
                pass
        try:
            self.acc.set_paid_price(chat, self.after_price())
        except Exception as e:
            print("не сбросил цену:", type(e).__name__, e)
        if not st["leader"]:
            return self.say(chat, f"🏁 Эвент закончился: никто не сделал ставку. Цена сообщения теперь {self.after_price()}⭐.")
        who = _who(st["leader"], st["uname"])
        if self.payouts is None:                      # запасной путь без очереди (не должен срабатывать в боте)
            try:
                nft = next(g for g in self.acc.stock(max_age=0) if (g.get("slug") or "").lower() == st["slug"].lower())
                self.acc.transfer(nft, st["leader"], st["uname"])
                return getattr(self, "pic_big", self.pic)(chat, f"🏆 <b>Победитель: {who}!</b>\nПриз 💎 {st['title']} отправлен.")
            except Exception as e:
                self.notify_admin(f"⚠️ Перебив: приз не выдан ({type(e).__name__}: {e}), победитель {who}")
                return self.say(chat, f"🏁 Эвент закончился, победитель {who}. Приз 💎 {st['title']} отправим вручную.")
        # приз записывается в очередь ДО отправки: что бы ни случилось, победитель его получит
        pid = self.payouts.add(chat, st["leader"], st["uname"], "nft", "Перебив", slug=st["slug"], title=st["title"])
        res = self.payouts.pay(pid)
        last = st["price"] - st.get("step", 1)
        if res.get("ok"):
            what = f"💎 {st['title']}" if res["kind"] == "nft" and not res.get("fallback") else (
                f"💎 NFT {res['title']}" if res["kind"] == "nft" else f"🎁 подарок {res['title']}")
            extra = "\nℹ️ Выбранный NFT передать не получилось, поэтому приз заменён равноценным запасным." if res.get("fallback") else ""
            return getattr(self, "pic_big", self.pic)(chat, f"🏆 <b>Победитель: {who}!</b>\nПриз {what} отправлен. Последняя ставка: {last}⭐, всего ставок: {st['bids']}.{extra}")
        hint = (" Аккаунт выдачи не знает победителя: напиши ему любое сообщение или поставь @username в профиле, и приз придёт сразу."
                if res.get("peer") else "")
        getattr(self, "pic_big", self.pic)(chat, f"🏆 <b>Победитель: {who}!</b>\nПриз 💎 {st['title']} закреплён за тобой и выдастся автоматически, "
                                               f"как только получится.{hint}\nПоследняя ставка: {last}⭐, всего ставок: {st['bids']}.")

    def loop(self):
        while True:
            time.sleep(0.5)
            try:
                st = self.st
                if st and time.time() - st["last"] >= st["idle"]:
                    self.finish()
                elif st and time.time() - st.get("board_t", 0) >= 10:
                    self._ev.set()                     # табло обновляет фоновый поток, чтобы финиш не ждал сети
            except Exception:
                traceback.print_exc()

    def start_loop(self):
        threading.Thread(target=self.loop, daemon=True).start()
        threading.Thread(target=self._worker, daemon=True).start()
