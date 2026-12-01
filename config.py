import os
BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("DATA_DIR") or BASE
ENV = os.path.join(BASE, ".env")
KEYS = ("BOT_TOKEN", "API_URL", "VERIFY_SSL", "ADMIN_ID", "GB_API_ID", "GB_API_HASH", "GB_SESSION", "GB_SESSION_STRING", "PORT", "RENDER_EXTERNAL_URL", "DROP_CHANCE", "COOLDOWN", "MAX_PER_HOUR", "DAILY_STARS_MAX", "NFT_SHARE", "GIFT_TIERS", "MIN_LEN", "ALLOWED_CHATS", "NFT_DEFAULT_PRICE", "NFT_PRICE_EXP", "CHANNEL", "CHAT", "BOT_NAME", "GB_HOST", "GB_PORT",
        "GB_DC", "NEW_POLL", "MARKET_POLL", "TIER_EXP", "SUB_PRICE", "SUB_CHANCE", "SUB_MAX_HOUR", "SUB_DAY_STARS", "SUB_MAX_CHANCE", "SUB_TIER_MAX",
        "SUB_NFT", "PROMO", "PEREB_PRICE", "PEREB_STEP", "ECO_SHARE", "QUEST_LEN", "JUNK_FILTER", "NO_REPEAT", "PITY", "QUEST", "NEED_MSGS", "QUEST_CHANCE", "QUEST_EXTRA", "MIN_STARS", "MSG_GAP", "RAIN_ADD", "RAIN_MULT", "AUTO_EV_HOURS", "AUTO_EV_MIN", "EMOJI_PACK", "EMOJI_FULL", "WIN_PIC")


def load():
    cfg = {"API_URL": "https://31.76.29.36:8081", "VERIFY_SSL": "0"}
    if os.path.exists(ENV):
        with open(ENV, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line.startswith("#"):
                    continue
                k, _, v = line.partition("=")
                v = v.split(" #")[0].strip()                    # комментарий после значения
                if k and v:
                    cfg[k.strip()] = v
    for k in KEYS:
        if os.environ.get(k):
            cfg[k] = os.environ[k]
    return cfg
