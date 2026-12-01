"""Подписка на бота для чужого чата: SUB_PRICE ⭐ в день (по умолчанию 200).
Как это работает для покупателя:
  1) /buy в личке с ботом -> пишешь @username чата (или добавляешь бота в чат и пишешь там /activate);
  2) выбираешь число дней -> счёт в звёздах;
  3) после оплаты бот работает в этом чате, а покупатель автоматически получает права админа бота ТОЛЬКО на этот чат
     (/admin в личке, /chat /event /chatset в самом чате). Проверка: покупатель должен быть админом или создателем чата.
Когда срок кончается: раздача и админ-права в чате отключаются, покупателю и чату приходит уведомление."""
import html
import time
import traceback

import db
import settings as st

DAYS = (1, 3, 7, 30)


def fmt_until(ts):
    lt = time.localtime(ts)
    return time.strftime("%d.%m.%Y %H:%M", lt)


def left_text(until, now=None):
    sec = int(until - (now or time.time()))
    if sec <= 0:
        return "истекла"
    d, h = sec // 86400, sec % 86400 // 3600
    return (f"{d} д " if d else "") + f"{h} ч" if d or h else f"{sec // 60} мин"


class Subs:
    def __init__(self, bot, cfg, say, pic, notify_admin, admin_id, bot_id=0):
        self.bot, self.cfg, self.say, self.pic = bot, cfg, say, pic
        self.notify_admin, self.admin_id, self.bot_id = notify_admin, admin_id, bot_id

    # ---------- цена ----------
    def price(self):
        v = db.get("sub_price") or self.cfg.get("SUB_PRICE")
        try:
            return max(1, int(float(v)))
        except (TypeError, ValueError):
            return int(st.default("sub_price"))

    # ---------- права ----------
    def can_admin(self, uid, chat):
        """Владелец бота — везде. Покупатель подписки — только в своём чате, пока подписка активна."""
        if uid and uid == self.admin_id:
            return True
        s = db.sub_get(chat)
        return bool(s) and s["owner"] == uid and s["until"] > time.time()

    def chats_of(self, uid):
        now = time.time()
        return [s for s in db.subs_of(uid) if s["until"] > now]

    # ---------- проверка чата ----------
    def resolve_chat(self, arg):
        """@имя / t.me/имя / числовой id -> (id, название). Бот должен состоять в чате."""
        a = (arg or "").strip().split("?")[0].rstrip("/")
        a = a.split("/")[-1]
        if not a:
            raise ValueError("не вижу чат")
        target = int(a) if a.lstrip("-").isdigit() else "@" + a.lstrip("@")
        ch = self.bot.get_chat(target)
        if getattr(ch, "type", "") not in ("group", "supergroup"):
            raise ValueError("подписка нужна для группы или супергруппы, не для канала и не для личного чата")
        try:
            mem = self.bot.get_chat_member(ch.id, self.bot_id)
            if getattr(mem, "status", "") in ("left", "kicked"):
                raise LookupError
        except Exception:
            raise LookupError("бот не состоит в этом чате: добавь его (лучше админом, чтобы видеть сообщения) и повтори")
        return ch.id, (getattr(ch, "title", "") or str(ch.id))

    def is_chat_admin(self, chat, uid):
        try:
            return getattr(self.bot.get_chat_member(chat, uid), "status", "") in ("creator", "administrator")
        except Exception:
            return False

    # ---------- покупка ----------
    def begin(self, uid):
        db.pend_set(uid, "await_chat")

    def bind_chat(self, uid, arg=None, chat_id=None, title=""):
        """Привязывает чат к покупке. Либо по ссылке (arg), либо по id (команда /activate в самом чате)."""
        if chat_id is None:
            chat_id, title = self.resolve_chat(arg)
        if not self.is_chat_admin(chat_id, uid) and uid != self.admin_id:
            raise PermissionError("подписку на чат может купить только его админ или создатель")
        db.pend_set(uid, "chat_ok", chat_id, title)
        return chat_id, title

    def days_markup(self, types):
        m = types.InlineKeyboardMarkup()
        p = self.price()
        m.row(*[types.InlineKeyboardButton(f"{d} дн · {p * d}⭐", callback_data=f"sub:buy:{d}") for d in DAYS[:2]])
        m.row(*[types.InlineKeyboardButton(f"{d} дн · {p * d}⭐", callback_data=f"sub:buy:{d}") for d in DAYS[2:]])
        return m

    def send_invoice(self, uid, chat, title, days):
        from telebot import types as t
        amount = self.price() * days
        self.bot.send_invoice(uid, f"Подписка на {days} дн.", f"Бот раздаёт подарки и NFT в чате «{title}». Вы получите права админа бота на этот чат.",
                              f"sub:{chat}:{days}:{uid}", "", "XTR", [t.LabeledPrice(label=f"{days} дн. × {self.price()}⭐", amount=amount)])

    def parse_payload(self, payload):
        p = (payload or "").split(":")
        if len(p) != 4 or p[0] != "sub":
            raise ValueError("неверный счёт")
        return int(p[1]), int(p[2]), int(p[3])

    def check_invoice(self, q):
        """pre_checkout: (ok, текст ошибки)."""
        try:
            chat, days, uid = self.parse_payload(q.invoice_payload)
            if q.currency != "XTR" or days not in DAYS or q.total_amount != self.price() * days:
                return False, "Цена изменилась, оформи заново через /buy"
            if q.from_user.id != uid:
                return False, "Счёт выставлен другому человеку"
            if not self.is_chat_admin(chat, uid) and uid != self.admin_id:
                return False, "Ты больше не админ этого чата"
            return True, ""
        except Exception as e:
            return False, f"Неверный счёт ({type(e).__name__})"

    def paid(self, m):
        """successful_payment: активирует подписку. Возвращает (chat, until, days) или None."""
        sp = m.successful_payment
        chat, days, uid = self.parse_payload(sp.invoice_payload)
        if sp.currency != "XTR" or sp.total_amount != self.price() * days:
            self.notify_admin(f"⚠️ Странный платёж подписки: {sp.total_amount} {sp.currency} от {uid}, чат {chat}, {days} дн.")
            return None
        title = (db.pend_get(uid) or {}).get("title") or ""
        until = db.sub_add(chat, uid, days, title)
        db.pay_add(uid, chat, sp.total_amount, days, getattr(sp, "telegram_payment_charge_id", ""))
        db.pend_clear(uid)
        return chat, until, days

    # ---------- срок ----------
    def tick(self):
        now = time.time()
        for s in db.subs_all():
            left = s["until"] - now
            if left <= 0 and s["warned"] < 2:
                db.sub_warn(s["chat"], 2)
                self._safe(s["owner"], f"⌛ Подписка на чат «{html.escape(s['title'] or str(s['chat']))}» закончилась. Бот там больше не работает.\nПродлить: /buy")
                self._safe(s["chat"], "⌛ Подписка бота в этом чате закончилась. Продлить может админ: /buy в личке с ботом.")
                self.notify_admin(f"Подписка закончилась: чат {s['chat']} ({s['title']}), владелец {s['owner']}")
            elif 0 < left <= 7200 and s["warned"] < 1:
                db.sub_warn(s["chat"], 1)
                self._safe(s["owner"], f"⏳ Подписка на чат «{html.escape(s['title'] or str(s['chat']))}» закончится через {left_text(s['until'])}. Продлить: /buy")

    def _safe(self, chat, text):
        try:
            self.say(chat, text)
        except Exception:
            traceback.print_exc()

    def start_loop(self):
        import threading

        def loop():
            while True:
                time.sleep(60)
                try:
                    self.tick()
                except Exception:
                    traceback.print_exc()
        threading.Thread(target=loop, daemon=True).start()
