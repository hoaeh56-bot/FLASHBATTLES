"""Аккаунт-покупатель (обычный пользователь Flashgram, MTProto через Telethon): смотрит каталог подарков и рынок
(перепродажа уникальных подарков), покупает. Форматы ответов Flashgram не проверены — если что-то не так,
запусти  python tools/probe.py  и пришли probe.json."""
import asyncio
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


class PriceChanged(Exception):
    pass


def _stars(v):
    """StarsAmount / число -> целые звёзды."""
    if v is None:
        return 0
    if isinstance(v, (int, float)):
        return int(v)
    n = type(v).__name__
    if "Ton" in n:
        return 0
    return int(getattr(v, "amount", 0) or 0)


def _price(g):
    ra = getattr(g, "resell_amount", None)
    if isinstance(ra, (list, tuple)):
        for a in ra:
            p = _stars(a)
            if p:
                return p
    p = _stars(getattr(g, "resell_stars", None))
    return p or _stars(ra)


def parse_unique(g, gift_id=""):
    model = backdrop = symbol = ""
    for a in getattr(g, "attributes", []) or []:
        n = type(a).__name__
        if n == "StarGiftAttributeModel":
            model = getattr(a, "name", "") or ""
        elif n == "StarGiftAttributeBackdrop":
            backdrop = getattr(a, "name", "") or ""
        elif n == "StarGiftAttributePattern":
            symbol = getattr(a, "name", "") or ""
    return {"gift_id": str(getattr(g, "gift_id", "") or gift_id), "slug": getattr(g, "slug", "") or "",
            "title": getattr(g, "title", "") or "", "num": getattr(g, "num", 0) or 0,
            "model": model, "backdrop": backdrop, "symbol": symbol, "price": _price(g)}


class Market:
    def __init__(self, cfg):
        self.api_id = int(cfg.get("GB_API_ID") or 0)
        self.api_hash = cfg.get("GB_API_HASH") or ""
        self.host = cfg.get("GB_HOST") or "flashgram.duckdns.org"
        self.port = int(cfg.get("GB_PORT") or 2398)
        self.dc = int(cfg.get("GB_DC") or 2)
        self.session = cfg.get("GB_SESSION") or os.path.join(config.DATA_DIR, "acc")
        self.string = (cfg.get("GB_SESSION_STRING") or "").strip()
        self.client = self.loop = self.me = None
        self.error = ""
        self.authorized = False
        self._ready = threading.Event()
        self._cat_hash = 0
        self._cat = []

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
        if self.string:                                   # сессия строкой (для хостов без постоянного диска, например Render)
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

    def run(self, coro, timeout=60):
        if not self.loop or not self.client:
            raise RuntimeError(self.error or "аккаунт не запущен")
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    def who(self):
        m = self.me
        return (f"@{m.username}" if getattr(m, "username", None) else getattr(m, "first_name", "")) if m else ""

    # ---- каталог подарков (вкладка «Подарки») ----
    async def _catalog(self):
        from telethon import functions
        res = await self.client(functions.payments.GetStarGiftsRequest(hash=self._cat_hash))
        if type(res).__name__ == "StarGiftsNotModified":
            return self._cat
        out = []
        for g in getattr(res, "gifts", []) or []:
            if type(g).__name__ != "StarGift":
                continue
            out.append({"id": str(g.id), "title": getattr(g, "title", "") or f"Подарок #{g.id}",
                        "stars": getattr(g, "stars", 0) or 0, "limited": bool(getattr(g, "limited", False)),
                        "sold_out": bool(getattr(g, "sold_out", False)), "remains": getattr(g, "availability_remains", None),
                        "total": getattr(g, "availability_total", None), "upgrade": getattr(g, "upgrade_stars", 0) or 0,
                        "resell_min": getattr(g, "resell_min_stars", 0) or 0})
        self._cat, self._cat_hash = out, getattr(res, "hash", 0) or 0
        return out

    def catalog(self):
        return self.run(self._catalog())

    # ---- рынок ----
    async def _listings(self, gift_id, limit):
        from telethon import functions
        out, offset = [], ""
        while len(out) < limit:
            res = await self.client(functions.payments.GetResaleStarGiftsRequest(
                gift_id=int(gift_id), offset=offset, limit=min(100, limit - len(out)), sort_by_price=True))
            for g in getattr(res, "gifts", []) or []:
                if type(g).__name__ == "StarGiftUnique":
                    it = parse_unique(g, gift_id)
                    if it["price"] and it["slug"]:
                        out.append(it)
            offset = getattr(res, "next_offset", "") or ""
            if not offset or not res.gifts:
                break
        return out

    async def _listings_many(self, gids, limit, par=6):
        sem = asyncio.Semaphore(par)
        out = {}

        async def one(g):
            async with sem:
                try:
                    out[g] = await self._listings(g, limit)
                except Exception as e:
                    out[g] = e
        await asyncio.gather(*[one(g) for g in gids])
        return out

    def listings_many(self, gids, limit=10):
        """Дешёвые лоты сразу по многим коллекциям (параллельно). {gift_id: [лоты] или Exception}."""
        return self.run(self._listings_many(gids, limit), 40)

    def listings(self, gift_id, limit=100):
        """Выставленные на продажу уникальные подарки коллекции, от дешёвых к дорогим."""
        return self.run(self._listings(gift_id, limit))

    # ---- покупка ----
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
        raise LookupError(f"аккаунт покупателя не знает тебя: напиши ему любое сообщение ({type(last).__name__})")

    async def _buy(self, slug, uid, username, max_price, self_ok=False):
        from telethon import functions, types
        try:
            peer = await self._peer(uid, username)
        except LookupError:
            if not self_ok:
                raise
            peer = types.InputPeerSelf()                      # владельцу: если не нашли, подарок остаётся на аккаунте
        inv = types.InputInvoiceStarGiftResale(slug=slug, to_id=peer)
        form = await self.client(functions.payments.GetPaymentFormRequest(invoice=inv))
        price = 0
        try:
            price = sum(int(p.amount) for p in form.invoice.prices)
        except Exception:
            pass
        if price and price > max_price:
            raise PriceChanged(f"цена выросла до {price}⭐ (лимит {max_price}⭐)")
        await self.client(functions.payments.SendStarsFormRequest(form_id=form.form_id, invoice=inv))
        return price or max_price

    def buy(self, slug, uid, username, max_price, self_ok=False):
        """Покупает подарок сразу на пользователя. Возвращает цену. Исключение = ничего не куплено."""
        if not self.authorized:
            raise RuntimeError(self.error or "аккаунт не авторизован")
        return self.run(self._buy(slug, uid, username, max_price, self_ok), 90)

    async def _stars(self):
        from telethon import functions, types
        st = await self.client(functions.payments.GetStarsStatusRequest(peer=types.InputPeerSelf()))
        return _stars(getattr(st, "balance", 0))

    def stars(self):
        return self.run(self._stars())

    def login_interactive(self):
        client = self._make_client()
        phone = input("Номер аккаунта-покупателя (с + и кодом страны): ").strip()
        client.start(phone=phone)
        me = client.loop.run_until_complete(client.get_me())
        print(f"Вход выполнен: {getattr(me, 'first_name', '')} @{getattr(me, 'username', '')} (id {me.id})")
        client.disconnect()
        try:
            print("\nСтрока сессии для хоста (GB_SESSION_STRING):\n" + session_string(self.session + ".session"))
        except Exception as e:
            print("строку сессии получить не вышло:", e)


def session_string(path):
    """Файл сессии (.session) -> строка для переменной GB_SESSION_STRING. Секрет! Даёт полный доступ к аккаунту."""
    from telethon.sessions import SQLiteSession, StringSession
    ss = SQLiteSession(path[:-8] if path.endswith(".session") else path)
    st = StringSession()
    st.set_dc(ss.dc_id, ss.server_address, ss.port)
    st.auth_key = ss.auth_key
    return st.save()
