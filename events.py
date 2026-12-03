"""Эвенты для чатов (запускает админ или подписчик в своём чате):
  lottery — «Лотерея»: кнопка «Участвовать», по таймеру случайный победитель;
  race    — «Гонка сообщений»: у кого больше сообщений за время, тот и выиграл;
  word    — «Первое слово»: кто первым напишет секретное слово;
  happy   — «Счастливый час»: шанс выдачи в чате растёт в N раз на время;
  math    — «Математика»: кто первым пришлёт верный ответ на пример;
  guess   — «Угадай число»: бот загадал число 1-100; точное попадание сразу выигрывает, иначе побеждает тот, кто был ближе всех.
Лотерея может быть на несколько победителей (winners).
(«Небопад» и «Перебив» остались как раньше: /rain и /pereviv.)
Старт и победа всегда идут с картинкой. Один эвент (кроме «Счастливого часа») на чат одновременно."""
import html
import json
import random
import re
import threading
import time
import traceback

import db

WORDS = ["подарок", "звезда", "дроп", "кристалл", "ракета", "сюрприз", "фортуна", "джекпот", "комета", "искра", "бонус", "алмаз"]
TITLES = {"lottery": "Лотерея", "race": "Гонка сообщений", "word": "Первое слово", "happy": "Счастливый час",
          "math": "Математика", "guess": "Угадай число"}
MAX_TRIES = 3                  # попыток ответа на человека в «Математике» и «Угадай число» (иначе число подбирают перебором)


def make_math():
    """Пример и ответ. Достаточно сложный, чтобы не отвечать наугад, и решаемый в уме."""
    k = random.choice(("mul", "add", "sub", "mix"))
    if k == "mul":
        a, b = random.randint(6, 19), random.randint(6, 19)
        return f"{a} × {b}", a * b
    if k == "add":
        a, b, c = random.randint(20, 99), random.randint(20, 99), random.randint(10, 50)
        return f"{a} + {b} + {c}", a + b + c
    if k == "sub":
        a, b = random.randint(100, 500), random.randint(20, 99)
        return f"{a} − {b}", a - b
    a, b, c = random.randint(5, 15), random.randint(3, 9), random.randint(10, 60)
    return f"{a} × {b} + {c}", a * b + c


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
        self.payouts = None                   # очередь призов (payouts.py)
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

    def start(self, chat, kind, minutes, prize, by=0, sub=False, word=None, boost=2.0, winners=1):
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
            if sub and kind == "lottery" and prize["kind"] == "gift" and int(winners or 1) > 1:
                p = self.drop.params(chat, True)
                need = (prize.get("stars") or max(p["tiers"])) * min(3, int(winners))
                if p["day_stars"] and self.drop.day_budget_left(chat=chat, sub=True) < need:
                    raise ValueError(f"дневного лимита звёзд на ваш чат не хватит на {min(3, int(winners))} победителей (нужно до {need}⭐)")
            now = time.time()
            ev = {"type": kind, "end": now + minutes * 60, "prize": prize, "by": int(by), "sub": bool(sub), "began": now, "minutes": minutes}
            if kind == "lottery":
                ev["users"] = {}
                ev["winners"] = max(1, min(3 if sub else 10, int(winners or 1)))
            elif kind == "race":
                ev["counts"] = {}
                ev["names"] = {}
            elif kind == "word":
                ev["word"] = (word or random.choice(WORDS)).strip().lower()
            elif kind == "math":
                expr, ans = make_math()
                ev["expr"], ev["word"], ev["tries"] = expr, str(ans), {}
            elif kind == "guess":
                ev["num"], ev["best"], ev["tries"] = random.randint(1, 100), None, {}
                ev["hints"] = [now + minutes * 60 * k for k in (0.34, 0.67)]
            else:
                raise ValueError("неизвестный эвент")
            self.st[chat] = ev
            self._save()
        pz = prize_label(prize)
        if kind == "lottery":
            n = ev["winners"]
            self.pic(chat, f"🎟 <b>Лотерея!</b>\nПриз: {pz}" + (f" · победителей: <b>{n}</b>" if n > 1 else "") +
                           f"\nНажми «Участвовать» — через <b>{minutes:g} мин.</b> бот случайно выберет {'победителей' if n > 1 else 'победителя'}.", markup=self.join_markup(chat))
        elif kind == "math":
            self.pic(chat, f"🧮 <b>Математика!</b>\nПриз: {pz}\nКто первым пришлёт верный ответ, тот и выиграл:\n<b>{ev['expr']} = ?</b>\n"
                           f"У вас <b>{minutes:g} мин.</b>, на человека {MAX_TRIES} попытки.")
        elif kind == "guess":
            self.pic(chat, f"🔢 <b>Угадай число!</b>\nПриз: {pz}\nЯ загадал число от <b>1 до 100</b>. Пишите числа в чат: точное попадание выигрывает сразу, "
                           f"а если никто не угадает за <b>{minutes:g} мин.</b>, приз получит тот, кто был ближе всех. {MAX_TRIES} попытки на человека.")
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
        t = (text or "").strip().lower().strip(".,!?«»\"'")
        if ev["type"] == "word" and t == ev["word"]:
            threading.Thread(target=self.finish, args=(chat, (int(uid), uname or "")), daemon=True).start()
            return True
        if ev["type"] == "math":
            m = re.sub(r"\s+", "", t.replace("=", ""))
            if re.fullmatch(r"-?\d{1,6}", m):
                with self.lock:
                    n = ev["tries"].get(str(uid), 0)
                    if n >= MAX_TRIES:
                        return False
                    ev["tries"][str(uid)] = n + 1
                if m == ev["word"]:
                    threading.Thread(target=self.finish, args=(chat, (int(uid), uname or "")), daemon=True).start()
                    return True
            return False
        if ev["type"] == "guess" and re.fullmatch(r"\d{1,3}", t):
            n = int(t)
            with self.lock:
                tries = ev["tries"].get(str(uid), 0)
                if tries >= MAX_TRIES or not 1 <= n <= 100:
                    return False
                ev["tries"][str(uid)] = tries + 1
                d = abs(n - ev["num"])
                if ev["best"] is None or d < ev["best"]["d"]:
                    ev["best"] = {"d": d, "uid": int(uid), "name": uname or "", "n": n}
            if n == ev["num"]:
                threading.Thread(target=self.finish, args=(chat, (int(uid), uname or "")), daemon=True).start()
                return True
        return False

    # ---------- итоги ----------
    def _award(self, chat, cands, ev, n=1):
        """Выдаёт приз n победителям. Если кому-то выдать не вышло, пробует следующих кандидатов (до n+3 попыток).
        Возвращает (список (uid, uname, результат), последняя ошибка, первый неудачник)."""
        pr = ev["prize"]
        random.shuffle(cands)
        got, last, first_fail = [], {"err": "нет участников"}, None
        tried = 0
        for uid, uname in cands:
            if len(got) >= n or tried >= n + 3:
                break
            tried += 1
            r = self.drop.give(int(uid), uname, chat, "Приз эвента", force=pr["kind"], sub=ev["sub"], stars=pr.get("stars"))
            if r.get("ok"):
                got.append((int(uid), uname, r))
            else:
                last = r
                if first_fail is None:
                    first_fail = (int(uid), uname)
        return got, last, first_fail

    def _reserve(self, chat, who, ev, title, why):
        """Приз не удалось выдать никому: резервируем за победителем, очередь выдаст сама. Возвращает подсказку для чата."""
        pr = ev["prize"]
        if self.payouts is None:
            return ""
        self.payouts.add(chat, who[0], who[1], pr["kind"], f"Эвент «{title}»", stars=pr.get("stars"), sub=ev["sub"], err=why)
        return True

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
            n = 1
            if forced:
                cands = [forced]
            elif ev["type"] == "lottery":
                cands = [(int(u), nm) for u, nm in ev["users"].items()]
                n = min(ev.get("winners", 1), max(1, len(cands)))
                extra = f"\nУчастников: {len(cands)}"
            elif ev["type"] == "race":
                cnt = ev["counts"]
                if cnt:
                    top = max(cnt.values())
                    cands = [(int(u), ev["names"].get(u, "")) for u, c in cnt.items() if c == top]
                    board = sorted(cnt.items(), key=lambda kv: -kv[1])[:3]
                    extra = "\nТоп: " + ", ".join(f"{mention(int(u), ev['names'].get(u, ''))} — {c}" for u, c in board)
            elif ev["type"] == "guess" and ev.get("best"):
                b = ev["best"]
                cands = [(b["uid"], b["name"])]
                extra = f"\nЗагадано было: <b>{ev['num']}</b>, ответ победителя: {b['n']}" + ("" if b["d"] else " (точно!)")
            elif ev["type"] == "math":
                extra = f"\nОтвет: <b>{ev['word']}</b>"
            if forced and ev["type"] == "guess":
                extra = f"\nЗагадано было: <b>{ev['num']}</b>, угадано точно!"
            if not cands:
                db.ev_log(chat, ev["type"], title, "")
                tail = f" Ответ: {ev['word']}." if ev["type"] == "math" else (f" Было загадано {ev['num']}." if ev["type"] == "guess" else "")
                return self.say(chat, f"🏁 Эвент «{title}» закончился: победителя нет (никто не участвовал).{tail}")
            got, last, first_fail = self._award(chat, cands, ev, n)
            if not got:
                who = first_fail or cands[0]
                hint = (" Аккаунт выдачи не знает победителя: напиши ему любое сообщение или поставь @username в профиле, и приз придёт сразу." if last.get("peer") else "")
                reserved = self._reserve(chat, who, ev, title, last.get("err") or "причина неизвестна")
                if not reserved:
                    self.notify_admin(f"⚠️ Эвент «{title}» в чате {chat}: приз не выдан ({last.get('err')})")
                db.ev_log(chat, ev["type"], title, "ошибка выдачи")
                tail = ("Приз закреплён за " + mention(*who) + " и выдастся автоматически, как только получится." if reserved
                        else "Админ уведомлён.")
                return self.say(chat, f"🏁 Эвент «{title}» закончился.{extra}\n🏆 Победитель: {mention(*who)}\n{tail}{hint}")
            db.ev_log(chat, ev["type"], title, ",".join(str(g[0]) for g in got))
            if len(got) == 1:
                uid, uname, res = got[0]
                pz = f"🎁 {res['title']}" if res["kind"] == "gift" else f"💎 NFT {html.escape(res['title'])}"
                head = f"👏 Победитель: {mention(uid, uname)}\n✅ Приз {pz} отправлен."
            else:
                lines = [f"• {mention(u, nm)}: " + (f"🎁 {r['title']}" if r["kind"] == "gift" else f"💎 NFT {html.escape(r['title'])}") for u, nm, r in got]
                head = "👏 Победители:\n" + "\n".join(lines) + "\n✅ Призы отправлены."
                if len(got) < n:
                    head += f"\n⚠️ Выдано {len(got)} из {n}: остальным аккаунт выдачи отправить не смог (админ уведомлён)."
                    self.notify_admin(f"⚠️ Эвент «{title}» в чате {chat}: выдано {len(got)} из {n} призов ({last.get('err')})")
            getattr(self, "pic_win", self.pic)(chat, f"🏆 <b>Эвент «{title}» завершён!</b>\n{head}{extra}")
        except Exception:
            traceback.print_exc()
            self.notify_admin(f"⚠️ Эвент «{TITLES.get(ev['type'], 'Эвент')}» в чате {chat} завершился с ошибкой, смотри консоль бота")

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
                         + (f", слово «{ev['word']}»" if ev["type"] == "word" else "")
                         + (f", пример {ev['expr']}" if ev["type"] == "math" else "")
                         + (f", загадано {ev['num']}" if ev["type"] == "guess" else "")
                         + (f", победителей {ev['winners']}" if ev["type"] == "lottery" and ev.get("winners", 1) > 1 else ""))
        return "\n".join(lines) or "Эвентов сейчас нет."

    # ---------- таймер ----------
    def loop(self):
        while True:
            time.sleep(3)
            try:
                now = time.time()
                for c, ev in list(self.st.items()):
                    if now >= ev["end"]:
                        threading.Thread(target=self.finish, args=(c,), daemon=True).start()    # выдача может идти долго и не должна тормозить таймер
                    elif ev["type"] == "guess" and ev.get("hints") and now >= ev["hints"][0]:
                        ev["hints"].pop(0)
                        b = ev.get("best")
                        if b:
                            self.say(c, f"🔢 Ближе всех пока {mention(b['uid'], b['name'])}: {b['n']}. Загаданное число {'больше' if ev['num'] > b['n'] else 'меньше'}. Осталось {fmt_left(ev['end'] - now)}.")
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
