# Новогоднее обновление shelter-bot — общий бриф

Статус: для субагентов. Продуктовые решения зафиксированы заказчиком.
Архитектура кодовой базы — см. explore-отчёт ниже (сжато).

## Стек и паттерны (не менять)

- discord.py ≥ 2.3, SQLAlchemy 2.0 async (`AsyncSessionLocal`), Alembic, SQLite.
- Коги в `cogs/`, модели в `models/` + экспорт в `models/__init__.py`.
- Миграции **не пишут субагенты** — только я (оркестратор) в финале. Субагенты описывают нужные таблицы/колонки в `docs/compose/plans/<track>-schema.md`.
- Head миграции сейчас: `d1b2c3d4e5f6`. Время naive UTC: `datetime.now(timezone.utc).replace(tzinfo=None)`.
- Persistent UI: фиксированные `custom_id` + `bot.add_view(...)` в `__init__` кога (эталон — `DeafView` в `cogs/voice_channels.py`).
- Get-or-create `User` — уже есть в `voice_channels.py`.
- Код-стайл: как в существующих когах, без лишних абстракций.

## Продуктовые решения (от заказчика)

### 1. Стикеры + импорт (one-shot скрипт, не ког)

- ~4 стикера, буст L3, слотов хватает. Команда в боте **не нужна**.
- Скрипт (например `scripts/new_year_import.py`) должен:
  1. Залить ~4 стикера на гильдию (тестовый файл: `https://bf0039b77167056edad220df38564682.bckt.ru/shelter-pictures/test-sticker.png`, формат Discord sticker: 320×320, PNG/APNG/Lottie, ≤512KB).
  2. Импортировать существующие роли в систему кастомных ролей: создать персональные треды управления, выдать владельцу, записать в БД.
  
  | role_id | user_id (владелец) |
  |---------|-------------------|
  | 1556287404204367872 | 513449703833075732 |
  | 1545838605728223252 | 1014983304241479710 |
  | 1542172300994936862 | 513323242988109855 |
  | 1459622342346018936 | 260767666741051392 |

- Скрипт идемпотентен, читает `.env` (`DISCORD_TOKEN`, `GUILD_ID`), можно dry-run.
- Тестовая картинка — временная; реальные файлы стикеров/иконок позже подставит заказчик. Скрипт принимает список источников (URL или локальный путь).

### 2. Кастомные роли

- Persistent embed с баннером `https://bf0039b77167056edad220df38564682.bckt.ru/shelter-pictures/create-role.jpg` + кнопка **«Создать роль»**.
- Клик → **Modal**: `label` (название), `color` (hex, например `#FF00AA`), **`ui.FileUpload`** (иконка) — discord.py **≥ 2.7**, `FileUpload.values` → `List[Attachment]`.
  1. Modal (label + color + file upload, required).
  2. `on_submit`: валидация (hex, размеры 256×256, ≤256KB, MIME PNG/JPG/WebP/GIF) → создание роли.
  3. При ошибке валидации — сохранить черновик (label/color) in-memory, показать ошибку.
- В `requirements.txt` поднять `discord.py>=2.7.0`.
- Неудачные попытки (валидация имени/цвета/иконки) — **in-memory** кэш черновика `drafts[user_id] = {label, color, ...}`, при следующем открытии Modal подставляются как default. (Заказчик выбрал RAM; рестарт теряет черновики — accepted.)
- Успешно: `guild.create_role(name=label, color=..., icon=bytes)` → `member.add_roles` → персональный **тред** в канале **«своя-ролька»** `1582353163300896860`, имя треда = label роли.
- В треде embed + persistent кнопки: **Удалить роль** / **Изменить роль** / **Выдать роль**.
  - Удалить: удалить Discord-роль + закрыть/удалить тред + запись в БД.
  - Изменить: Modal (label/color) + смена иконки тем же flow с вложением.
  - Выдать: модалка или select — указать участника (или «кому» через упоминание/ID) — владелец может выдать другим; снять роль может владелец или при delete.
- **Лимит 5 ролей** на юзера.
- Цена создания — константа `ROLE_CREATE_COST` (пока placeholder, магазин позже). Если не хватает баллов — ошибка на кнопке/после модалки.
- Boost L3 → иконки ролей доступны.

### 3. Экономика (баллы, дейлики, лидерборд)

- Баллы за активность:
  - **Войс:** начислять по `VoiceSession.duration_seconds` (учесть **два** места закрытия сессий: `on_voice_state_update` и `refresh_sessions` в `bot.py`). Курс (константы в config/`economy` cog): например `POINTS_PER_VOICE_MINUTE`.
  - **Сообщения:** опционально `POINTS_PER_MESSAGE` (есть `MessageCounter`).
- `/balance` — ephemeral embed с балансом.
- **Дейлик = лотерея:** нужно **выполнить два события** (не одно), чтобы получить дневной бонус.
  - Каждому пользователю на сутки генерируются **2 случайных события** из пула (тип(ы) обновляются раз в сутки).
  - Пул событий (пример): «Зашёл в войс», «Написал сообщение», «Провёл 10 минут в войсе», «Болтал в войсе 30 минут», …
  - Прогресс по событиям трекается в БД (чтобы пережить рестарт).
  - Когда оба выполнены → начислить `DAILY_REWARD` (константа) один раз в сутки.
  - Повторная выдача — только на следующий календарный день (UTC).
- **Лидерборд:** `/top` или `/leaderboard` — ephemeral/public embed, сортировка по баллам (или по голосовому времени — на выбор, лучше по баллам).
- Анти-AFK: **не нужен** (приватный сервер).
- Магазин **вне** этого обновления — только баланс и списание за создание роли.

## Схема БД (предложение оркестратора — субагенты согласуют/уточняют в `*-schema.md`)

Все discord id — `BigInteger`. FK на `users.discord_id`.

### custom_roles
| колонка | тип | |
|---------|-----|---|
| id | int PK | |
| owner_discord_id | BigInteger FK users.discord_id | |
| role_id | BigInteger unique | Discord role |
| control_thread_id | BigInteger | тред в канале 1582353163300896860 |
| name | String(100) | label |
| color | Integer | 0xRRGGBB |
| icon_asset | String nullable | optional, если хотим хранить |
| created_at | DateTime | |

Индекс: `(owner_discord_id)`.

### point_transactions (рекомендуется вместо сырой колонки)
| колонка | тип | |
|---------|-----|---|
| id | int PK | |
| user_discord_id | BigInteger FK | |
| amount | Integer | +/− |
| reason | String(64) | `voice`, `message`, `daily`, `role_create`, ... |
| created_at | DateTime | |

Баланс = `SUM(amount)` (можно денормализовать `users.points` при желании субагента экономики — обосновать).

### daily_challenges (или две таблицы)
| колонка | тип | |
|---------|-----|---|
| user_discord_id | BigInteger FK | PK составной с day или id |
| day | String(10)/Date | `2026-12-31` UTC |
| event_type_1 | String(64) | |
| event_type_2 | String(64) | |
| done_1 / done_2 | Boolean | |
| claimed | Boolean | |
| updated_at | DateTime | |

### stickers (опционально)
Учёт загруженных стикеров в скрипте можно держать в JSON рядом со скриптом, БД не обязательна.

## Субагенты (3 трека)

| # | Трек | Артефакты |
|---|------|-----------|
| A | Скрипт New Year (стикеры + импорт 4 ролей) | `scripts/new_year_import.py`, `docs/compose/plans/stickers-schema.md` (если нужна БД) |
| B | Кастомные роли | `cogs/roles.py` (+ maybe `cogs/role_panel.py`), модели, `docs/compose/plans/roles-schema.md` |
| C | Экономика | `cogs/economy.py`, модели, `docs/compose/plans/economy-schema.md` |

### Порядок работы субагентов
1. Каждый пишет **план** в `docs/compose/plans/<track>-plan.md` (что делает, какие таблицы, какие пересечения с другими треками).
2. Согласовывают схему между собой через `actor send` (пересечения: `point_transactions`, `custom_roles` ↔ cost, `users`).
3. После согласования реализуют код. **Не создают файлы alembic/versions/**.
4. Фиксируют итоговый schema-дифф в `*-schema.md` для оркестратора.

### Жёсткие ограничения
- Не трогать `main` / `production`. Коммиты — отдельные ветки по issue (workflow заказчика активируется отдельно).
- Без playwright / тестовых фреймворков.
- Не ломать существующий voice tracking.
- `RegionView` как anti-pattern (не persistent); все новые View — persistent с `custom_id`.
- Оркестратор делает `alembic revision` + регистрацию когов в `bot.py` в финале (субагенты могут подготовить `bot.py` правку load_extension).

## ID / константы

- Guild: `1307622842048839731` (env `GUILD_ID`)
- Канал «своя-ролька»: `1582353163300896860`
- Категория войсов: `1517577490368041200`
- Лог-канал: `1517446069192102003`
- Баннер create-role: `https://bf0039b77167056edad220df38564682.bckt.ru/shelter-pictures/create-role.jpg`
- Тестовый стикер: `https://bf0039b77167056edad220df38564682.bckt.ru/shelter-pictures/test-sticker.png`
