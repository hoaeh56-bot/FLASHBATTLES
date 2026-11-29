"""Gift Radar: бот-уведомления о новых подарках и о подарках на рынке по фильтрам + автопокупка."""
import html
import sys
import threading
import time
import traceback

import config
import db
import market as mk
import radar as rd
import sniper as sn

PACKS = (100, 500, 1000, 5000)
ST = {}                       # состояние мастера фильтра по пользователям


def esc(s):
    return html.escape(str(s))


def configure_api(cfg):
    base = (cfg.get("API_URL") or "").rstrip("/")
    if not base or base.lower() in ("tg", "telegram", "default"):
        return
    from telebot import apihelper
    apihelper.API_URL = base + "/bot{0}/{1}"
    apihelper.FILE_URL = base + "/file/bot{0}/{1}"
    if cfg.get("VERIFY_SSL", "0") == "0":
        import requests
        try:
            import urllib3
            urllib3.disable_warnings()
        except Exception:
            pass
        orig = requests.Session.request

        def patched(self, method, url, **kw):
            if str(url).startswith(base):
                kw["verify"] = False
            return orig(self, method, url, **kw)
        requests.Session.request = patched


def start_web(cfg):
    """Для Render/хостов: порт для проверки живости + самопинг, чтобы бесплатный сервис не засыпал."""
    port = int(cfg.get("PORT") or 0)
    if not port:
        return
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        do_HEAD = do_GET

        def log_message(self, *a):
            pass
    threading.Thread(target=ThreadingHTTPServer(("0.0.0.0", port), H).serve_forever, daemon=True).start()
    url = cfg.get("RENDER_EXTERNAL_URL")
    if url:
        def ping():
            import urllib.request
            while True:
                time.sleep(540)
                try:
                    urllib.request.urlopen(url, timeout=20).read()
                except Exception:
                    pass
        threading.Thread(target=ping, daemon=True).start()
    print(f"web: порт {port}" + (", самопинг включён" if url else ""))


def main():
    cfg = config.load()
    if not cfg.get("BOT_TOKEN"):
        sys.exit("Нет BOT_TOKEN. Впиши его в файл .env (см. .env.example)")
    admin = int(cfg.get("ADMIN_ID") or 0)
    configure_api(cfg)
    import telebot
    from telebot import types as T
    db.init()
    bot = telebot.TeleBot(cfg["BOT_TOKEN"], parse_mode="HTML")
    acc = mk.Market(cfg)
    ok = acc.start()
    print("Аккаунт-покупатель:", acc.who() if ok else "НЕ ГОТОВ — " + acc.error)

    def notify(uid, text, buy=None):
        try:
            kb = None
            if buy:
                fid, slug, price = buy
                kb = T.InlineKeyboardMarkup()
                kb.add(T.InlineKeyboardButton(f"🛒 Купить за {price}⭐", callback_data=f"buy:{fid}:{slug}:{price}"))
            bot.send_message(uid, text, reply_markup=kb)
        except Exception as e:
            print(f"не отправил {uid}: {type(e).__name__}: {e}")

    radar = rd.Radar(acc, notify, cfg)
    snp = sn.Sniper(acc, notify, admin, cfg) if admin else None

    def safe(fn):
        def w(*a):
            try:
                fn(*a)
            except Exception:
                traceback.print_exc()
        w.__name__ = fn.__name__
        return w

    # ---------- меню ----------
    def main_kb(uid):
        u = db.get_user(uid)
        kb = T.InlineKeyboardMarkup(row_width=2)
        kb.add(T.InlineKeyboardButton("➕ Новый фильтр", callback_data="new"), T.InlineKeyboardButton("📋 Мои фильтры", callback_data="list"))
        kb.add(T.InlineKeyboardButton(f"💰 Баланс: {db.bal(uid)}⭐", callback_data="bal"),
               T.InlineKeyboardButton("🔔 Новые подарки: " + ("вкл" if u and u["notify_new"] else "выкл"), callback_data="nn"))
        return kb

    HOME = ("<b>🎁 Gift Radar</b>\nСообщаю, когда в магазине появляется новый подарок, и когда на рынке выставляют подарок "
            "под твой фильтр (коллекция, модель, фон, цена). Можно включить автопокупку: бот купит подарок за твои звёзды и отправит тебе.")

    def home(chat, uid, edit=None):
        if edit:
            try:
                bot.edit_message_text(HOME, chat, edit, reply_markup=main_kb(uid))
                return
            except Exception:
                pass
        bot.send_message(chat, HOME, reply_markup=main_kb(uid))

    @bot.message_handler(commands=["start", "menu"])
    @safe
    def start(m):
        db.user(m.from_user.id, m.from_user.first_name or "", m.from_user.username or "")
        ST.pop(m.from_user.id, None)
        home(m.chat.id, m.from_user.id)

    @bot.message_handler(commands=["acc"])
    @safe
    def acc_cmd(m):
        if m.from_user.id != admin:
            return
        s = ""
        try:
            s = f"\nЗвёзд на аккаунте: {acc.stars()}⭐"
        except Exception as e:
            s = f"\nЗвёзды аккаунта: ошибка {type(e).__name__}: {e}"
        bot.send_message(m.chat.id, f"Аккаунт: {acc.who() or '—'} ({'готов' if acc.authorized else acc.error}){s}\n"
                         f"Фильтров активных: {len(db.active_filters())}\nСнайпер: {('вкл, кругов ' + str(snp.ticks)) if snp and snp.on else 'выкл'}\nПоследняя ошибка радара: {radar.last_err or 'нет'}")

    @bot.message_handler(commands=["give"])
    @safe
    def give(m):
        if m.from_user.id != admin:
            return
        try:
            _, uid, n = m.text.split()
            b = db.credit(int(uid), int(n), "admin", f"adm:{time.time()}")
            bot.send_message(m.chat.id, f"Ок, баланс {uid}: {b}⭐")
        except Exception:
            bot.send_message(m.chat.id, "Формат: /give ID ЗВЁЗДЫ")

    # ---------- мастер фильтра ----------
    def page_kb(items, page, per, prefix, extra=()):
        kb = T.InlineKeyboardMarkup(row_width=1)
        for i in range(page * per, min(len(items), (page + 1) * per)):
            kb.add(T.InlineKeyboardButton(items[i][0], callback_data=f"{prefix}:{i}"))
        nav = []
        if page > 0:
            nav.append(T.InlineKeyboardButton("◀", callback_data=f"gp:{page - 1}"))
        if (page + 1) * per < len(items):
            nav.append(T.InlineKeyboardButton("▶", callback_data=f"gp:{page + 1}"))
        if nav:
            kb.row(*nav)
        for e in extra:
            kb.add(e)
        kb.add(T.InlineKeyboardButton("✖ Отмена", callback_data="home"))
        return kb

    def step_gift(c, uid, page=0, edit=None):
        cat = acc.catalog()
        cat = sorted(cat, key=lambda g: (not g["upgrade"], g["stars"]))
        ST[uid] = {"step": "gift", "cat": cat}
        items = [(f"{'💎 ' if g['upgrade'] else ''}{g['title']} · {g['stars']}⭐", g["id"]) for g in cat]
        ST[uid]["items"] = items
        txt = "<b>Шаг 1/4.</b> Выбери коллекцию подарка:"
        kb = page_kb(items, page, 8, "g")
        (bot.edit_message_text(txt, c, edit, reply_markup=kb) if edit else bot.send_message(c, txt, reply_markup=kb))

    def attr_step(c, uid, edit, key, title, nxt):
        s = ST[uid]
        cnt = {}
        for it in s["items_m"]:
            v = it.get(key)
            if v:
                cnt[v] = cnt.get(v, 0) + 1
        names = [n for n, _ in sorted(cnt.items(), key=lambda kv: -kv[1])][:14]
        s["opts"] = names
        kb = T.InlineKeyboardMarkup(row_width=2)
        kb.add(T.InlineKeyboardButton("✅ Любая", callback_data=f"a:{key}:-1"))
        kb.add(*[T.InlineKeyboardButton(f"{n} ({cnt[n]})", callback_data=f"a:{key}:{i}") for i, n in enumerate(names)])
        kb.add(T.InlineKeyboardButton("✖ Отмена", callback_data="home"))
        bot.edit_message_text(title, c, edit, reply_markup=kb)

    def filter_card(f):
        a = "🤖 автопокупка" if f["auto"] else "🔔 только уведомление"
        pr = f"{f['pmin']}–{f['pmax']}⭐" if f["pmax"] else (f"от {f['pmin']}⭐" if f["pmin"] else "любая")
        return (f"<b>{esc(f['gift_title'])}</b>  {'▶️' if f['on_'] else '⏸'}\nМодель: {esc(f['model'] or 'любая')}\n"
                f"Фон: {esc(f['backdrop'] or 'любой')}\nУзор: {esc(f['symbol'] or 'любой')}\nЦена: {pr}\nРежим: {a}")

    def finish(c, uid, auto):
        s = ST.pop(uid, None)
        if not s:
            return
        fid = db.add_filter(uid, s["gift_id"], s["gift_title"], s.get("model", ""), s.get("backdrop", ""), s.get("symbol", ""), s["pmin"], s["pmax"], auto)
        txt = "✅ Фильтр создан. Сообщу, как только подходящий подарок появится на рынке.\n\n" + filter_card(db.get_filter(fid))
        if auto and db.bal(uid) < (s["pmin"] or 1):
            txt += "\n\n⚠️ Для автопокупки нужны звёзды на балансе — пополни в разделе «Баланс»."
        bot.send_message(c, txt, reply_markup=main_kb(uid))


    # ---------- секретный снайпер (только владелец) ----------
    def is_owner(uid):
        return bool(admin) and uid == admin

    def snipe_panel(c, edit=None):
        rules = db.snipes()
        lines = [f"<b>⚡ Снайпер</b> — {'ВКЛ' if snp.on else 'ВЫКЛ'} · опрос раз в {snp.interval:g} с · кругов: {snp.ticks}"]
        kb = T.InlineKeyboardMarkup(row_width=1)
        for r in rules:
            cap = f" · {r['got']}/{r['qty']}" if r["qty"] else f" · куплено {r['got']}"
            kb.add(T.InlineKeyboardButton(f"{'▶️' if r['on_'] else '⏸'} {r['gift_title']} до {r['pmax']}⭐{cap}", callback_data=f"sn:t:{r['id']}"))
        kb.add(T.InlineKeyboardButton("➕ Новое правило", callback_data="sn:new"),
               T.InlineKeyboardButton("⏹ Выключить всё" if snp.on else "▶️ Включить", callback_data="sn:on"))
        if rules:
            kb.add(T.InlineKeyboardButton("🗑 Удалить правило…", callback_data="sn:delmenu"))
        if snp.last_err:
            lines.append("Последняя ошибка: " + esc(snp.last_err[:150]))
        lines.append("Нажми на правило, чтобы поставить на паузу.")
        txt = "\n".join(lines)
        (bot.edit_message_text(txt, c, edit, reply_markup=kb) if edit else bot.send_message(c, txt, reply_markup=kb))

    @bot.message_handler(commands=["snipe"])
    @safe
    def snipe_cmd(m):
        if not is_owner(m.from_user.id):
            return                                                   # для остальных команды как будто нет
        snipe_panel(m.chat.id)

    def snipe_cb(q):
        uid, c, mid, d = q.from_user.id, q.message.chat.id, q.message.message_id, q.data
        if not is_owner(uid):
            return
        p = d.split(":")
        if p[1] == "on":
            snp.on = not snp.on
        elif p[1] == "t":
            db.snipe_toggle(int(p[2]))
        elif p[1] == "d":
            db.snipe_del(int(p[2]))
        elif p[1] == "delmenu":
            kb = T.InlineKeyboardMarkup(row_width=1)
            for r in db.snipes():
                kb.add(T.InlineKeyboardButton(f"🗑 {r['gift_title']} до {r['pmax']}⭐", callback_data=f"sn:d:{r['id']}"))
            kb.add(T.InlineKeyboardButton("⬅ Назад", callback_data="sn:back"))
            return bot.edit_message_text("Какое правило удалить?", c, mid, reply_markup=kb)
        elif p[1] == "new":
            cat = sorted(acc.catalog(), key=lambda g: (not g["upgrade"], g["stars"]))
            ST[uid] = {"step": "sn_gift", "cat": cat}
            items = [("🌐 ЛЮБАЯ коллекция (весь рынок)", "*")] + [(f"{'💎 ' if g['upgrade'] else ''}{g['title']}", g["id"]) for g in cat]
            ST[uid]["items"] = items
            kb = page_kb(items, 0, 8, "sg")
            return bot.edit_message_text("Где ловить? Выбери коллекцию:", c, mid, reply_markup=kb)
        snipe_panel(c, mid)

    def snipe_pick(q):
        uid, c, mid, d = q.from_user.id, q.message.chat.id, q.message.message_id, q.data
        if not is_owner(uid) or uid not in ST or ST[uid].get("step") != "sn_gift":
            return
        s = ST[uid]
        if d.startswith("gp:"):
            pg = int(d[3:])
            return bot.edit_message_text("Где ловить? Выбери коллекцию:", c, mid, reply_markup=page_kb(s["items"], pg, 8, "sg"))
        i = int(d.split(":")[1])
        title, gid = s["items"][i]
        s.update(step="sn_price", gift_id=gid, gift_title="ЛЮБАЯ" if gid == "*" else title.replace("💎 ", ""))
        bot.edit_message_text(f"<b>{esc(s['gift_title'])}</b>\nДо скольки звёзд ловить? Одним сообщением: <code>50</code>\n"
                              "Диапазон: <code>10-50</code>. Ограничить количество покупок: <code>50 x3</code>.", c, mid)

    @bot.message_handler(func=lambda m: is_owner(m.from_user.id) and ST.get(m.from_user.id, {}).get("step") == "sn_price", content_types=["text"])
    @safe
    def snipe_price(m):
        import re
        t = m.text or ""
        qty = 0
        mq = re.search(r"[xх×]\s*(\d+)", t, re.I)
        if mq:
            qty = int(mq.group(1))
            t = t[:mq.start()]
        nums = [int(n) for n in re.findall(r"\d+", t)]
        if not nums:
            return bot.send_message(m.chat.id, "Напиши число, например 50 или 10-50 x3")
        s = ST.pop(m.from_user.id)
        pmin, pmax = (0, nums[0]) if len(nums) == 1 else (min(nums[:2]), max(nums[:2]))
        db.snipe_add(s["gift_id"], s["gift_title"], pmin, pmax, qty)
        bot.send_message(m.chat.id, f"✅ Правило добавлено: {esc(s['gift_title'])}, до {pmax}⭐" + (f", не больше {qty} шт." if qty else "") +
                         "\nПроверь звёзды на аккаунте: /acc")
        snipe_panel(m.chat.id)

    @bot.callback_query_handler(func=lambda q: True)
    @safe
    def cb(q):
        if (q.data or "").startswith("sn:"):
            try:
                bot.answer_callback_query(q.id)
            except Exception:
                pass
            return snipe_cb(q)
        if (q.data or "").startswith("sg:") or ((q.data or "").startswith("gp:") and ST.get(q.from_user.id, {}).get("step") == "sn_gift"):
            try:
                bot.answer_callback_query(q.id)
            except Exception:
                pass
            return snipe_pick(q)
        uid, c, mid, d = q.from_user.id, q.message.chat.id, q.message.message_id, q.data or ""
        db.user(uid, q.from_user.first_name or "", q.from_user.username or "")
        try:
            bot.answer_callback_query(q.id)
        except Exception:
            pass
        if d == "sn:back":
            return
        if d == "home":
            ST.pop(uid, None)
            return home(c, uid, mid)
        if d == "nn":
            u = db.get_user(uid)
            db.x("UPDATE users SET notify_new=? WHERE uid=?", (0 if u["notify_new"] else 1, uid))
            return home(c, uid, mid)
        if d == "new":
            try:
                return step_gift(c, uid)
            except Exception as e:
                return bot.send_message(c, f"Не получил каталог подарков: {esc(e)}")
        if d.startswith("gp:"):
            return step_gift(c, uid, int(d[3:]), mid)
        if d.startswith("g:") and uid in ST and ST[uid].get("step") == "gift":
            g = ST[uid]["cat"][int(d[2:])]
            ST[uid].update(step="attrs", gift_id=g["id"], gift_title=g["title"])
            try:
                ST[uid]["items_m"] = acc.listings(g["id"], 100)
            except Exception as e:
                ST[uid]["items_m"] = []
                bot.send_message(c, f"Не смог посмотреть рынок этой коллекции ({esc(e)}). Выбор модели/фона пропущен.")
            return attr_step(c, uid, mid, "model", "<b>Шаг 2/4.</b> Модель:", "backdrop")
        if d.startswith("a:") and uid in ST:
            _, key, i = d.split(":")
            s = ST[uid]
            if int(i) >= 0:
                s[key] = s["opts"][int(i)]
            if key == "model":
                return attr_step(c, uid, mid, "backdrop", "<b>Шаг 3/4.</b> Фон:", "price")
            s["step"] = "price"
            return bot.edit_message_text("<b>Шаг 4/4.</b> Диапазон цены в звёздах одним сообщением, например <code>100-500</code>.\n"
                                         "Только максимум: <code>до 300</code>. Любая цена: <code>0</code>.", c, mid)
        if d in ("auto0", "auto1") and uid in ST and ST[uid].get("step") == "mode":
            return finish(c, uid, d == "auto1")
        if d == "list":
            fl = db.filters(uid)
            if not fl:
                return bot.edit_message_text("Фильтров пока нет.", c, mid, reply_markup=main_kb(uid))
            kb = T.InlineKeyboardMarkup(row_width=1)
            for f in fl:
                kb.add(T.InlineKeyboardButton(f"{'▶️' if f['on_'] else '⏸'} {f['gift_title']} · {f['model'] or '*'} · {f['pmin']}-{f['pmax']}⭐{' 🤖' if f['auto'] else ''}", callback_data=f"f:{f['id']}"))
            kb.add(T.InlineKeyboardButton("⬅ Назад", callback_data="home"))
            return bot.edit_message_text("<b>Твои фильтры</b>", c, mid, reply_markup=kb)
        if d.startswith("f:") or d.startswith("ft:") or d.startswith("fa:") or d.startswith("fd:"):
            act, fid = d.split(":")[0], int(d.split(":")[1])
            f = db.get_filter(fid)
            if not f or f["uid"] != uid:
                return
            if act == "ft":
                db.set_filter(fid, on_=not f["on_"])
            elif act == "fa":
                db.set_filter(fid, auto=not f["auto"])
            elif act == "fd":
                db.del_filter(fid, uid)
                d = "list"
                return cb_list(c, uid, mid)
            f = db.get_filter(fid)
            kb = T.InlineKeyboardMarkup(row_width=2)
            kb.add(T.InlineKeyboardButton("⏸ Пауза" if f["on_"] else "▶️ Включить", callback_data=f"ft:{fid}"),
                   T.InlineKeyboardButton("🔔 Только уведомлять" if f["auto"] else "🤖 Автопокупка", callback_data=f"fa:{fid}"))
            kb.add(T.InlineKeyboardButton("🗑 Удалить", callback_data=f"fd:{fid}"), T.InlineKeyboardButton("⬅ Назад", callback_data="list"))
            return bot.edit_message_text(filter_card(f), c, mid, reply_markup=kb)
        if d == "bal":
            kb = T.InlineKeyboardMarkup(row_width=2)
            kb.add(*[T.InlineKeyboardButton(f"+{n}⭐", callback_data=f"pay:{n}") for n in PACKS])
            kb.add(T.InlineKeyboardButton("⬅ Назад", callback_data="home"))
            return bot.edit_message_text(f"<b>Баланс: {db.bal(uid)}⭐</b>\nЗвёзды тратятся только на покупки по твоим фильтрам. "
                                         "При ошибке покупки звёзды возвращаются на баланс.", c, mid, reply_markup=kb)
        if d.startswith("pay:"):
            n = int(d[4:])
            if n not in PACKS:
                return
            bot.send_invoice(uid, title=f"Пополнение {n}⭐", description=f"{n} звёзд на баланс Gift Radar для автопокупки подарков.",
                             invoice_payload=f"topup:{n}", provider_token="", currency="XTR",
                             prices=[T.LabeledPrice(label=f"{n} звёзд", amount=n)])
            return
        if d.startswith("buy:"):
            _, fid, slug, price = d.split(":")
            f = db.get_filter(int(fid))
            if not f or f["uid"] != uid:
                return
            bot.send_message(c, "⏳ Покупаю…")
            threading.Thread(target=lambda: radar.buy(uid, f, slug, f["gift_title"], int(price)), daemon=True).start()

    def cb_list(c, uid, mid):
        class Q:  # перерисовать список после удаления
            pass
        fl = db.filters(uid)
        kb = T.InlineKeyboardMarkup(row_width=1)
        for f in fl:
            kb.add(T.InlineKeyboardButton(f"{'▶️' if f['on_'] else '⏸'} {f['gift_title']} · {f['model'] or '*'}", callback_data=f"f:{f['id']}"))
        kb.add(T.InlineKeyboardButton("⬅ Назад", callback_data="home"))
        bot.edit_message_text("<b>Твои фильтры</b>" if fl else "Фильтров нет.", c, mid, reply_markup=kb)

    @bot.message_handler(func=lambda m: m.from_user.id in ST and ST[m.from_user.id].get("step") == "price", content_types=["text"])
    @safe
    def price_in(m):
        uid = m.from_user.id
        nums = [int(x) for x in __import__("re").findall(r"\d+", m.text or "")]
        if not nums:
            return bot.send_message(m.chat.id, "Напиши числа, например 100-500")
        s = ST[uid]
        t = (m.text or "").lower()
        s["pmin"], s["pmax"] = (0, nums[0]) if len(nums) == 1 else (min(nums[:2]), max(nums[:2]))
        if len(nums) == 1 and nums[0] == 0:
            s["pmax"] = 0
        s["step"] = "mode"
        kb = T.InlineKeyboardMarkup(row_width=1)
        kb.add(T.InlineKeyboardButton("🔔 Только уведомлять", callback_data="auto0"),
               T.InlineKeyboardButton("🤖 Автопокупка (спишу звёзды с баланса)", callback_data="auto1"))
        bot.send_message(m.chat.id, "Что делать, когда подарок найдётся?", reply_markup=kb)

    @bot.pre_checkout_query_handler(func=lambda q: True)
    def pre(q):
        try:
            good = q.currency == "XTR" and (q.invoice_payload or "").startswith("topup:")
            bot.answer_pre_checkout_query(q.id, ok=good, error_message=None if good else "Неверный счёт")
        except Exception:
            traceback.print_exc()

    @bot.message_handler(content_types=["successful_payment"])
    @safe
    def paid(m):
        sp, uid = m.successful_payment, m.from_user.id
        try:
            n = int(sp.invoice_payload.split(":")[1])
        except Exception:
            return
        if sp.currency != "XTR" or sp.total_amount != n:
            return
        b = db.credit(uid, n, "topup", sp.telegram_payment_charge_id or f"{uid}-{time.time()}")
        if b is not None:
            bot.send_message(m.chat.id, f"Оплата прошла! +{n}⭐. Баланс: <b>{b}⭐</b>", reply_markup=main_kb(uid))

    radar.start()
    if snp:
        snp.start()
    start_web(cfg)
    print("Gift Radar запущен. Ctrl+C — остановить.")
    while True:                                  # 409 «другой getUpdates активен» = где-то ещё запущен бот с этим токеном
        try:
            bot.infinity_polling(allowed_updates=["message", "callback_query", "pre_checkout_query"], skip_pending=False,
                                 timeout=30, long_polling_timeout=25)
        except Exception as e:
            print(f"polling упал: {type(e).__name__}: {e}. Повтор через 5 с (если 409 — останови другую копию бота с этим токеном)")
            time.sleep(5)


if __name__ == "__main__":
    main()
