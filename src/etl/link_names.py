"""Резолвер осмысленных имён для «пустых» ссылок вида [ЗДЕСЬ](url).

Подмена используется для подготовки Markdown-датасета: вместо
бессодержательных якорей («ЗДЕСЬ», «далее», «подробнее») подставляется
отображаемое имя цели (заголовок страницы или имя документа) и — для
скачанных файлов — указывается локальный путь.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import unquote, urlparse

from .crawler import normalize_url
from .download_cli import _FILE_EXTS

_GENERIC_ANCHORS = {
    "здесь", "тут", "далее", "далее...", "подробнее", "подробнее здесь",
    "скачать", "смотреть", "посмотреть", "загрузить", "перейти", "читать",
    "читать далее", "по ссылке", "ссылке", "информация", "подробной информации",
    "полная информация", "подробная информация",
}

# Отображаемые имена для типовых файлов (по имени файла из URL).
_FILE_DISPLAY = [
    (re.compile(r"(?i)^pravila_priema"), "Правила приёма в СПбПУ"),
    (re.compile(r"(?i)^pamyatka_abiturient"), "Памятка абитуриента"),
    (re.compile(r"(?i)^health-insurance"), "Договор медицинского страхования (2022)"),
    (re.compile(r"(?i)^medical_insurance"), "Договор медицинского страхования"),
    (re.compile(r"(?i)^dactilascopia|dactalaskopia"), "Дактилоскопическая регистрация"),
    (re.compile(r"(?i)^number_places_bachelor"), "Число мест (бакалавриат/специалитет)"),
    (re.compile(r"(?i)^postgrad_1year_prices"), "Стоимость обучения (аспирантура, 1 год)"),
    (re.compile(r"(?i)^entry_rules"), "Правила въезда в РФ"),
    (re.compile(r"(?i)^how-get-us"), "Как добраться до СПбПУ"),
    (re.compile(r"(?i)^registraziya"), "Регистрация иностранных граждан"),
    (re.compile(r"(?i)^residence-rules"), "Правила проживания"),
    (re.compile(r"(?i)^ruid"), "Инструкция по приложению RUid"),
    (re.compile(r"(?i)^arrival-notification|^sample-fill-notification"), "Образец уведомления о прибытии"),
    (re.compile(r"(?i)^visa-application"), "Анкета на визу"),
    (re.compile(r"(?i)^application-(?:departure|for_restoration|departure-reception)"), "Заявление (СПбПУ)"),
    (re.compile(r"(?i)^personal_data_policy|^personal_cookie|^approval_pd"), "Политика обработки персональных данных"),
    (re.compile(r"(?i)^expert-opinion"), "Экспертное заключение"),
    (re.compile(r"(?i)^инструкция по заполнению"), "Инструкция по заполнению Личного кабинета абитуриента"),
]


# Отображаемые имена для известных страниц (match по подстроке href).
# Используются, когда страница не входит в датасет, но цель должна быть названа.
_PAGE_DISPLAY = [
    ("edudoc.spbstu.ru/priznanie-inostrannykh-dokumentov/legalizatsiya", "Проверка необходимости легализации документов"),
    ("summerschool.spbstu.ru/dashboard/student/login", "Вход в систему онлайн-приёма летней школы"),
    ("youtube.com/watch", "Видеоинструкция (YouTube)"),
    ("gosuslugi.ru/help/faq/ruID_app", "FAQ: приложение RUid (Госуслуги)"),
    ("library.spbstu.ru/ru/librarymap", "Карта библиотеки СПбПУ"),
    ("podorozhnik.spb.ru", "Транспортная карта «Подорожник»"),
    ("metro.spb.ru/ticket", "Тарифы метрополитена Санкт-Петербурга"),
    ("numbeo.com/cost-of-living", "Стоимость жизни: сравнение городов (Numbeo)"),
]


def clean_anchor(text: str) -> str:
    """Привести текст якоря к «чистому» виду для проверки на пустоту."""
    stripped = re.sub(r"[*_`~\[\]#>|]", "", text or "")
    return re.sub(r"[\s.,;:!?…]+", " ", stripped).strip().lower()


def is_generic_anchor(text: str) -> bool:
    """Якорь не несёт смысла (ЗДЕСЬ/далее/пусто) или это просто URL."""
    raw = (text or "").strip()
    if not raw:
        return True
    if raw.startswith(("http://", "https://")):
        return True
    cleaned = clean_anchor(raw)
    if not cleaned:
        return True
    return cleaned in _GENERIC_ANCHORS


def url_basename(href: str) -> str:
    return unquote(urlparse(href).path).rsplit("/", 1)[-1] or "file"


class LinkNameResolver:
    """Имя по ссылке: страницы -> заголовок, файлы -> отображаемое имя + локальный файл."""

    def __init__(self) -> None:
        self.pages: dict[str, str] = {}
        self.files: dict[str, str] = {}
        self._downloads: dict[str, str] = {}  # lowercase basename -> actual name

    # ---- построение ---------------------------------------------------------

    @classmethod
    def build_from_corpus(
        cls,
        jsonl_path: Path,
        md_dir: Path,
        downloads_dir: Path,
    ) -> LinkNameResolver:
        resolver = cls()

        if md_dir.is_dir():
            for path in sorted(md_dir.glob("*.md")):
                url, title = _read_frontmatter(path)
                if url and title:
                    resolver.pages[normalize_url(url)] = title

        if jsonl_path.is_file():
            with jsonl_path.open(encoding="utf-8") as fh:
                for line in fh:
                    record = json.loads(line)
                    norm = normalize_url(record["url"])
                    title = record.get("title") or record.get("pdf_name") or ""
                    if record.get("source_type") == "pdf":
                        resolver.files[norm] = title
                    elif title:
                        resolver.pages.setdefault(norm, title)

        if downloads_dir.is_dir():
            for path in downloads_dir.iterdir():
                if path.is_file():
                    resolver._downloads[path.name.lower()] = path.name
        return resolver

    # ---- поиск --------------------------------------------------------------

    def local_name(self, href: str) -> str | None:
        return self._downloads.get(url_basename(href).lower())

    def resolve(self, anchor_text: str, href: str) -> str | None:
        """Осмысленный текст ссылки; None — оставить якорь как есть."""
        ext = Path(unquote(urlparse(href).path)).suffix.lower()
        if ext in _FILE_EXTS:
            return self._resolve_file(normalize_url(href), href)
        for marker, name in _PAGE_DISPLAY:
            if marker in href:
                return name
        return self.pages.get(normalize_url(href))

    def _resolve_file(self, norm: str, href: str) -> str | None:
        base = url_basename(href)
        for pattern, name in _FILE_DISPLAY:
            if pattern.match(base):
                local = self.local_name(href)
                if local:
                    return f"{name} (файл: {local})"
                return name
        return self.files.get(norm) or base


def _read_frontmatter(path: Path) -> tuple[str | None, str | None]:
    url: str | None = None
    title: str | None = None
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip() == "---" and not title:
            continue
        if line.startswith("url:"):
            url = line.split(":", 1)[1].strip()
        elif line.startswith("title:"):
            title = line.split(":", 1)[1].strip().strip('"')
        if line.strip() == "---" and title and url:
            break
    return url, title


_LINK_OPEN_RE = re.compile(r"\[(?P<text>[^\]\n]*?)\]\((?P<scheme>https?://)")


def _scan_url(text: str, start: int) -> tuple[str, int]:
    """Прочитать URL с поддержкой скобок; вернуть (url, pos_после_url)."""
    depth = 0
    i = start
    while i < len(text):
        ch = text[i]
        if ch in " \t\n":
            break
        if ch == "]":
            break
        if ch == "(":
            depth += 1
        elif ch == ")":
            if depth == 0:
                break
            depth -= 1
        i += 1
    return text[start:i], i


def iter_links(markdown_text: str):
    """Итерация inline-ссылок: (anchor, href)."""
    for m in _LINK_OPEN_RE.finditer(markdown_text):
        href = m.group("scheme") + _scan_url(markdown_text, m.end())[0]
        if "://" not in href:
            continue
        yield m.group("text"), href


def rewrite_links(markdown_text: str, resolver: LinkNameResolver) -> tuple[str, list[tuple[str, str]]]:
    """Заменить бессодержательные якоря на осмысленные имена.

    Возвращает (новый текст, список нераспознанных ссылок [(href, anchor)]).
    """
    unresolved: list[tuple[str, str]] = []
    out: list[str] = []
    pos = 0

    for m in _LINK_OPEN_RE.finditer(markdown_text):
        out.append(markdown_text[pos : m.start()])
        anchor = m.group("text")
        href = m.group("scheme") + _scan_url(markdown_text, m.end())[0]
        url_end = _scan_url(markdown_text, m.end())[1]

        full_end = url_end
        if url_end < len(markdown_text) and markdown_text[url_end] == ")":
            full_end = url_end + 1
            title_rest = re.match(r'\s+"[^"]*"\)', markdown_text[full_end:])
            if title_rest is None:
                title_rest = re.match(r"\s+'[^']*'\)", markdown_text[full_end:])
            if title_rest:
                full_end += title_rest.end()

        if "://" not in href:
            out.append(markdown_text[m.start() : full_end])
            pos = full_end
            continue

        if is_generic_anchor(anchor):
            name = resolver.resolve(anchor, href)
            if name:
                out.append(f"[{name}]({href})")
            else:
                unresolved.append((href, anchor))
                out.append(markdown_text[m.start() : full_end])
        else:
            out.append(markdown_text[m.start() : full_end])
        pos = full_end

    out.append(markdown_text[pos:])
    return "".join(out), unresolved