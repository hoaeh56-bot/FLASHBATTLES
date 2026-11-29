import os
BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("DATA_DIR") or BASE
ENV = os.path.join(BASE, ".env")
KEYS = ("BOT_TOKEN", "API_URL", "VERIFY_SSL", "ADMIN_ID", "GB_API_ID", "GB_API_HASH", "GB_SESSION", "GB_SESSION_STRING", "PORT", "RENDER_EXTERNAL_URL", "GB_HOST", "GB_PORT",
        "GB_DC", "NEW_POLL", "MARKET_POLL")


def load():
    cfg = {"API_URL": "https://31.76.29.36:8081", "VERIFY_SSL": "0"}
    if os.path.exists(ENV):
        with open(ENV, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line.startswith("#"):
                    continue
                k, _, v = line.partition("=")
                if k and v.strip():
                    cfg[k.strip()] = v.strip()
    for k in KEYS:
        if os.environ.get(k):
            cfg[k] = os.environ[k]
    return cfg
