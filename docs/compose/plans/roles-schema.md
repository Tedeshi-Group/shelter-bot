# roles-schema.md — schema-дифф трека B (кастомные роли)

Для оркестратора: alembic-миграцию пишет оркестратор.
Head сейчас: `d1b2c3d4e5f6`.

## 1. Таблица `custom_roles` (новая)

Модель: `models/custom_role.py` → `CustomRole`, экспорт в `models/__init__.py`.

| Колонка | Тип | Constraints | Описание |
|---------|-----|-------------|----------|
| `id` | Integer | PK autoincrement | |
| `owner_discord_id` | BigInteger | FK `users.discord_id`, NOT NULL | владелец роли |
| `role_id` | BigInteger | UNIQUE, NOT NULL | Discord role id |
| `control_thread_id` | BigInteger | NOT NULL | тред в канале 1582353163300896860 |
| `name` | String(100) | NOT NULL | label роли |
| `color` | Integer | NOT NULL | 0xRRGGBB |
| `icon_asset` | String(255) | NULL | опционально (пока не пишем; можно URL/путь) |
| `created_at` | DateTime | NOT NULL, naive UTC | `datetime.now(timezone.utc).replace(tzinfo=None)` |

Индексы:
- `ix_custom_roles_owner_discord_id` ON `(owner_discord_id)`
- unique на `role_id` (достаточно `unique=True` на колонке)

FK: `owner_discord_id` → `users.discord_id` (как у `voice_sessions.user_discord_id`).

### Потребители таблицы

- **B (`cogs/roles.py`)**: create / update (name, color, role_id after edit) / delete; lookup по `control_thread_id`, count по `owner_discord_id`.
- **A (`scripts/new_year_import.py`)**: запись 4 импортированных ролей:

  | role_id | owner user_id |
  |---------|---------------|
  | 1556287404204367872 | 513449703833075732 |
  | 1545838605728223252 | 1014983304241479710 |
  | 1542172300994936862 | 513323242988109855 |
  | 1459622342346018936 | 260767666741051392 |

  A при импорте: get-or-create `User` для owner → `guild.create_thread` в канале 1582353163300896860 (name = имя роли) → `CustomRole(...)` insert → `member.add_roles`. Идемпотентность: skip если `role_id` уже есть в `custom_roles`.
  A использует ту же модель `CustomRole` из `models` (не дублирует DDL).

### Что B НЕ делает с этой таблицей

- Не пишет alembic revision.
- Не хранит иконку в БД (иконка живёт в Discord Role; `icon_asset` — optional nullable, можно не заполнять).

## 2. Таблица `point_transactions` (трек C, владеет C)

B **не создаёт** таблицу и **не пишет** raw SQL. Согласовано с C
(`economy-api-for-tracks.md`):

```python
from cogs.economy import get_balance, add_points, spend_points, InsufficientPoints

await spend_points(user_id, ROLE_CREATE_COST, reason="role_create",
                   source_type="role", source_id=None)
```

- `ROLE_CREATE_COST` живёт в `config.py` (=100 placeholder).
- B зовёт `spend_points` **до** `guild.create_role`; при HTTPException — `add_points(..., reason="role_create_refund")`.
- Нехватка → `InsufficientPoints` → ephemeral-ошибка, роль не создаётся.

### Что B НЕ делает

- Не создаёт `point_transactions` / не пишет миграцию C.
- Не модифицирует экономику/дейлики/баланс-команды.

## 3. `users`

Без изменений. Только get-or-create (как в `voice_channels.py`).

## 4. Согласования

| С кем | Предмет | Статус |
|-------|---------|--------|
| A | структура `custom_roles`, импорт 4 ролей | согласовано; A пишет INSERT (owner_discord_id, role_id, control_thread_id, name, color, icon_asset, created_at) |
| C | `spend_points`/`get_balance`/`add_points`, `ROLE_CREATE_COST` в `config.py`, reason=`role_create` | согласовано (`economy-api-for-tracks.md`); B использует API |

## 5. Код-артефакты B

- `models/custom_role.py` — ORM
- `cogs/roles.py` — вся логика UI + lifecycle
- `bot.py` — добавить `"cogs.roles"` в `load_extension` loop `setup_hook` (B подготовит правку)
