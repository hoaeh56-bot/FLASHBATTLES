"""Картинка при выигрыше и при старте эвентов: показывается ВСЕГДА.
Порядок: фото с подписью (с премиум-эмодзи) -> фото с подписью (обычные эмодзи) -> фото без разметки -> просто текст.
Подпись длиннее лимита Telegram (1024) не режется: фото уходит с заголовком, остальной текст — следующим сообщением."""
import html
import os
import re
import time

import emojis

BASE = os.path.dirname(os.path.abspath(__file__))
CAP = 1000


def plain(text):
    return html.unescape(re.sub(r"<[^>]+>", "", text or ""))


class Pics:
    FILES = {"win": "win.jpg", "start": "ev_start.jpg", "big": "ev_big.jpg"}   # выигрыш подарка / старт эвента / победа в «Перебиве»

    def __init__(self, bot, default_path=None, enabled=lambda: True):
        self.bot = bot
        self.dir = os.path.dirname(default_path) if default_path else os.path.join(BASE, "assets")
        self.enabled = enabled
        self.ids = {}
        self.last_err = ""
        self.admin = None
        self.acc = None                 # запасной отправитель: аккаунт выдачи
        self.notify = None              # notify(text) — сообщить админу причину
        self._told = {}
        self.alias = {}                 # chat -> id, под которым бот-API принял чат

    def _path(self, kind):
        p = os.path.join(self.dir, self.FILES.get(kind, "win.jpg"))
        return p if os.path.exists(p) else os.path.join(self.dir, "win.jpg")

    def _bytes(self, kind):
        with open(self._path(kind), "rb") as f:
            return f.read()

    def _send_photo(self, chat, caption, reply=None, markup=None, kind="win"):
        """Одна попытка. Файл каждый раз грузится заново байтами (без file_id): сервер Flashgram не всегда принимает чужие id.
        Порядок: send_photo -> send_document (если фото отвергнуто)."""
        import io
        c0 = int(chat)
        cands = [self.alias.get(c0, c0)] + [x for x in self._alts(c0) if x != self.alias.get(c0, c0)]
        last = None
        for i, cid in enumerate(cands):
            try:
                m = self._send_photo1(cid, caption, reply, markup, kind)
                self.alias[c0] = cid
                return m
            except Exception as e:
                last = e
                if "CHAT_ID_INVALID" not in str(e) and "chat not found" not in str(e).lower():
                    raise
        raise last

    @staticmethod
    def _alts(c):
        """Другие записи того же чата (-100… / без префикса): на разных серверах Bot API id отличается."""
        a = abs(c)
        out = [c]
        if a > 10 ** 12:
            raw = a - 10 ** 12
            out += [-raw, int("-100" + str(raw))]
        elif str(a).startswith("100") and len(str(a)) > 9:
            out += [-int(str(a)[3:])]
        return out

    def _send_photo1(self, chat, caption, reply=None, markup=None, kind="win"):
        """Каскад: фото байтами -> фото без reply/кнопок -> file_id (файл заливается в личку админу, потом по id в чат) -> документ."""
        import io
        data = self._bytes(kind)

        def bio():
            b = io.BytesIO(data)
            b.name = "photo.jpg"
            return b
        kw = dict(caption=caption, reply_to_message_id=reply, allow_sending_without_reply=True, reply_markup=markup)
        errs = []

        def attempt(name, fn):
            try:
                return fn() or True
            except Exception as e:
                errs.append(f"{name}: {e}")
                print(f"фото [{name}] не прошло:", type(e).__name__, str(e)[:160])
                return None
        r = attempt("bytes", lambda: self.bot.send_photo(chat, bio(), **kw))
        if r:
            return r
        r = attempt("min", lambda: self.bot.send_photo(chat, bio(), caption=caption, reply_markup=markup))
        if r:
            return r
        fid = self.ids.get(kind)
        if not fid and self.admin:
            m = attempt("via-admin", lambda: self.bot.send_photo(self.admin, bio(), caption="📷"))
            try:
                fid = m.photo[-1].file_id if m and m is not True else None
                if fid:
                    self.ids[kind] = fid
            except Exception:
                fid = None
        if fid:
            r = attempt("file_id", lambda: self.bot.send_photo(chat, fid, **kw))
            if r:
                return r
            r = attempt("file_id-min", lambda: self.bot.send_photo(chat, fid, caption=caption, reply_markup=markup))
            if r:
                return r
            self.ids.pop(kind, None)
        r = attempt("document", lambda: self.bot.send_document(chat, bio(), **kw))
        if r:
            return r
        raise RuntimeError(" | ".join(errs)[:500])

    def send(self, chat, text, reply=None, markup=None, say=None, kind="win"):
        """Всегда пытается показать картинку. Возвращает True, если ушла хотя бы подпись или текст."""
        say = say or (lambda c, t, r=None, markup=None: self.bot.send_message(c, t, reply_to_message_id=r, allow_sending_without_reply=True, reply_markup=markup))
        if not self.enabled() or not os.path.exists(self._path(kind)):
            say(chat, text, reply, markup=markup)
            return True
        head, rest = text, ""
        if len(plain(text)) > CAP:
            parts = text.split("\n\n", 1)
            head = parts[0] if len(plain(parts[0])) <= CAP else plain(parts[0])[:CAP]
            rest = parts[1] if len(parts) > 1 else (text[len(head):] if head is text else "")
        variants = [emojis.fx(head), head, plain(head)]
        seen = []
        for body in variants:
            if body in seen:
                continue
            seen.append(body)
            for attempt in range(2):
                try:
                    self._send_photo(chat, body, reply, markup if not rest else None, kind)
                    if rest:
                        say(chat, rest, None, markup=markup)
                    return True
                except Exception as e:
                    self.last_err = f"{type(e).__name__}: {e}"
                    print("фото не ушло:", self.last_err)
                    time.sleep(0.4)
        if self.notify and time.time() - self._told.get(chat, 0) > 900:
            self._told[chat] = time.time()
            try:
                self.notify(f"⚠️ Чат <code>{chat}</code>: бот не может отправить картинку (" + html.escape(self.last_err[:200]) + "). "
                            "Скорее всего бота нет в этом чате или у него нет права писать — добавь бота в чат и дай админку. Пока картинку шлёт аккаунт выдачи.")
            except Exception:
                pass
        if self.acc is not None and getattr(self.acc, "authorized", False):
            try:
                path = self._path(kind)
                if markup:                                  # у аккаунта нет кнопок: фото отдельно, текст с кнопкой — от бота
                    self.acc.send_photo(chat, path, "")
                    say(chat, text, reply, markup=markup)
                else:
                    self.acc.send_photo(chat, path, text[:1000] if len(plain(text)) <= CAP else plain(text)[:CAP])
                return True
            except Exception as e:
                print("фото аккаунтом не ушло:", type(e).__name__, e)
        say(chat, text, reply, markup=markup)           # крайний случай: хотя бы текст
        return False
