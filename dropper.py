"""Логика раздачи: шанс, кулдаун, лимиты, выбор приза, выдача с аккаунта. Не зависит от Telegram-библиотеки."""
import random
import threading
import re
import time
import traceback

import db
import giver as gv
import settings as st


class Dropper:
    def __init__(self, acc, cfg):
        self.acc = acc
        self.cfg = cfg
        self.lock = threading.Lock()
        self.busy = set()
        self.floor = {}                       # gift_id -> (время, цена в звёздах, 0 = не знаем)
        self._stars_cache = (0.0, None)
        self.excluded = None                  # excluded(chat, uid) -> True для владельца чата: ему призы не выдаются никогда

    # ---------- цены NFT и шансы ----------
    nft_default = property(lambda s: int(s._f("nft_default", "NFT_DEFAULT_PRICE", st.default("nft_default"))))
    price_exp = property(lambda s: s._f("price_exp", "NFT_PRICE_EXP", st.default("price_exp")))
    tier_exp = property(lambda s: s._f("tier_exp", "TIER_EXP", st.default("tier_exp")))

    def nft_price(self, g):
        """Цена NFT в звёздах: самый дешёвый лот коллекции на рынке; нет данных — NFT_DEFAULT_PRICE."""
        rec = self.floor.get(g.get("gift_id"))
        if rec and rec[1]:
            return rec[1]
        return self.nft_default

    def refresh_prices(self):
        """Обновляет цены коллекций со склада (по одному запросу на коллекцию)."""
        try:
            ids = sorted({g["gift_id"] for g in self.acc.stock(max_age=0) if g.get("gift_id")})
        except Exception:
            traceback.print_exc()
            return
        now = time.time()
        for gid in ids:
            rec = self.floor.get(gid)
            if rec and now - rec[0] < 1800:
                continue
            try:
                self.floor[gid] = (time.time(), int(self.acc.floor_price(gid)))
            except Exception as e:
                print(f"цена коллекции {gid} не получена: {type(e).__name__}: {e}")
                self.floor[gid] = (time.time(), (rec or (0, 0))[1])
            time.sleep(0.3)

    def start_prices(self):
        def loop():
            while True:
                self.refresh_prices()
                time.sleep(900)
        threading.Thread(target=loop, daemon=True).start()

    def nft_weights(self, stock):
        """[(nft, цена, вес)]: чем дороже NFT, тем реже выпадает (вес = 1 / цена^степень)."""
        exp = self.price_exp
        return [(g, p, 1.0 / (max(p, 1) ** exp)) for g in stock for p in [self.nft_price(g)]]

    def nft_table(self, limit=15):
        now = time.time()
        stock = [g for g in self.acc.stock() if not g.get("can_at") or g["can_at"] <= now]
        rows = self.nft_weights(stock)
        tot = sum(w for _, _, w in rows) or 1
        rows.sort(key=lambda r: -r[2])
        return [(g, p, w / tot) for g, p, w in rows][:limit], len(stock)

    # ---------- «В наличии» ----------
    def stars_left(self):
        t, v = self._stars_cache
        if time.time() - t < 20:
            return v
        try:
            v = int(self.acc.stars())
        except Exception:
            v = None
        self._stars_cache = (time.time(), v)
        return v

    def inventory(self):
        """(сколько подарков за звёзды можно выдать, сколько NFT готово к выдаче)."""
        self._stars_cache = (0.0, None)
        st = self.stars_left()
        cheapest = min(self.tiers)
        gifts = None if st is None else max(0, st // cheapest)
        try:
            now = time.time()
            nft = len([g for g in self.acc.stock() if not g.get("can_at") or g["can_at"] <= now])
        except Exception:
            nft = None
        return gifts, nft

    # ---------- настройки (в БД, меняются командами админа; по умолчанию из .env) ----------
    def _f(self, key, env, default):
        v = db.get(key)
        if v is None:
            v = self.cfg.get(env)
        try:
            return float(v) if v not in (None, "") else default
        except ValueError:
            return default

    def rain_left(self):
        """Секунд до конца «небопада» NFT (0 = не идёт)."""
        try:
            return max(0, int(float(db.get("rain_until", "0")) - time.time()))
        except ValueError:
            return 0

    def rain_boost(self):
        return float(db.get("rain_boost") or st.default("rain_mult")) if self.rain_left() else 1.0

    @property
    def chance(self):
        base = max(0.0, min(1.0, self._f("chance", "DROP_CHANCE", st.default("chance"))))
        return min(1.0, base * self.rain_boost())

    @property
    def enabled(self):
        return db.get("enabled", "1") == "1"

    cooldown = property(lambda s: int(s._f("cooldown", "COOLDOWN", st.default("cooldown"))))
    max_hour = property(lambda s: int(s._f("max_hour", "MAX_PER_HOUR", st.default("max_hour"))))
    max_day_stars = property(lambda s: int(s._f("day_stars", "DAILY_STARS_MAX", st.default("day_stars"))))

    @property
    def nft_share(self):
        base = max(0.0, min(1.0, self._f("nft_share", "NFT_SHARE", st.default("nft_share"))))
        return min(1.0, base + (self._f("rain_add", "RAIN_ADD", st.default("rain_add")) if self.rain_left() else 0.0))
    min_len = property(lambda s: int(s._f("min_len", "MIN_LEN", st.default("min_len"))))
    price_aware = property(lambda s: int(s._f("price_aware", "PRICE_AWARE", st.default("price_aware"))) == 1)

    @property
    def tiers(self):
        raw = db.get("tiers") or self.cfg.get("GIFT_TIERS") or st.default("tiers")
        out = []
        for p in str(raw).replace(" ", "").split(","):
            if p.isdigit() and int(p) > 0:
                out.append(int(p))
        return out or [100]

    # ---------- настройки для конкретного чата ----------
    def happy_boost(self, chat):
        """Множитель шанса от эвента «Счастливый час» в этом чате (1 = нет)."""
        try:
            until, boost = (db.get(f"happy:{chat}") or "0|1").split("|")
            return float(boost) if float(until) > time.time() else 1.0
        except ValueError:
            return 1.0

    def happy_left(self, chat):
        try:
            return max(0, int(float((db.get(f"happy:{chat}") or "0|1").split("|")[0]) - time.time()))
        except ValueError:
            return 0

    def _ov(self, chat, key):
        """Личная настройка чата (/chatset) или None."""
        v = db.get(f"cs:{chat}:{key}") if chat is not None else None
        try:
            return float(v) if v not in (None, "") else None
        except ValueError:
            return None

    def _minstars(self, tiers):
        """В режиме «заработай» дешёвые подарки не выдаём: только от min_stars (если таких нет — самый дорогой из доступных)."""
        if int(self._f("quest", "QUEST", st.default("quest"))) != 1:
            return tiers
        lo = int(self._f("min_stars", "MIN_STARS", st.default("min_stars")))
        return [t for t in tiers if t >= lo] or [max(tiers)]

    def params(self, chat=None, sub=False):
        """Действующие настройки для чата. sub=True: чат подписчика (свои, более строгие лимиты, без NFT по умолчанию)."""
        boost = self.happy_boost(chat) if chat is not None else 1.0
        if not sub:
            ch = self._ov(chat, "chance")
            base = ch if ch is not None else self.chance
            return {"chance": min(1.0, base * boost), "cooldown": int(self._ov(chat, "cooldown") or self.cooldown), "max_hour": self.max_hour,
                    "day_stars": self.max_day_stars, "nft_share": self.nft_share, "min_len": int(self._ov(chat, "min_len") or self.min_len),
                    "tiers": self._minstars(self.tiers), "per_chat": False}
        cap = max(0.0, min(1.0, self._f("sub_max_chance", "SUB_MAX_CHANCE", st.default("sub_max_chance"))))
        ch = self._ov(chat, "chance")
        base = max(0.0, min(1.0, self._f("sub_chance", "SUB_CHANCE", st.default("sub_chance"))))
        chance = min(cap, ch if ch is not None else base)
        tier_max = int(self._f("sub_tier_max", "SUB_TIER_MAX", st.default("sub_tier_max")))
        tiers = [t for t in self.tiers if t <= tier_max] or [min(self.tiers)]
        nft_on = int(self._f("sub_nft", "SUB_NFT", st.default("sub_nft"))) == 1
        return {"chance": min(1.0, chance * boost), "cooldown": max(self.cooldown, int(self._ov(chat, "cooldown") or 0), 60),
                "max_hour": int(self._f("sub_max_hour", "SUB_MAX_HOUR", st.default("sub_max_hour"))),
                "day_stars": int(self._f("sub_day_stars", "SUB_DAY_STARS", st.default("sub_day_stars"))),
                "nft_share": self.nft_share if nft_on else 0.0, "min_len": max(int(self._ov(chat, "min_len") or 0), self.min_len),
                "tiers": self._minstars(tiers), "per_chat": True}

    # ---------- можно ли выдавать ----------
    def should_try(self, uid, text, now=None, chat=None, sub=False):
        """(можно, причина). Шанс бросается в самом конце."""
        now = now or time.time()
        p = self.params(chat, sub)
        if not self.enabled:
            return False, "выключено"
        if db.get(f"off:{chat}") == "1":
            return False, "выключено в этом чате"
        if self.rand_mode and not sub:
            return self.random_step(uid, text, chat)
        quest0 = int(self._f("quest", "QUEST", st.default("quest"))) == 1
        if not quest0 and len((text or "").strip()) < p["min_len"]:
            return False, "коротко"
        if quest0 and not (text or "").strip():
            return False, "пусто"
        if uid in self.busy:
            return False, "занят"
        quest = int(self._f("quest", "QUEST", st.default("quest"))) == 1
        if not quest and now - db.last_ok(uid) < p["cooldown"]:
            return False, "кулдаун"
        scope = chat if p["per_chat"] else None
        if p["max_hour"] and db.count_since(now - 3600, scope) >= p["max_hour"]:
            return False, "лимит в час"
        if int(self._f("quest", "QUEST", st.default("quest"))) == 1:
            return self.quest_step(uid, text, now, chat, p)
        # «гарантия»: не больше pity подходящих сообщений в чате подряд без приза
        pity = int(self._f("pity", "PITY", st.default("pity")))
        key = f"pity:{chat}"
        n = int(self._f(key, "_", 0)) + 1
        if (pity and n >= pity) or random.random() < p["chance"]:
            db.put(key, 0)
            return True, "гарантия" if (pity and n >= pity) else "шанс"
        db.put(key, n)
        return False, "шанс"

    # ---------- режим «рандом»: приз выпадает через случайное число сообщений, без лимитов ----------
    rand_mode = property(lambda s: int(s._f("rand_mode", "RAND_MODE", 1)) == 1)

    def random_step(self, uid, text, chat):
        """В каждом чате свой счётчик. Следующий приз — через случайное число сообщений (RAND_MIN..RAND_MAX), никогда не за каждое."""
        if not (text or "").strip():
            return False, "пусто"
        if uid in self.busy:
            return False, "занят"
        lo = max(2, int(self._f("rand_min", "RAND_MIN", 2)))
        hi = max(lo, int(self._f("rand_max", "RAND_MAX", 15)))
        key, tkey = f"rcnt:{chat}", f"rtgt:{chat}"
        n = int(self._f(key, "_", 0)) + 1
        tgt = int(self._f(tkey, "_", 0)) or random.randint(lo, hi)
        if n >= tgt:
            db.put(key, 0)
            db.put(tkey, random.randint(lo, hi))
            return True, f"рандом: выпало на {n}-м сообщении"
        db.put(key, n)
        db.put(tkey, tgt)
        return False, f"рандом: {n}/{tgt}"

    def quest_cfg(self):
        g = lambda k, e: self._f(k, e, st.default(k))
        return {"need": int(g("need_msgs", "NEED_MSGS")), "chance": min(1.0, max(0.0, g("quest_chance", "QUEST_CHANCE"))), "extra": int(g("quest_extra", "QUEST_EXTRA")),
                "gap": int(g("msg_gap", "MSG_GAP")), "min": int(g("min_stars", "MIN_STARS")), "len": int(g("quest_len", "QUEST_LEN")), "junk": int(g("junk", "JUNK_FILTER")), "rep": int(g("no_repeat", "NO_REPEAT"))}

    def quest_progress(self, uid, chat):
        """(сколько засчитано, сколько нужно)."""
        raw = db.get(f"q:{chat}:{uid}") or "0|0|"
        try:
            return int(raw.split("|")[0]), self.quest_cfg()["need"]
        except ValueError:
            return 0, self.quest_cfg()["need"]

    @staticmethod
    def junk(norm, need):
        """Причина, почему сообщение не засчитывается («мусор»), или пустая строка. Буква-две, набор одинаковых букв, куча односложных обрывков — не считаются."""
        toks = [t for t in re.split(r"\W+", norm) if t]
        letters = sum(ch.isalpha() for ch in norm)
        if letters < need:
            return f"коротко ({letters} букв < {need})"
        if len(set(ch for ch in norm if ch.isalnum())) < 4:
            return "одни и те же буквы"
        if not any(sum(c.isalpha() for c in t) >= 3 for t in toks):
            return "нет нормального слова"
        if sum(1 for t in toks if len(t) <= 2) * 100 > 60 * len(toks):
            return "слишком много обрывков"
        return ""

    def quest_step(self, uid, text, now, chat, p):
        """Система «заработай»: сообщение засчитывается (с паузой и без повторов); набрал need — дальше шанс, а не позже need+extra приз гарантирован."""
        q = self.quest_cfg()
        key = f"q:{chat}:{uid}"
        parts = (db.get(key) or "0|0|").split("|", 2)
        try:
            n, last = int(parts[0]), float(parts[1])
        except ValueError:
            n, last = 0, 0.0
        prev = parts[2] if len(parts) > 2 else ""
        norm = (text or "").strip().lower()
        if len(norm) < q["len"]:
            return False, f"не засчитано: короче {q['len']}"
        if q["junk"]:
            bad = self.junk(norm, max(q["len"], 6))
            if bad:
                return False, "не засчитано: " + bad
        if now - last < q["gap"] or (q["rep"] and norm == prev):
            return False, f"не засчитано ({n}/{q['need']})"
        n += 1
        if n < q["need"]:
            db.put(key, f"{n}|{now}|{norm}")
            return False, f"накопление {n}/{q['need']}"
        if n >= q["need"] + q["extra"] or random.random() < q["chance"]:
            db.put(key, f"0|{now}|{norm}")
            return True, f"приз после {n} сообщений"
        db.put(key, f"{n}|{now}|{norm}")
        return False, f"набрано {n}, ждём удачу"

    def day_budget_left(self, now=None, chat=None, sub=False):
        p = self.params(chat, sub)
        if not p["day_stars"]:
            return 10 ** 9
        lt = time.localtime(now or time.time())
        start = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
        bonus = 0
        if not p["per_chat"]:                       # экономика: часть сегодняшнего дохода идёт в бюджет подарков
            bonus = int(self._f("eco_share", "ECO_SHARE", st.default("eco_share")) * db.income_since(start)["total"])
        return p["day_stars"] + bonus - db.stars_since(start, chat if p["per_chat"] else None)

    # ---------- выбор и выдача ----------
    def pick_gift(self, tiers=None, left=None, stars=None, free=False):
        """Подарок за звёзды. Цена выбирается с весом 1/цена^TIER_EXP (дешёвые чаще), внутри цены — случайный."""
        if free and stars is None:
            cat = [g for g in self.acc.catalog() if not g["sold_out"]]
            bal = self.stars_left()
            if bal is not None:
                cat = [g for g in cat if g["stars"] <= bal]          # единственное ограничение: хватает ли звёзд на аккаунте
            if not cat:
                raise LookupError("на аккаунте не хватает звёзд ни на один подарок")
            if self.price_aware:                                      # бот читает цены каталога: дорогие подарки выпадают реже (вес 1/цена^TIER_EXP)
                by = {}
                for g in cat:
                    by.setdefault(g["stars"], []).append(g)
                prices = sorted(by)
                price = random.choices(prices, weights=[1.0 / (p ** self.tier_exp) for p in prices], k=1)[0]
                return random.choice([g for g in by[price] if not g["limited"]] or by[price])
            return random.choice(cat)                                 # цены не учитываются: любой подарок равновероятно
        tiers = tiers or self.tiers
        left = self.day_budget_left() if left is None else left
        cat = [g for g in self.acc.catalog() if not g["sold_out"] and g["stars"] in tiers and (stars is None or g["stars"] == stars)]
        if not cat:
            raise LookupError("в каталоге нет подарков с нужной ценой " + ",".join(map(str, tiers)))
        cat = [g for g in cat if g["stars"] <= left]
        if not cat:
            raise LookupError("дневной лимит звёзд исчерпан")
        by = {}
        for g in cat:
            by.setdefault(g["stars"], []).append(g)
        prices = sorted(by)
        price = random.choices(prices, weights=[1.0 / (p ** self.tier_exp) for p in prices], k=1)[0]
        free = [g for g in by[price] if not g["limited"]] or by[price]
        return random.choice(free)

    def pick_nft(self, free=False, skip=()):
        now = time.time()
        stock = [g for g in self.acc.stock() if (not g.get("can_at") or g["can_at"] <= now) and g.get("id") not in skip]
        if not stock:
            raise LookupError("на складе нет NFT, готовых к выдаче")
        if free and not self.price_aware:
            g = random.choice(stock)                                  # цены не учитываются: любой NFT равновероятно
            return g, len(stock), self.nft_price(g)
        rows = self.nft_weights(stock)
        g, price, _ = random.choices(rows, weights=[w for _, _, w in rows], k=1)[0]
        return g, len(stock), price

    def give(self, uid, uname, chat, text_comment="Подарок за активность", force=None, sub=False, stars=None):
        """Выдаёт приз. force = 'gift' или 'nft' (эвенты), stars = цена подарка (эвенты).
        Возвращает {"ok", "kind", "title", "stars", "price", "err"}."""
        p = self.params(chat, sub)
        if self.excluded and self.excluded(chat, uid):
            return {"ok": False, "err": "владелец чата не участвует"}
        free = self.rand_mode and not sub                         # «свободная экономика»: без лимитов в своих чатах
        if free and force is None:
            order = random.sample(["nft", "gift"], 2)                 # 50/50, второй вариант — запасной
        elif force == "nft":
            order = ["nft", "gift"]                                  # NFT выдать не вышло — запасной подарок за звёзды, чтобы победитель не остался ни с чем
        elif force == "gift":
            order = ["gift"]
        else:
            order = ["nft", "gift"] if random.random() < p["nft_share"] else ["gift", "nft"]
            if p["nft_share"] <= 0:
                order = ["gift"]
        errs = []
        with self.lock:                                     # выдачи по одной: склад и баланс общие
            self.busy.add(uid)
            try:
                for kind in order:
                    rec = None
                    try:
                        if kind == "nft":
                            tried, last_e = set(), None
                            for _ in range(4):                      # не вышло с одним NFT (заблокирован, нельзя передать) — берём другой
                                g, left, price = self.pick_nft(free, tried)
                                tried.add(g.get("id"))
                                rec = db.drop_start(uid, uname, chat, "nft", f"{g['title']} #{g['num']}", 0)
                                try:
                                    self.acc.transfer(g, uid, uname)
                                except gv.PeerNotFound:
                                    raise
                                except Exception as e:
                                    db.drop_set(rec, "fail", f"{type(e).__name__}: {e}")
                                    rec, last_e = None, e
                                    print("NFT не передался, пробую другой:", type(e).__name__, e)
                                    continue
                                db.drop_set(rec, "ok")
                                return {"ok": True, "kind": "nft", "title": f"{g['title']} #{g['num']}", "stars": 0, "price": price}
                            raise last_e
                        # лимит звёзд: свободный режим и эвенты владельца без лимита; в чате подписчика лимит действует и на эвенты
                        left = 10 ** 9 if (free or (force is not None and not sub)) else self.day_budget_left(chat=chat, sub=sub)
                        g = self.pick_gift(p["tiers"] if stars is None else [stars], left, stars, free)
                        rec = db.drop_start(uid, uname, chat, "gift", f"Подарок {g['stars']}⭐", g["stars"])
                        self.acc.send_gift(g["id"], uid, uname, text_comment)
                        db.drop_set(rec, "ok")
                        return {"ok": True, "kind": "gift", "title": f"{g['stars']}⭐", "stars": g["stars"], "price": g["stars"]}
                    except gv.PeerNotFound as e:
                        if rec:
                            db.drop_set(rec, "fail", str(e))
                        return {"ok": False, "err": str(e), "peer": True}
                    except Exception as e:
                        if rec:
                            db.drop_set(rec, "fail", f"{type(e).__name__}: {e}")
                        errs.append(f"{kind}: {type(e).__name__}: {e}")
                return {"ok": False, "err": "; ".join(errs) or "нечего выдавать"}
            finally:
                self.busy.discard(uid)
