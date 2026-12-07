"""Замена бессодержательных якорей ([ЗДЕСЬ](url)) на осмысленные имена
во всех Markdown-файлах подготовленного датасета.

Пример:
  python -m src.etl.rename_links_cli --jsonl spbstu_rag.jsonl \
      --md-dir md_export --downloads-dir md_export/downloads
"""
from __future__ import annotations

import argparse
from pathlib import Path

from .link_names import LinkNameResolver, is_generic_anchor, iter_links, rewrite_links


def _generic_count(text: str) -> int:
    return sum(1 for anchor, _href in iter_links(text) if is_generic_anchor(anchor))


def main() -> None:
    parser = argparse.ArgumentParser(description="Замена пустых ссылок на имена")
    parser.add_argument("--md-dir", type=Path, default=Path("md_export"))
    parser.add_argument("--jsonl", type=Path, default=Path("spbstu_rag.jsonl"))
    parser.add_argument("--downloads-dir", type=Path, default=Path("md_export/downloads"))
    parser.add_argument("--unresolved-file", type=Path, default=Path("unresolved_links.txt"))
    args = parser.parse_args()

    resolver = LinkNameResolver.build_from_corpus(args.jsonl, args.md_dir, args.downloads_dir)
    print(f"Резолвер: страниц={len(resolver.pages)}, файлов={len(resolver.files)}, "
          f"локальных файлов={len(resolver._downloads)}")

    total_changed = 0
    all_unresolved: dict[str, list[tuple[str, str]]] = {}
    for path in sorted(args.md_dir.glob("*.md")):
        original = path.read_text(encoding="utf-8")
        new_text, unresolved = rewrite_links(original, resolver)
        generic = _generic_count(original)
        replaced = generic - len(unresolved)
        changed = new_text != original
        if changed:
            path.write_text(new_text, encoding="utf-8")
            total_changed += 1
        if unresolved:
            all_unresolved[path.name] = unresolved
        print(f"[{'R  ' if changed else '----'}] {path.name}: "
              f"пустых={generic}, заменено={replaced}, нераспознано={len(unresolved)}")

    if args.unresolved_file:
        if all_unresolved:
            with args.unresolved_file.open("w", encoding="utf-8") as fh:
                for name, items in all_unresolved.items():
                    for href, anchor in items:
                        fh.write(f"{name}\thref={href}\tanchor={anchor}\n")
            print(f"\nНераспознанные ссылки -> {args.unresolved_file} "
                  f"({sum(len(v) for v in all_unresolved.values())} шт.)")
        else:
            args.unresolved_file.unlink(missing_ok=True)
            print("\nНераспознанных ссылок нет.")
    print(f"Файлов изменено: {total_changed}")


if __name__ == "__main__":
    main()