# Трек A — New Year one-shot script (план)

Статус: план → согласование схемы → реализация.
Артефакт: `scripts/new_year_import.py` (one-shot, не ког).

## Артефакты

| Файл | Что |
|------|-----|
| `scripts/new_year_import.py` | one-shot: загрузка стикеров + импорт 4 кастомных ролей |
| `docs/compose/plans/stickers-schema.md` | schema-дифф (запись в `custom_roles`) |
| `scripts/new_year_import_state.json` | (опц.) состояние загруженных стикеров для идемпотентности |

Alembic-миграции **не создаём**. Модели не дублируем — используем существующие
(и `CustomRole` из трека B, когда модель появится; до тех пор raw INSERT по схеме
из `roles-schema.md`).

## 1. Стикеры

- ~4 стикера на гильдию, буст L3 → слотов хватает.
- Формат Discord sticker: 320×320, PNG/APNG/Lottie, ≤512KB.
- Источники: CLI-аргументы (список URL или локальных путей). Тестовый URL из брифа:
  `https://bf0039b77167056edad220df38564682.bckt.ru/shelter-pictures/test-sticker.png`
- Учёт загруженных — JSON рядом со скриптом (`scripts/new_year_import_state.json`),
  в БД не нужен (по брифу).
- Валидация: размер файла ≤512KB, имя/emoji name (Discord sticker name: 2–30 символов,
  `a-z0-9_`), лимит слотов гильдии (`guild.sticker_limit`).
- Идемпотентность: если sticker с таким именем уже есть на гильдии — skip.

### Discord API (discord.py)

```python
sticker_file = discord.File(io.BytesIO(data), filename="name.png")
await guild.create_sticker(name=..., description=..., emoji=..., file=sticker_file, reason=...)
```

Слоты: `len(guild.stickers)` vs `guild.sticker_limit` (L3 → 60, но проверяем факт).

## 2. Импорт 4 ролей в custom_roles

Пары role_id|user_id (владелец) из брифа:

| role_id | user_id |
|---------|---------|
| 1556287404204367872 | 513449703833075732 |
| 1545838605728223252 | 1014983304241479710 |
| 1542172300994936862 | 513323242988109855 |
| 1459622342346018936 | 260767666741051392 |

Для каждой пары (идемпотентно):

1. **Skip если `role_id` уже есть в `custom_roles`** (unique).
2. Get-or-create `User` для owner (как в `voice_channels.py`).
3. Получить Discord-роль по id (`guild.get_role`); если нет — skip с warning.
4. Выдать роль владельцу, если у него её нет (`member.add_roles`).
5. Создать персональный тред в канале **«своя-ролька»** `1582353163300896860`,
   имя треда = имя роли. Тип — public thread (в канале с кнопками; подойдёт
   `ChannelType.public_thread`, auto_archive 1440).
6. В тред: embed (описание роли, владелец, цвет) + **persistent кнопки**
   с `custom_id` из будущего `cogs/roles.py` трека B:
   - `role_control_delete` — Удалить роль
   - `role_control_edit` — Изменить роль
   - `role_control_give` — Выдать роль
   
   Кнопки persistent живут в cogе B (регистрация `bot.add_view` там).
   Скрипт только **шлёт сообщение с view**, чьи custom_id совпадают с B.
   View в скрипте — минимальный `discord.ui.View` с `timeout=None` и нужными
   `custom_id` (без callback-логики: обработчик будет в cogе B).
7. INSERT в `custom_roles`:
   `owner_discord_id`, `role_id`, `control_thread_id`, `name`, `color`,
   `icon_asset=NULL`, `created_at=now naive UTC`.
   
   Цвет/имя берём из Discord-роли (`role.color.value`, `role.name`).
8. Commit.

Списание баллов при импорте **не делаем** — это перенос существующих ролей,
а не создание новых (пересечение с C нет по деньгам).

### custom_id кнопок (согласовано с B)

| Кнопка | custom_id |
|--------|-----------|
| Удалить роль | `role_control_delete` |
| Изменить роль | `role_control_edit` |
| Выдать роль | `role_control_give` |

## 3. CLI / запуск

```
python scripts/new_year_import.py --dry-run
python scripts/new_year_import.py --stickers url1 url2 path3
python scripts/new_year_import.py            # всё: стикеры (по умолчанию тестовый URL) + роли
```

- Флаги: `--dry-run` (логировать действия, не писать в Discord/БД),
  `--skip-stickers`, `--skip-roles`, `--stickers ...` (список источников).
- `.env`: `DISCORD_TOKEN`, `GUILD_ID` (fallback `1307622842048839731`).
- Без токена в dry-run — работает, не падает (мок/логика: пропускает Discord-часть,
  пишет план действий в stdout).
- Без сети: dry-run не качает URL; реальный режим — `urllib`/`aiohttp` download,
  ошибки сети логируем и идём дальше (не падаем).
- Один процесс, `asyncio.run(main())`, `discord.py` Client без intents-излишеств
  (нужен `guilds` intent; `members` для add_roles — по возможности, иначе fetch).

## 4. Идемпотентность

- Стикеры: state JSON + сверка имён с `guild.stickers`.
- Роли: `SELECT custom_roles WHERE role_id = ?` → skip.
- Повторный запуск безопасен.

## 5. Согласования

| С кем | Предмет | Статус |
|-------|---------|--------|
| B (`general-2`) | `custom_roles` колонки, `custom_id` кнопок, тред | см. `stickers-schema.md` / `roles-schema.md` |
| C (`general-3`) | пересечение по `point_transactions` (импорт не списывает) | см. `stickers-schema.md` |

## 6. Ограничения

- Не трогаем `main`/`production`, не коммитим.
- Без playwright / тестовых фреймворков.
- Не создаём `alembic/versions/*`.
- Не ломаем существующий код бота.
- Стиль — как в `scripts/` и существующих модулях.

## 7. Оценка

| Шаг | Зависимости |
|-----|-------------|
| CLI + env + dry-run каркас | нет |
| Стикеры (download, validate, upload, state) | Discord API |
| Импорт ролей (thread, embed, view, DB) | `custom_roles` (схема B), канал 1582353163300896860 |
