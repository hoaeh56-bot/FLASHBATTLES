import os
import sqlite3
import threading
import time

import config

_c = None
_lock = threading.RLock()


def init(path=None):
    global _c
    path = path or os.path.join(config.DATA_DIR, "drop.db")
    _c = sqlite3.connect(path, check_same_thread=False)
    _c.row_factory = sqlite3.Row
    _c.executescript("""
    CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT);
    CREATE TABLE IF NOT EXISTS subs(chat INTEGER PRIMARY KEY, owner INTEGER, until INTEGER, title TEXT DEFAULT '', warned INTEGER DEFAULT 0, created INTEGER);
    CREATE TABLE IF NOT EXISTS pending(uid INTEGER PRIMARY KEY, state TEXT, chat INTEGER DEFAULT 0, title TEXT DEFAULT '', ts INTEGER);
    CREATE TABLE IF NOT EXISTS payments(id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER, chat INTEGER, stars INTEGER, days INTEGER, charge TEXT DEFAULT '', ts INTEGER);
    CREATE TABLE IF NOT EXISTS ev_log(id INTEGER PRIMARY KEY AUTOINCREMENT, chat INTEGER, kind TEXT, title TEXT, winner TEXT, ts INTEGER);
    CREATE TABLE IF NOT EXISTS ledger(id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, stars INTEGER, chat INTEGER DEFAULT 0, ts INTEGER);
    CREATE TABLE IF NOT EXISTS prizes(id INTEGER PRIMARY KEY AUTOINCREMENT, chat INTEGER, uid INTEGER, uname TEXT DEFAULT '', kind TEXT,
        slug TEXT DEFAULT '', title TEXT DEFAULT '', stars INTEGER DEFAULT 0, source TEXT DEFAULT '', sub INTEGER DEFAULT 0,
        status TEXT DEFAULT 'pending', attempts INTEGER DEFAULT 0, err TEXT DEFAULT '', ts INTEGER, next_ts INTEGER DEFAULT 0,
        paid_title TEXT DEFAULT '', notified INTEGER DEFAULT 0);
    CREATE INDEX IF NOT EXISTS ix_prizes_status ON prizes(status, next_ts);
    CREATE TABLE IF NOT EXISTS drops(id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER, uname TEXT, chat INTEGER,
        kind TEXT, title TEXT, stars INTEGER DEFAULT 0, status TEXT, err TEXT DEFAULT '', ts INTEGER);
    """)
    _c.commit()


def q(sql, a=()):
    with _lock:
        return _c.execute(sql, a).fetchall()


def x(sql, a=()):
    with _lock:
        cur = _c.execute(sql, a)
        _c.commit()
        return cur


def get(k, default=None):
    r = q("SELECT v FROM settings WHERE k=?", (k,))
    return r[0]["v"] if r else default


def put(k, v):
    x("INSERT INTO settings(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, str(v)))


def drop_start(uid, uname, chat, kind, title, stars):
    return x("INSERT INTO drops(uid,uname,chat,kind,title,stars,status,ts) VALUES(?,?,?,?,?,?,'try',?)",
             (uid, uname or "", chat, kind, title, stars, int(time.time()))).lastrowid


def drop_set(i, status, err=""):
    x("UPDATE drops SET status=?, err=? WHERE id=?", (status, err[:300], i))


def last_ok(uid):
    r = q("SELECT MAX(ts) t FROM drops WHERE uid=? AND status IN ('ok','try')", (uid,))
    return r[0]["t"] or 0


def count_since(ts, chat=None):
    if chat is not None:
        return q("SELECT COUNT(*) c FROM drops WHERE status IN ('ok','try') AND ts>=? AND chat=?", (ts, chat))[0]["c"]
    return q("SELECT COUNT(*) c FROM drops WHERE status IN ('ok','try') AND ts>=?", (ts,))[0]["c"]


def stars_since(ts, chat=None):
    if chat is not None:
        return q("SELECT COALESCE(SUM(stars),0) s FROM drops WHERE kind='gift' AND status IN ('ok','try') AND ts>=? AND chat=?", (ts, chat))[0]["s"]
    return q("SELECT COALESCE(SUM(stars),0) s FROM drops WHERE kind='gift' AND status IN ('ok','try') AND ts>=?", (ts,))[0]["s"]


def stats():
    r = q("SELECT kind, status, COUNT(*) c FROM drops GROUP BY kind, status")
    return {f"{x['kind']}/{x['status']}": x["c"] for x in r}


# ---- белый список чатов (раздача ТОЛЬКО в них) ----
def chats():
    raw = get("chats", "")
    return {int(x) for x in raw.split(",") if x.strip().lstrip("-").isdigit()}


def chat_add(cid):
    s = chats(); s.add(int(cid)); put("chats", ",".join(str(i) for i in sorted(s)))


def chat_del(cid):
    s = chats(); s.discard(int(cid)); put("chats", ",".join(str(i) for i in sorted(s)))


# ---- статистика ----
def stats_report(since_ts=0):
    ok = "status='ok' AND ts>=?"
    tot = q(f"SELECT kind, COUNT(*) c, COALESCE(SUM(stars),0) s FROM drops WHERE {ok} GROUP BY kind", (since_ts,))
    fail = q("SELECT COUNT(*) c FROM drops WHERE status='fail' AND ts>=?", (since_ts,))[0]["c"]
    top = q(f"SELECT uid, MAX(uname) un, COUNT(*) c FROM drops WHERE {ok} GROUP BY uid ORDER BY c DESC LIMIT 5", (since_ts,))
    chats = q(f"SELECT chat, COUNT(*) c FROM drops WHERE {ok} GROUP BY chat ORDER BY c DESC LIMIT 5", (since_ts,))
    users = q(f"SELECT COUNT(DISTINCT uid) c FROM drops WHERE {ok}", (since_ts,))[0]["c"]
    return {"tot": {r["kind"]: (r["c"], r["s"]) for r in tot}, "fail": fail, "top": top, "chats": chats, "users": users}


# ---- подписки на чаты ----
def sub_get(chat):
    r = q("SELECT * FROM subs WHERE chat=?", (int(chat),))
    return dict(r[0]) if r else None


def sub_active(chat, now=None):
    s = sub_get(chat)
    return bool(s) and s["until"] > (now or time.time())


def sub_add(chat, owner, days, title="", now=None):
    """Продлевает подписку на чат (от конца текущей, если она ещё идёт). Возвращает новый срок (unix)."""
    now = int(now or time.time())
    cur = sub_get(chat)
    base = max(now, cur["until"]) if cur else now
    until = int(base + days * 86400)
    if cur:
        x("UPDATE subs SET owner=?, until=?, title=?, warned=0 WHERE chat=?", (int(owner), until, title or cur["title"], int(chat)))
    else:
        x("INSERT INTO subs(chat,owner,until,title,warned,created) VALUES(?,?,?,?,0,?)", (int(chat), int(owner), until, title, now))
    return until


def sub_drop(chat):
    x("DELETE FROM subs WHERE chat=?", (int(chat),))


def subs_of(uid):
    return [dict(r) for r in q("SELECT * FROM subs WHERE owner=? ORDER BY until DESC", (int(uid),))]


def subs_all():
    return [dict(r) for r in q("SELECT * FROM subs ORDER BY until DESC")]


def sub_warn(chat, level):
    x("UPDATE subs SET warned=? WHERE chat=?", (level, int(chat)))


def sub_chats(now=None):
    now = now or time.time()
    return {r["chat"] for r in q("SELECT chat FROM subs WHERE until>?", (now,))}


def pend_set(uid, state, chat=0, title=""):
    x("INSERT INTO pending(uid,state,chat,title,ts) VALUES(?,?,?,?,?) ON CONFLICT(uid) DO UPDATE SET state=excluded.state, chat=excluded.chat, title=excluded.title, ts=excluded.ts",
      (int(uid), state, int(chat), title, int(time.time())))


def pend_get(uid):
    r = q("SELECT * FROM pending WHERE uid=?", (int(uid),))
    return dict(r[0]) if r else None


def pend_clear(uid):
    x("DELETE FROM pending WHERE uid=?", (int(uid),))


def pay_add(uid, chat, stars, days, charge=""):
    x("INSERT INTO payments(uid,chat,stars,days,charge,ts) VALUES(?,?,?,?,?,?)", (int(uid), int(chat), int(stars), int(days), charge or "", int(time.time())))


def pay_total(since=0):
    r = q("SELECT COUNT(*) c, COALESCE(SUM(stars),0) s FROM payments WHERE ts>=?", (since,))[0]
    return r["c"], r["s"]


def ev_log(chat, kind, title, winner):
    x("INSERT INTO ev_log(chat,kind,title,winner,ts) VALUES(?,?,?,?,?)", (int(chat), kind, title, winner or "", int(time.time())))


def ev_recent(n=8):
    return [dict(r) for r in q("SELECT * FROM ev_log ORDER BY id DESC LIMIT ?", (n,))]


def top_chat(chat, since):
    return q("SELECT uid, MAX(uname) un, COUNT(*) c FROM drops WHERE status='ok' AND chat=? AND ts>=? GROUP BY uid ORDER BY c DESC LIMIT 10", (int(chat), since))


def user_drops(uid, n=8):
    tot = q("SELECT COUNT(*) c FROM drops WHERE status='ok' AND uid=?", (int(uid),))[0]["c"]
    rows = q("SELECT kind, title, ts FROM drops WHERE status='ok' AND uid=? ORDER BY id DESC LIMIT ?", (int(uid), n))
    return tot, rows


def settings_clear(prefix):
    x("DELETE FROM settings WHERE k LIKE ?", (prefix + "%",))


# ---- экономика: доходы (подписки + платные сообщения «Перебива») ----
def inc_add(kind, stars, chat=0):
    x("INSERT INTO ledger(kind,stars,chat,ts) VALUES(?,?,?,?)", (kind, int(stars), int(chat), int(time.time())))


def income_since(since):
    """{'sub': звёзд с подписок, 'auction': звёзд с платных сообщений, 'total'}"""
    sub = pay_total(since)[1]
    au = q("SELECT COALESCE(SUM(stars),0) s FROM ledger WHERE kind='auction' AND ts>=?", (since,))[0]["s"]
    return {"sub": sub, "auction": au, "total": sub + au}


def spend_since(since):
    """(звёзд на подарки, штук NFT)"""
    g = q("SELECT COALESCE(SUM(stars),0) s FROM drops WHERE status='ok' AND kind='gift' AND ts>=?", (since,))[0]["s"]
    n = q("SELECT COUNT(*) c FROM drops WHERE status='ok' AND kind='nft' AND ts>=?", (since,))[0]["c"]
    return g, n


# ---------- очередь невыданных призов ----------
def prize_add(chat, uid, uname, kind, source, slug="", title="", stars=0, sub=False):
    return x("INSERT INTO prizes(chat,uid,uname,kind,slug,title,stars,source,sub,ts) VALUES(?,?,?,?,?,?,?,?,?,?)",
             (int(chat), int(uid), uname or "", kind, slug or "", title or "", int(stars or 0), source, int(bool(sub)), int(time.time()))).lastrowid


def prize_get(pid):
    r = q("SELECT * FROM prizes WHERE id=?", (int(pid),))
    return dict(r[0]) if r else None


def prize_set(pid, **kw):
    if not kw:
        return
    cols = ", ".join(f"{k}=?" for k in kw)
    x(f"UPDATE prizes SET {cols} WHERE id=?", (*kw.values(), int(pid)))


def prizes_due(now=None):
    return [dict(r) for r in q("SELECT * FROM prizes WHERE status='pending' AND next_ts<=? ORDER BY id", (int(now or time.time()),))]


def prizes_open(limit=30):
    return [dict(r) for r in q("SELECT * FROM prizes WHERE status IN ('pending','dead') ORDER BY id DESC LIMIT ?", (limit,))]


def prize_uids():
    return {r["uid"] for r in q("SELECT DISTINCT uid FROM prizes WHERE status='pending'")}
