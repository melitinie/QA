# Пайплайн подготовки данных

Документ описывает, как из сайта СПбПУ и приложенных к нему файлов получается
корпус для RAG. В финальном индексе `university_rag_e5` хранятся 3 386 фрагментов из 149 документов СПбПУ. Отдельная база `QA_SPBPU` содержит сведения о 304 образовательных программах и используется для SQL-запросов.

## Источники

1. **Страницы сайта** [spbstu.ru](https://www.spbstu.ru/) — разделы «Поступление иностранных граждан»
   и «Международное сотрудничество» (с вложенными подразделами).
2. **Файлы со страниц** — PDF, DOC, DOCX, DOCM, XLS: правила приёма, формы,
   приказы, образцы документов.

## Схема

```
сайт spbstu.ru
   │  crawler
   ├──────────────► spbstu_rag.jsonl (HTML + PDF) + spbstu_pdf/
   │  export_cli
   ├──────────────► md_export/*.md, md_export/urls.txt
   │  download_cli
   ├──────────────► md_export/downloads/ (бинарные файлы)
   │  rename_links_cli + audit_cli
   ├──────────────► читаемые подписи ссылок + отчёт полноты
   │  files_cli --ocr
   ├──────────────► downloads_corpus.jsonl (+ _new) + downloads_txt/
   │  jsonl_cli
   ├──────────────► chunks_base.json, chunks_new.json
   │  merge
   ├──────────────► chunks_all.json
   │  index_cli
   └──────────────► university_rag_e5.chunks (pgvector)
```

## Шаги

### 1. Обход сайта

```powershell
python -m src.etl.crawler --output spbstu_rag.jsonl --pdf-dir spbstu_pdf
```

[Краулер](src/etl/crawler.py) идёт по карте сайта (`--sitemap-url`, по умолчанию — карта СПбПУ),
удаляет меню/футер/навигацию, сохраняет текст страниц и PDF. На выходе —
JSONL с полями `url`, `title`, `raw_text`, `content_type`, `parent_url`;
PDF дополнительно складываются в `spbstu_pdf/`.

### 2. Экспорт страниц в Markdown

```powershell
python -m src.etl.export_cli md_export/urls.txt --out-dir md_export
```

[Скрипт экспорта](src/etl/export_cli.py) сохраняет каждую страницу как `md_export/<slug>.md` с front matter
(`title`, `url`). Markdown используется для человекочитаемой проверки и для
поиска ссылок на файлы. [Список адресов](md_export/urls.txt) · [Пример страницы](md_export/protsedura-postupleniya-dlya-inostrannykh-grazhdan.md)

### 3. Скачивание файлов

```powershell
python -m src.etl.download_cli md_export/urls.txt --out-dir md_export/downloads
```

[Загрузчик](src/etl/download_cli.py) собирает со страниц ссылки на файлы и скачивает вложения с проверкой
расширения и дедупликацией по имени. Уже существующие файлы пропускаются.

### 4. Читаемые подписи ссылок и аудит

```powershell
python -m src.etl.rename_links_cli --md-dir md_export `
    --jsonl spbstu_rag.jsonl --downloads-dir md_export/downloads

python -m src.etl.audit_cli --md-dir md_export `
    --jsonl spbstu_rag.jsonl --downloads-dir md_export/downloads
```

[rename_links_cli](src/etl/rename_links_cli.py) заменяет подписи вида «здесь»/«подробнее» на название
страницы или файла; нерешённые ссылки пишет в `unresolved_links.txt`.
[audit_cli](src/etl/audit_cli.py) сверяет ссылки в Markdown с индексом и локальными файлами и
показывает категории:

- `F-OK` — файл скачан и проиндексирован;
- `F-NO-INDEX` — скачан, но отсутствует в корпусе;
- `F-NO-LOCAL` — есть в корпусе, но локально не скачан;
- `F-MISSING` — ссылка есть, файла нет;
- `P-MISSING` — страница сайта не попала в индекс.

### 5. Конвертация файлов в текст

```powershell
python -m src.etl.files_cli `
    --downloads-dir md_export/downloads `
    --md-dir md_export `
    --corpus spbstu_rag.jsonl `
    --out downloads_corpus.jsonl `
    --txt-out md_export/downloads_txt `
    --ocr
```

- PDF — через PyMuPDF (`pypdf` как резерв);
- DOCX/DOCM — `python-docx`;
- DOC — через Word COM (нужен установленный Microsoft Word);
- XLS — `xlrd`;
- `--ocr` включает OCR для PDF без текстового слоя.

Дубликаты (по имени файла или хешу текста) не попадают в
`downloads_corpus_new.jsonl` — именно этот файл идёт в индекс, чтобы не
задваивать уже проиндексированные PDF из [spbstu_rag.jsonl](spbstu_rag.jsonl).

`--txt-out` создаёт читаемые `.txt`-копии всех документов — удобно для
проверки качества распознавания.

### OCR сканов

Используется встроенный OCR Windows (`Windows.Media.Ocr`, язык `ru`):

1. страница PDF рендерится через PyMuPDF при 300 dpi;
2. изображение проходит autocontrast (`Pillow`);
3. распознанный текст добавляется в запись корпуса.

`registraziya.pdf` — скан низкого качества: OCR-текст содержит ошибки, но
проиндексирован; чистые аналоги формы уже есть в корпусе
(`arrival-notification_01-01-2023.xls`, docm-образцы).

### 6. Чанкинг

```powershell
# страницы и PDF из краулера
python -m src.etl.jsonl_cli spbstu_rag.jsonl --output chunks_base.json

# новые скачанные файлы
python -m src.etl.jsonl_cli downloads_corpus_new.jsonl --output chunks_new.json
```

Параметры по умолчанию: `--chunk-size 500`, `--overlap 80` (символы).
Можно переопределить в команде или через `CHUNK_SIZE` / `CHUNK_OVERLAP`
в `.env`. [Образец настроек](.env.example)

### 7. Объединение и индексация

```powershell
python -c "import json,pathlib as p; a=json.loads(p.Path('chunks_base.json').read_text(encoding='utf-8')); b=json.loads(p.Path('chunks_new.json').read_text(encoding='utf-8')); p.Path('chunks_all.json').write_text(json.dumps(a+b, ensure_ascii=False, indent=2), encoding='utf-8')"

python -m src.vector_store.index_cli chunks_all.json --reset
```

`--reset` очищает таблицу `chunks` перед загрузкой. Без него новые чанки
добавляются к существующим (возможны дубликаты).

[Скрипт переиндексации](scripts/reindex_enriched.py) запускается командой `python scripts/reindex_enriched.py`:
она дополнительно очищает текст, канонизирует заголовки документов
([src/retrieval/titles.py](src/retrieval/titles.py)) и обогащает каждый чанк названием документа, чтобы
BM25 и dense-поиск видели контекст. Скрипт вызывает `store.clear()`, поэтому не
запускайте его параллельно с полным eval.

## Объёмы первоначальной выгрузки

Таблица описывает этап до последующих пополнений. В комплекте E5 от 7 декабря в базе 3 386 фрагментов. [Карточка актуального набора](docs/05_Dataset_card.md)

| Артефакт | Количество |
|---|---|
| [spbstu_rag.jsonl](spbstu_rag.jsonl) | 96 записей (35 HTML + 61 PDF) |
| [md_export/](md_export/) | 44 страницы |
| `md_export/downloads/` | 59 файлов (32 PDF, 14 DOC, 11 DOCX, 1 XLS, 1 DOCM) |
| `downloads_corpus.jsonl` | 59 записей |
| `downloads_corpus_new.jsonl` | 43 записи (без дубликатов) |
| `chunks_base.json` | 2600 чанков |
| `chunks_new.json` | 635 чанков |
| `chunks_all.json` | 3235 чанков, 139 уникальных URL |
| `university_rag.chunks` | 3235 записей |

## Проверка результата

После запуска сервиса доступны [веб-интерфейс](http://127.0.0.1:8002/) и [состояние базы](http://127.0.0.1:8002/health).

```powershell
# основной интерфейс (свой HTML/CSS/JS)
Invoke-WebRequest http://127.0.0.1:8002/ | Select-Object StatusCode

# число чанков и модель
Invoke-RestMethod http://127.0.0.1:8002/health | ConvertTo-Json

# поиск по векторной базе
python -m src.vector_store.search_cli

# сквозная проверка RAG-ответа
python -m src.llm.rag_cli
```

## Что не хранится в git

Согласно [.gitignore](.gitignore), в репозиторий не попадают тяжёлые и промежуточные
артефакты:

- `spbstu_pdf/` — скачанные PDF;
- `md_export/downloads/` — бинарные файлы;
- `chunks*.json`, `downloads_corpus*.jsonl` и логи.

Markdown-экспорт ([md_export/](md_export/)), [spbstu_rag.jsonl](spbstu_rag.jsonl) и [urls.txt](md_export/urls.txt)
остаются в репозитории как воспроизводимый источник.

> Для показа промежуточного результата тяжёлые бинарные файлы (`spbstu_pdf/`,
> `md_export/downloads/`, `md_export/downloads_txt/`), HTML-зеркало `spbstu_data/`
> и промежуточные `chunks_base.json` / `chunks_new.json` удалены с диска.
> `chunks_all.json` и `downloads_corpus.jsonl` оставлены. Всё удалённое
> восстанавливается командами из этого документа.

## Полная пересборка

```powershell
python -m src.etl.crawler --output spbstu_rag.jsonl --pdf-dir spbstu_pdf
python -m src.etl.export_cli md_export/urls.txt --out-dir md_export
python -m src.etl.download_cli md_export/urls.txt --out-dir md_export/downloads
python -m src.etl.rename_links_cli --md-dir md_export --jsonl spbstu_rag.jsonl --downloads-dir md_export/downloads
python -m src.etl.audit_cli --md-dir md_export --jsonl spbstu_rag.jsonl --downloads-dir md_export/downloads
python -m src.etl.files_cli --downloads-dir md_export/downloads --md-dir md_export --corpus spbstu_rag.jsonl --out downloads_corpus.jsonl --txt-out md_export/downloads_txt --ocr
python -m src.etl.jsonl_cli spbstu_rag.jsonl --output chunks_base.json
python -m src.etl.jsonl_cli downloads_corpus_new.jsonl --output chunks_new.json
python -c "import json,pathlib as p; a=json.loads(p.Path('chunks_base.json').read_text(encoding='utf-8')); b=json.loads(p.Path('chunks_new.json').read_text(encoding='utf-8')); p.Path('chunks_all.json').write_text(json.dumps(a+b, ensure_ascii=False, indent=2), encoding='utf-8')"
python -m src.vector_store.index_cli chunks_all.json --reset
```
