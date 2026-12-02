"""Эвенты для чатов (запускает админ или подписчик в своём чате):
  lottery — «Лотерея»: кнопка «Участвовать», по таймеру случайный победитель;
  race    — «Гонка сообщений»: у кого больше сообщений за время, тот и выиграл;
  word    — «Первое слово»: кто первым напишет секретное слово;
  happy   — «Счастливый час»: шанс выдачи в чате растёт в N раз на время.
(«Небопад» и «Перебив» остались как раньше: /rain и /pereviv.)
Старт и победа всегда идут с картинкой. Один эвент (кроме «Счастливого часа») на чат одновременно."""
import html
import json
import random
import threading
import time
import traceback

import db

WORDS = ["подарок", "звезда", "дроп", "кристалл", "ракета", "сюрприз", "фортуна", "джекпот", "комета", "искра", "бонус", "алмаз"]
TITLES = {"lottery": "Лотерея", "race": "Гонка сообщений", "word": "Первое слово", "happy": "Счастливый час"}


def mention(uid, uname):
    return f"@{html.escape(uname)}" if uname else f'<a href="tg://user?id={int(uid)}">игрок</a>'


def prize_label(p):
    if p.get("kind") == "nft":
        return "💎 NFT"
    return f"🎁 подарок {p['stars']}⭐" if p.get("stars") else "🎁 подарок за звёзды"


def fmt_left(sec):
    sec = max(0, int(sec))
    return f"{sec // 60} мин {sec % 60:02d} с" if sec >= 60 else f"{sec} с"


class Events:
    def __init__(self, drop, say, pic, notify_admin=None, join_markup=None):
        self.drop, self.say, self.pic = drop, say, pic
        self.notify_admin = notify_admin or (lambda t: None)
        self.join_markup = join_markup or (lambda chat: None)
        self.lock = threading.RLock()
        self.st = {}
        self.happy = {}                       # chat -> конец «Счастливого часа»
        try:
            raw = json.loads(db.get("events") or "{}")
            self.st = {int(k): v for k, v in raw.items()}
        except ValueError:
            self.st = {}

    def _save(self):
        db.put("events", json.dumps({str(k): v for k, v in self.st.items()}))

    # ---------- запуск ----------
    def check_prize(self, chat, prize, sub):
        p = self.drop.params(chat, sub)
        if prize["kind"] == "nft" and sub and p["nft_share"] <= 0:
            raise ValueError("в чатах подписчиков NFT-призы отключены (владелец включает: /set sub_nft 1)")
        if prize["kind"] == "gift" and prize.get("stars"):
            top = max(p["tiers"])
            if sub and prize["stars"] > top:
                raise ValueError(f"в вашем чате приз-подарок не дороже {top}⭐")
            if sub and p["day_stars"] and self.drop.day_budget_left(chat=chat, sub=True) < prize["stars"]:
                raise ValueError("дневной лимит звёзд на ваш чат исчерпан, эвент с таким призом не запустить")

    def start(self, chat, kind, minutes, prize, by=0, sub=False, word=None, boost=2.0):
        chat = int(chat)
        with self.lock:
            if kind == "happy":
                if self.drop.happy_left(chat):
                    raise RuntimeError("«Счастливый час» уже идёт в этом чате")
                boost = max(1.1, min(5.0 if not sub else 2.5, float(boost)))
                end = time.time() + minutes * 60
                db.put(f"happy:{chat}", f"{end}|{boost}")
                self.happy[chat] = end
                self.pic(chat, f"🍀 <b>Счастливый час!</b>\nСледующие <b>{minutes:g} мин.</b> шанс получить подарок в этом чате выше в <b>×{boost:g}</b> раза.\n"
                               "💬 Пишите в чат — призы ждут!")
                return {"type": "happy", "boost": boost}
            if chat in self.st:
                raise RuntimeError(f"в этом чате уже идёт эвент «{TITLES.get(self.st[chat]['type'], '?')}»: /event stop")
            self.check_prize(chat, prize, sub)
            now = time.time()
            ev = {"type": kind, "end": now + minutes * 60, "prize": prize, "by": int(by), "sub": bool(sub), "began": now, "minutes": minutes}
            if kind == "lottery":
                ev["users"] = {}
            elif kind == "race":
                ev["counts"] = {}
                ev["names"] = {}
            elif kind == "word":
                ev["word"] = (word or random.choice(WORDS)).strip().lower()
            else:
                raise ValueError("неизвестный эвент")
            self.st[chat] = ev
            self._save()
        pz = prize_label(prize)
        if kind == "lottery":
            self.pic(chat, f"🎟 <b>Лотерея!</b>\nПриз: {pz}\nНажми «Участвовать» — через <b>{minutes:g} мин.</b> бот случайно выберет победителя.", markup=self.join_markup(chat))
        elif kind == "race":
            self.pic(chat, f"🚀 <b>Гонка сообщений!</b>\nПриз: {pz}\nУ кого за <b>{minutes:g} мин.</b> окажется больше сообщений в чате — тот победил. Пишите!")
        elif kind == "word":
            self.pic(chat, f"⚡ <b>Первое слово!</b>\nПриз: {pz}\nКто первым напишет слово <b>«{html.escape(ev['word'])}»</b> — забирает приз!\nУ вас <b>{minutes:g} мин.</b>")
        return ev

    # ---------- участие ----------
    def join(self, uid, uname, chat):
        """Кнопка «Участвовать». Возвращает (ok, текст для всплывающего ответа)."""
        if self.drop.excluded and self.drop.excluded(chat, uid):
            return False, "Владелец чата в эвентах не участвует"
        with self.lock:
            ev = self.st.get(int(chat))
            if not ev or ev["type"] != "lottery":
                return False, "Лотерея уже закончилась"
            if str(uid) in ev["users"]:
                return True, f"Ты уже участвуешь. Участников: {len(ev['users'])}"
            ev["users"][str(uid)] = uname or ""
            self._save()
            return True, f"Ты в игре! Участников: {len(ev['users'])}"

    def on_message(self, uid, uname, chat, text):
        """Вызывается на каждое сообщение чата. True — сообщение выиграло «Первое слово» (обычную раздачу пропускаем)."""
        chat = int(chat)
        ev = self.st.get(chat)
        if not ev:
            return False
        if ev["type"] == "race":
            with self.lock:
                ev["counts"][str(uid)] = ev["counts"].get(str(uid), 0) + 1
                ev["names"][str(uid)] = uname or ""
            return False
        if ev["type"] == "word" and (text or "").strip().lower().strip(".,!?«»\"'") == ev["word"]:
            threading.Thread(target=self.finish, args=(chat, (int(uid), uname or "")), daemon=True).start()
            return True
        return False

    # ---------- итоги ----------
    def _award(self, chat, cands, ev):
        pr = ev["prize"]
        random.shuffle(cands)
        last = {"err": "нет участников"}
        for uid, uname in cands[:4]:
            r = self.drop.give(int(uid), uname, chat, "Приз эвента", force=pr["kind"], sub=ev["sub"], stars=pr.get("stars"))
            if r.get("ok"):
                return (int(uid), uname), r
            last = r
        return None, last

    def finish(self, chat, forced=None):
        chat = int(chat)
        with self.lock:
            ev = self.st.pop(chat, None)
            if ev:
                self._save()
        if not ev:
            return
        try:
            title = TITLES.get(ev["type"], "Эвент")
            cands = []
            extra = ""
            if forced:
                cands = [forced]
            elif ev["type"] == "lottery":
                cands = [(int(u), n) for u, n in ev["users"].items()]
                extra = f"\nУчастников: {len(cands)}"
            elif ev["type"] == "race":
                cnt = ev["counts"]
                if cnt:
                    top = max(cnt.values())
                    cands = [(int(u), ev["names"].get(u, "")) for u, c in cnt.items() if c == top]
                    board = sorted(cnt.items(), key=lambda kv: -kv[1])[:3]
                    extra = "\nТоп: " + ", ".join(f"{mention(int(u), ev['names'].get(u, ''))} — {c}" for u, c in board)
            if not cands:
                db.ev_log(chat, ev["type"], title, "")
                return self.say(chat, f"🏁 Эвент «{title}» закончился: победителя нет (никто не участвовал).")
            winner, res = self._award(chat, cands, ev)
            if not winner:
                self.notify_admin(f"⚠️ Эвент «{title}» в чате {chat}: приз не выдан ({res.get('err')})")
                db.ev_log(chat, ev["type"], title, "ошибка выдачи")
                hint = (" Аккаунт выдачи не знает победителя: напиши ему любое сообщение или поставь @username в профиле." if res.get("peer") else "")
                return self.say(chat, f"🏁 Эвент «{title}» закончился, но выдать приз не вышло.{hint} Админ уже знает.")
            db.ev_log(chat, ev["type"], title, str(winner[0]))
            pz = f"🎁 {res['title']}" if res["kind"] == "gift" else f"💎 NFT {html.escape(res['title'])}"
            getattr(self, "pic_win", self.pic)(chat, f"🏆 <b>Эвент «{title}» завершён!</b>\n👏 Победитель: {mention(*winner)}\n✅ Приз {pz} отправлен.{extra}")
        except Exception:
            traceback.print_exc()

    def stop(self, chat, reason="Эвент остановлен"):
        chat = int(chat)
        with self.lock:
            ev = self.st.pop(chat, None)
            if ev:
                self._save()
        hp = self.drop.happy_left(chat)
        if hp:
            db.put(f"happy:{chat}", "0|1")
            self.happy.pop(chat, None)
        if ev or hp:
            self.say(chat, "⛔ " + reason + ".")
        return bool(ev or hp)

    def status(self, chat=None):
        lines = []
        for c, ev in list(self.st.items()):
            if chat is not None and int(chat) != c:
                continue
            lines.append(f"• чат {c}: «{TITLES.get(ev['type'])}», приз {prize_label(ev['prize'])}, осталось {fmt_left(ev['end'] - time.time())}"
                         + (f", участников {len(ev.get('users', {}))}" if ev["type"] == "lottery" else "")
                         + (f", слово «{ev['word']}»" if ev["type"] == "word" else ""))
        return "\n".join(lines) or "Эвентов сейчас нет."

    # ---------- таймер ----------
    def loop(self):
        while True:
            time.sleep(3)
            try:
                now = time.time()
                for c, ev in list(self.st.items()):
                    if now >= ev["end"]:
                        self.finish(c)
                for c, end in list(self.happy.items()):
                    if now >= end:
                        self.happy.pop(c, None)
                        self.say(c, "🍀 «Счастливый час» закончился. Спасибо, что были с нами!")
            except Exception:
                traceback.print_exc()

    def start_loop(self):
        for c in self._restore_happy():
            self.happy[c] = self.drop.happy_left(c) + time.time()
        threading.Thread(target=self.loop, daemon=True).start()

    def _restore_happy(self):
        return [int(r["k"][6:]) for r in db.q("SELECT k FROM settings WHERE k LIKE 'happy:%'") if self.drop.happy_left(int(r["k"][6:]))]
