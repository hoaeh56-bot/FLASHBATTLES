"""Очередь призов: победитель эвента НИКОГДА не остаётся без приза.
Приз записывается в базу до отправки. Не вышло (NFT на «кулдауне», аккаунт выдачи не знает человека, сбой сети) — бот
пробует запасной NFT, потом подарок за звёзды, а если и это не удалось, приз ждёт в очереди и выдаётся сам (с нарастающими
паузами и сразу, когда победитель снова пишет в чат). Админ получает настоящее уведомление с причиной, а не просто «админ в курсе»."""
import html
import threading
import time
import traceback

import db
import giver as gv

BACKOFF = [30, 60, 120, 300, 600, 600, 900, 1800, 1800, 3600, 3600, 3600]      # паузы между попытками, сек
MAX_ATTEMPTS = len(BACKOFF) + 1


def mention(uid, uname):
    return f"@{html.escape(uname)}" if uname else f'<a href="tg://user?id={int(uid)}">победитель</a>'


class Payouts:
    def __init__(self, drop, acc, say, pic_win=None, notify_admin=None):
        self.drop, self.acc, self.say = drop, acc, say
        self.pic_win = pic_win or say
        self.notify_admin = notify_admin or (lambda t: None)
        self.running = set()
        self.lock = threading.Lock()
        self.uids = set()
        self.last_kick = {}
        try:
            self.uids = db.prize_uids()
        except Exception:
            self.uids = set()

    # ---------- постановка и выдача ----------
    def add(self, chat, uid, uname, kind, source, slug="", title="", stars=None, sub=False, err=""):
        """Ставит приз в очередь. err: причина, по которой выдать не вышло сразу (тогда админ уведомляется немедленно)."""
        pid = db.prize_add(chat, uid, uname, kind, source, slug, title, stars or 0, sub)
        self.uids.add(int(uid))
        if err:
            db.prize_set(pid, err=str(err)[:300], notified=1, attempts=1, next_ts=int(time.time()) + BACKOFF[0])
            self.notify_admin(f"⚠️ Приз #{pid} ({html.escape(source)}, чат {chat}) не выдан {mention(uid, uname)}: {html.escape(str(err))}. "
                              f"Бот повторит сам (через {BACKOFF[0]} с), список: /prizes.")
        return pid

    def _free_nft(self, slug):
        for g in self.acc.stock(max_age=0):
            if (g.get("slug") or "").lower() == (slug or "").lower():
                return g
        return None

    def pay(self, pid, announce=False):
        """Одна попытка выдачи. Возвращает {"ok", "title", "kind", "fallback", "err", "peer"}."""
        with self.lock:
            if pid in self.running:
                return {"ok": False, "err": "выдача уже идёт", "busy": True}
            self.running.add(pid)
        try:
            return self._pay(pid, announce)
        except Exception as e:
            traceback.print_exc()
            return {"ok": False, "err": f"{type(e).__name__}: {e}"}
        finally:
            with self.lock:
                self.running.discard(pid)

    def _pay(self, pid, announce):
        p = db.prize_get(pid)
        if not p or p["status"] != "pending":
            return {"ok": False, "err": "приз уже обработан"}
        uid, uname, chat = int(p["uid"]), p["uname"], int(p["chat"])
        res, err, peer, fallback = None, "", False, False
        if p["kind"] == "nft" and p["slug"]:
            try:
                nft = self._free_nft(p["slug"])
                if nft is None:
                    raise LookupError("этого NFT уже нет на складе")
                if nft.get("can_at") and nft["can_at"] > time.time():
                    raise PermissionError("NFT нельзя передавать до " + time.strftime("%H:%M", time.localtime(nft["can_at"])) + " (ограничение сервера)")
                self.acc.transfer(nft, uid, uname)
                res = {"ok": True, "kind": "nft", "title": p["title"]}
            except gv.PeerNotFound as e:
                err, peer = str(e), True
            except Exception as e:
                err = f"{type(e).__name__}: {e}"
        if res is None and not peer:
            fallback = bool(p["slug"])
            force = "gift" if p["kind"] == "gift" else "nft"
            r = self.drop.give(uid, uname, chat, "Приз эвента", force=force, sub=bool(p["sub"]), stars=(p["stars"] or None) if force == "gift" else None)
            if r.get("ok"):
                res = {"ok": True, "kind": r["kind"], "title": (r["title"] if r["kind"] == "gift" else r["title"])}
            else:
                err = (err + "; " if err else "") + str(r.get("err") or "нечего выдавать")
                peer = bool(r.get("peer"))
        if res:
            res["fallback"] = fallback
            title = f"подарок {res['title']}" if res["kind"] == "gift" else f"NFT {res['title']}"
            db.prize_set(pid, status="paid", paid_title=title, err="", attempts=p["attempts"] + 1)
            self._refresh_uids()
            if announce:
                try:
                    self.pic_win(chat, f"✅ <b>Приз эвента выдан!</b>\n🏆 {mention(uid, uname)} получает {'💎' if res['kind'] == 'nft' else '🎁'} {html.escape(title)}.")
                except Exception:
                    traceback.print_exc()
            if p["notified"]:
                self.notify_admin(f"✅ Приз #{pid} ({html.escape(p['source'])}) всё-таки выдан: {mention(uid, uname)} получил {html.escape(title)}.")
            return res
        n = p["attempts"] + 1
        wait = BACKOFF[min(n - 1, len(BACKOFF) - 1)]
        dead = n >= MAX_ATTEMPTS
        db.prize_set(pid, attempts=n, err=err[:300], next_ts=int(time.time()) + wait, status="dead" if dead else "pending", notified=1)
        if dead:
            self._refresh_uids()
        if not p["notified"] or dead:
            hint = "Аккаунт выдачи не знает победителя." if peer else ""
            self.notify_admin(("🛑 " if dead else "⚠️ ") + f"Приз #{pid} ({html.escape(p['source'])}, чат {chat}) не выдан {mention(uid, uname)}: {html.escape(err)}. {hint} "
                              + ("Попытки закончились: /prizes retry " + str(pid) if dead else f"Бот повторит сам (следующая попытка через {wait} с), список: /prizes."))
        return {"ok": False, "err": err, "peer": peer}

    def _refresh_uids(self):
        try:
            self.uids = db.prize_uids()
        except Exception:
            pass

    # ---------- повторы ----------
    def seen(self, uid):
        """Победитель с зависшим призом снова написал в чат: пробуем выдать сразу (не чаще раза в минуту)."""
        uid = int(uid)
        if uid not in self.uids or time.time() - self.last_kick.get(uid, 0) < 60:
            return
        self.last_kick[uid] = time.time()
        threading.Thread(target=self._kick, args=(uid,), daemon=True).start()

    def _kick(self, uid):
        for p in db.q("SELECT id FROM prizes WHERE uid=? AND status='pending'", (uid,)):
            self.pay(p["id"], announce=True)

    def retry(self, pid=None):
        """Принудительно: один приз или все висящие. Возвращает число выданных."""
        done = 0
        rows = [db.prize_get(pid)] if pid else db.prizes_open(100)
        for p in rows:
            if p and p["status"] in ("pending", "dead"):
                db.prize_set(p["id"], status="pending", next_ts=0)
                if self.pay(p["id"], announce=True).get("ok"):
                    done += 1
        return done

    def drop_prize(self, pid):
        db.prize_set(pid, status="dropped")
        self._refresh_uids()

    def loop(self):
        while True:
            time.sleep(20)
            try:
                for p in db.prizes_due():
                    self.pay(p["id"], announce=True)
            except Exception:
                traceback.print_exc()

    def start_loop(self):
        threading.Thread(target=self.loop, daemon=True).start()

    def report(self):
        rows = db.prizes_open(20)
        if not rows:
            return "Невыданных призов нет. ✅"
        out = []
        for p in rows:
            st = "⏳ ждёт" if p["status"] == "pending" else "🛑 исчерпаны попытки"
            out.append(f"#{p['id']} {st} · {html.escape(p['source'])} · чат {p['chat']} · {mention(p['uid'], p['uname'])} · "
                       f"{'💎' if p['kind'] == 'nft' else '🎁'} {html.escape(p['title'] or p['kind'])} · попыток {p['attempts']}"
                       + (f"\n   причина: {html.escape(p['err'][:140])}" if p["err"] else ""))
        return "\n".join(out) + "\n\n/prizes retry [id] — выдать сейчас · /prizes drop id — убрать из очереди"
