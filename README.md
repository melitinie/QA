# Справочный ассистент СПбПУ

Вопросно-ответный веб-чат для иностранных абитуриентов и студентов СПбПУ. Ассистент отвечает на вопросы о поступлении, образовательных программах, стоимости, визах и общежитиях по документам университета и базе программ.

## Как работает сервис

- **Веб-чат** — HTML, CSS и JavaScript. Запросы принимает FastAPI.
- **RAG** — модель `intfloat/multilingual-e5-large` кодирует вопрос. Поиск по векторам в PostgreSQL с pgvector дополняет лексический поиск BM25. Выдачи объединяются через RRF.
- **SQL** — сервис получает сведения из базы программ. Сгенерированные запросы проверяются и выполняются в транзакции только для чтения. Для типовых обзоров программ и стоимости используются фиксированные запросы.
- **Гибридный режим** — GigaChat-2-Max получает данные из обеих веток и формирует один ответ. GigaChat также участвует в выборе маршрута.

## Запуск локально

Понадобятся Python 3.11+, доступ к GigaChat API и PostgreSQL 18 с pgvector. Для локального запуска базы можно использовать Docker Desktop с Docker Compose.

### 1. Установить зависимости и настроить приложение

Откройте в терминале папку, где лежит `pyproject.toml`. Создайте виртуальное окружение и установите зависимости.

**Windows PowerShell**

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
Copy-Item .env.example .env
```

**macOS**

```bash
python3.11 -m venv .venv
.venv/bin/python -m pip install -e .
cp -n .env.example .env
```

В файл `.env` впишите ключ в `GIGACHAT_BASIC_AUTH` и задайте пароль в `POSTGRES_PASSWORD` и `SQL_PASSWORD`. Для новой локальной базы в Compose значения пароля в обоих полях должны совпадать. Команды ниже рассчитаны на пользователя `postgres` из шаблона.

### 2. Восстановить базы

Для запуска с данными отдельно нужны два дампа PostgreSQL. В `QA_SPBPU.dump` — каталог образовательных программ, в `university_rag_e5.dump` — готовый поисковый индекс E5. Положите файлы рядом с папкой проекта, на один уровень выше `pyproject.toml`.

При первом запуске контейнера:

```bash
docker compose up -d db
docker compose exec db pg_isready -h 127.0.0.1 -U postgres
```

После сообщения `accepting connections` восстановите базы:

```bash
docker compose cp ../QA_SPBPU.dump db:/tmp/QA_SPBPU.dump
docker compose cp ../university_rag_e5.dump db:/tmp/university_rag_e5.dump
docker compose exec db createdb -U postgres QA_SPBPU
docker compose exec db pg_restore -U postgres --no-owner --no-acl --exit-on-error -d QA_SPBPU /tmp/QA_SPBPU.dump
docker compose exec db pg_restore -U postgres --no-owner --no-acl --exit-on-error -d university_rag_e5 /tmp/university_rag_e5.dump
```

Compose создаёт пустую базу `university_rag_e5` автоматически. Если PostgreSQL уже установлен, можно восстановить дампы в две пустые базы с этими именами и указать параметры подключения в `.env`. Векторы E5 входят в дамп. Повторно индексировать документы не нужно.

### 3. Запустить чат

**Windows PowerShell**

```powershell
.\.venv\Scripts\python.exe -m uvicorn src.api.main:app --host 127.0.0.1 --port 8002
```

**macOS**

```bash
.venv/bin/python -m uvicorn src.api.main:app --host 127.0.0.1 --port 8002
```

При первом обращении загрузка весов E5 может занять несколько минут. Откройте [веб-чат](http://127.0.0.1:8002/), [Swagger](http://127.0.0.1:8002/docs) или [проверку состояния](http://127.0.0.1:8002/health). С переданным индексом `/health` показывает модель `intfloat/multilingual-e5-large` и 3 386 фрагментов.

## API

Основной запрос — `POST /chat` с JSON:

```json
{"question":"Какие документы нужны для поступления в бакалавриат?"}
```

- `question` — обязательная строка от 1 до 2 000 символов. `top_k` — необязательное число от 1 до 10 для поиска по документам.
- Ответ содержит `answer`, `route`, `reason`, `sources`, `no_context`, исходный `question` и диагностические поля `sql`, `sql_rows`, `sql_error`.
- Пустая строка и превышение длины дают HTTP 422. Ошибка генерации, возвращённая клиентом LLM, даёт HTTP 502.

В `university_rag_e5.chunks` хранится 3 386 текстовых фрагментов из 139 источников. В `QA_SPBPU.educational_programs` — 304 записи. Направления, группы и контакты находятся в связанных таблицах.

Сейчас каждый вопрос обрабатывается отдельно. История переписки отображается в интерфейсе, но в запрос на поиск не передаётся.
