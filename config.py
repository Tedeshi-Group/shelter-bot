import os
from dotenv import load_dotenv

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///shelter_bot.db")
ASYNC_DATABASE_URL = DATABASE_URL.replace("sqlite:///", "sqlite+aiosqlite:///")

# --- Economy rates ---
ROLE_CREATE_COST = 1200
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
