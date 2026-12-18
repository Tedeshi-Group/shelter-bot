import os
from datetime import datetime

from dotenv import load_dotenv

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///shelter_bot.db")
ASYNC_DATABASE_URL = DATABASE_URL.replace("sqlite:///", "sqlite+aiosqlite:///")

# --- Economy rates ---
ROLE_CREATE_COST = 3000
POINTS_PER_VOICE_MINUTE = 1
POINTS_PER_MESSAGE = 0
DAILY_REWARD = 10

# Daily challenge event pool (event_type -> human label)
DAILY_EVENT_POOL = {
    "voice_join": "Зашёл в войс",
    "message_send": "Написал сообщение",
    "voice_10m": "Провёл 10 минут в войсе",
    "voice_30m": "Болтал в войсе 30 минут",
    "voice_60m": "Провёл час в войсе",
}

# Daily challenges: public notifications/rewards only after New Year.
# Before that, progress/claims are limited to admins + holders of this role.
DAILY_PUBLIC_START = datetime(2027, 1, 1, 0, 0, 0)  # naive UTC
DAILY_EARLY_ROLE_ID = 1582422572757155882

# Category for per-role permanent voice channels.
ROLE_VOICE_CATEGORY_ID = 1582456223004098699

# --- Seasonal currency ---
# Balances are isolated per season; only the display name changes.
# season_key format: "<start_year>-<season>" (winter starts in December).
SEASON_CURRENCY = {
    "winter": "снежки",
    "spring": "цветочки",
    "summer": "лучики",
    "autumn": "листики",
}
SEASON_TITLE = {
    "winter": "зима",
    "spring": "весна",
    "summer": "лето",
    "autumn": "осень",
}
