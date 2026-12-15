# shelter-bot
Ботяра дискорда, который является хранителем нашего убежища

## Деплой на VPS

### Первоначальная настройка

1. Клонируйте репозиторий на VPS:
   ```bash
   git clone https://github.com/Tedeshi-Group/shelter-bot.git /opt/shelter-bot
   cd /opt/shelter-bot
   ```

2. Создайте виртуальное окружение и установите зависимости:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

3. Создайте файл `.env` с переменными:
   ```
   DISCORD_TOKEN=ваш_токен
   GUILD_ID=ваш_guild_id
   DATABASE_URL=sqlite:///shelter_bot.db

   # бекапы в S3
   DISCORD_BACKUP_WEBHOOK=https://discord.com/api/webhooks/...
   # опционально (дефолты в scripts/backup-db.sh):
   # DB_PATH=/opt/shelter-bot/shelter_bot.db
   # S3_PATH=s3backups:backups/db
   # RETENTION_DAYS=30
   ```

4. Установите systemd сервис:
   ```bash
   sudo cp systemd/shelter-bot.service /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable shelter-bot
   sudo systemctl start shelter-bot
   ```

### GitHub Secrets

Добавьте в Settings → Secrets → Actions:

| Secret | Описание |
|--------|----------|
| `VPS_HOST` | IP или домен VPS |
| `VPS_USER` | Пользователь SSH (например `bot`) |
| `VPS_SSH_KEY` | Приватный SSH ключ |
| `VPS_PATH` | Путь к проекту на VPS (например `/opt/shelter-bot`) |

## Бекапы базы в S3

Снапшот SQLite (`sqlite3 .backup`) → gzip → загрузка в S3-совместимый бакет через `rclone`.
Статус каждого прогона приходит в Discord webhook.

### Разовая настройка на VPS

1. Пакеты: `sudo apt install sqlite3` (или аналог) и [rclone](https://rclone.org/install/).
2. Конфиг rclone (`/home/bot/.config/rclone/rclone.conf`, владелец `bot`, права `600`):

   ```
   [s3backups]
   type = s3
   provider = Other
   endpoint = https://s3.buckets.ru/
   access_key_id = user-...
   secret_access_key = ...
   region = ru-1
   ```

   Проверка: `rclone lsd s3backups:backups` (бакет `backups`, префикс объектов `db/`).

3. В `/opt/shelter-bot/.env` добавить `DISCORD_BACKUP_WEBHOOK=...` (и при необходимости `DB_PATH`, `S3_PATH`, `RETENTION_DAYS`).
4. Права: `chmod +x /opt/shelter-bot/scripts/*.sh`, скрипты и `.env` читает пользователь `bot`.
5. systemd:

   ```bash
   sudo cp systemd/shelter-bot-backup.service systemd/shelter-bot-backup.timer /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now shelter-bot-backup.timer
   ```

6. Первый прогон вручную:

   ```bash
   sudo -u bot -H bash -c 'set -a; source /opt/shelter-bot/.env; set +a; /opt/shelter-bot/scripts/backup-db.sh'
   ```

   Затем проверить объект в бакете и сообщение в Discord.

### Политика

- Ежедневно в 04:15 (UTC сервера), `Persistent=true` — догон после ребута.
- На S3 хранятся последние `RETENTION_DAYS` (по умолчанию 30) объектов `shelter_bot-YYYY-mm-dd_HHMMSS.db.gz`.
- Шифрование не используется — доступ к S3-ключам = доступ к дампам.

### Восстановление

```bash
# список свежих копий
/opt/shelter-bot/scripts/restore-db.sh

# последняя копия (бот останавливается, текущий db уходит в *.before-restore-*)
sudo -u bot -H bash -c 'set -a; source /opt/shelter-bot/.env; set +a; /opt/shelter-bot/scripts/restore-db.sh latest'

# конкретный объект
sudo -u bot -H bash -c 'set -a; source /opt/shelter-bot/.env; set +a; /opt/shelter-bot/scripts/restore-db.sh shelter_bot-2026-02-12_041500.db.gz'
```

Раз в месяц прогоняйте restore вручную хотя бы на список/скачивание — бекап без проверки восстановления не считается бекапом.

### Секреты

S3 access/secret key и `DISCORD_BACKUP_WEBHOOK` живут только в `.env` / `rclone.conf` на VPS. В git их не коммитить.
