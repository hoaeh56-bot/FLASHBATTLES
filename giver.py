"""Аккаунт выдачи (обычный пользователь Flashgram, Telethon): отправляет подарки за звёзды и переводит NFT со своего склада.
Форматы ответов Flashgram не проверены: если что-то не работает — python tools/probe.py и пришли probe.json."""
import asyncio
import re
import os
import socket
import threading
import time
import traceback

import config

DEFAULT_PUBKEY = """-----BEGIN RSA PUBLIC KEY-----
MIIBCgKCAQEAvXoliv9doaaoZZTh2xz5eNRaI24REVge4vpfc7XSbm33no1Iz8w5
Uyu8BoLYkz25oBWzfPgSFciybGYzcDFNJM0wTjq6Rj3ELtr+TZ/kizy3UWbxzbNv
ajfyyhLC48QcSLhSEA3Jp4vNpsh3oRjhhnEyPlCOM/WZkZ4LeZhdm+OUHzPtViYj
hIlj7wSlU/85KwRHWD9pRDHTfa3RqNkJvCCJn9olUcISjPWy5CTglapXjdkpqwWz
xcDOUF+lSWF9jIBks/zqy4UOfgct/9jBlInIO9kB3sfO2yjpl2x1ZxKnYZrsDNc0
TL70pdpTLJl2X0VRIY5hAshmjoUxcum5dQIDAQAB
-----END RSA PUBLIC KEY-----"""


class PeerNotFound(LookupError):
    pass


def _amount(v):
    if v is None:
        return 0
    if isinstance(v, (int, float)):
        return int(v)
    return int(getattr(v, "amount", 0) or 0)


TG_EMOJI = re.compile(r'<tg-emoji emoji-id="?(\d+)"?>(.*?)</tg-emoji>', re.S)


def _u16(s):
    return len(s.encode("utf-16-le")) // 2


def parse_fx(text, html_parse=None):
    """HTML с <tg-emoji emoji-id=..> -> (текст, entities) с премиум-эмодзи для Telethon (его HTML-парсер тег tg-emoji не знает)."""
    if html_parse is None:
        from telethon.extensions import html as th
        html_parse = th.parse
    ids, fallbacks = [], []

    def sub(m):
        ids.append(int(m.group(1)))
        fallbacks.append(m.group(2) or "⭐")
        return "\ue000"
    pre = TG_EMOJI.sub(sub, text)
    plain, ents = html_parse(pre)
    if not ids:
        return plain, ents
    # позиции плейсхолдеров в UTF-16
    marks, pos16, k = [], 0, 0
    for ch in plain:
        if ch == "\ue000" and k < len(ids):
            marks.append((pos16, k))
            k += 1
        pos16 += _u16(ch)
    out = plain
    for i in range(len(ids)):
        out = out.replace("\ue000", fallbacks[i], 1)
    deltas = [(p, _u16(fallbacks[k]) - 1) for p, k in marks]
    for e in ents:
        o, l = e.offset, e.length
        e.offset = o + sum(d for p, d in deltas if p < o)
        e.length = l + sum(d for p, d in deltas if o <= p < o + l)
    from telethon.tl.types import MessageEntityCustomEmoji
    shift = 0
    for p, k in marks:
        ents.append(MessageEntityCustomEmoji(offset=p + shift, length=_u16(fallbacks[k]), document_id=ids[k]))
        shift += _u16(fallbacks[k]) - 1
    ents.sort(key=lambda e: e.offset)
    return out, ents


class Giver:
    def __init__(self, cfg):
        self.api_id = int(cfg.get("GB_API_ID") or 0)
        self.api_hash = cfg.get("GB_API_HASH") or ""
        self.host = cfg.get("GB_HOST") or "flashgram.duckdns.org"
        self.port = int(cfg.get("GB_PORT") or 2398)
        self.dc = int(cfg.get("GB_DC") or 2)
        self.session = cfg.get("GB_SESSION") or os.path.join(config.DATA_DIR, "give")
        self.string = (cfg.get("GB_SESSION_STRING") or "").strip()
        self.client = self.loop = self.me = None
        self.error = ""
        self.authorized = False
        self._ready = threading.Event()
        self._lock = threading.RLock()
        self._stock, self._stock_ts = [], 0.0
        self._cat, self._cat_ts = [], 0.0
        self._listeners = []

    def configured(self):
        return bool(self.api_id and self.api_hash)

    def _make_client(self):
        from telethon import TelegramClient
        from telethon.crypto import rsa
        for old in (True, False):
            try:
                rsa.add_key(DEFAULT_PUBKEY, old=old)
            except TypeError:
                rsa.add_key(DEFAULT_PUBKEY)
                break
            except Exception:
                pass
        sess = self.session
        if self.string:
            from telethon.sessions import StringSession
            sess = StringSession(self.string)
        client = TelegramClient(sess, self.api_id, self.api_hash)
        try:
            ip = socket.gethostbyname(self.host)
        except OSError:
            ip = self.host
        client.session.set_dc(self.dc, ip, self.port)
        return client

    def start(self):
        if not self.configured():
            self.error = "не заданы GB_API_ID и GB_API_HASH в .env"
            return False
        try:
            import telethon  # noqa: F401
        except ImportError:
            self.error = "не установлен telethon (pip install -U telethon)"
            return False
        threading.Thread(target=self._thread, daemon=True).start()
        self._ready.wait(40)
        return self.authorized

    def _thread(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        try:
            self.client = self._make_client()
            self.loop.run_until_complete(self._connect())
        except Exception as e:
            self.error = f"{type(e).__name__}: {e}"
            traceback.print_exc()
        finally:
            self._ready.set()
        self.loop.run_forever()

    async def _connect(self):
        await self.client.connect()
        self.authorized = await self.client.is_user_authorized()
        if not self.authorized:
            self.error = "вход не выполнен: запусти  python tools/login.py"
            return
        self.me = await self.client.get_me()
        self.error = ""
        self._hook()

    def on_message(self, cb):
        """cb(dict(uid, uname, chat, mid, text)) на каждое входящее сообщение групп, где состоит аккаунт выдачи."""
        self._listeners.append(cb)

    def _hook(self):
        from telethon import events

        async def handler(ev):
            try:
                if not ev.is_group:
                    return
                uid = ev.sender_id
                if not uid:
                    return
                s = None
                try:
                    s = ev.sender or await ev.get_sender()          # у «min»-пользователей без access_hash Telethon падает — не страшно
                except Exception:
                    s = None
                if getattr(s, "bot", False) or getattr(ev, "out", False):
                    return
                if self.me is not None and int(uid) == int(self.me.id):
                    return
                info = {"uid": int(uid), "uname": getattr(s, "username", "") or "", "chat": int(ev.chat_id),
                        "mid": int(ev.id), "text": ev.raw_text or ""}
                for cb in list(self._listeners):
                    cb(info)
            except Exception as e:
                print("слушатель аккаунта:", type(e).__name__, e)
        self.client.add_event_handler(handler, events.NewMessage(incoming=True))

    def _prem(self, text):
        """(текст, entities) с премиум-эмодзи набора или None, если разметка не получилась."""
        try:
            import emojis
            fx = emojis.fx(text)
            if fx == text:
                return None
            return parse_fx(fx)
        except Exception as e:
            print("премиум-разметка аккаунта:", type(e).__name__, e)
            return None

    def send_photo(self, chat, path, caption=""):
        """Запасной путь для картинок: фото отправляет сам аккаунт выдачи (с премиум-эмодзи, при отказе — с обычными)."""
        async def _go():
            pr = self._prem(caption) if caption else None
            if pr:
                try:
                    return await self.client.send_file(int(chat), path, caption=pr[0], formatting_entities=pr[1])
                except Exception as e:
                    print("премиум в подписи не принят:", type(e).__name__, e)
            await self.client.send_file(int(chat), path, caption=caption or None, parse_mode="html")
        return self.run(_go(), 60)

    def send_text(self, chat, text, reply=None):
        """Запасной путь для текста: пишет аккаунт выдачи (премиум-эмодзи набора). Возвращает id сообщения."""
        async def _go():
            pr = self._prem(text)
            if pr:
                try:
                    m = await self.client.send_message(int(chat), pr[0], formatting_entities=pr[1], reply_to=reply)
                    return int(m.id)
                except Exception as e:
                    print("премиум в тексте не принят:", type(e).__name__, e)
            m = await self.client.send_message(int(chat), text, parse_mode="html", reply_to=reply)
            return int(m.id)
        return self.run(_go(), 30)

    def run(self, coro, timeout=90):
        if not self.loop or not self.client:
            raise RuntimeError(self.error or "аккаунт выдачи не запущен")
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    def who(self):
        m = self.me
        return (f"@{m.username}" if getattr(m, "username", None) else getattr(m, "first_name", "")) if m else ""

    # ---------- склад NFT ----------
    async def _scan(self):
        from telethon import functions, types
        out, offset = [], ""
        for _ in range(20):
            res = await self.client(functions.payments.GetSavedStarGiftsRequest(peer=types.InputPeerSelf(), offset=offset, limit=100))
            for sg in res.gifts:
                g = sg.gift
                if type(g).__name__ != "StarGiftUnique":
                    continue
                can_at = getattr(sg, "can_transfer_at", None)
                out.append({"id": str(getattr(sg, "msg_id", None) if getattr(sg, "msg_id", None) is not None else getattr(sg, "saved_id", None)),
                            "msg_id": getattr(sg, "msg_id", None), "saved_id": getattr(sg, "saved_id", None),
                            "gift_id": str(getattr(g, "gift_id", "") or ""),
                            "title": getattr(g, "title", "") or "NFT", "num": getattr(g, "num", 0) or 0, "slug": getattr(g, "slug", "") or "",
                            "transfer_stars": getattr(sg, "transfer_stars", 0) or 0,
                            "can_at": int(can_at.timestamp()) if hasattr(can_at, "timestamp") else (int(can_at) if can_at else 0)})
            offset = getattr(res, "next_offset", "") or ""
            if not offset or not res.gifts:
                break
        return out

    def stock(self, max_age=30):
        with self._lock:
            if self._stock_ts and time.time() - self._stock_ts < max_age:
                return list(self._stock)
        data = self.run(self._scan(), 120)
        with self._lock:
            self._stock, self._stock_ts = data, time.time()
        return list(data)

    def drop_from_cache(self, gid):
        with self._lock:
            self._stock = [g for g in self._stock if g["id"] != gid]

    # ---------- каталог подарков за звёзды ----------
    async def _catalog(self):
        from telethon import functions
        res = await self.client(functions.payments.GetStarGiftsRequest(hash=0))
        out = []
        for g in getattr(res, "gifts", []) or []:
            if type(g).__name__ != "StarGift":
                continue
            out.append({"id": str(g.id), "stars": getattr(g, "stars", 0) or 0, "limited": bool(getattr(g, "limited", False)),
                        "sold_out": bool(getattr(g, "sold_out", False)), "title": getattr(g, "title", "") or "",
                        "resell_min": getattr(g, "resell_min_stars", 0) or 0})
        return out

    def catalog(self, max_age=600):
        with self._lock:
            if self._cat and time.time() - self._cat_ts < max_age:
                return list(self._cat)
        data = self.run(self._catalog(), 60)
        with self._lock:
            self._cat, self._cat_ts = data, time.time()
        return list(data)

    # ---------- отправка ----------
    async def _peer(self, uid, username):
        last = None
        try:
            return await self.client.get_input_entity(int(uid))
        except Exception as e:
            last = e
        if username:
            try:
                return await self.client.get_input_entity(username.lstrip("@"))
            except Exception as e:
                last = e
        raise PeerNotFound(f"аккаунт выдачи не знает этого человека (нужен @username или чтобы он написал аккаунту): {type(last).__name__}")

    async def _send_gift(self, gift_id, uid, username, text):
        from telethon import functions, types
        peer = await self._peer(uid, username)
        variants = []
        if text:
            variants.append({"message": types.TextWithEntities(text=text, entities=[]), "hide_name": False})
        variants += [{"hide_name": False}, {}]                 # без подписи: некоторые подарки/сервер отвечают STARGIFT_MESSAGE_INVALID
        last = None
        for kw in variants:
            try:
                inv = types.InputInvoiceStarGift(peer=peer, gift_id=int(gift_id), **kw)
            except TypeError:
                continue
            try:
                form = await self.client(functions.payments.GetPaymentFormRequest(invoice=inv))
                await self.client(functions.payments.SendStarsFormRequest(form_id=form.form_id, invoice=inv))
                return
            except Exception as e:
                last = e
                if "MESSAGE_INVALID" in str(e) or "TEXT_INVALID" in str(e):
                    print("подпись к подарку не принята, шлю без неё:", e)
                    continue
                raise
        if last:
            raise last

    def send_gift(self, gift_id, uid, username="", text=""):
        if not self.authorized:
            raise RuntimeError(self.error or "аккаунт выдачи не авторизован")
        self.run(self._send_gift(gift_id, uid, username, text), 120)

    async def _transfer(self, gift, uid, username):
        from telethon import functions, types
        peer = await self._peer(uid, username)
        if gift.get("msg_id") is not None:
            inp = types.InputSavedStarGiftUser(msg_id=int(gift["msg_id"]))
        else:
            inp = types.InputSavedStarGiftChat(peer=types.InputPeerSelf(), saved_id=int(gift["saved_id"]))
        if gift.get("transfer_stars"):
            inv = types.InputInvoiceStarGiftTransfer(stargift=inp, to_id=peer)
            form = await self.client(functions.payments.GetPaymentFormRequest(invoice=inv))
            await self.client(functions.payments.SendStarsFormRequest(form_id=form.form_id, invoice=inv))
        else:
            await self.client(functions.payments.TransferStarGiftRequest(stargift=inp, to_id=peer))

    def transfer(self, gift, uid, username=""):
        if not self.authorized:
            raise RuntimeError(self.error or "аккаунт выдачи не авторизован")
        self.run(self._transfer(gift, uid, username), 120)
        self.drop_from_cache(gift["id"])

    # ---------- цена NFT: самый дешёвый лот этой коллекции на рынке ----------
    async def _floor(self, gift_id):
        from telethon import functions
        res = await self.client(functions.payments.GetResaleStarGiftsRequest(gift_id=int(gift_id), offset="", limit=1, sort_by_price=True))
        for it in getattr(res, "gifts", []) or []:
            ra = getattr(it, "resell_amount", None)
            for a in (ra if isinstance(ra, (list, tuple)) else [ra]):
                if a is not None and "Ton" not in type(a).__name__:
                    p = _amount(a)
                    if p:
                        return p
        return 0

    def floor_price(self, gift_id):
        return self.run(self._floor(gift_id), 30)

    async def _paid_price(self, chat_id, stars):
        from telethon import functions
        if not hasattr(functions.channels, "UpdatePaidMessagesPriceRequest"):
            raise NotImplementedError("в этом Telethon нет UpdatePaidMessagesPriceRequest: pip install -U telethon")
        ch = await self.client.get_input_entity(int(chat_id))
        await self.client(functions.channels.UpdatePaidMessagesPriceRequest(channel=ch, send_paid_messages_stars=int(stars)))

    def delete_msg(self, chat, mid):
        async def _go():
            await self.client.delete_messages(int(chat), [int(mid)])
        return self.run(_go(), 30)

    def set_paid_price(self, chat_id, stars):
        """Ставит цену сообщения в чате (0 = бесплатно). Нужны права админа у аккаунта выдачи."""
        self.run(self._paid_price(chat_id, stars), 30)

    async def _resolve(self, name):
        from telethon import utils
        ent = await self.client.get_entity(name.lstrip("@"))
        return int(utils.get_peer_id(ent)), (getattr(ent, "title", "") or getattr(ent, "first_name", "") or "")

    def resolve_chat(self, name):
        """@username / ссылка -> (id чата в формате бота, название). Аккаунт должен видеть этот чат."""
        return self.run(self._resolve(name), 30)

    async def _stars(self):
        from telethon import functions, types
        st = await self.client(functions.payments.GetStarsStatusRequest(peer=types.InputPeerSelf()))
        return _amount(getattr(st, "balance", 0))

    def stars(self):
        return self.run(self._stars(), 30)

    def login_interactive(self):
        client = self._make_client()
        phone = input("Номер аккаунта выдачи (с + и кодом страны): ").strip()
        client.start(phone=phone)
        me = client.loop.run_until_complete(client.get_me())
        print(f"Вход выполнен: {getattr(me, 'first_name', '')} @{getattr(me, 'username', '')} (id {me.id})")
        client.disconnect()
        try:
            print("\nСтрока сессии для хоста (GB_SESSION_STRING):\n" + session_string(self.session + ".session"))
        except Exception as e:
            print("строку сессии получить не вышло:", e)


def session_string(path):
    """Файл сессии (.session) -> строка GB_SESSION_STRING. Секрет! Даёт полный доступ к аккаунту."""
    from telethon.sessions import SQLiteSession, StringSession
    ss = SQLiteSession(path[:-8] if path.endswith(".session") else path)
    st = StringSession()
    st.set_dc(ss.dc_id, ss.server_address, ss.port)
    st.auth_key = ss.auth_key
    return st.save()
