# Трек B — Система кастомных ролей (план)

Статус: план → согласование схемы → реализация.
Ветка: feature/custom-roles (не main/production).

## Артефакты

| Файл | Что |
|------|-----|
| `cogs/roles.py` | Cog: panel, modal, icon flow, role lifecycle, thread controls |
| `models/custom_role.py` | ORM-модель `CustomRole` |
| `models/__init__.py` | экспорт `CustomRole` |
| `bot.py` | `load_extension("cogs.roles")` в `setup_hook` |
| `docs/compose/plans/roles-schema.md` | schema-дифф для оркестратора |

Alembic-миграции **не создаём** — только описание в schema.md.

## UX-flow

### Создание

1. Persistent embed в канале «своя-ролька» (`1582353163300896860`) с баннером
   `https://bf0039b77167056edad220df38564682.bckt.ru/shelter-pictures/create-role.jpg`
   + кнопка **«Создать роль»** (`custom_id=role_panel_create`).
   Панель постится автоматически при `on_ready`, если бот ещё не находил своё сообщение
   с этим custom_id (идемпотентно).
2. Клик → Modal (`RoleCreateModal`): `label` (≤100), `color` (hex `#RRGGBB`/`RRGGBB`),
   **`ui.FileUpload`** (иконка, required=True, max_values=1) — discord.py ≥ 2.7.
3. `on_submit`: `upload.values` → `List[Attachment]` → `attachment.read()`.
   Валидация: hex, PNG/JPG/WebP/GIF, 256×256, ≤256KB → `guild.create_role(name, color, icon=bytes)`
   → `member.add_roles` → персональный тред в «своя-ролька», имя треда = label
   → embed + persistent `RoleControlView`.
4. При ошибке валидации — сохранить черновик (label/color) in-memory, показать ошибку.
   **Без `wait_for` message** (устаревший flow).

### Черновики (in-memory)

`drafts: dict[int, dict]` на cog (`user_id -> {label, color}`).
Любая неудачная валидация имени/цвета/иконки сохраняет черновик; при повторном
открытии Modal значения подставляются как `default`. RAM — сознательное решение
заказчика (рестарт теряет черновики).

### Управление в треде

Persistent `RoleControlView` (`custom_id` фиксированные, `timeout=None`, `bot.add_view`):
роль определяется по `interaction.channel_id` → `custom_roles.control_thread_id`.

| Кнопка | custom_id | Действие |
|--------|-----------|----------|
| Удалить роль | `role_control_delete` | delete Discord-role + закрыть тред + удалить запись БД |
| Изменить роль | `role_control_edit` | Modal (label/color + optional FileUpload), `role.edit(...)` |
| Выдать роль | `role_control_give` | Modal с упоминанием/ID участника → `member.add_roles` |

Все кнопки — только владелец роли (`owner_discord_id == interaction.user.id`).
Снять роль у другого — только при удалении (delete снимает со всех).

### Лимиты и стоимость

- **5 ролей** на юзера (count по `custom_roles.owner_discord_id`).
- `ROLE_CREATE_COST` из `config.py` (placeholder 100) — списание через API C:
  `spend_points(user_id, ROLE_CREATE_COST, reason="role_create", source_type="role")`.
  Нехватка (`InsufficientPoints`) → ephemeral-ошибка. Рефанд `add_points` при падении `create_role`.
- Изменение роли — бесплатно (в рамках текущего поведения; можно поменять позже).

## Схема БД (кратко; полная — roles-schema.md)

### custom_roles (создаёт оркестратор)

- `id` PK int
- `owner_discord_id` BigInteger FK `users.discord_id`
- `role_id` BigInteger unique — Discord role
- `control_thread_id` BigInteger — тред управления
- `name` String(100)
- `color` Integer (0xRRGGBB)
- `icon_asset` String nullable (не обязательно; иконка живёт в Discord)
- `created_at` DateTime naive UTC
- индекс `(owner_discord_id)`

### point_transactions (трек C)

B не создаёт таблицу. Вызывает API C: spend с reason `role_create`.
Нужны: `spend_points` / `get_balance` (см. roles-schema.md).

## Согласования

| С кем | О чём | Статус |
|-------|-------|--------|
| A (`general-1`) | структура `custom_roles` для импорта 4 ролей | см. roles-schema.md |
| C (`general-3`) | `ROLE_CREATE_COST`, `spend_points` / `point_transactions` | см. roles-schema.md |

## Паттерны (переиспользуем)

- `AsyncSessionLocal` как async context manager
- get-or-create `User` (как в `voice_channels.py`)
- Persistent view: `timeout=None` + fixed `custom_id` + `bot.add_view` в `__init__` кога
- naive UTC: `datetime.now(timezone.utc).replace(tzinfo=None)`
- Код-стайл существующих когов, без лишних абстракций

## Ограничения

- Не трогаем `main`/`production`
- Без playwright / тестовых фреймворков
- Не создаём `alembic/versions/*`
- Не ломаем voice tracking
- Не дублируем slash-команды из `bot.py`
