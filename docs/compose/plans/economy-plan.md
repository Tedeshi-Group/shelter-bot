# Economy track (C) — план

Ветка: `feat/economy-new-year` (не трогаем `production`/`main`).
Head миграции: `d1b2c3d4e5f6`. Время: naive UTC (`datetime.now(timezone.utc).replace(tzinfo=None)`).
Миграции **не создаём** — только schema-дифф в `economy-schema.md`.

## Что делаем

1. **Баллы за войс** — начисление при закрытии `VoiceSession` по `duration_seconds`, курс `POINTS_PER_VOICE_MINUTE`.
   Два места закрытия сессий:
   - `cogs/voice_channels.py` → `on_voice_state_update` (leave / move)
   - `bot.py` → `refresh_sessions` (каждые 10 мин закрывает открытые сессии и, если юзер ещё в войсе, открывает новую)

   **Идемпотентность:** каждая закрытая сессия начисляется ровно один раз.
   Механизм: `point_transactions.source_type='voice_session'` + `source_id=VoiceSession.id`,
   составной unique `(source_type, source_id)` не даёт двойной капли даже при гонке
   `on_voice_state_update` ↔ `refresh_sessions`.

2. **Баллы за сообщения** (опционально, включено) — `POINTS_PER_MESSAGE` при `on_message`
   в `voice_channels.py` (там уже пишется `MessageCounter`). Аналогично идемпотентно
   через `source_type='message'` + `source_id=MessageCounter.id` (нужен `db.flush()` чтобы получить id).

3. **`/balance`** — ephemeral embed: текущие баллы + краткий статус дейлика.

4. **Дейлик-лотерея:**
   - На каждый UTC-день юзеру при первом обращении генерируются **2 случайных события**
     из `DAILY_EVENT_POOL` (уникальные между собой).
   - Нужно выполнить **оба**, чтобы получить `DAILY_REWARD` (один раз в сутки).
   - Прогресс хранится в `daily_challenges` (переживает рестарт).
   - Повторная выдача — только следующий календарный день (UTC).

5. **`/top`** — leaderboard по баллам (`users.points`), ephemeral embed, топ-10.

6. **Публичный API для трека B (роли):**
   - `get_balance(user_discord_id) -> int`
   - `add_points(user_discord_id, amount, reason, *, source_type=None, source_id=None) -> int`
   - `spend_points(user_discord_id, amount, reason, *, source_type=None, source_id=None) -> int`
   - Исключение `InsufficientPoints` при нехватке.
   - Импорт: `from cogs.economy import get_balance, add_points, spend_points, InsufficientPoints`
     или `bot.get_cog("Economy")` — оба стиля работают (функции модульные, cog — тонкая обёртка).

## События дейлика (DAILY_EVENT_POOL)

| event_type | Условие выполнения | Хук |
|---|---|---|
| `voice_join` | Зашёл в войс (реальный join/move, не roll refresh_sessions) | economy hook из `on_voice_state_update` |
| `message_send` | Написал сообщение (guild, не бот) | economy hook из `on_message` |
| `voice_10m` | Накопил 10 минут войса за сегодня (UTC) | при закрытии сессии, суммарный `duration_seconds` за день |
| `voice_30m` | Накопил 30 минут войса за сегодня | то же |
| `voice_60m` | Накопил 60 минут войса за сегодня | то же |

Генерация 2 событий: `random.sample(DAILY_EVENT_POOL, 2)`.

## Файлы

| Файл | Действие |
|---|---|
| `config.py` | + константы `ROLE_CREATE_COST`, `POINTS_PER_VOICE_MINUTE`, `POINTS_PER_MESSAGE`, `DAILY_REWARD`, `DAILY_EVENT_POOL` |
| `models/point_transaction.py` | новая модель `PointTransaction` |
| `models/daily_challenge.py` | новая модель `DailyChallenge` |
| `models/user.py` | + `points: Mapped[int]` (денормализованный баланс, default 0) |
| `models/__init__.py` | экспорт новых моделей |
| `cogs/economy.py` | новый cog: API + `/balance` + `/top` + дейлик-хуки |
| `cogs/voice_channels.py` | хуки: award при закрытии сессии / сообщении / join (вызов из economy, без изменения логики трекинга) |
| `bot.py` | `load_extension("cogs.economy")` + award при закрытии сессий в `refresh_sessions` |
| `docs/compose/plans/economy-schema.md` | schema-дифф для оркестратора |

## Пересечения с другими треками

- **B (роли):** `ROLE_CREATE_COST` из `config.py`, вызов `spend_points` / `get_balance`.
  B **не** пишет `point_transactions` напрямую — только через API.
- **A (скрипт импорта ролей):** при импорте существующих ролей может понадобиться
  списание/начисление — только через тот же API. Таблица `custom_roles` мне не нужна.
- **users.points** — денормализация для быстрого `/top` и `/balance`. Леджер — `point_transactions`.
  Обновление баланса и вставка транзакции — одна транзакция БД.

## Что НЕ делаем

- Магазин, анти-AFK.
- Alembic-миграции (`alembic/versions/` не создаём).
- Не ломаем `/stats`, `/monthly`, voice tracking (`MessageCounter`, `VoiceSession`).
- Не трогаем `production`/`main`.
