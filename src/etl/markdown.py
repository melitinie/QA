"""Преобразование HTML-страниц в Markdown для экспорта ветки карты сайта."""
from __future__ import annotations

import re

from bs4 import BeautifulSoup, Comment, NavigableString

_H1 = {"h1", "h2", "h3", "h4", "h5", "h6"}
_LIST = {"ul", "ol"}
_BLOCK = {
    "p", "div", "section", "article", "main", "figure", "figcaption",
    "address", "details", "summary",
}
_SKIP = {
    "script", "style", "noscript", "link", "meta", "svg", "canvas",
    "form", "iframe", "button", "select", "input", "textarea",
}
_INLINE_ONLY = {
    "a", "b", "strong", "i", "em", "span", "u", "s", "small", "strike",
    "del", "sub", "sup", "mark", "abbr", "code", "q", "label", "time",
    "cite", "dfn", "kbd", "var", "samp", "wbr",
}


def _single_inline(el) -> str:
    """Markdown для одного элемента, вложенного в абзац/заголовок."""
    if isinstance(el, Comment):
        return ""
    if isinstance(el, NavigableString):
        return " ".join(str(el).split())
    name = (el.name or "").lower()
    if name in _SKIP:
        return ""
    if name == "br":
        return "  \n"
    if name == "img":
        alt = " ".join((el.get("alt") or "").split())
        src = el.get("src") or ""
        if src:
            return f"![{alt}]({src})" if alt else f"![]({src})"
        return alt
    if name == "a":
        href = (el.get("href") or "").strip()
        inner = "".join(_single_inline(c) for c in el.children).strip()
        if href and href.lower().startswith(("http://", "https://")):
            return f"[{inner or href}]({href})"
        return inner
    if name in {"strong", "b"}:
        return "**" + "".join(_single_inline(c) for c in el.children).strip() + "**"
    if name in {"em", "i"}:
        return "*" + "".join(_single_inline(c) for c in el.children).strip() + "*"
    if name in {"s", "strike", "del"}:
        return "~~" + "".join(_single_inline(c) for c in el.children).strip() + "~~"
    if name == "code":
        return "`" + "".join(_single_inline(c) for c in el.children).strip() + "`"
    if name in _INLINE_ONLY:
        return "".join(_single_inline(c) for c in el.children)
    # блоковый элемент внутри строки: рекурсивно берём его строковое содержимое
    return " ".join(_block_to_lines(el)).strip()


def render_inline(el) -> str:
    """Весь HTML-фрагмент как inline-Markdown (для заголовков, цитат, ячеек)."""
    return " ".join("".join(_single_inline(c) for c in el.children).split())


def _render_table(table) -> list[str]:
    rows = []
    for tr in table.find_all("tr"):
        cells = tr.find_all(["th", "td"])
        if not cells:
            continue
        row = [render_inline(c).replace("|", "\\|") for c in cells]
        if any(row):
            rows.append(row)
    if not rows:
        return []
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    lines = ["| " + " | ".join(rows[0]) + " |"]
    lines.append("|" + "|".join("---" for _ in range(width)) + "|")
    for row in rows[1:]:
        lines.append("| " + " | ".join(row) + " |")
    return lines


def _render_item(li, marker: str, indent: str, depth: int) -> list[str]:
    item_text: list[str] = []
    sub: list[str] = []
    para: list[str] = []

    def flush() -> None:
        text = " ".join(" ".join(para).split())
        if text:
            item_text.append(text)
        para.clear()

    for child in li.children:
        if isinstance(child, Comment):
            continue
        if isinstance(child, NavigableString):
            text = " ".join(str(child).split())
            if text:
                para.append(text)
            continue
        name = (child.name or "").lower()
        if name in _SKIP:
            continue
        if name in _LIST:
            flush()
            sub.extend(_render_list(child, depth + 1))
        elif name == "table":
            flush()
            sub.extend(_render_table(child))
        elif name in _BLOCK or name in _H1:
            flush()
            sub.extend(_block_to_lines(child))
        elif name == "br":
            para.append("  \n")
        elif name == "img":
            para.append(_single_inline(child))
        else:
            para.append(_single_inline(child))
    flush()

    lines = []
    wrapped = item_text[0] if item_text else ""
    lines.append(f"{indent}{marker}{wrapped}" if wrapped else f"{indent}{marker}")
    continuation = indent + " " * len(marker)
    for rest in item_text[1:]:
        lines.append(continuation + rest)
    lines.extend(sub)
    return lines


def _render_list(el, depth: int = 0) -> list[str]:
    ordered = (el.name or "").lower() == "ol"
    lines: list[str] = []
    counter = 1
    indent = "  " * depth
    for li in el.find_all("li", recursive=False):
        marker = f"{counter}. " if ordered else "- "
        counter += 1
        lines.extend(_render_item(li, marker, indent, depth))
    return lines


def _block_to_lines(el) -> list[str]:
    """Рекурсивный разбор блока в список строк Markdown."""
    lines: list[str] = []
    para: list[str] = []

    def flush() -> None:
        text = " ".join(" ".join(para).split())
        if text:
            lines.append(text)
        para.clear()

    def walk(node) -> None:
        for child in node.children:
            if isinstance(child, Comment):
                continue
            if isinstance(child, NavigableString):
                text = " ".join(str(child).split())
                if text:
                    para.append(text)
                continue
            name = (child.name or "").lower()
            if name in _SKIP:
                continue
            if name == "br":
                para.append("  \n")
            elif name in _H1:
                flush()
                text = render_inline(child)
                if text:
                    lines.append("#" * int(name[1]) + " " + text)
                    lines.append("")
            elif name in _LIST:
                flush()
                lines.extend(_render_list(child))
                lines.append("")
            elif name == "table":
                flush()
                lines.extend(_render_table(child))
                lines.append("")
            elif name == "blockquote":
                flush()
                inner = html_to_markdown(child)
                lines.extend(("> " + q if q else ">") for q in inner.splitlines())
                lines.append("")
            elif name == "pre":
                flush()
                code = child.get_text("\n").strip()
                if code:
                    lines.extend(["```", code, "```", ""])
            elif name == "hr":
                flush()
                lines.extend(["---", ""])
            elif name == "img":
                para.append(_single_inline(child))
            elif name in _BLOCK:
                flush()
                walk(child)
                flush()
            else:
                para.append(_single_inline(child))

    walk(el)
    flush()
    text = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", text).strip().splitlines()


def html_to_markdown(node) -> str:
    """Превратить узел DOM в Markdown (заголовки, списки, таблицы, ссылки)."""
    if node is None:
        return ""
    if not isinstance(node, (BeautifulSoup, type(node))):
        return str(node)
    return "\n".join(_block_to_lines(node)).strip()