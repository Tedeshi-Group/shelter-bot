# Economy schema-дифф (трек C)

Head: `d1b2c3d4e5f6`. Миграции не создаются — описание для оркестратора.
Все discord id — `BigInteger`. FK — на `users.discord_id`.
Время — naive UTC: `DateTime`, default `datetime.now(timezone.utc).replace(tzinfo=None)`.

## 1. `users` — изменение

| колонка | тип | |
|---------|-----|---|
| points | Integer NOT NULL DEFAULT 0 | денормализованный баланс = SUM(point_transactions.amount) |

**Обоснование денормализации:** `/balance` и `/top` — горячие чтения; SUM по ledger на каждый чих
избыточен. Баланс меняется только внутри `add_points`/`spend_points` (одна транзакция: UPDATE users.points + INSERT point_transactions).
Леджер остаётся источником истины для аудита/сверки.

## 2. `point_transactions` — новая таблица

| колонка | тип | |
|---------|-----|---|
| id | Integer PK | |
| user_discord_id | BigInteger FK users.discord_id NOT NULL | |
| amount | Integer NOT NULL | +/−, никогда 0 |
| reason | String(64) NOT NULL | `voice`, `message`, `daily`, `role_create`, `manual`, ... |
| source_type | String(32) NULL | `voice_session` \| `message` \| `daily_challenge` \| `role` \| NULL |
| source_id | BigInteger NULL | PK исходной сущности (VoiceSession.id, Discord message.id, DailyChallenge.id, ...) |
| created_at | DateTime NOT NULL | naive UTC |

Индексы:
- `ix_point_transactions_user` (`user_discord_id`)
- **UNIQUE** `uq_point_transactions_source` (`source_type`, `source_id`) — идемпотентность начислений.
  NULL в SQLite в unique-индексе различимы → ручные/прочие транзакции без source допускают дубли по желанию вызывающего
  (для дейлика защищаемся отдельно флагом `claimed` + reason=`daily`).

Семантика:
- `amount > 0` — начисление, `amount < 0` — списание.
- Баланс = `users.points` = SUM(amount) по юзеру (поддерживается приложением).

## 3. `daily_challenges` — новая таблица

| колонка | тип | |
|---------|-----|---|
| id | Integer PK | |
| user_discord_id | BigInteger FK users.discord_id NOT NULL | |
| day | String(10) NOT NULL | `YYYY-MM-DD` UTC |
| event_type_1 | String(64) NOT NULL | из DAILY_EVENT_POOL |
| event_type_2 | String(64) NOT NULL | из DAILY_EVENT_POOL, ≠ event_type_1 |
| done_1 | Boolean NOT NULL DEFAULT False | |
| done_2 | Boolean NOT NULL DEFAULT False | |
| claimed | Boolean NOT NULL DEFAULT False | выдан ли DAILY_REWARD за этот день |
| updated_at | DateTime NOT NULL | naive UTC |

Индексы/констрейнты:
- **UNIQUE** `uq_daily_challenges_user_day` (`user_discord_id`, `day`) — одна строка на юзера-день.

Логика:
1. Любой хук активности → `get_or_create_challenge(user, today)` (генерирует 2 события, если строки нет).
2. Если `event_type_N` совпало с событием → `done_N = True`.
3. Если `done_1 and done_2 and not claimed` → `add_points(DAILY_REWARD, reason='daily')` в той же
   транзакции, `claimed = True`. Повторно в этот день не выдаётся.
4. На следующий UTC-день создаётся новая строка.

## 4. API для B (не схема, но контракт)

```python
# cogs/economy.py
async def get_balance(user_discord_id: int) -> int
async def add_points(user_discord_id: int, amount: int, reason: str,
                     *, source_type: str | None = None, source_id: int | None = None) -> int  # new balance
async def spend_points(user_discord_id: int, amount: int, reason: str,
                       *, source_type: str | None = None, source_id: int | None = None) -> int  # amount>0, writes -amount
class InsufficientPoints(Exception): ...
```

- `spend_points` атомарна: SELECT points → проверка → UPDATE users.points += -amount + INSERT ledger.
  При `amount > points` — `InsufficientPoints`, ничего не пишется.
- Для списания за создание роли B вызывает:
  `await spend_points(user_id, ROLE_CREATE_COST, reason="role_create", source_type="role", source_id=role_row_id)`
  (source_id опционален, но с ним списание за конкретную роль идемпотентно).
- `ROLE_CREATE_COST` живёт в `config.py`.

## 5. Что не меняется

- `voice_sessions`, `message_counters`, `users.total_messages`, `users.username`, `users.created_at` — без изменений.
- Таблица `custom_roles` (трек B) — вне зоны экономики.
