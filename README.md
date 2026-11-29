# 🤖 Bot_YBT — Telegram-бот учёта УБТ-трафика

Бот для автоматизированной выдачи персональных инвайт-ссылок в целевой Telegram-канал, учёта вступлений, антифрод-фильтрации и расчёта KPI воркеров.

---

## 🚀 Быстрый старт (локально, SQLite)

### 1. Установка зависимостей

```bash
python -m venv .venv
source .venv/bin/activate        # Linux/Mac
# .venv\Scripts\activate.bat    # Windows CMD
# .venv\Scripts\Activate.ps1   # Windows PowerShell

pip install -r requirements.txt
```

### 2. Настройка `.env`

```bash
cp .env.example .env
# Открой .env и заполни:
# BOT_TOKEN — токен от @BotFather
# ADMIN_IDS — твой Telegram ID (узнать через @userinfobot)
# TARGET_CHANNEL_ID — ID канала (отрицательное число для групп/каналов)
```

> **Как узнать ID канала:** добавь бота в канал администратором, перешли любое сообщение из канала боту @JsonDumpBot.

### 3. Запуск

```bash
python main.py
```

---

## 🐳 Продакшен — Docker Compose (PostgreSQL)

```bash
cp .env.example .env
# Заполни .env (DATABASE_URL оставь пустым — docker-compose перекроет)

docker-compose up -d --build
```

Бот + PostgreSQL поднимаются автоматически. Таблицы создаются при первом старте.

---

## 📂 Структура проекта

```
Bot_YBT/
├── main.py                     # Точка входа
├── config.py                   # Pydantic-настройки из .env
├── requirements.txt
├── Dockerfile
├── docker-compose.yml
├── .env.example
│
├── database/
│   ├── base.py                 # SQLAlchemy engine + Base
│   ├── models.py               # ORM-модели (Admin, Worker, InviteLink, Subscriber, PayoutCheckpoint)
│   └── crud.py                 # Все запросы к БД
│
├── bot/
│   ├── handlers/
│   │   ├── admin_menu.py       # /start, главное меню
│   │   ├── create_link.py      # FSM: одиночное и пакетное создание ссылок
│   │   ├── stats.py            # Список ссылок + пагинация + карточка ссылки + CSV
│   │   ├── settings.py         # Настройки уведомлений + общая статистика KPI
│   │   ├── tracking.py         # Обработчик chat_member (вступления / отписки)
│   │   └── worker_cabinet.py   # Личный кабинет воркера
│   │
│   ├── keyboards/
│   │   ├── admin_kb.py         # Главное меню, кнопка «Отмена», настройки
│   │   ├── stats_kb.py         # Пагинация, карточка ссылки, подтверждение отзыва
│   │   └── create_link_kb.py   # Выбор режима создания
│   │
│   ├── middlewares/
│   │   ├── session.py          # DbSessionMiddleware — сессия БД в хендлерах
│   │   └── role.py             # RoleMiddleware — role: admin | worker | guest
│   │
│   └── services/
│       └── link_service.py     # Telegram API + бизнес-логика (FloodWait, антифрод, уведомления)
│
└── alembic/                    # Миграции БД
    ├── env.py
    └── versions/
```

---

## 🔑 Роли пользователей

| Роль | Как определяется | Доступ |
|------|-----------------|--------|
| `admin` | `ADMIN_IDS` в `.env` | Всё: создание ссылок, статистика, настройки |
| `worker` | Запись в таблице `workers` с совпадающим `telegram_id` | Только личный кабинет |
| `guest` | Всё остальное | Только сообщение «обратитесь к администратору» |

---

## ⚙️ Ключевые настройки `.env`

| Переменная | По умолчанию | Описание |
|------------|-------------|----------|
| `BOT_TOKEN` | — | Токен бота (обязательно) |
| `ADMIN_IDS` | — | Telegram ID администраторов через запятую |
| `TARGET_CHANNEL_ID` | — | ID целевого канала (обязательно) |
| `DATABASE_URL` | SQLite | URL базы данных |
| `MAX_SLOTS` | `100` | Максимум активных ссылок |
| `PAYOUT_THRESHOLD` | `10` | Порог выплаты (валидных подписчиков) |
| `DEBUG` | `False` | Подробные SQL-логи |

---

## 📋 Команды бота

| Команда | Роль | Описание |
|---------|------|----------|
| `/start` | Все | Главное меню (для админа) / кабинет (для воркера) |
| `/stats` | Admin | Список всех ссылок с пагинацией |

---

## 🛡️ Антифрод

- Пользователь, который уже заходил в канал по **любой** ссылке, помечается `is_unique_global = False` и **не засчитывается** в KPI воркера.
- Повторный апдейт от Telegram не создаёт дублирующую запись благодаря статусной проверке.
- Все `callback_data` хендлеры защищены `RoleMiddleware` по `ADMIN_IDS`.

---

## 🔔 Уведомления администратору

При каждом **валидном** вступлении:
```
🎉 Новое вступление!

🔗 worker_name: +1 (Всего активных: 7)
👤 @username · Имя Фамилия

Отключить уведомления можно в «⚙️ Настройки».
```

При достижении порога выплаты:
```
💰 Воркер worker_name достиг порога в 10 активных подписчиков!
```

---

## 📊 Экспорт CSV

В карточке любой ссылки → кнопка **📥 Экспорт CSV** — выгружает файл с BOM-маркером (корректно открывается в Excel без перекодирования).

---

## 🗄️ Миграции (Alembic)

```bash
# Создать первую миграцию
alembic revision --autogenerate -m "initial"

# Применить
alembic upgrade head
```

> На первом запуске `main.py` таблицы создаются автоматически через `Base.metadata.create_all` — миграции опциональны для продакшена.
