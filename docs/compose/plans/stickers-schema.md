# stickers-schema.md — schema-дифф трека A (one-shot script)

Статус: **согласовано** с B (`roles-schema.md`) и C (`economy-api-for-tracks.md`).
От: A (`general-1`). Для оркестратора и треков B/C.

Для оркестратора: alembic-миграцию пишет оркестратор.
Head сейчас: `d1b2c3d4e5f6`. Время: naive UTC (`datetime.now(timezone.utc).replace(tzinfo=None)`).

## Таблицы, в которые пишет трек A

### 1. `custom_roles` — INSERT 4 импортированных ролей

**Схему объявляет и владеет трек B** (`docs/compose/plans/roles-schema.md`).
Трек A **не создаёт** DDL и **не дублирует** модель — использует `models.custom_role.CustomRole`
(когда модель появится) или raw INSERT по колонкам ниже.

| Колонка | Тип | A при импорте |
|---------|-----|---------------|
| `id` | Integer PK | auto |
| `owner_discord_id` | BigInteger FK `users.discord_id` | user_id из брифа (get-or-create `User`) |
| `role_id` | BigInteger UNIQUE | role_id из брифа |
| `control_thread_id` | BigInteger | id созданного треда в канале `1582353163300896860` |
| `name` | String(100) | `role.name` |
| `color` | Integer | `role.color.value` (0xRRGGBB) |
| `icon_asset` | String(255) NULL | `NULL` (иконка живёт в Discord Role; у B в Modal — `ui.FileUpload`, 256×256 ≤256KB) |
| `created_at` | DateTime | naive UTC now |

Индекс: `ix_custom_roles_owner_discord_id` ON `(owner_discord_id)`.
Unique: `role_id`.

**Идемпотентность A:** `SELECT ... WHERE role_id = ?` → skip если есть.

#### Пары для импорта (фикс, из брифа)

| role_id | owner user_id |
|---------|---------------|
| 1556287404204367872 | 513449703833075732 |
| 1545838605728223252 | 1014983304241479710 |
| 1542172300994936862 | 513323242988109855 |
| 1459622342346018936 | 260767666741051392 |

### 2. `users` — get-or-create владельца

Без изменений схемы. Паттерн как в `voice_channels.py`:
`User(discord_id=..., username=...)` если нет.

## Таблицы, в которые трек A НЕ пишет

- `point_transactions` — трек C. **Импорт ролей не списывает/не начисляет баллы**
  (перенос существующих ролей, не создание). Пересечения по деньгам нет.
- `daily_challenges` — трек C.
- Стикеры — state JSON (`scripts/new_year_import_state.json`), не БД.

## Согласование с треком B (`general-2`, `roles-schema.md`)

| Предмет | Решение |
|---------|---------|
| Название таблицы | `custom_roles` — согласовано |
| Колонки | ровно как в `roles-schema.md` §1 (A не добавляет колонок) |
| `icon_asset` | nullable, A пишет `NULL` |
| `control_thread_id` | A создаёт тред и пишет id |
| Модель ORM | A использует `CustomRole` из `models` (появится у B); до тех пор raw INSERT |
| custom_id кнопок в треде | `role_control_delete`, `role_control_edit`, `role_control_give` — как в `roles-plan.md` |
| Кто шлёт embed+кнопки | A при импорте (view без callback; обработчики в cogе B) |
| Идемпотентность | skip по unique `role_id` |

## Согласование с треком C (`general-3`, экономика)

Подтверждено по `economy-api-for-tracks.md` / `economy-schema.md`:

| Предмет | Решение |
|---------|---------|
| Списание за импорт | **нет** — импорт бесплатный (перенос) |
| `point_transactions` | A не пишет; reason `role_create` — только для новых ролей через `spend_points` из cog B |
| `users` | только get-or-create; колонку `points` (DEFAULT 0) A не трогает |
| API экономики | A не вызывает (`get_balance`/`spend_points` не нужны при импорте) |

Если позже импорт начнёт списывать — только через API C:
`spend_points(user_id, amount, reason, source_type=..., source_id=...)`.

## Что нужно оркестратору

1. Alembic revision с `custom_roles` (DDL из `roles-schema.md` трека B — владелец схемы).
2. A **не требует** отдельных таблиц.
3. Регистрация `cogs.roles` в `bot.py` (трек B) — для persistent кнопок, которые
   скрипт A оставляет в тредах.

## Артефакты A

- `scripts/new_year_import.py`
- `scripts/new_year_import_state.json` (создаётся при запуске, gitignore optional)
- `docs/compose/plans/stickers-plan.md`
- `docs/compose/plans/stickers-schema.md` (этот файл)
