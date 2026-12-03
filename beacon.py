"""Часовой анонс «бот в строю»: раз в N минут (по умолчанию 60) бот пишет в чат, что он на посту и готов принимать всех,
и заманивает свежей статистикой: сколько подарков выдано за час и сутки, кто выиграл последним, какой эвент идёт сейчас.
Старый анонс удаляется, чат не засоряется. Управление: /beacon, админ-панель «📡 Анонсы»; отключить для одного чата: /beacon off в нём."""
import html
import random
import threading
import time
import traceback

import db


def ago(sec):
    sec = max(0, int(sec))
    if sec < 90:
        return "только что"
    if sec < 3600:
        return f"{sec // 60} мин назад"
    if sec < 86400:
        return f"{sec // 3600} ч назад"
    return f"{sec // 86400} дн назад"


class Beacon:
    def __init__(self, chats, post, delete, drop, events, auction=None, inventory=None):
        self.chats, self.post, self.delete = chats, post, delete
        self.drop, self.events, self.auction, self.inventory = drop, events, auction, inventory
        self.lock = threading.Lock()

    # ---------- настройки ----------
    @property
    def on(self):
        return (db.get("beacon_on") or "1") == "1"

    @property
    def minutes(self):
        try:
            return max(10, min(1440, int(float(db.get("beacon_min") or 60))))
        except ValueError:
            return 60

    def chat_on(self, chat):
        return db.get(f"beacon_off:{chat}") != "1"

    def set_on(self, v):
        db.put("beacon_on", "1" if v else "0")

    def set_minutes(self, m):
        db.put("beacon_min", str(max(10, min(1440, int(m)))))

    def set_chat(self, chat, v):
        db.put(f"beacon_off:{chat}", "0" if v else "1")

    # ---------- текст ----------
    def _facts(self, chat):
        now = time.time()
        hour, day = db.count_since(now - 3600, chat), db.count_since(now - 86400, chat)
        last = db.q("SELECT uname, title, kind, ts FROM drops WHERE chat=? AND status='ok' ORDER BY id DESC LIMIT 1", (chat,))
        ev = None
        e = getattr(self.events, "st", {}).get(int(chat))
        if e:
            from events import TITLES
            ev = f"«{TITLES.get(e['type'], 'Эвент')}», осталось {max(0, int(e['end'] - now)) // 60 + 1} мин"
        happy = self.drop.happy_left(chat) if hasattr(self.drop, "happy_left") else 0
        rain = self.drop.rain_left() if hasattr(self.drop, "rain_left") else 0
        nft = 0
        try:
            nft = int(self.inventory()[1]) if self.inventory else 0
        except Exception:
            pass
        return {"hour": hour, "day": day, "last": last[0] if last else None, "ev": ev, "happy": happy, "rain": rain, "nft": nft, "now": now}

    def text(self, chat, n=None):
        f = self._facts(chat)
        stat = (f"🎁 За час выдано: <b>{f['hour']}</b> · за сутки: <b>{f['day']}</b>" if f["day"] else "🎁 Сегодня победителей ещё нет: станьте первым!")
        last = ""
        if f["last"]:
            who = f"@{html.escape(f['last']['uname'])}" if f["last"]["uname"] else "кто-то из вас"
            what = "NFT" if f["last"]["kind"] == "nft" else "подарок"
            last = f"\n🏆 Последний победитель: {who}, {what} ({ago(f['now'] - f['last']['ts'])})"
        hot = ""
        if f["ev"]:
            hot = f"\n🔥 Сейчас идёт эвент {f['ev']}. Участвуйте!"
        elif f["happy"]:
            hot = f"\n🍀 Счастливый час: шанс выше, осталось {f['happy'] // 60 + 1} мин!"
        elif f["rain"]:
            hot = f"\n🌧 Небопад: подарки падают чаще, осталось {f['rain'] // 60 + 1} мин!"
        nftl = f"\n💎 На складе NFT ждут владельцев: <b>{f['nft']}</b>" if f["nft"] else ""
        variants = [
            "🟢 <b>Бот в строю и готов принимать всех!</b>\nПишите в чат: каждое сообщение — шанс на подарок.",
            "⚡ <b>Дежурю на посту!</b>\nКто следующий? Подарок может прилететь прямо сейчас.",
            "🎰 <b>Фортуна на связи.</b>\nПишите, общайтесь: приз находит самых активных.",
            "🚀 <b>Я на месте и готов раздавать!</b>\nНе молчите: вдруг следующий приз ваш?",
            "🎁 <b>Подарки ждут своих героев.</b>\nНапишите в чат, и бот сам решит, кому повезёт.",
            "🔥 <b>Всё работает, все на связи!</b>\nПриходите, пишите, выигрывайте.",
        ]
        i = (int(f["now"] // 3600) if n is None else n) % len(variants)
        return f"{variants[i]}\n{stat}{last}{hot}{nftl}"

    # ---------- отправка ----------
    def send(self, chat, force=False):
        """Отправляет анонс в чат. Возвращает True, если отправлено."""
        chat = int(chat)
        if not force and (not self.on or not self.chat_on(chat)):
            return False
        if not force and not self.drop.enabled:
            return False                                     # раздача выключена: не обещаем призы
        if self.auction is not None and self.auction.active(chat):
            return False                                     # идёт «Перебив»: у него своё табло
        old = db.get(f"beacon_mid:{chat}")
        txt = self.text(chat)
        try:
            mid = self.post(chat, txt)
        except Exception as e:
            print("анонс не отправлен:", type(e).__name__, e)
            return False
        db.put(f"beacon_last:{chat}", str(time.time()))
        if mid:
            db.put(f"beacon_mid:{chat}", str(mid))
        if old and old.isdigit() and mid:
            try:
                self.delete(chat, int(old))                  # прошлый анонс убираем
            except Exception:
                pass
        return bool(mid)

    def tick(self):
        if not self.on:
            return 0
        sent, now = 0, time.time()
        for chat in sorted(self.chats()):
            try:
                last = float(db.get(f"beacon_last:{chat}") or 0)
                if now - last >= self.minutes * 60 and self.send(chat):
                    sent += 1
                    time.sleep(1.5)
            except Exception:
                traceback.print_exc()
        return sent

    def send_all(self):
        n = 0
        for chat in sorted(self.chats()):
            if self.send(chat, force=True):
                n += 1
                time.sleep(1.0)
        return n

    def loop(self):
        time.sleep(60)                                       # после старта не спамим сразу
        while True:
            try:
                self.tick()
            except Exception:
                traceback.print_exc()
            time.sleep(30)

    def start_loop(self):
        threading.Thread(target=self.loop, daemon=True).start()
