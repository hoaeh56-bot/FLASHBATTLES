"""Премиум (кастомные) эмодзи. Главный источник: набор upgraderofficial_byuzari (t.me/addemoji/upgraderofficial_byuzari).
Бот сам скачивает набор через аккаунт выдачи и сохраняет emoji_pack.json (эмодзи -> id). Если какого-то эмодзи в наборе нет,
а EMOJI_FULL=1 (по умолчанию), ему назначается свободная картинка из набора, так что бот почти везде показывает эмодзи набора.
Вручную: /emoji set 🎁 <id>, /emoji pack <имя_набора>, /emoji. Если сервер не принял разметку, бот пришлёт обычные эмодзи."""
import json
import os
import re

import config

PATH = os.path.join(config.DATA_DIR, "emoji.json")             # найденные в наборах сервера (старый способ)
PACK_PATH = os.path.join(config.DATA_DIR, "emoji_pack.json")    # из набора EMOJI_PACK
MANUAL_PATH = os.path.join(config.DATA_DIR, "emoji_manual.json")  # заданные вручную: /emoji set
DEFAULT_PACK = "upgraderofficial_byuzari"
# эмодзи, которыми бот пользуется в сообщениях (все они заменяются на эмодзи набора)
WANT = ["🎁", "👏", "✅", "💬", "🛒", "💎", "⭐", "🔥", "🌧", "🏆", "⚠️", "🏁", "⛔", "💰", "📊", "🎉", "⏱",
        "⚡", "🎟", "👑", "🎯", "🚀", "💸", "📈", "🔔", "❤️", "🍀", "🎲", "💫", "✨", "🔒", "📅", "🤝", "🛠", "📢", "🔑"]
_map = {}
_pack_all = []


def _norm(e):
    return e.replace("️", "")


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def full_mode():
    return str(config.load().get("EMOJI_FULL", "1")) != "0"


def load():
    """Собирает карту эмодзи -> id: найденные на сервере < набор < ручные настройки."""
    global _map, _pack_all
    m = {_norm(k): str(v) for k, v in _read(PATH).items() if v}
    pack = _read(PACK_PATH)
    _pack_all = [str(i) for i in pack.get("all", [])]
    m.update({_norm(k): str(v) for k, v in (pack.get("map") or {}).items() if v})
    if _pack_all and full_mode():
        used = set(m.values())
        free = [i for i in _pack_all if i not in used] or list(_pack_all)
        n = 0
        for e in WANT:
            if _norm(e) not in m:
                m[_norm(e)] = free[n % len(free)]
                n += 1
    m.update({_norm(k): str(v) for k, v in _read(MANUAL_PATH).items() if v})
    _map = m
    return _map


def fx(text):
    """Заменяет обычные эмодзи на <tg-emoji>, где id известен. Один проход: уже вставленная разметка не трогается."""
    if not _map or not text:
        return text
    pat = re.compile("(<tg-emoji[^>]*>.*?</tg-emoji>)|(" + "|".join(re.escape(e) for e in sorted(_map, key=len, reverse=True)) + ")️?", re.S)

    def sub(m):
        if m.group(1):
            return m.group(1)
        e = m.group(2)
        return f'<tg-emoji emoji-id="{_map[e]}">{e}</tg-emoji>'
    return pat.sub(sub, text)


def info():
    pk = _read(PACK_PATH)
    return {"mapped": len(_map), "wanted": len(WANT), "pack": pk.get("set") or "—", "pack_size": len(pk.get("all", [])),
            "pack_matched": len(pk.get("map") or {}), "full": full_mode(), "manual": len(_read(MANUAL_PATH))}


def set_manual(emoji, eid):
    d = _read(MANUAL_PATH)
    if eid in ("", "-", "del"):
        d.pop(emoji, None)
    else:
        d[emoji] = str(eid)
    with open(MANUAL_PATH, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    load()


def load_pack(acc, name=None):
    """Скачивает набор эмодзи (по короткому имени) через аккаунт выдачи. Возвращает (сколько эмодзи в наборе, сколько совпало по смыслу)."""
    name = (name or config.load().get("EMOJI_PACK") or DEFAULT_PACK).strip().split("/")[-1]

    async def fetch():
        from telethon import functions, types
        full = await acc.client(functions.messages.GetStickerSetRequest(stickerset=types.InputStickerSetShortName(short_name=name), hash=0))
        mp, allids = {}, []
        for d in getattr(full, "documents", []) or []:
            allids.append(str(d.id))
        for pack in getattr(full, "packs", []) or []:
            em = _norm(pack.emoticon or "")
            if em and pack.documents and em not in mp:
                mp[em] = str(pack.documents[0])
        return mp, allids
    mp, allids = acc.run(fetch(), 90)
    if not allids:
        raise LookupError(f"набор «{name}» пуст или не найден на сервере")
    with open(PACK_PATH, "w", encoding="utf-8") as f:
        json.dump({"set": name, "map": mp, "all": allids}, f, ensure_ascii=False, indent=1)
    load()
    return len(allids), len([e for e in WANT if _norm(e) in mp])


def discover(acc):
    """Старый способ: ищет WANT среди наборов эмодзи сервера, пишет emoji.json. Возвращает (найдено, наборов просмотрено)."""
    async def find():
        from telethon import functions, types
        found, seen = {}, 0
        res = await acc.client(functions.messages.GetEmojiStickersRequest(hash=0))
        for s in getattr(res, "sets", [])[:60]:
            try:
                full = await acc.client(functions.messages.GetStickerSetRequest(
                    stickerset=types.InputStickerSetID(id=s.id, access_hash=s.access_hash), hash=0))
            except Exception:
                continue
            seen += 1
            for pack in getattr(full, "packs", []) or []:
                em = _norm(pack.emoticon or "")
                for want in WANT:
                    if em == _norm(want) and want not in found and pack.documents:
                        found[want] = str(pack.documents[0])
            if len(found) == len(WANT):
                break
        return found, seen
    found, seen = acc.run(find(), 180)
    if found:
        with open(PATH, "w", encoding="utf-8") as f:
            json.dump(found, f, ensure_ascii=False, indent=1)
        load()
    return found, seen


load()
