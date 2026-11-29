"""SQLite: пользователи, баланс (внутренние звёзды), фильтры, журнал, «уже видели»."""
import os
import sqlite3
import threading
import time

import config

_c = None
_lock = threading.RLock()


def init(path=None):
    global _c
    path = path or os.path.join(config.DATA_DIR, "radar.db")
    _c = sqlite3.connect(path, check_same_thread=False)
    _c.row_factory = sqlite3.Row
    _c.executescript("""
    CREATE TABLE IF NOT EXISTS users(uid INTEGER PRIMARY KEY, name TEXT, uname TEXT DEFAULT '', bal INTEGER DEFAULT 0, notify_new INTEGER DEFAULT 1, ts INTEGER);
    CREATE TABLE IF NOT EXISTS filters(id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER, gift_id TEXT, gift_title TEXT,
        model TEXT DEFAULT '', backdrop TEXT DEFAULT '', symbol TEXT DEFAULT '', pmin INTEGER DEFAULT 0, pmax INTEGER DEFAULT 0,
        auto INTEGER DEFAULT 0, on_ INTEGER DEFAULT 1, ts INTEGER);
    CREATE TABLE IF NOT EXISTS tx(id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER, kind TEXT, amount INTEGER, ref TEXT UNIQUE, ts INTEGER);
    CREATE TABLE IF NOT EXISTS seen(key TEXT PRIMARY KEY, ts INTEGER);
    CREATE TABLE IF NOT EXISTS snipes(id INTEGER PRIMARY KEY AUTOINCREMENT, gift_id TEXT, gift_title TEXT, pmin INTEGER DEFAULT 0, pmax INTEGER, qty INTEGER DEFAULT 0, got INTEGER DEFAULT 0, on_ INTEGER DEFAULT 1, ts INTEGER);
    CREATE TABLE IF NOT EXISTS buys(id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER, fid INTEGER, slug TEXT, title TEXT, price INTEGER, status TEXT, err TEXT DEFAULT '', ts INTEGER);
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


# ---- пользователи / баланс ----
def user(uid, name="", uname=""):
    x("INSERT OR IGNORE INTO users(uid,name,uname,ts) VALUES(?,?,?,?)", (uid, name, uname, int(time.time())))
    if uname or name:
        x("UPDATE users SET name=?, uname=? WHERE uid=?", (name, uname or "", uid))


def get_user(uid):
    r = q("SELECT * FROM users WHERE uid=?", (uid,))
    return r[0] if r else None


def bal(uid):
    r = get_user(uid)
    return r["bal"] if r else 0


def credit(uid, n, kind, ref):
    """Зачисляет n звёзд. ref уникален: повторный платёж/возврат не зачислится дважды. Возвращает новый баланс или None."""
    with _lock:
        cur = _c.execute("INSERT OR IGNORE INTO tx(uid,kind,amount,ref,ts) VALUES(?,?,?,?,?)", (uid, kind, n, ref, int(time.time())))
        if cur.rowcount == 0:
            return None
        _c.execute("UPDATE users SET bal=bal+? WHERE uid=?", (n, uid))
        _c.commit()
        return bal(uid)


def debit(uid, n, kind, ref):
    """Атомарно списывает n звёзд, если хватает. True/False."""
    with _lock:
        cur = _c.execute("UPDATE users SET bal=bal-? WHERE uid=? AND bal>=?", (n, uid, n))
        if cur.rowcount == 0:
            return False
        _c.execute("INSERT OR IGNORE INTO tx(uid,kind,amount,ref,ts) VALUES(?,?,?,?,?)", (uid, kind, -n, ref, int(time.time())))
        _c.commit()
        return True


# ---- фильтры ----
def add_filter(uid, gift_id, title, model, backdrop, symbol, pmin, pmax, auto):
    cur = x("INSERT INTO filters(uid,gift_id,gift_title,model,backdrop,symbol,pmin,pmax,auto,ts) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (uid, str(gift_id), title, model, backdrop, symbol, pmin, pmax, int(auto), int(time.time())))
    return cur.lastrowid


def filters(uid):
    return q("SELECT * FROM filters WHERE uid=? ORDER BY id", (uid,))


def get_filter(fid):
    r = q("SELECT * FROM filters WHERE id=?", (fid,))
    return r[0] if r else None


def active_filters():
    return q("SELECT * FROM filters WHERE on_=1")


def set_filter(fid, **kw):
    for k, v in kw.items():
        if k in ("on_", "auto"):
            x(f"UPDATE filters SET {k}=? WHERE id=?", (int(v), fid))


def del_filter(fid, uid):
    x("DELETE FROM filters WHERE id=? AND uid=?", (fid, uid))


# ---- «уже видели» ----
def seen_add(key):
    return x("INSERT OR IGNORE INTO seen(key,ts) VALUES(?,?)", (key, int(time.time()))).rowcount > 0


def seen_has(key):
    return bool(q("SELECT 1 FROM seen WHERE key=?", (key,)))


def seen_count(prefix):
    return q("SELECT COUNT(*) c FROM seen WHERE key LIKE ?", (prefix + "%",))[0]["c"]


def seen_cleanup(days=3):
    x("DELETE FROM seen WHERE key LIKE 'L:%' AND ts<?", (int(time.time()) - days * 86400,))


# ---- покупки ----
def buy_new(uid, fid, slug, title, price):
    return x("INSERT INTO buys(uid,fid,slug,title,price,status,ts) VALUES(?,?,?,?,?,'try',?)", (uid, fid, slug, title, price, int(time.time()))).lastrowid


def buy_set(bid, status, price=None, err=""):
    x("UPDATE buys SET status=?, err=?, price=COALESCE(?,price) WHERE id=?", (status, err[:300], price, bid))


def users_notify_new():
    return [r["uid"] for r in q("SELECT uid FROM users WHERE notify_new=1")]


# ---- снайпер (только владелец) ----
def snipe_add(gift_id, title, pmin, pmax, qty):
    return x("INSERT INTO snipes(gift_id,gift_title,pmin,pmax,qty,ts) VALUES(?,?,?,?,?,?)", (str(gift_id), title, pmin, pmax, qty, int(time.time()))).lastrowid


def snipes():
    return q("SELECT * FROM snipes ORDER BY id")


def snipes_active():
    return q("SELECT * FROM snipes WHERE on_=1 AND (qty=0 OR got<qty)")


def snipe_get(i):
    r = q("SELECT * FROM snipes WHERE id=?", (i,))
    return r[0] if r else None


def snipe_toggle(i):
    x("UPDATE snipes SET on_=1-on_ WHERE id=?", (i,))


def snipe_del(i):
    x("DELETE FROM snipes WHERE id=?", (i,))


def snipe_got(i):
    x("UPDATE snipes SET got=got+1 WHERE id=?", (i,))
