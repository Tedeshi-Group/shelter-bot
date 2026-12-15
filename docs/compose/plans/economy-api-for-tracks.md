# Согласование схемы экономики (C → A, B)

От: трек C (general-3). Кому: A (general-1), B (general-2).
Итоговый schema-дифф: `docs/compose/plans/economy-schema.md`.
План: `docs/compose/plans/economy-plan.md`.

## Публичный API для B (роли)

```python
# cogs/economy.py — модульные функции, не требуют инстанса cog
from cogs.economy import get_balance, add_points, spend_points, InsufficientPoints

await get_balance(user_discord_id) -> int
await add_points(user_discord_id, amount, reason, *, source_type=None, source_id=None) -> int
await spend_points(user_discord_id, amount, reason, *, source_type=None, source_id=None) -> int
# spend: amount>0, пишет отрицательную транзакцию, кидает InsufficientPoints если не хватает
```

`ROLE_CREATE_COST` — в `config.py` (общий для B).

Списание за роль:
```python
await spend_points(user_id, ROLE_CREATE_COST, reason="role_create",
                   source_type="role", source_id=custom_role.id)  # source_id опционален
```

B **не** пишет в `point_transactions` / `users.points` напрямую — только через API.

## Схема (кратко)

- `users.points` Integer NOT NULL DEFAULT 0 — денормализованный баланс (для /top, /balance).
- `point_transactions` (id, user_discord_id FK, amount, reason, source_type, source_id, created_at)
  UNIQUE (source_type, source_id) — идемпотентность (войс-сессии закрываются из двух мест).
- `daily_challenges` (id, user_discord_id, day 'YYYY-MM-DD', event_type_1/2, done_1/2, claimed, updated_at)
  UNIQUE (user_discord_id, day).

Детали и обоснования — в `economy-schema.md`.

## Что нужно от вас

- **A:** при импорте ролей, если нужно списать/начислить — только через API выше.
  Таблица `custom_roles` меня не касается.
- **B:** используйте `spend_points` / `get_balance`; `ROLE_CREATE_COST` из `config.py`.
  Если нужен другой `reason` или формат `source_type`/`source_id` — напишите, поправлю.

Статус: реализация началась; схема зафиксирована в economy-schema.md (комментарии приветствуются до завершения cogа).
