"""Плагин для Flashgram: подпись под постами. Ставится на ТВОЙ аккаунт (отдельная сессия footer.session, не аккаунт выдачи).
Когда ты публикуешь пост в канале, плагин сам редактирует его: оставляет одну пустую строку и добавляет внизу
    📢 Подписаться | 💬 Чат | 🤖 Бот
где «Подписаться» = ссылка на канал, «Чат» = ссылка на чат, «Бот» = ссылка на бота. Форматирование и эмодзи поста сохраняются.

Первый запуск (вход в аккаунт):   python footer_plugin.py login
Запуск:                            python footer_plugin.py        (или bash footer.sh)
Настройки в .env:  FOOTER_CHANNEL, FOOTER_CHAT, FOOTER_BOT (ссылки или @имя), FOOTER_WATCH (каналы через запятую; пусто = любой твой канал),
                   FOOTER_LABELS=Подписаться|Чат|Бот   FOOTER_ICONS=1
Команды (пиши в «Избранное»):  .футер выкл  |  .футер вкл  |  .футер статус
"""
import asyncio
import json
import os
import sys

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
import config  # noqa: E402

STATE = os.path.join(config.DATA_DIR, "footer_state.json")
LIMIT_CAPTION, LIMIT_TEXT = 1024, 4096


def u16(s):
    return len(s.encode("utf-16-le")) // 2


def link(v):
    """@name / t.me/name / https://t.me/name -> https://t.me/name"""
    v = (v or "").strip()
    if not v:
        return ""
    if v.startswith("@"):
        return "https://t.me/" + v[1:]
    if v.startswith("t.me/") or v.startswith("telegram.me/"):
        return "https://" + v
    if "://" not in v and "." not in v:
        return "https://t.me/" + v
    return v


def footer_parts(cfg):
    labels = (cfg.get("FOOTER_LABELS") or "Подписаться|Чат|Бот").split("|")
    labels = (labels + ["Подписаться", "Чат", "Бот"])[:3]
    icons = str(cfg.get("FOOTER_ICONS", "1")) != "0"
    bot = cfg.get("FOOTER_BOT") or cfg.get("BOT_NAME") or ""
    items = [(("📢 " if icons else ""), labels[0], link(cfg.get("FOOTER_CHANNEL") or cfg.get("CHANNEL"))),
             (("💬 " if icons else ""), labels[1], link(cfg.get("FOOTER_CHAT") or cfg.get("CHAT"))),
             (("🤖 " if icons else ""), labels[2], link(bot))]
    return [it for it in items if it[2]]          # без ссылки пункт не показывается


def build(raw_text, parts):
    """(новый текст, [(offset, length, url)]) — одна пропущенная строка и строка со ссылками. Офсеты в UTF-16, как требует Telegram."""
    base = (raw_text + "\n\n") if raw_text else ""
    text, links = base, []
    for i, (icon, label, url) in enumerate(parts):
        if i:
            text += " | "
        text += icon
        links.append((u16(text), u16(label), url))
        text += label
    return text, links


def has_footer(raw_text, parts):
    return bool(parts) and all(label in (raw_text or "") for _, label, _ in parts) and (raw_text or "").rstrip().endswith(parts[-1][1])


def load_state():
    try:
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"on": True}


def save_state(s):
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(s, f)


def make_giver(cfg):
    import giver
    cfg = dict(cfg)
    cfg["GB_SESSION"] = os.path.join(config.DATA_DIR, "footer")
    cfg.pop("GB_SESSION_STRING", None)
    return giver.Giver(cfg)


def login(cfg):
    g = make_giver(cfg)
    if not g.configured():
        sys.exit("Впиши GB_API_ID и GB_API_HASH в .env")
    client = g._make_client()
    phone = input("Номер ТВОЕГО аккаунта (с + и кодом страны): ").strip()
    client.start(phone=phone)
    me = client.loop.run_until_complete(client.get_me())
    print(f"Вход выполнен: {getattr(me, 'first_name', '')} @{getattr(me, 'username', '')} (id {me.id}). Теперь запускай: python footer_plugin.py")
    client.disconnect()


def watch_match(ev, watch):
    if not watch:
        return True
    chat = ev.chat
    names = {str(getattr(chat, "username", "") or "").lower(), str(ev.chat_id)}
    return any(w in names for w in watch)


async def run(cfg):
    from telethon import events
    from telethon.tl.types import MessageEntityTextUrl
    g = make_giver(cfg)
    if not g.configured():
        sys.exit("Впиши GB_API_ID и GB_API_HASH в .env")
    client = g._make_client()
    await client.connect()
    if not await client.is_user_authorized():
        sys.exit("Нет входа. Сначала:  python footer_plugin.py login")
    me = await client.get_me()
    parts = footer_parts(cfg)
    watch = [w.strip().lstrip("@").lower() for w in (cfg.get("FOOTER_WATCH") or "").split(",") if w.strip()]
    state = load_state()
    print(f"Плагин подписи запущен на @{getattr(me, 'username', '')}. Ссылок в подписи: {len(parts)}. "
          f"Каналы: {', '.join(watch) or 'все мои'}. Подпись: {'ВКЛ' if state.get('on', True) else 'ВЫКЛ'}")
    if not parts:
        print("⚠️ Нет ни одной ссылки: впиши FOOTER_CHANNEL / FOOTER_CHAT / FOOTER_BOT (или CHANNEL / CHAT / BOT_NAME) в .env")

    @client.on(events.NewMessage(chats="me", outgoing=True, pattern=r"(?i)^\.(футер|footer)\b"))
    async def cmd(ev):
        a = (ev.raw_text.split(maxsplit=1) + [""])[1].strip().lower()
        if a in ("выкл", "off"):
            state["on"] = False
        elif a in ("вкл", "on"):
            state["on"] = True
        save_state(state)
        text, links = build("Пример поста", parts)
        await ev.reply(f"Подпись: {'ВКЛ ✅' if state['on'] else 'ВЫКЛ ⛔'}\nТак будет выглядеть:\n\n{text}", link_preview=False,
                       formatting_entities=[MessageEntityTextUrl(offset=u16(f"Подпись: {'ВКЛ ✅' if state['on'] else 'ВЫКЛ ⛔'}\nТак будет выглядеть:\n\n") + o, length=l, url=u) for o, l, u in links])

    @client.on(events.NewMessage(outgoing=True))
    async def on_post(ev):
        try:
            m = ev.message
            if not state.get("on", True) or not parts or not (ev.is_channel and not ev.is_group):
                return
            if not watch_match(ev, watch):
                return
            raw = m.raw_text or ""
            if has_footer(raw, parts):
                return
            if m.grouped_id and not raw:
                return                                       # альбом: подпись добавляем к сообщению с текстом
            if m.media and not raw:
                new, links = build("", parts)
            else:
                new, links = build(raw, parts)
            if u16(new) > (LIMIT_CAPTION if m.media else LIMIT_TEXT):
                print("пост слишком длинный для подписи, пропускаю:", m.id)
                return
            shift = 0
            ents = list(m.entities or [])
            ents += [MessageEntityTextUrl(offset=o, length=l, url=u) for o, l, u in links]
            await client.edit_message(ev.chat_id, m.id, new, formatting_entities=ents, link_preview=False)
            print(f"подпись добавлена к посту {m.id} в {getattr(ev.chat, 'title', ev.chat_id)}")
        except Exception as e:
            print("не смог изменить пост:", type(e).__name__, e)

    await client.run_until_disconnected()


def main():
    cfg = config.load()
    if len(sys.argv) > 1 and sys.argv[1] == "login":
        return login(cfg)
    while True:
        try:
            asyncio.run(run(cfg))
        except KeyboardInterrupt:
            return
        except SystemExit:
            raise
        except Exception as e:
            print("плагин упал:", type(e).__name__, e, "— перезапуск через 5 с")
            import time
            time.sleep(5)


if __name__ == "__main__":
    main()
