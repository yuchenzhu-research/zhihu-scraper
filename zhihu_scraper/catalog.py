"""Write local indexes that share the archive's existing content files."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from html import escape
from os.path import relpath
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from .archive import ArchiveReceipt, _atomic_write_text, _document_reference, _relative_href
from .filenames import safe_filename
from .pdf_export import PdfDocument, PdfExporter, export_pdfs
from .platform import RuntimePlatform
from .render import HtmlRenderer, _html_document, _html_link, _markdown_link, _markdown_single_line
from .settings import ArchiveSettings

_CATALOG_NAMES = {"collection": "收藏夹", "column": "专栏", "author": "作者"}


@dataclass(frozen=True, slots=True)
class CatalogEntry:
    title: str
    source_url: str | None
    receipt: ArchiveReceipt | None = None
    status: str = ""


def write_catalog(
    settings: ArchiveSettings,
    *,
    kind: Literal["collection", "column", "author"],
    catalog_id: str,
    title: str,
    source_url: str,
    entries: Sequence[CatalogEntry],
    pdf_exporter: PdfExporter = export_pdfs,
) -> ArchiveReceipt:
    """Write each enabled index in listing order, using links within the archive root."""
    if not _source_href(source_url):
        raise ValueError("目录须提供有效的原文链接。")
    root = settings.output_dir.resolve()
    namespace = root / _CATALOG_NAMES[kind]
    if namespace.is_symlink():
        raise ValueError("归档目录不能是符号链接。")
    namespace.mkdir(parents=True, exist_ok=True)
    runtime = RuntimePlatform.detect()
    budget = runtime.archive_name_budget(namespace, media_download=False)
    directory = _catalog_directory(namespace, title, catalog_id, source_url, budget)
    stem = directory / directory.name
    markdown_path = stem.with_name(f"{stem.name}.md") if settings.markdown else None
    html_path = stem.with_name(f"{stem.name}.html") if settings.html else None
    pdf_path = stem.with_name(f"{stem.name}.pdf") if settings.pdf else None
    for destination in (markdown_path, html_path, pdf_path):
        if destination is not None:
            runtime.validate_archive_path(destination, extra_units=5)

    if pdf_path is not None:
        pdf_html = _render_html(title, source_url, entries, root, directory, output="pdf")
        pdf_exporter((PdfDocument(pdf_path, pdf_html),), resource_root=root)
    if html_path is not None:
        for filename, content in HtmlRenderer.assets().items():
            _atomic_write_text(directory / "assets" / filename, content)
        _atomic_write_text(
            html_path, _render_html(title, source_url, entries, root, directory, output="html")
        )
    if markdown_path is not None:
        lines = [f"# {_markdown_single_line(title)}", ""]
        lines.append(f"> 知乎原文：{_markdown_link('知乎原文', source_url)}")
        lines.extend([f"> 共 {len(entries)} 项", ""])
        for index, entry in enumerate(entries, start=1):
            local = _entry_href(entry.receipt, "markdown", directory, root)
            source = _source_href(entry.source_url)
            label = _markdown_link(entry.title, local or source)
            if local and source:
                label += f" · {_markdown_link('知乎原文', source)}"
            if entry.status:
                label += f" · {_markdown_single_line(entry.status)}"
            lines.append(f"{index}. {label}")
        _atomic_write_text(markdown_path, "\n".join((*lines, "")))
    return ArchiveReceipt(directory, markdown_path, html_path, pdf_path=pdf_path)


def _catalog_directory(
    namespace: Path, title: str, catalog_id: str, source_url: str, budget: int | None
) -> Path:
    # Read the source link in previously exported documents to keep renamed catalogs in place.
    occupied: set[str] = set()
    for directory in sorted(namespace.iterdir()):
        occupied.add(directory.name.casefold())
        if not directory.is_dir() or directory.is_symlink():
            continue
        for suffix in ("md", "html", "pdf"):
            document = directory / f"{directory.name}.{suffix}"
            if document.is_file() and not document.is_symlink():
                reference = _document_reference(document)
                if reference is not None and reference[1] == source_url:
                    return directory
    name = safe_filename(title, max_utf16=budget)
    if name.casefold() in occupied:
        name = safe_filename(f"{title}--{catalog_id}", max_utf16=budget)
    counter = 2
    while name.casefold() in occupied:
        name = safe_filename(f"{title}--{catalog_id}-{counter}", max_utf16=budget)
        counter += 1
    return namespace / name


def _entry_href(
    receipt: ArchiveReceipt | None,
    output: Literal["markdown", "html", "pdf"],
    directory: Path,
    root: Path,
) -> str:
    if receipt is None:
        return ""
    path = getattr(receipt, f"{output}_path")
    if path is None:
        return ""
    resolved = Path(path).resolve()
    if not resolved.is_relative_to(root) or not resolved.is_file():
        return ""
    relative = Path(relpath(resolved, directory)).as_posix()
    return _relative_href(relative)


def _source_href(value: str | None) -> str:
    if value is None or any(ord(character) < 32 for character in value):
        return ""
    try:
        parsed = urlsplit(value)
    except ValueError:
        return ""
    return value if parsed.scheme in {"https", "http"} and parsed.hostname else ""


def _render_html(
    title: str,
    source_url: str,
    entries: Sequence[CatalogEntry],
    root: Path,
    directory: Path,
    *,
    output: Literal["html", "pdf"],
) -> str:
    rows: list[str] = []
    for entry in entries:
        local = _entry_href(entry.receipt, output, directory, root)
        source = _source_href(entry.source_url)
        label = _html_link(entry.title, local or source)
        if local and source:
            label += f" · {_html_link('知乎原文', source)}"
        if entry.status:
            label += f" · {escape(entry.status)}"
        rows.append(f"<li>{label}</li>")
    body = (
        f"<main><h1>{escape(title)}</h1>"
        f"<p>{_html_link('知乎原文', source_url)} · 共 {len(entries)} 项</p>"
        f"<ol>{''.join(rows)}</ol></main>"
    )
    return _html_document(title, body, stylesheet_href="assets/archive.css")
