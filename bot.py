"""Gift Drop: бот для чатов. За сообщения в чате иногда выдаёт подарок за звёзды или случайный NFT с аккаунта выдачи.
Эвенты (лотерея, гонка, первое слово, счастливый час, небопад, перебив), подписки для чужих чатов (200⭐/день),
админка /admin и подробная справка /help admin. Премиум-эмодзи из набора upgraderofficial_byuzari. Картинка при старте эвента и при выигрыше всегда."""
import html
import os
import random
import re
import sys
import threading
import time
import traceback

import config
import db
import emojis
import helpdoc
import settings as st
import design as ds
import dropper as dr
import giver as gv
from auction import Auction, parse_time
from events import Events, TITLES, prize_label
from beacon import Beacon
from payouts import Payouts
from pics import Pics
from subs import Subs, fmt_until, left_text

BASE = os.path.dirname(os.path.abspath(__file__))
WIN_IMG = os.path.join(BASE, "assets", "win.jpg")
NOTED = {}                    # uid -> время последней подсказки «аккаунт тебя не знает»
PHRASES = ["Поздравляю!", "Вот это удача!", "Фортуна улыбнулась!", "Тебе повезло!", "Джекпот!", "Красавчик!"]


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
    """Для Render/хостов: порт для проверки живости + самопинг."""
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


def main(bot_factory=None, acc_factory=None):
    cfg = config.load()
    if not cfg.get("BOT_TOKEN"):
        sys.exit("Нет BOT_TOKEN. Впиши его в файл .env (см. .env.example)")
    admin = int(cfg.get("ADMIN_ID") or 0)
    configure_api(cfg)
    import telebot
    from telebot import types
    db.init()
    bot = (bot_factory or telebot.TeleBot)(cfg["BOT_TOKEN"], parse_mode="HTML")
    acc = (acc_factory or gv.Giver)(cfg)
    ok = acc.start()
    print("Аккаунт выдачи:", acc.who() if ok else "НЕ ГОТОВ — " + acc.error)
    drop = dr.Dropper(acc, cfg)
    try:
        me = bot.get_me()
        botname, bot_id = me.username or cfg.get("BOT_NAME") or "bot", me.id
    except Exception as e:
        botname, bot_id = cfg.get("BOT_NAME") or "bot", 0
        print("get_me не вышло:", type(e).__name__, e)

    # ---------- отправка ----------
    PROMO = (cfg.get("PROMO") or "@popaaa").strip()

    def foot(text):
        """Внизу каждого сообщения бота: подписка на канал обновлений."""
        if not PROMO or PROMO in text:
            return text
        return f"{text}\n\n📢 Подпишись на {PROMO}, чтобы быть в курсе всех обновлений"

    def say(chat, text, reply=None, markup=None):
        return say_raw(chat, foot(text), reply, markup)

    def say_raw(chat, text, reply=None, markup=None):
        fx = emojis.fx(text)
        for body in ([fx, text] if fx != text else [text]):   # сначала премиум-эмодзи, при отказе сервера обычные
            try:
                bot.send_message(chat, body, reply_to_message_id=reply, allow_sending_without_reply=True, reply_markup=markup)
                return
            except Exception as e:
                print("не отправил:", type(e).__name__, e)
        if acc.authorized:                                   # бот в чат писать не может (CHAT_ID_INVALID и т.п.) — пишет аккаунт выдачи
            try:
                acc.send_text(chat, text, reply)
            except Exception as e:
                print("аккаунтом не отправил:", type(e).__name__, e)

    def say_long(chat, text, markup=None):
        """Длинный текст режется по строкам на куски до ~3500 символов."""
        parts, cur = [], ""
        for line in text.split("\n"):
            if len(cur) + len(line) + 1 > 3500:
                parts.append(cur)
                cur = ""
            cur += line + "\n"
        parts.append(cur)
        for i, p in enumerate(parts):
            last = i == len(parts) - 1
            (say if last else say_raw)(chat, p.strip(), markup=markup if last else None)

    def pic_enabled():
        try:
            return int(float(db.get("win_pic") or cfg.get("WIN_PIC") or 1)) == 1
        except ValueError:
            return True
    pics = Pics(bot, WIN_IMG, pic_enabled)
    pics.acc = acc
    pics.admin = admin
    pics.notify = lambda t: notify_admin(t)

    def pic(chat, text, reply=None, markup=None, kind="win"):
        """kind: win — выдан подарок/NFT, start — старт любого эвента, big — победа в «Перебиве»."""
        return pics.send(chat, foot(text), reply, markup, say_raw, kind)

    def pic_start(chat, text, reply=None, markup=None):
        return pic(chat, text, reply, markup, "start")

    def pic_win(chat, text, reply=None, markup=None):
        return pic(chat, text, reply, markup, "win")

    def pic_big(chat, text, reply=None, markup=None):
        return pic(chat, text, reply, markup, "big")

    def notify_admin(text):
        if admin:
            say_raw(admin, text)

    def join_markup(chat):
        m = types.InlineKeyboardMarkup()
        m.add(types.InlineKeyboardButton("🎟 Участвовать", callback_data=f"ev:join:{chat}"))
        return m

    subs = Subs(bot, cfg, say, pic_start, notify_admin, admin, bot_id)
    events = Events(drop, say, pic_start, notify_admin, join_markup)
    events.pic_win = pic_win
    payouts = Payouts(drop, acc, say, pic_win, notify_admin)      # очередь призов: победитель не остаётся без приза
    events.payouts = payouts
    def post(chat, text):
        text = foot(text)
        for body in ([emojis.fx(text), text] if emojis.fx(text) != text else [text]):
            try:
                return bot.send_message(chat, body).message_id
            except Exception as e:
                print("табло не отправил:", type(e).__name__, e)
        if acc.authorized:
            try:
                return acc.send_text(chat, text)
            except Exception as e:
                print("табло аккаунтом не отправил:", type(e).__name__, e)
        return None

    def delete(chat, mid):
        try:
            bot.delete_message(chat, mid)
        except Exception:
            if acc.authorized:
                acc.delete_msg(chat, mid)
    auction = Auction(acc, say, pic_start, post, delete)
    auction.pic_big = pic_big
    auction.payouts = payouts
    auction.notify_admin = notify_admin
    beacon = Beacon(lambda: allowed_chats() | db.sub_chats(), post, delete, drop, events, auction, drop.inventory)
    auction.after_price = lambda: max(0, int(drop._f("after_price", "AFTER_PRICE", 20)))

    # ---------- права и чаты ----------
    def is_owner_id(uid):
        return bool(admin) and uid == admin

    def is_admin(m):
        return bool(m.from_user) and is_owner_id(m.from_user.id)

    def allowed_chats():
        env = {int(x) for x in str(cfg.get("ALLOWED_CHATS") or "").replace(" ", "").split(",") if x.lstrip("-").isdigit()}
        return env | db.chats()

    def chat_mode(chat):
        """'main' — чат владельца (белый список), 'sub' — чат с активной подпиской, None — бот там молчит."""
        chat = int(chat)
        if chat in allowed_chats():
            return "main"
        return "sub" if db.sub_active(chat) else None

    def getv(key):
        env, dflt, kind = st.REG[key][0], st.REG[key][1], st.REG[key][2]
        v = db.get(key)
        if v is None:
            v = cfg.get(env)
        if v is None:
            return dflt
        if kind in ("pct", "float"):
            try:
                return float(v)
            except ValueError:
                return dflt
        if kind == "int":
            try:
                return int(float(v))
            except ValueError:
                return dflt
        return v

    def resolve_any(arg):
        """@имя / ссылка / id -> (id, название) для владельца."""
        a = (arg or "").strip().split("?")[0].rstrip("/").split("/")[-1].lstrip("@")
        if not a:
            raise ValueError("не вижу чат")
        if a.lstrip("-").isdigit():
            return int(a), a
        try:
            ch = bot.get_chat("@" + a)
            return ch.id, getattr(ch, "title", "") or a
        except Exception:
            return acc.resolve_chat(a)

    # ---------- выдача приза ----------
    def win_text(r, chat, sub):
        prize = f"🎁 {r['title']}" if r["kind"] == "gift" else f"💎 NFT {esc(r['title'])} (~{r.get('price', 0)}⭐)"
        left = ""
        if not sub:
            gifts, nft = drop.inventory()
            left = "\n🛒 В наличии: 🎁 " + (f"{gifts}" if gifts is not None else "—") + " подарков · 💎 " + (f"{nft}" if nft is not None else "—") + " NFT"
        promo = ""
        ch, chat_name = cfg.get("CHANNEL"), cfg.get("CHAT")
        if (ch or chat_name) and not sub:
            promo = "\n\n" + "Подпишись на " + esc(ch or "") + (" и зайди в чат " + esc(chat_name) if chat_name else "") + ", общайся там, получая подарки и нфт!"
        who = r.get("who") or ""
        line = "━━━━━━━━━━━━━━"
        return (f"✨ {line} ✨\n👏 <b>{random.choice(PHRASES)}</b>\n🍀 Фортуна улыбнулась {who}!\n{line}\n"
                f"🎁 <b>Приз:</b> {prize}\n✅ Отправлен от @{esc(botname)}\n{line}\n"
                f"💬 Пиши сообщения в чате и получай шанс так же залутать подарки{left}{promo}")

    def announce(chat, reply, r, sub=False):
        r = dict(r, who=r.get("who") or "")
        pic(chat, win_text(r, chat, sub), reply)         # картинка показывается всегда (pics.send сам делает запасные попытки)

    def bonus_roll(uid, uname, chat, mid):
        """Бонусные призы (только в своих чатах): купон на подписку 1–2 дня вместо подарка. Возвращает True, если приз выдан этим."""
        if random.random() >= max(0.0, min(1.0, drop._f("bonus_chance", "BONUS_CHANCE", 0.12))):
            return False
        days = random.choice([1, 2])
        db.put(f"coupon:{uid}", int(float(db.get(f"coupon:{uid}") or 0)) + days)
        who = f"@{esc(uname)}" if uname else f'<a href="tg://user?id={int(uid)}">победитель</a>'
        pic(chat, f"✨ ━━━━━━━━━━━━━━ ✨\n🎉 <b>Джекпот!</b>\n🍀 {who} выиграл 🎫 <b>подписку на {days} {'день' if days == 1 else 'дня'}</b>!\n━━━━━━━━━━━━━━\n"
                 f"🔑 Напиши <code>/promo</code> в своём чате (ты должен быть там админом) — бот заработает там на {days} {'день' if days == 1 else 'дня'}.", mid)
        print(f"бонус: купон {days} дн. -> {uid}")
        return True

    @bot.message_handler(commands=["promo"])
    def promo_cmd(m):
        uid = m.from_user.id if m.from_user else 0
        days = int(float(db.get(f"coupon:{uid}") or 0))
        if days <= 0:
            return say(m.chat.id, "У тебя нет купонов на подписку. Их можно выиграть в чате! 🎫", m.message_id)
        if m.chat.type in ("private", "channel"):
            return say(m.chat.id, f"У тебя 🎫 купон на {days} дн. Напиши /promo в своём чате (ты там админ), и бот заработает там.")
        if not subs.is_chat_admin(m.chat.id, uid):
            return say(m.chat.id, "⚠️ Купон активирует админ чата.", m.message_id)
        until = db.sub_add(m.chat.id, uid, days, m.chat.title or str(m.chat.id))
        db.put(f"coupon:{uid}", 0)
        say(m.chat.id, f"✅ Подписка на {days} дн. активирована до {fmt_until(until)}! Настройки: /admin в личке с ботом.", m.message_id)

    def handle_drop(uid, uname, chat, mid, sub=False):
        if not sub and bonus_roll(uid, uname, chat, mid):
            return
        try:
            r = drop.give(uid, uname or "", chat, "Подарок за активность в чате", sub=sub)
        except Exception:
            traceback.print_exc()
            return
        if r.get("ok"):
            print(f"выдано {r['kind']} {r['title']} -> {uid} (@{uname})")
            r["who"] = f"@{esc(uname)}" if uname else f'<a href="tg://user?id={int(uid)}">победителю</a>'
            announce(chat, mid, r, sub)
            return
        print("выдача не удалась:", r.get("err"))
        if r.get("peer"):
            if time.time() - NOTED.get(uid, 0) > 600:
                NOTED[uid] = time.time()
                say(chat, f"🎁 Ты мог получить приз, но аккаунт выдачи ({esc(acc.who() or '—')}) тебя не знает. "
                          "Поставь @username в профиле или напиши ему любое сообщение.", mid)
        notify_admin(f"⚠️ Выдача не удалась (чат {chat}, @{esc(uname or uid)}): {esc(r.get('err'))}")

    SEEN = {}                                   # (chat, message_id) -> время: одно сообщение обрабатываем один раз (бот и аккаунт могут слышать оба)
    seen_lock = threading.Lock()

    def first_time(chat, mid):
        with seen_lock:
            now = time.time()
            for k in [k for k, t in SEEN.items() if now - t > 300]:
                del SEEN[k]
            if (chat, mid) in SEEN:
                return False
            SEEN[(chat, mid)] = now
            return True

    ADM_CACHE = {}

    def chat_admin_cached(chat, uid):
        """Админ/создатель чата? Результат помнится 2 минуты. При ошибке проверки считаем «не админ»."""
        k = (int(chat), int(uid))
        hit = ADM_CACHE.get(k)
        if hit and time.time() - hit[0] < 120:
            return hit[1]
        try:
            res = bool(subs.is_chat_admin(chat, uid))
        except Exception as e:
            print("проверка админа не вышла:", type(e).__name__, e)
            res = False
        ADM_CACHE[k] = (time.time(), res)
        return res

    OWNER_CACHE = {}

    def chat_owner(chat):
        """id создателя чата (помнится 10 минут). Неизвестен — None."""
        hit = OWNER_CACHE.get(int(chat))
        if hit and time.time() - hit[0] < 600:
            return hit[1]
        own = None
        try:
            for a in bot.get_chat_administrators(chat):
                if getattr(a, "status", "") == "creator":
                    own = a.user.id
                    break
        except Exception as e:
            print("владельца чата не узнал:", type(e).__name__, e)
        if own is not None or not hit:
            OWNER_CACHE[int(chat)] = (time.time(), own)
        return OWNER_CACHE[int(chat)][1] if OWNER_CACHE.get(int(chat)) else own

    def is_owner(chat, uid):
        o = chat_owner(chat)
        return o is not None and int(o) == int(uid)
    drop.excluded = is_owner

    def consider(uid, uname, chat, mid, text, via):
        """Общая проверка: режим чата, эвенты, шанс, кулдаун, лимиты. via = откуда сообщение (bot/acc)."""
        auction.maxmid[int(chat)] = max(auction.maxmid.get(int(chat), 0), int(mid or 0))
        if (text or "").startswith("/"):
            return
        if (bot_id and int(uid) == int(bot_id)) or (acc.me is not None and int(uid) == int(acc.me.id)):
            return                                               # сообщения самого бота и аккаунта выдачи (табло!) ставками не считаются
        if is_owner(chat, uid):                                  # владелец чата нигде не участвует: ни призы, ни эвенты, ни перебив
            return
        payouts.seen(uid)                                        # у человека есть невыданный приз: он снова написал, пробуем выдать сразу
        if auction.active(chat):                                 # идёт «Перебив»: сообщение = ставка, обычная раздача в этом чате на паузе
            if first_time(chat, mid) and uid != admin and not chat_admin_cached(chat, uid):   # админы чата в «Перебиве» не участвуют
                auction.on_message(uid, uname, chat, mid, text)
            return
        mode = chat_mode(chat)
        if not mode:                                             # чужие чаты не трогаем вообще
            return
        if not first_time(chat, mid):
            return
        if events.on_message(uid, uname, chat, text):            # «Первое слово» выиграно этим сообщением
            return
        go, why = drop.should_try(uid, text, chat=chat, sub=(mode == "sub"))
        print(f"[чат/{via}] chat={chat} ({mode}) от={uid}/@{uname} текст={(text or '')[:30]!r} -> {'ВЫДАЮ' if go else 'нет'} ({why})")
        if go:
            threading.Thread(target=handle_drop, args=(uid, uname, chat, mid, mode == "sub"), daemon=True).start()

    # сообщения групп слышит и аккаунт выдачи (если он состоит в группе) — не зависит от прав бота
    if acc.authorized:
        def _acc_msg(i):                                          # в отдельном потоке: сетевые вызовы не должны тормозить слушатель аккаунта
            threading.Thread(target=consider, args=(i["uid"], i["uname"], i["chat"], i["mid"], i["text"], "acc"), daemon=True).start()
        acc.on_message(_acc_msg)

    # =====================================================================================
    # Справка
    # =====================================================================================
    def sub_caps():
        return {"chance": getv("sub_max_chance"), "tier": getv("sub_tier_max"), "nft": int(getv("sub_nft")) == 1,
                "day": getv("sub_day_stars"), "hour": getv("sub_max_hour")}

    @bot.message_handler(commands=["start", "help"], func=lambda m: m.chat.type == "private")
    def start(m):
        args = (m.text or "").split()[1:]
        if args and args[0].lower() in ("admin", "админ"):
            sec = " ".join(args[1:])
            if is_admin(m):
                vals = {k: getv(k) for k in st.ORDER}
                return say_long(m.chat.id, helpdoc.admin_page(sec, vals, subs.price()))
            if subs.chats_of(m.from_user.id):
                return say(m.chat.id, helpdoc.sub_help(subs.price(), sub_caps()))
            return say(m.chat.id, "Справка админа доступна владельцу бота и тем, кто купил подписку: /buy")
        if is_admin(m):
            say(m.chat.id, "<b>Gift Drop</b>\nПанель с кнопками: /admin\nПодробная справка: /help admin\n"
                           "Быстро: /status · /preset drop · /event · /on · /off · /test")
        else:
            pitch(m.chat.id)

    def pitch(chat):
        mk = types.InlineKeyboardMarkup()
        mk.add(types.InlineKeyboardButton(f"💳 Купить подписку — {subs.price()}⭐/день", callback_data="buy:go"))
        say(chat, "<b>🎁 Gift Drop</b>\nБот раздаёт <b>подарки за сообщения</b> прямо в чате — люди пишут, а бот дарит.\n\n"
                  f"<b>Купите подписку</b> ({subs.price()}⭐ в день), добавьте бота в свой чат — и он заработает там. "
                  "Вы получите админ-права на свой чат: настройки, эвенты (лотерея, гонка, первое слово, счастливый час).\n\n"
                  "Команды: /buy — купить · /sub — мои подписки", markup=mk)

    @bot.callback_query_handler(func=lambda c: c.data == "buy:go")
    def buy_go(c):
        try:
            bot.answer_callback_query(c.id)
        except Exception:
            pass
        subs.begin(c.from_user.id)
        say(c.from_user.id, buy_text(c.from_user.id))

    @bot.message_handler(commands=["here"])
    def here(m):
        say(m.chat.id, f"chat_id: <code>{m.chat.id}</code>\nтип: {esc(m.chat.type)}\nты: <code>{getattr(m.from_user, 'id', '—')}</code>", m.message_id)

    @bot.message_handler(commands=["top"], func=lambda m: m.chat.type not in ("private", "channel"))
    def top_cmd(m):
        rows = db.top_chat(m.chat.id, time.time() - 7 * 86400)
        if not rows:
            return say(m.chat.id, "🏆 За неделю здесь ещё никто ничего не выигрывал. Пишите в чат!", m.message_id)
        say(m.chat.id, "🏆 <b>Счастливчики недели</b>\n" + "\n".join(
            f"{i + 1}. {('@' + esc(r['un'])) if r['un'] else r['uid']} — {r['c']}" for i, r in enumerate(rows[:7])), m.message_id)

    @bot.message_handler(commands=["me"])
    def me_cmd(m):
        tot, rows = db.user_drops(m.from_user.id)
        if m.chat.type not in ("private", "channel") and chat_mode(m.chat.id) and drop.quest_cfg():
            n, need = drop.quest_progress(m.from_user.id, m.chat.id)
            say(m.chat.id, f"📈 Твой прогресс: <b>{n}/{need}</b> сообщений до приза (от {drop.quest_cfg()['min']}⭐). Всего призов: {tot}", m.message_id)
            return
        if not tot:
            return say(m.chat.id, "У тебя пока нет призов. Пиши в чатах, где работает бот 🎁", m.message_id)
        say(m.chat.id, f"🎁 <b>Твои призы: {tot}</b>\n" + "\n".join(
            f"• {'💎' if r['kind'] == 'nft' else '🎁'} {esc(r['title'])} — {time.strftime('%d.%m', time.localtime(r['ts']))}" for r in rows), m.message_id)

    # =====================================================================================
    # Настройки, пресеты, статус (владелец)
    # =====================================================================================
    def status_text():
        try:
            stars = f"{acc.stars()}⭐"
        except Exception as e:
            stars = f"ошибка {type(e).__name__}"
        try:
            n = len(acc.stock())
        except Exception as e:
            n = f"ошибка {type(e).__name__}"
        p = drop.params()
        c, s = db.pay_total()
        em = emojis.info()
        rain = drop.rain_left()
        return (f"✨ <b>СТАТУС</b> ✨\n" + ds.LINE + "\nАккаунт: {esc(acc.who() or '—')} ({'готов' if acc.authorized else esc(acc.error)})\nЗвёзды: {stars} · NFT на складе: {n}\n"
                f"Раздача: <b>{'ВКЛ' if drop.enabled else 'ВЫКЛ'}</b> · шанс {p['chance'] * 100:g}% · пауза {p['cooldown']} с · {p['max_hour']}/час · "
                f"{p['day_stars']}⭐/сутки · NFT {p['nft_share'] * 100:g}% · цены {p['tiers']}\n"
                f"Чатов в белом списке: {len(allowed_chats())} · активных подписок: {len(db.sub_chats())} · платежей: {c} на {s}⭐\n"
                f"Эвенты: {events.status()}" + (f"\n🌧 Небопад: ещё {rain // 60} мин" if rain else "") +
                f"\nЭмодзи: {em['mapped']} · набор {esc(em['pack'])} ({em['pack_size']})\nИтоги: {esc(db.stats())}")

    def settings_text():
        lines = ["<b>⚙️ Настройки</b> (изменить: <code>/set ключ значение</code>)\n"]
        for k in st.ORDER:
            lines.append(f"<code>{k}</code> = <b>{st.show(k, getv(k))}</b> — {st.REG[k][5]}")
        return "\n".join(lines)

    @bot.message_handler(commands=["set"])
    def set_(m):
        if not is_admin(m):
            return
        try:
            _, k, v = m.text.split(maxsplit=2)
        except ValueError:
            return say_long(m.chat.id, settings_text() + "\n\nПример: <code>/set chance 8%</code> · подробно: /help admin настройки")
        k = k.lower()
        if k not in st.REG:
            return say(m.chat.id, "Нет такой настройки. Ключи: " + ", ".join(st.ORDER))
        try:
            val = st.parse(k, v)
        except ValueError as e:
            return say(m.chat.id, "⚠️ " + esc(e))
        db.put(k, val)
        say(m.chat.id, f"✅ {k} = <b>{st.show(k, val)}</b> ({st.REG[k][5]})")

    @bot.message_handler(commands=["chance"])
    def chance(m):
        if not is_admin(m):
            return
        try:
            val = st.parse("chance", m.text.split()[1])
            db.put("chance", val)
            say(m.chat.id, f"✅ Шанс: {val * 100:g}%")
        except Exception:
            say(m.chat.id, "Формат: /chance 8 (8%) или /chance 0.08")

    @bot.message_handler(commands=["preset"])
    def preset(m):
        if not is_admin(m):
            return
        arg = (m.text.split() + [""])[1].lower()
        if arg not in st.PRESETS:
            return say(m.chat.id, "<b>Пресеты</b>\n" + "\n".join(f"<code>/preset {k}</code> — {v[0]}" for k, v in st.PRESETS.items()) +
                       "\n\nПодробно: /help admin пресеты")
        title, vals = st.PRESETS[arg]
        st.set_many(vals)
        say(m.chat.id, f"✅ Пресет «{arg}»: {title}\n" + ", ".join(f"{a}={st.show(a, b)}" for a, b in vals.items()))

    @bot.message_handler(commands=["status"])
    def status(m):
        if is_admin(m):
            say(m.chat.id, status_text())

    @bot.message_handler(commands=["on", "off"])
    def onoff(m):
        if is_admin(m):
            db.put("enabled", "1" if m.text.startswith("/on") else "0")
            say(m.chat.id, "✅ Раздача " + ("включена" if drop.enabled else "выключена"))

    @bot.message_handler(commands=["stats"])
    def stats_cmd(m):
        if not is_admin(m):
            return
        arg = (m.text.split() + [""])[1].lower()
        lt = time.localtime()
        day0 = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
        spans = {"": ("сегодня", day0), "today": ("сегодня", day0), "7d": ("7 дней", time.time() - 7 * 86400), "all": ("всё время", 0)}
        name, since = spans.get(arg, spans[""])
        r = db.stats_report(since)
        g, n = r["tot"].get("gift", (0, 0)), r["tot"].get("nft", (0, 0))
        lines = [f"📊 <b>Статистика ({name})</b>", f"Выдач: {g[0] + n[0]} (🎁 {g[0]} на {g[1]}⭐ · 💎 {n[0]} NFT), неудач: {r['fail']}", f"Получателей: {r['users']}"]
        if r["top"]:
            lines.append("Топ получателей: " + ", ".join(f"{('@' + t['un']) if t['un'] else t['uid']} ×{t['c']}" for t in r["top"]))
        if r["chats"]:
            lines.append("По чатам: " + ", ".join(f"{c['chat']} ×{c['c']}" for c in r["chats"]))
        lines.append("Варианты: /stats today, /stats 7d, /stats all")
        say(m.chat.id, "\n".join(lines))

    @bot.message_handler(commands=["nft"])
    def nft_cmd(m):
        if not is_admin(m):
            return
        try:
            rows, total = drop.nft_table(15)
            lines = [f"• {esc(g['title'])} #{g['num']} — ~{p}⭐ — шанс {share * 100:.1f}%" for g, p, share in rows]
            say(m.chat.id, f"NFT к выдаче: {total}. Шанс обратно пропорционален цене (степень {drop.price_exp:g}).\n" + "\n".join(lines) +
                           f"\n\nЦена неизвестной коллекции: {drop.nft_default}⭐ (/set nft_default N, /set price_exp 1)")
        except Exception as e:
            say(m.chat.id, "Не вышло: " + esc(f"{type(e).__name__}: {e}"))

    @bot.message_handler(commands=["stock"])
    def stock(m):
        if not is_admin(m):
            return
        try:
            s = acc.stock(max_age=0)
            say(m.chat.id, f"NFT на складе: {len(s)}\n" + "\n".join(f"• {esc(g['title'])} #{g['num']}" for g in s[:30]))
        except Exception as e:
            say(m.chat.id, "Не вышло: " + esc(f"{type(e).__name__}: {e}"))

    @bot.message_handler(commands=["test"])
    def test(m):
        if is_admin(m):
            threading.Thread(target=handle_drop, args=(m.from_user.id, m.from_user.username or "", m.chat.id, m.message_id), daemon=True).start()

    # ---------- белый список чатов ----------
    def chat_arg(text):
        parts = (text or "").split(maxsplit=1)
        if len(parts) < 2:
            return None
        a = parts[1].strip().split("?")[0].rstrip("/")
        return a.split("/")[-1].lstrip("@") or None

    @bot.message_handler(commands=["addchat", "delchat"])
    def addchat(m):
        """Только админ. В самом чате: /addchat. В личке: /addchat @имя_чата (или ссылка, или id)."""
        if not is_admin(m):
            return
        add = m.text.startswith("/addchat")
        arg = chat_arg(m.text)
        if m.chat.type in ("private", "channel") or arg:
            if not arg:
                return say(m.chat.id, "Формат: /addchat @имя_чата или /addchat https://t.me/имя_чата (или напиши /addchat прямо в чате)")
            try:
                if arg.lstrip("-").isdigit():
                    cid, title = int(arg), arg
                else:
                    cid, title = acc.resolve_chat(arg)
            except Exception as e:
                return say(m.chat.id, "Не нашёл чат «" + esc(arg) + "»: " + esc(f"{type(e).__name__}: {e}") + "\nАккаунт выдачи должен состоять в этом чате.")
        else:
            cid, title = m.chat.id, m.chat.title or m.chat.id
        (db.chat_add if add else db.chat_del)(cid)
        say(m.chat.id, ("✅ Раздача включена в чате " if add else "⛔ Раздача выключена в чате ") + f"{esc(title)} ({cid})")

    @bot.message_handler(commands=["chats"])
    def chats_cmd(m):
        if is_admin(m):
            say(m.chat.id, "Разрешённые чаты: " + (", ".join(map(str, sorted(allowed_chats()))) or "нет (раздача нигде не работает). Напиши /addchat в нужном чате"))

    # =====================================================================================
    # Эмодзи
    # =====================================================================================
    @bot.message_handler(commands=["emoji"])
    def emoji_cmd(m):
        if not is_admin(m):
            return
        p = m.text.split(maxsplit=3)[1:]
        sub = (p[0].lower() if p else "")
        try:
            if sub == "pack":
                n, hit = emojis.load_pack(acc, p[1] if len(p) > 1 else None)
                return say(m.chat.id, f"✅ Набор загружен: {n} эмодзи, совпало по смыслу {hit} из {len(emojis.WANT)}. Остальным бот назначил картинки набора (EMOJI_FULL).")
            if sub == "set" and len(p) >= 3:
                emojis.set_manual(p[1], p[2])
                return say(m.chat.id, f"✅ {esc(p[1])} → {esc(p[2])}")
            if sub == "del" and len(p) >= 2:
                emojis.set_manual(p[1], "del")
                return say(m.chat.id, f"✅ ручная настройка для {esc(p[1])} удалена")
        except Exception as e:
            return say(m.chat.id, "Не вышло: " + esc(f"{type(e).__name__}: {e}"))
        i = emojis.info()
        say(m.chat.id, f"<b>Эмодзи</b>\nНабор: {esc(i['pack'])} ({i['pack_size']} шт., совпало {i['pack_matched']})\nВсего в карте: {i['mapped']} из {i['wanted']} · "
                       f"EMOJI_FULL={'1' if i['full'] else '0'} · вручную: {i['manual']}\n\n/emoji pack [имя] · /emoji set 🎁 ID · /emoji del 🎁\nПроверка: 🎁 ⭐ 🏆 💎 🔥")

    # =====================================================================================
    # Эвенты: «Небопад» и «Перебив» (как раньше) + новые через /event
    # =====================================================================================
    @bot.message_handler(commands=["rain"])
    def rain_cmd(m):
        """/rain [минуты] [множитель шанса] — «Небопад NFT»: на время растут шансы выдачи и доля NFT."""
        if not is_admin(m):
            return
        p = m.text.split()[1:]
        try:
            mins = float(p[0]) if p else 5.0
            boost = float(p[1].replace(",", ".")) if len(p) > 1 else float(getv("rain_mult"))
        except ValueError:
            return say(m.chat.id, "Формат: /rain 5 1.3 (минуты, множитель шанса). /rain 0 — выключить")
        if mins <= 0:
            db.put("rain_until", "0")
            return say(m.chat.id, "Небопад остановлен.")
        db.put("rain_until", str(time.time() + mins * 60))
        db.put("rain_boost", str(boost))
        txt = f"🌧 <b>Небопад NFT!</b> Ближайшие {mins:g} мин. шансы получить подарок и NFT выше. Пишите в чат!"
        for c in sorted(allowed_chats()):
            pic_start(c, txt)
        say(m.chat.id, f"Небопад запущен на {mins:g} мин., шанс ×{boost:g}, доля NFT +{getv('rain_add') * 100:g}%. Объявление отправлено в {len(allowed_chats())} чат(ов).")

    @bot.message_handler(commands=["diag"])
    def diag_cmd(m):
        """/diag — в нужном чате (админ): проверяет, что именно бот может отправить сюда, и показывает точные ошибки."""
        if not is_admin(m):
            return
        import io
        chat = m.chat.id
        out = [f"<b>Диагностика чата</b> <code>{chat}</code>"]
        try:
            me_m = bot.get_chat_member(chat, bot_id)
            out.append(f"Статус бота: {esc(getattr(me_m, 'status', '?'))}")
        except Exception as e:
            out.append("get_chat_member: " + esc(str(e)[:150]))
        data = open(pics._path("win"), "rb").read()

        def b():
            x = io.BytesIO(data)
            x.name = "photo.jpg"
            return x
        for name, fn in (("текст", lambda: bot.send_message(chat, "diag: текст")),
                         ("фото", lambda: bot.send_photo(chat, b(), caption="diag: фото")),
                         ("документ", lambda: bot.send_document(chat, b(), caption="diag: документ")),
                         ("фото без подписи", lambda: bot.send_photo(chat, b()))):
            try:
                r = fn()
                out.append(f"✅ {name}")
                try:
                    bot.delete_message(chat, r.message_id)
                except Exception:
                    pass
            except Exception as e:
                out.append(f"❌ {name}: " + esc(str(e)[:200]))
        say_raw(m.chat.id, "\n".join(out))

    @bot.message_handler(commands=["pereviv", "per", "pereb"])
    def per_cmd(m):
        """/pereviv <ссылка на NFT> [время на перебив: 10 = минут, 90с = секунд; по умолч. 10 мин] [старт⭐=20] — «Перебив». /pereviv stop, /pereviv (статус). Писать в нужном чате."""
        if not is_admin(m):
            return
        p = m.text.split()[1:]
        if not p:
            return say(m.chat.id, auction.status())
        if p[0].lower() in ("stop", "стоп"):
            return say(m.chat.id, "Остановлено." if auction.stop("Эвент остановлен админом") else "Эвент не идёт.")
        target = m.chat.id
        if m.chat.type in ("private", "channel"):             # из лички: эвент стартует в основной группе (первая из белого списка или @чат первым словом)
            if p[0].startswith("@") or p[0].lstrip("-").isdigit():
                try:
                    target, _ = resolve_any(p[0])
                    p = p[1:]
                except Exception as e:
                    return say(m.chat.id, "Не нашёл чат: " + esc(f"{type(e).__name__}: {e}"))
            else:
                cs = sorted(allowed_chats())
                if not cs:
                    return say(m.chat.id, "Нет основной группы: напиши /addchat в нужной группе.")
                target = cs[0]
            if not p:
                return say(m.chat.id, "Формат: /pereb ссылка_на_NFT [минуты на перебив] [старт⭐]")
        try:
            idle = parse_time(p[1]) if len(p) > 1 else 600
            start_p = int(p[2]) if len(p) > 2 else int(getv("pereb_price"))
            step = int(getv("pereb_step"))
            warn = auction.start(target, p[0], start_p, idle, step)
            if warn:
                say_raw(m.chat.id, warn)
            say_raw(m.chat.id, eco_hint(p[0], start_p, step))
            if target != m.chat.id:
                say(m.chat.id, f"✅ «Перебив» запущен в чате {target}")
        except Exception as e:
            say(m.chat.id, "Не запустил: " + esc(f"{type(e).__name__}: {e}"))

    def eco_hint(link, start_p, step):
        """Окупаемость «Перебива»: сколько ставок нужно, чтобы цена NFT вернулась звёздами."""
        try:
            from auction import slug_from_link
            slug = (slug_from_link(link) or "").lower()
            g = next(x for x in acc.stock() if (x.get("slug") or "").lower() == slug)
            price = drop.nft_price(g)
            n, tot = 0, 0
            while tot < price and n < 5000:
                tot += start_p + step * n
                n += 1
            return f"💹 NFT ≈ {price}⭐. Ставки: {start_p}⭐, +{step}⭐ каждая. Окупится после ~{n} ставок (≈{tot}⭐ собрано; комиссию Flashgram не учитываю)."
        except Exception:
            return f"💹 Ставки: {start_p}⭐, +{step}⭐ каждая. Цену NFT оценить не вышло."

    @bot.message_handler(commands=["eco"])
    def eco_cmd(m):
        if not is_admin(m):
            return
        lt = time.localtime()
        day0 = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
        out = ["💹 <b>Экономика</b>"]
        for name, since in (("Сегодня", day0), ("7 дней", time.time() - 7 * 86400)):
            inc, (gs, nn) = db.income_since(since), db.spend_since(since)
            out.append(f"\n<b>{name}</b>\nДоход: {inc['total']}⭐ (подписки {inc['sub']} · перебив {inc['auction']})\nРасход: подарки {gs}⭐ · NFT {nn} шт.\nЗвёздами в плюсе: {inc['total'] - gs}⭐ (NFT не в счёте)")
        left = drop.day_budget_left()
        out.append(f"\nБюджет подарков на сегодня осталось: {left}⭐ (лимит {getv('day_stars')}⭐ + {getv('eco_share') * 100:g}% дохода)\n"
                   f"Подписка: {subs.price()}⭐/день, подарков в чате подписчика не больше {getv('sub_day_stars')}⭐ в сутки\n"
                   "Настройки: /set eco_share, /set pereb_price, /set pereb_step, /set sub_price")
        say_raw(m.chat.id, "\n".join(out))

    @bot.message_handler(commands=["prizes", "призы"])
    def prizes_cmd(m):
        if not is_admin(m):
            return
        a = (m.text or "").split()[1:]
        if a and a[0] == "retry":
            n = payouts.retry(int(a[1]) if len(a) > 1 and a[1].isdigit() else None)
            return say(m.chat.id, f"🔁 Выдано призов: {n}\n" + payouts.report())
        if a and a[0] == "drop" and len(a) > 1 and a[1].isdigit():
            payouts.drop_prize(int(a[1]))
            return say(m.chat.id, "Убрано из очереди.\n" + payouts.report())
        say(m.chat.id, "<b>🎁 Очередь призов</b>\n" + payouts.report())

    @bot.message_handler(commands=["beacon", "анонс"])
    def beacon_cmd(m):
        if not is_admin(m):
            return
        a = (m.text or "").split()[1:]
        if a and a[0] in ("on", "вкл"):
            if m.chat.type in ("private", "channel"):
                beacon.set_on(True)
            else:
                beacon.set_chat(m.chat.id, True)
            return say(m.chat.id, "📡 Анонсы включены.")
        if a and a[0] in ("off", "выкл"):
            if m.chat.type in ("private", "channel"):
                beacon.set_on(False)
            else:
                beacon.set_chat(m.chat.id, False)
            return say(m.chat.id, "📡 Анонсы выключены" + (" в этом чате." if m.chat.type not in ("private", "channel") else "."))
        if a and a[0] in ("now", "сейчас"):
            n = beacon.send_all() if m.chat.type in ("private", "channel") else int(beacon.send(m.chat.id, force=True))
            return say(m.chat.id, f"📣 Отправлено: {n}")
        if a and a[0].isdigit():
            beacon.set_minutes(int(a[0]))
            return say(m.chat.id, f"📡 Анонсы раз в {beacon.minutes} мин.")
        say(m.chat.id, f"📡 <b>Анонсы «в строю»</b>: {'ВКЛ' if beacon.on else 'ВЫКЛ'}, раз в {beacon.minutes} мин.\n/beacon on|off · /beacon 30 · /beacon now")

    def parse_event(tokens):
        """['lottery', '5', 'nft'] -> (тип, минуты, приз, слово, множитель) или ValueError."""
        if not tokens:
            raise ValueError("нет типа эвента")
        kind = {"лотерея": "lottery", "гонка": "race", "слово": "word", "счастье": "happy", "happy": "happy",
                "математика": "math", "число": "guess", "угадай": "guess"}.get(tokens[0].lower(), tokens[0].lower())
        if kind not in ("lottery", "race", "word", "happy", "math", "guess"):
            raise ValueError("тип эвента: lottery, race, word, happy, math, guess")
        prize, nums, word = {"kind": "gift", "stars": None}, [], None
        for t in tokens[1:]:
            tl = t.lower()
            if tl in ("nft", "gift"):
                prize["kind"] = tl
            elif re.fullmatch(r"\d+(⭐|s|зв|stars?)", tl):
                prize["stars"] = int(re.match(r"\d+", tl).group())
            elif re.fullmatch(r"[xхw]\d{1,2}", tl):              # x3: лотерея на 3 победителей
                prize["winners"] = int(tl[1:])
            elif re.fullmatch(r"\d+([.,]\d+)?", tl):
                nums.append(float(tl.replace(",", ".")))
            elif kind == "word" and not word:
                word = t
        default_min = {"lottery": 5, "race": 10, "word": 10, "happy": 30, "math": 3, "guess": 5}[kind]
        minutes = nums[0] if nums else default_min
        if not 0.5 <= minutes <= 720:
            raise ValueError("время эвента от 0.5 до 720 минут")
        boost = (nums[1] if len(nums) > 1 else 2.0) if kind == "happy" else 1.0
        return kind, minutes, prize, word, boost

    def scoped_chat(m, args):
        """В группе: её id. В личке у владельца: первый аргумент — чат. Возвращает (chat, оставшиеся_аргументы) или (None, ...)."""
        if m.chat.type in ("private", "channel"):
            if is_admin(m) and args:
                try:
                    cid, _ = resolve_any(args[0])
                    return cid, args[1:]
                except Exception as e:
                    say(m.chat.id, "Не нашёл чат: " + esc(f"{type(e).__name__}: {e}"))
                    return None, args
            say(m.chat.id, "Команду пиши в самом чате. Владелец может из лички: /event @чат lottery 5 nft")
            return None, args
        return m.chat.id, args

    def can_admin_chat(uid, chat):
        return subs.can_admin(uid, chat)

    def start_event(uid, chat, kind, minutes, prize, word, boost):
        sub = (not is_owner_id(uid)) and chat_mode(chat) == "sub"
        if chat_mode(chat) is None and not is_owner_id(uid):
            raise PermissionError("в этом чате нет активной подписки")
        events.start(chat, kind, minutes, prize, by=uid, sub=sub, word=word, boost=boost, winners=prize.get("winners", 1))

    @bot.message_handler(commands=["event", "events"])
    def event_cmd(m):
        uid = m.from_user.id if m.from_user else 0
        chat, args = scoped_chat(m, (m.text or "").split()[1:])
        if chat is None:
            return
        if not can_admin_chat(uid, chat):
            return say(m.chat.id, "Эвенты доступны владельцу и покупателю подписки в его чате. Подписка: /buy")
        if not args:
            return say(m.chat.id, "<b>Эвенты</b>\n" + events.status(chat) + "\n\n/event lottery [мин] [приз] · race · word · happy · stop · подробно: /help admin эвенты")
        if args[0].lower() in ("stop", "стоп"):
            return say(m.chat.id, "✅ Остановлено." if events.stop(chat) else "Эвентов нет.")
        try:
            kind, minutes, prize, word, boost = parse_event(args)
            start_event(uid, chat, kind, minutes, prize, word, boost)
            if m.chat.type == "private":
                say(m.chat.id, f"✅ Эвент «{TITLES[kind]}» запущен в чате {chat}")
        except Exception as e:
            say(m.chat.id, "⚠️ " + esc(e))

    @bot.callback_query_handler(func=lambda c: (c.data or "").startswith("ev:join:"))
    def ev_join(c):
        try:
            chat = int(c.data.split(":")[2])
            okk, txt = events.join(c.from_user.id, c.from_user.username or "", chat)
            bot.answer_callback_query(c.id, txt, show_alert=False)
        except Exception as e:
            print("join:", type(e).__name__, e)
            try:
                bot.answer_callback_query(c.id, "Не вышло, попробуй ещё раз")
            except Exception:
                pass

    # =====================================================================================
    # Настройки отдельного чата (владелец и подписчик в своём чате)
    # =====================================================================================
    def chat_settings_text(chat):
        mode = chat_mode(chat)
        p = drop.params(chat, mode == "sub")
        off = db.get(f"off:{chat}") == "1"
        s = db.sub_get(chat)
        mode_txt = "владельца" if mode == "main" else ("подписка до " + fmt_until(s["until"]) + " (ещё " + left_text(s["until"]) + ")" if mode == "sub" and s else "бот не работает")
        lines = [f"<b>⚙️ Чат {chat}</b>", f"Режим: {mode_txt}",
                 f"Раздача: <b>{'ВЫКЛ в этом чате' if off else 'ВКЛ'}</b>", f"Шанс: {p['chance'] * 100:g}% · пауза {p['cooldown']} с · мин. длина {p['min_len']}",
                 f"Лимиты: {p['max_hour']}/час · {p['day_stars']}⭐/сутки · подарки: {p['tiers']} · NFT: {p['nft_share'] * 100:g}%"]
        if drop.happy_left(chat):
            lines.append(f"🍀 Счастливый час ещё {drop.happy_left(chat) // 60} мин")
        lines.append("Эвент: " + events.status(chat))
        return "\n".join(lines)

    @bot.message_handler(commands=["chat", "chatset"])
    def chat_cmd(m):
        uid = m.from_user.id if m.from_user else 0
        parts = (m.text or "").split()
        is_set = parts[0].lower().startswith("/chatset")
        chat, args = scoped_chat(m, parts[1:])
        if chat is None:
            return
        if not can_admin_chat(uid, chat):
            return say(m.chat.id, "Настройки чата доступны владельцу и покупателю подписки. Подписка: /buy")
        mode = chat_mode(chat)
        sub = (not is_owner_id(uid)) and mode == "sub"
        if not is_set:
            if args and args[0].lower() in ("on", "off", "вкл", "выкл"):
                db.put(f"off:{chat}", "0" if args[0].lower() in ("on", "вкл") else "1")
            return say(m.chat.id, chat_settings_text(chat))
        if not args:
            return say(m.chat.id, "Формат: /chatset chance 5% · /chatset cooldown 120 · /chatset min_len 5 · /chatset reset")
        k = args[0].lower()
        if k == "reset":
            db.settings_clear(f"cs:{chat}:")
            return say(m.chat.id, "✅ Свои настройки чата сброшены.\n" + chat_settings_text(chat))
        if k not in ("chance", "cooldown", "min_len") or len(args) < 2:
            return say(m.chat.id, "Можно менять: chance, cooldown, min_len. Пример: /chatset chance 4%")
        try:
            v = st.parse(k if k != "chance" else "chance", args[1])
            if k == "chance" and sub:
                cap = getv("sub_max_chance")
                if v > cap:
                    return say(m.chat.id, f"⚠️ Шанс в чатах подписчиков не выше {cap * 100:g}%")
            if k == "cooldown" and sub and v < 60:
                return say(m.chat.id, "⚠️ Пауза не меньше 60 секунд")
            db.put(f"cs:{chat}:{k}", v)
            say(m.chat.id, "✅ Готово.\n" + chat_settings_text(chat))
        except ValueError as e:
            say(m.chat.id, "⚠️ " + esc(e))

    # =====================================================================================
    # Подписки
    # =====================================================================================
    def buy_text(uid):
        p = subs.price()
        return (f"💳 <b>Подписка на бота — {p}⭐ в день</b>\nБот будет раздавать подарки за активность в <b>твоём чате</b>, а ты получишь права админа бота на этот чат: "
                "настройки, эвенты (лотерея, гонка, первое слово, счастливый час).\n\n"
                "1. Добавь бота в чат (лучше админом, чтобы он видел сообщения).\n2. Пришли мне сюда @username чата (или ссылку), либо напиши /activate прямо в чате.\n"
                "3. Выбери срок и оплати звёздами.\nПодписку может купить только админ или создатель чата.")

    @bot.message_handler(commands=["buy"], func=lambda m: m.chat.type == "private")
    def buy(m):
        subs.begin(m.from_user.id)
        say(m.chat.id, buy_text(m.from_user.id))

    @bot.message_handler(commands=["activate"], func=lambda m: m.chat.type not in ("private", "channel"))
    def activate(m):
        uid = m.from_user.id if m.from_user else 0
        try:
            cid, title = subs.bind_chat(uid, chat_id=m.chat.id, title=m.chat.title or str(m.chat.id))
        except PermissionError as e:
            return say(m.chat.id, "⚠️ " + esc(e), m.message_id)
        say(m.chat.id, f"✅ Чат «{esc(title)}» выбран для подписки. Открой личку с @{esc(botname)} и нажми /buy — там выбор срока и оплата.", m.message_id)
        try:
            ask_days(uid, cid, title)
        except Exception:
            pass                                                   # человек ещё не писал боту: подсказка в чате выше

    def ask_days(uid, chat, title):
        say(uid, f"Чат «{esc(title)}» выбран. Сколько дней? Цена {subs.price()}⭐/день:", markup=subs.days_markup(types))

    @bot.message_handler(func=lambda m: m.chat.type == "private" and m.content_type == "text" and not (m.text or "").startswith("/")
                         and (db.pend_get(m.from_user.id) or {}).get("state") == "await_chat")
    def buy_chat_text(m):
        try:
            cid, title = subs.bind_chat(m.from_user.id, arg=m.text)
        except Exception as e:
            return say(m.chat.id, "⚠️ " + esc(f"{e}"))
        ask_days(m.from_user.id, cid, title)

    @bot.callback_query_handler(func=lambda c: (c.data or "").startswith("sub:buy:"))
    def sub_buy_cb(c):
        try:
            days = int(c.data.split(":")[2])
            pend = db.pend_get(c.from_user.id)
            if not pend or pend["state"] != "chat_ok" or not pend["chat"]:
                bot.answer_callback_query(c.id, "Сначала выбери чат: /buy")
                return
            bot.answer_callback_query(c.id)
            subs.send_invoice(c.from_user.id, pend["chat"], pend["title"] or str(pend["chat"]), days)
        except Exception as e:
            print("sub buy:", type(e).__name__, e)
            say(c.from_user.id, "Не получилось выставить счёт: " + esc(f"{type(e).__name__}: {e}"))

    @bot.pre_checkout_query_handler(func=lambda q: (q.invoice_payload or "").startswith("sub:"))
    def pre_checkout(q):
        ok_, why = subs.check_invoice(q)
        try:
            bot.answer_pre_checkout_query(q.id, ok=ok_, error_message=None if ok_ else why)
        except Exception as e:
            print("pre_checkout:", type(e).__name__, e)

    @bot.message_handler(content_types=["successful_payment"])
    def paid(m):
        try:
            if not (m.successful_payment.invoice_payload or "").startswith("sub:"):
                return
            res = subs.paid(m)
            if not res:
                return say(m.chat.id, "⚠️ Платёж получен, но цена не совпала. Напиши админу.")
            chat, until, days = res
            s = db.sub_get(chat) or {}
            say(m.chat.id, f"✅ <b>Подписка активна!</b> Чат «{esc(s.get('title') or chat)}» · до {fmt_until(until)} (+{days} дн.)\n"
                           "Ты — админ бота в этом чате: /admin здесь, а в чате /chat, /chatset, /event. Справка: /help admin")
            pic_start(chat, f"🔔 <b>Бот подключён!</b>\nПодписка активна до {fmt_until(until)}. Пишите сообщения в чат — иногда я буду дарить подарки 🎁")
            notify_admin(f"💳 Новая подписка: чат {chat} ({esc(s.get('title') or '')}), {days} дн., {m.successful_payment.total_amount}⭐, покупатель {m.from_user.id} @{esc(m.from_user.username or '')}")
        except Exception:
            traceback.print_exc()

    @bot.message_handler(commands=["sub", "subs"])
    def sub_cmd(m):
        uid = m.from_user.id
        parts = (m.text or "").split()
        arg = parts[1].lower() if len(parts) > 1 else ""
        if is_admin(m) and (parts[0].lower().startswith("/subs") or arg in ("give", "revoke", "price", "list")):
            if arg == "give" and len(parts) >= 4:
                try:
                    cid, _ = resolve_any(parts[2])
                    until = db.sub_add(cid, admin, int(parts[3]), "")
                    return say(m.chat.id, f"✅ Чат {cid}: подписка до {fmt_until(until)}. Владелец подписки — ты (можешь передать: /sub owner ID_чата ID_юзера).")
                except Exception as e:
                    return say(m.chat.id, "⚠️ " + esc(f"{type(e).__name__}: {e}"))
            if arg == "owner" and len(parts) >= 4:
                s = db.sub_get(int(parts[2]))
                if not s:
                    return say(m.chat.id, "Подписки на этот чат нет.")
                db.x("UPDATE subs SET owner=? WHERE chat=?", (int(parts[3]), int(parts[2])))
                return say(m.chat.id, f"✅ Владелец подписки чата {parts[2]} теперь {parts[3]}")
            if arg == "revoke" and len(parts) >= 3:
                db.sub_drop(int(parts[2]))
                return say(m.chat.id, f"✅ Подписка на чат {parts[2]} отключена.")
            if arg == "price" and len(parts) >= 3:
                try:
                    v = st.parse("sub_price", parts[2])
                    db.put("sub_price", v)
                    return say(m.chat.id, f"✅ Цена подписки: {v}⭐ в день")
                except ValueError as e:
                    return say(m.chat.id, "⚠️ " + esc(e))
            return say_long(m.chat.id, subs_text())
        mine = subs.chats_of(uid)
        if not mine:
            return say(m.chat.id, "У тебя нет активных подписок. Купить бота в свой чат: /buy (" + f"{subs.price()}⭐ в день)")
        say(m.chat.id, "💳 <b>Мои подписки</b>\n" + "\n".join(
            f"• «{esc(s['title'] or s['chat'])}» — до {fmt_until(s['until'])} (ещё {left_text(s['until'])})" for s in mine) + "\nПродлить: /buy")

    def subs_text():
        rows = db.subs_all()
        c, s = db.pay_total()
        lines = [f"💳 <b>Подписки</b> · цена {subs.price()}⭐/день · платежей {c} на {s}⭐\n"]
        for r in rows[:30]:
            act = r["until"] > time.time()
            lines.append(f"{'✅' if act else '⌛'} {r['chat']} «{esc(r['title'])}» — до {fmt_until(r['until'])}, владелец {r['owner']}")
        if not rows:
            lines.append("Пока нет.")
        lines.append("\n/sub give ID дни · /sub revoke ID · /sub price N · /sub owner ID_чата ID_юзера")
        return "\n".join(lines)

    # =====================================================================================
    # Панель /admin (кнопки)
    # =====================================================================================
    def kb(rows):
        mk = types.InlineKeyboardMarkup()
        for r in rows:
            mk.row(*[types.InlineKeyboardButton(t, callback_data=d) for t, d in r])
        return mk

    def edit(c, text, markup=None):
        try:
            bot.edit_message_text(emojis.fx(text), c.message.chat.id, c.message.message_id, reply_markup=markup)
        except Exception:
            try:
                bot.edit_message_text(text, c.message.chat.id, c.message.message_id, reply_markup=markup)
            except Exception as e:
                if "not modified" not in str(e).lower():
                    say(c.message.chat.id, text, markup=markup)

    def home_panel():
        return ("<b>🛠 Gift Drop — админ-панель</b>\n" + f"Раздача: <b>{'ВКЛ' if drop.enabled else 'ВЫКЛ'}</b> · шанс {drop.chance * 100:g}% · подписок: {len(db.sub_chats())}\n"
                "Подробная справка: /help admin"), kb([
            [("📊 Статус", "adm:status"), ("⚙️ Настройки", "adm:set")],
            [("🎉 Эвенты", "adm:ev"), ("💳 Подписки", "adm:subs")],
            [("🎛 Пресеты", "adm:pre"), ("😀 Эмодзи", "adm:emoji")],
            [("🎁 Невыданные призы", "adm:pz"), ("📡 Анонсы «в строю»", "adm:bc")],
            [("⏯ Вкл/Выкл раздачу", "adm:toggle"), ("📖 Справка", "adm:help")]])

    back = [("⬅️ Назад", "adm:home")]

    def sub_home(uid):
        mine = subs.chats_of(uid)
        if not mine:
            return "У тебя нет активных подписок. Купить: /buy", None
        return ("<b>🛠 Мои чаты</b>\nВыбери чат для настройки:", kb([[(f"{s['title'] or s['chat']} · {left_text(s['until'])}", f"sc:{s['chat']}")] for s in mine[:10]]))

    def chat_panel(chat):
        off = db.get(f"off:{chat}") == "1"
        return chat_settings_text(chat), kb([
            [("🔴 Выключить раздачу" if not off else "🟢 Включить раздачу", f"sc:{chat}:tog")],
            [("Шанс −1%", f"sc:{chat}:ch:-1"), ("Шанс +1%", f"sc:{chat}:ch:1")],
            [("🎟 Лотерея", f"sc:{chat}:ev:lot"), ("🚀 Гонка", f"sc:{chat}:ev:race")],
            [("⚡ Слово", f"sc:{chat}:ev:word"), ("🍀 Счастливый час", f"sc:{chat}:ev:happy")],
            [("🧮 Математика", f"sc:{chat}:ev:math"), ("🔢 Угадай число", f"sc:{chat}:ev:guess")],
            [("📡 Анонс «в строю»: " + ("вкл" if beacon.chat_on(chat) else "выкл"), f"sc:{chat}:bc"), ("⛔ Стоп эвент", f"sc:{chat}:ev:stop")],
            [("📖 Справка", f"sc:{chat}:help"), ("⬅️ Назад", "sc:home")]])

    @bot.message_handler(commands=["admin"], func=lambda m: m.chat.type == "private")
    def admin_cmd(m):
        if is_admin(m):
            t, mk = home_panel()
        else:
            t, mk = sub_home(m.from_user.id)
        say(m.chat.id, t, markup=mk)

    def bump_chance(delta):
        cur = getv("chance")
        v = max(0.0, min(1.0, round(cur + delta, 4)))
        db.put("chance", v)
        return v

    EV_PRESETS = {   # код кнопки -> (эвент, минуты, приз, слово, подпись)
        "lot": ("lottery", 5, {"kind": "gift", "stars": None}, None, "Лотерея"),
        "lotn": ("lottery", 5, {"kind": "nft", "stars": None}, None, "Лотерея NFT"),
        "lot3": ("lottery", 5, {"kind": "gift", "stars": None, "winners": 3}, None, "Лотерея на 3 победителей"),
        "xlot": ("lottery", 2, {"kind": "gift", "stars": None}, None, "Экспресс-лотерея 2 мин"),
        "race": ("race", 10, {"kind": "gift", "stars": None}, None, "Гонка"),
        "race5": ("race", 5, {"kind": "gift", "stars": None}, None, "Быстрая гонка 5 мин"),
        "word": ("word", 10, {"kind": "gift", "stars": None}, None, "Слово"),
        "blitz": ("word", 1, {"kind": "gift", "stars": None}, None, "Блиц-слово 1 мин"),
        "math": ("math", 3, {"kind": "gift", "stars": None}, None, "Математика"),
        "mathn": ("math", 3, {"kind": "nft", "stars": None}, None, "Математика на NFT"),
        "guess": ("guess", 5, {"kind": "gift", "stars": None}, None, "Угадай число"),
        "happy": ("happy", 30, {"kind": "gift", "stars": None}, None, "Счастливый час"),
    }

    def apply_event(uid, chat, code):
        """Кнопки эвентов (см. EV_PRESETS) и stop."""
        if code == "stop":
            return "Остановлено." if events.stop(chat) else "Эвентов нет."
        kind, minutes, prize, word, label = EV_PRESETS[code]
        start_event(uid, chat, kind, minutes, dict(prize), word, 2.0 if is_owner_id(uid) else 1.5)
        return f"Эвент «{label}» запущен"

    @bot.callback_query_handler(func=lambda c: (c.data or "").startswith("adm:"))
    def adm_cb(c):
        uid = c.from_user.id
        if not is_owner_id(uid):
            return bot.answer_callback_query(c.id, "Только владелец")
        parts = c.data.split(":")
        act = parts[1]
        try:
            if act == "home":
                t, mk = home_panel()
                edit(c, t, mk)
            elif act == "status":
                edit(c, status_text(), kb([back]))
            elif act == "toggle":
                db.put("enabled", "0" if drop.enabled else "1")
                t, mk = home_panel()
                edit(c, t, mk)
                return bot.answer_callback_query(c.id, "Раздача " + ("включена" if drop.enabled else "выключена"))
            elif act == "set":
                if len(parts) > 3 and parts[2] == "ch":
                    bump_chance(int(parts[3]) / 100)
                edit(c, settings_text() + "\n\nИзменить: <code>/set ключ значение</code>", kb([
                    [("−5%", "adm:set:ch:-5"), ("−1%", "adm:set:ch:-1"), (f"шанс {getv('chance') * 100:g}%", "adm:set"), ("+1%", "adm:set:ch:1"), ("+5%", "adm:set:ch:5")], back]))
            elif act == "pre":
                if len(parts) > 2 and parts[2] in st.PRESETS:
                    st.set_many(st.PRESETS[parts[2]][1])
                    bot.answer_callback_query(c.id, f"Применён «{parts[2]}»")
                edit(c, "<b>🎛 Пресеты</b>\n" + "\n".join(f"<b>{k}</b> — {v[0]}" for k, v in st.PRESETS.items()) +
                     f"\n\nСейчас: шанс {getv('chance') * 100:g}%, пауза {getv('cooldown')} с, NFT {getv('nft_share') * 100:g}%, цены {getv('tiers')}",
                     kb([[("🔥 Дроп", "adm:pre:drop"), ("😌 Спокойный", "adm:pre:calm")], [("🎉 Праздник", "adm:pre:party"), ("🧪 Тест", "adm:pre:test")], back]))
                if len(parts) > 2:
                    return
            elif act == "ev":
                chats = sorted(allowed_chats())[:10]
                if not chats:
                    edit(c, "Нет чатов в белом списке. Напиши /addchat в нужном чате.", kb([back]))
                else:
                    edit(c, "<b>🎉 Эвенты</b>\nВыбери чат:\n" + events.status(), kb([[(str(ch), f"adm:evc:{ch}")] for ch in chats] + [[("🌧 Небопад 5 мин (все чаты)", "adm:rain")], back]))
            elif act == "rain":
                db.put("rain_until", str(time.time() + 300))
                db.put("rain_boost", str(getv("rain_mult")))
                for ch in sorted(allowed_chats()):
                    pic_start(ch, "🌧 <b>Небопад NFT!</b> Ближайшие 5 мин. шансы получить подарок и NFT выше. Пишите в чат!")
                return bot.answer_callback_query(c.id, "Небопад запущен")
            elif act == "evc":
                chat = int(parts[2])
                edit(c, f"<b>Эвент в чате {chat}</b>\n" + events.status(chat), kb([
                    [("🎟 Лотерея", f"adm:evs:{chat}:lot"), ("💎 Лотерея NFT", f"adm:evs:{chat}:lotn")],
                    [("🚀 Гонка", f"adm:evs:{chat}:race"), ("⚡ Слово", f"adm:evs:{chat}:word")],
                    [("🍀 Счастливый час ×2", f"adm:evs:{chat}:happy"), ("⛔ Стоп", f"adm:evs:{chat}:stop")],
                    [("🧮 Математика", f"adm:evs:{chat}:math"), ("🔢 Угадай число", f"adm:evs:{chat}:guess")],
                    [("🔥 Перебив", f"adm:pb:{chat}"), ("✨ Ещё эвенты", f"adm:evm:{chat}")], [("⬅️ К чатам", "adm:ev")]]))
            elif act == "evm":
                chat = int(parts[2])
                edit(c, f"<b>✨ Ещё эвенты · чат {chat}</b>\nБыстрые пресеты. Приз за звёзды выбирается из каталога случайно, победитель получает его автоматически.", kb([
                    [("⚡ Блиц-слово 1 мин", f"adm:evs:{chat}:blitz"), ("🎟 Экспресс-лотерея 2 мин", f"adm:evs:{chat}:xlot")],
                    [("🎟 Лотерея на 3 победителей", f"adm:evs:{chat}:lot3"), ("🏁 Гонка 5 мин", f"adm:evs:{chat}:race5")],
                    [("💎 Математика на NFT", f"adm:evs:{chat}:mathn"), ("💎 Лотерея NFT", f"adm:evs:{chat}:lotn")],
                    [("🌧 Небопад 5 мин", "adm:rain"), ("⛔ Стоп", f"adm:evs:{chat}:stop")],
                    [("⬅️ Назад", f"adm:evc:{chat}")]]))
            elif act == "pb":
                chat = int(parts[2])
                if auction.active():
                    edit(c, "<b>🔥 Перебив</b>\n" + esc(auction.status()), kb([[("⛔ Остановить перебив", "adm:pbx")], [("⬅️ Назад", f"adm:evc:{chat}")]]))
                else:
                    stock = sorted(acc.stock(max_age=0), key=lambda g: (g["title"], g["num"]))[:16]
                    if not stock:
                        edit(c, "На складе нет NFT.", kb([[("⬅️ Назад", f"adm:evc:{chat}")]]))
                    else:
                        edit(c, "<b>🔥 Перебив</b>\nВыбери NFT-приз:", kb([[(f"{g['title']} #{g['num']}", f"adm:pbn:{chat}:{i}")] for i, g in enumerate(stock)] + [[("⬅️ Назад", f"adm:evc:{chat}")]]))
            elif act == "pbn":
                chat, i = int(parts[2]), int(parts[3])
                stock = sorted(acc.stock(max_age=60), key=lambda g: (g["title"], g["num"]))[:16]
                db.put(f"pbsel:{uid}", stock[i]["slug"])
                edit(c, f"<b>🔥 Перебив</b>\nПриз: {esc(stock[i]['title'])} #{stock[i]['num']}\nСколько держать до победы лидера?",
                     kb([[("30 сек", f"adm:pbt:{chat}:30"), ("1 мин", f"adm:pbt:{chat}:60"), ("5 мин", f"adm:pbt:{chat}:300")],
                         [("10 мин", f"adm:pbt:{chat}:600"), ("30 мин", f"adm:pbt:{chat}:1800"), ("1 час", f"adm:pbt:{chat}:3600")], [("⬅️ Назад", f"adm:pb:{chat}")]]))
            elif act == "pbt":
                chat, sec = int(parts[2]), int(parts[3])
                slug = db.get(f"pbsel:{uid}")
                try:
                    warn = auction.start(chat, slug, int(getv("pereb_price")), sec, int(getv("pereb_step")))
                    bot.answer_callback_query(c.id, "Перебив запущен" + (" (без платных сообщений: дай аккаунту выдачи права админа)" if warn else ""), show_alert=bool(warn))
                except Exception as e:
                    bot.answer_callback_query(c.id, ("Не вышло: " + f"{type(e).__name__}: {e}")[:190], show_alert=True)
                return
            elif act == "pbx":
                auction.stop("Эвент остановлен админом")
                bot.answer_callback_query(c.id, "Остановлено")
                return
            elif act == "evs":
                msg = apply_event(uid, int(parts[2]), parts[3])
                return bot.answer_callback_query(c.id, msg)
            elif act == "pz":
                edit(c, "<b>🎁 Очередь призов</b>\n" + payouts.report(), kb([[("🔁 Выдать всё сейчас", "adm:pzr")], back]))
            elif act == "pzr":
                n = payouts.retry()
                bot.answer_callback_query(c.id, f"Выдано призов: {n}")
                edit(c, "<b>🎁 Очередь призов</b>\n" + payouts.report(), kb([[("🔁 Выдать всё сейчас", "adm:pzr")], back]))
                return
            elif act == "bc":
                if len(parts) > 2:
                    if parts[2] == "tog":
                        beacon.set_on(not beacon.on)
                    elif parts[2] == "min":
                        beacon.set_minutes(int(parts[3]))
                    elif parts[2] == "now":
                        n = beacon.send_all()
                        bot.answer_callback_query(c.id, f"Анонс отправлен в чатов: {n}")
                edit(c, f"<b>📡 Анонсы «бот в строю»</b>\nСтатус: <b>{'ВКЛ' if beacon.on else 'ВЫКЛ'}</b> · раз в {beacon.minutes} мин · чатов: {len(allowed_chats())}\n"
                        "Бот пишет, что он на посту, и заманивает свежей статистикой. Старый анонс удаляется.", kb([
                    [("⏸ Выключить" if beacon.on else "▶️ Включить", "adm:bc:tog")],
                    [("30 мин", "adm:bc:min:30"), ("1 час", "adm:bc:min:60"), ("2 часа", "adm:bc:min:120"), ("6 часов", "adm:bc:min:360")],
                    [("📣 Отправить сейчас", "adm:bc:now")], back]))
            elif act == "subs":
                edit(c, subs_text(), kb([back]))
            elif act == "emoji":
                if len(parts) > 2 and parts[2] == "pack":
                    try:
                        n, hit = emojis.load_pack(acc)
                        bot.answer_callback_query(c.id, f"Набор: {n} эмодзи, совпало {hit}")
                    except Exception as e:
                        bot.answer_callback_query(c.id, f"Не вышло: {type(e).__name__}"[:190])
                i = emojis.info()
                edit(c, f"<b>😀 Эмодзи</b>\nНабор: {esc(i['pack'])} ({i['pack_size']} шт.)\nВ карте: {i['mapped']} из {i['wanted']}\nПроверка: 🎁 ⭐ 🏆 💎 🔥",
                     kb([[("⬇️ Загрузить набор", "adm:emoji:pack")], back]))
                if len(parts) > 2:
                    return
            elif act == "help":
                edit(c, helpdoc.admin_index(), kb([back]))
            bot.answer_callback_query(c.id)
        except Exception as e:
            traceback.print_exc()
            try:
                bot.answer_callback_query(c.id, ("⚠️ " + str(e))[:190])
            except Exception:
                pass

    @bot.callback_query_handler(func=lambda c: (c.data or "").startswith("sc:"))
    def sc_cb(c):
        uid = c.from_user.id
        parts = c.data.split(":")
        try:
            if parts[1] == "home":
                t, mk = sub_home(uid)
                edit(c, t, mk)
                return bot.answer_callback_query(c.id)
            chat = int(parts[1])
            if not can_admin_chat(uid, chat):
                return bot.answer_callback_query(c.id, "Подписка закончилась или это не твой чат")
            if len(parts) == 2:
                t, mk = chat_panel(chat)
                edit(c, t, mk)
            elif parts[2] == "tog":
                db.put(f"off:{chat}", "0" if db.get(f"off:{chat}") == "1" else "1")
                t, mk = chat_panel(chat)
                edit(c, t, mk)
            elif parts[2] == "ch":
                p = drop.params(chat, chat_mode(chat) == "sub")
                cap = getv("sub_max_chance") if chat_mode(chat) == "sub" and not is_owner_id(uid) else 1.0
                v = max(0.0, min(cap, round(p["chance"] + int(parts[3]) / 100, 4)))
                db.put(f"cs:{chat}:chance", v)
                t, mk = chat_panel(chat)
                edit(c, t, mk)
            elif parts[2] == "ev":
                try:
                    msg = apply_event(uid, chat, parts[3])
                except Exception as e:
                    return bot.answer_callback_query(c.id, ("⚠️ " + str(e))[:190], show_alert=True)
                t, mk = chat_panel(chat)
                edit(c, t, mk)
                return bot.answer_callback_query(c.id, msg)
            elif parts[2] == "bc":
                beacon.set_chat(chat, not beacon.chat_on(chat))
                t, mk = chat_panel(chat)
                edit(c, t, mk)
            elif parts[2] == "help":
                edit(c, helpdoc.sub_help(subs.price(), sub_caps()), kb([[("⬅️ Назад", f"sc:{chat}")]]))
            bot.answer_callback_query(c.id)
        except Exception as e:
            traceback.print_exc()
            try:
                bot.answer_callback_query(c.id, ("⚠️ " + str(e))[:190])
            except Exception:
                pass

    # =====================================================================================
    # Сообщения чатов (регистрируется ПОСЛЕ команд: telebot вызывает только первый подходящий обработчик)
    # =====================================================================================
    @bot.message_handler(func=lambda m: m.chat.type not in ("private", "channel") and not (m.text or "").startswith("/"), content_types=["text"])
    def on_chat(m):
        try:
            u = m.from_user
            if not u or u.is_bot or getattr(m, "sender_chat", None) or getattr(m, "is_automatic_forward", False):
                print(f"[чат/bot] пропуск: сообщение от канала/анонимного админа/бота (chat={m.chat.id})")
                return
            consider(u.id, u.username or "", m.chat.id, m.message_id, m.text, "bot")
        except Exception:
            traceback.print_exc()

    # ---------- меню команд: владельцу — админские, остальным — только покупка ----------
    try:
        from telebot import types as _t
        pub = [_t.BotCommand("start", "О боте и подписка"), _t.BotCommand("buy", "Купить подписку"), _t.BotCommand("sub", "Мои подписки"),
               _t.BotCommand("top", "Топ чата"), _t.BotCommand("me", "Мои призы")]
        own = [_t.BotCommand("admin", "Админ-панель"), _t.BotCommand("status", "Статус"), _t.BotCommand("preset", "Пресеты"),
               _t.BotCommand("event", "Эвенты"), _t.BotCommand("eco", "Экономика"), _t.BotCommand("set", "Настройки"), _t.BotCommand("help", "Справка (/help admin)")] + pub
        try:
            bot.set_my_commands(pub)
        except Exception:
            pass                                             # Flashgram может не поддерживать меню команд — не страшно
    except Exception as e:
        pass

    # ---------- запуск ----------
    def auto_loop():
        """Каждые AUTO_EV_HOURS часов запускает «Небопад»: шанс ×mult и NFT +rain_add на auto_min минут (во всех чатах белого списка)."""
        while True:
            time.sleep(30)
            try:
                hrs = float(getv("auto_hours"))
                if hrs <= 0 or not drop.enabled or drop.rain_left():
                    continue
                last = float(db.get("auto_last") or 0)
                if not last:
                    db.put("auto_last", time.time())
                    continue
                if time.time() - last < hrs * 3600:
                    continue
                db.put("auto_last", time.time())
                mins = int(getv("auto_min"))
                db.put("rain_until", str(time.time() + mins * 60))
                db.put("rain_boost", str(getv("rain_mult")))
                for ch in sorted(allowed_chats()):
                    if not auction.active(ch):
                        pic_start(ch, f"🌧 <b>Небопад NFT!</b> Следующие {mins} мин. шанс выпадения подарков ×{getv('rain_mult'):g}, а NFT падают чаще (+{getv('rain_add') * 100:g}%). Пишите в чат! 🔥")
            except Exception:
                traceback.print_exc()
    threading.Thread(target=auto_loop, daemon=True).start()
    auction.start_loop()
    events.start_loop()
    payouts.start_loop()
    beacon.start_loop()
    subs.start_loop()
    if acc.authorized:
        def emoji_boot():
            try:
                n, hit = emojis.load_pack(acc)
                print(f"эмодзи: набор загружен ({n} шт., по смыслу {hit})")
            except Exception as e:
                print("набор эмодзи не загрузился:", type(e).__name__, e)
                if not emojis._map:
                    try:
                        print('эмодзи:', list(emojis.discover(acc)[0].keys()) or 'не найдены')
                    except Exception as e2:
                        print("эмодзи не найдены:", type(e2).__name__, e2)
        threading.Thread(target=emoji_boot, daemon=True).start()
        drop.start_prices()
    start_web(cfg)
    print("Gift Drop запущен. Режим:", ("рандом: приз через %d–%d сообщений, любые подарки, без лимитов" % (int(drop._f("rand_min", "RAND_MIN", 2)), int(drop._f("rand_max", "RAND_MAX", 15)))) if drop.rand_mode else ("«заработай» (приз после %d сообщений)" % int(getv("need_msgs")) if int(getv("quest")) == 1 else "шанс %g%%" % (drop.chance * 100)), "· Ctrl+C — остановить.")
    if bot_factory:
        return bot, locals()
    while True:
        try:
            bot.infinity_polling(skip_pending=False, timeout=30, long_polling_timeout=25,
                                 allowed_updates=["message", "callback_query", "pre_checkout_query", "my_chat_member"])
        except Exception as e:
            print(f"polling упал: {type(e).__name__}: {e}. Повтор через 5 с (409 = запущена другая копия с этим токеном)")
            time.sleep(5)


if __name__ == "__main__":
    main()
