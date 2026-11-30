"""Archive ordered catalogs through the existing standalone archive workflow."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Protocol

from .application import ArchiveReport
from .archive import ArchiveReceipt, LocalArchive, _atomic_write_text
from .archive_state import ArchiveRevision, ArchiveState
from .author_source import AuthorKind, AuthorSource
from .catalog import CatalogEntry, write_catalog
from .collection_source import CollectionSource
from .domain import ArchiveTarget
from .http import AuthenticationError, RateLimitError, ZhihuHttpError
from .normalize import _utc_datetime, normalize_column
from .render import _markdown_single_line
from .retry import RetryWaitError
from .settings import ArchiveSettings
from .source import ZhihuSource, _PayloadClient
from .urls import TargetKind, UnsupportedZhihuUrlError, ZhihuTarget, route_zhihu_url


@dataclass(frozen=True, slots=True)
class BulkFailure:
    source: str
    reason: str


@dataclass(frozen=True, slots=True)
class AuthorFilters:
    kind: AuthorKind = "all"
    since: date | None = None
    until: date | None = None
    limit: int | None = None


@dataclass(frozen=True, slots=True)
class BulkArchiveReport:
    receipts: tuple[ArchiveReceipt, ...]
    saved: int
    reused: int
    failures: tuple[BulkFailure, ...]
    progress_path: Path


class ArchiveRunner(Protocol):
    def __call__(
        self, raw_url: str, *, reuse: Callable[[ArchiveTarget], ArchiveReceipt | None] | None = None
    ) -> ArchiveReport: ...


class BulkArchive:
    def __init__(
        self,
        settings: ArchiveSettings,
        *,
        client: _PayloadClient,
        archive: ArchiveRunner,
        storage: LocalArchive,
        refresh: bool = False,
        author_filters: AuthorFilters | None = None,
    ) -> None:
        self._settings = settings
        self._client = client
        self._archive = archive
        self._existing = storage.existing_documents()
        self._state = ArchiveState(settings)
        self._refresh = refresh or settings.comments
        self._author_filters = author_filters or AuthorFilters()
        self._completed: dict[tuple[str, str], tuple[ArchiveReceipt | None, str]] = {}
        self._saved = 0
        self._reused = 0
        self._failures: list[BulkFailure] = []
        self._outcomes: dict[str, str] = {}

    def run(self, urls: Iterable[str]) -> BulkArchiveReport:
        receipts: list[ArchiveReceipt] = []
        seen: set[tuple[str, str]] = set()
        catalogs = {
            TargetKind.COLLECTION: self._collection,
            TargetKind.COLUMN: self._column,
            TargetKind.AUTHOR: self._author,
        }
        for url in urls:
            try:
                target = route_zhihu_url(url)
                identity = (target.kind.value, target.content_id)
                if identity in seen:
                    continue
                seen.add(identity)
                if writer := catalogs.get(target.kind):
                    receipts.append(writer(target))
                    self._outcomes[target.canonical_url] = "目录已保存"
                elif (receipt := self._save(target)[0]) is not None:
                    receipts.append(receipt)
            except (AuthenticationError, RateLimitError, RetryWaitError) as error:
                self._record_failure(url, error)
                self._finish(receipts, interrupted=True)
                raise
            except Exception as error:
                self._record_failure(url, error)
            except KeyboardInterrupt:
                self._finish(receipts, interrupted=True)
                raise
        return self._finish(receipts)

    def _finish(
        self, receipts: list[ArchiveReceipt], *, interrupted: bool = False
    ) -> BulkArchiveReport:
        self._state.save()
        path = self._settings.output_dir / "链接归档进度.md"
        status = "已中断" if interrupted else "已结束"
        lines = [
            "# 链接归档进度",
            "",
            f"{status}。已保存 {self._saved} 项，复用 {self._reused} 项，失败 {len(self._failures)} 项。",
            "",
        ]
        lines.extend(
            f"- {_markdown_single_line(source)}：{_markdown_single_line(result)}"
            for source, result in self._outcomes.items()
        )
        _atomic_write_text(path, "\n".join(lines) + "\n")
        return BulkArchiveReport(
            tuple(receipts), self._saved, self._reused, tuple(self._failures), path
        )

    def _record_failure(self, url: str, error: Exception) -> str:
        reason = _failure_reason(error)
        self._failures.append(BulkFailure(url, reason))
        self._outcomes[url] = f"失败 · {reason}"
        return reason

    def _collection(self, target: ZhihuTarget) -> ArchiveReceipt:
        source = CollectionSource(self._client)
        collection = source.fetch(target.content_id)
        entries: list[CatalogEntry] = []
        for item in source.iter_items(target.content_id, page_size=self._settings.page_size):
            entries.append(self._entry(item.title, item.source_url, item.target, item.updated_at))
        return write_catalog(
            self._settings,
            kind="collection",
            catalog_id=collection.id,
            title=collection.title,
            source_url=collection.source_url,
            entries=entries,
        )

    def _column(self, target: ZhihuTarget) -> ArchiveReceipt:
        source = ZhihuSource(self._client)
        column = normalize_column(
            source.fetch_column_payload(target), source_url=target.canonical_url
        )
        entries: list[CatalogEntry] = []
        for item in source.iter_column_article_payloads(target, page_size=self._settings.page_size):
            identifier = str(item.get("id", ""))
            if not identifier.isascii() or not identifier.isdigit():
                raise ValueError("专栏条目缺少有效的文章 ID。")
            article = route_zhihu_url(f"https://zhuanlan.zhihu.com/p/{identifier}")
            updated_at = _utc_datetime(item.get("updated") or item.get("updated_at"))
            title = str(item.get("title") or article.canonical_url)
            entries.append(self._entry(title, article.canonical_url, article, updated_at))
        return write_catalog(
            self._settings,
            kind="column",
            catalog_id=column.token,
            title=column.title,
            source_url=target.canonical_url,
            entries=entries,
        )

    def _author(self, target: ZhihuTarget) -> ArchiveReceipt:
        limits = self._author_filters
        author = AuthorSource(self._client).fetch_author(
            target.content_id,
            kind=limits.kind,
            since=limits.since,
            until=limits.until,
            limit=limits.limit,
            page_size=self._settings.page_size,
        )
        return write_catalog(
            self._settings,
            kind="author",
            catalog_id=author.token,
            title=author.title,
            source_url=author.source_url,
            entries=[
                self._entry(item.title, item.target.canonical_url, item.target, item.updated_at)
                for item in author.items
            ],
        )

    def _entry(
        self,
        title: str,
        source_url: str | None,
        target: ZhihuTarget | None,
        updated_at: datetime | None,
    ) -> CatalogEntry:
        if target is None:
            return CatalogEntry(title, source_url, status="暂不支持或条目不可用")
        receipt, status = self._save(target, updated_at=updated_at)
        return CatalogEntry(title, source_url, receipt, status)

    def _save(
        self, target: ZhihuTarget, *, updated_at: datetime | None = None
    ) -> tuple[ArchiveReceipt | None, str]:
        identity = (target.kind.value, target.content_id)
        if identity in self._completed:
            return self._completed[identity]
        key = ":".join(identity)
        existing = self._existing.get(identity)
        old_revision = self._state.get(key)
        if (
            not self._refresh
            and existing is not None
            and old_revision is not None
            and updated_at is not None
            and old_revision.options == self._state.options
            and old_revision.updated_at == updated_at.isoformat()
        ):
            self._reused += 1
            self._outcomes[target.canonical_url] = "已复用"
            self._completed[identity] = (existing, "")
            return existing, ""

        revision: ArchiveRevision | None = None

        def reuse(normalized: ArchiveTarget) -> ArchiveReceipt | None:
            timestamp = updated_at or getattr(normalized, "updated_at", None)
            revision_value = self._state.revision(normalized, timestamp)
            nonlocal revision
            revision = revision_value
            return existing if not self._refresh and revision_value == old_revision else None

        try:
            report = self._archive(
                target.canonical_url,
                reuse=reuse if target.kind is not TargetKind.QUESTION else None,
            )
        except (AuthenticationError, RateLimitError, RetryWaitError):
            raise
        except Exception as error:
            reason = self._record_failure(target.canonical_url, error)
            self._completed[identity] = (existing, reason)
        else:
            if report.receipt is existing:
                self._reused += 1
                self._outcomes[target.canonical_url] = "已复用"
            else:
                self._saved += 1
                self._outcomes[target.canonical_url] = "已保存"
            if (
                revision is not None
                and not report.media_failures
                and not report.embedded_video_warnings
            ):
                self._state.pending[key] = revision
            self._completed[identity] = (report.receipt, "")
        return self._completed[identity]


def _failure_reason(error: Exception) -> str:
    if isinstance(error, ZhihuHttpError):
        return f"知乎 HTTP {error.status_code}"
    if isinstance(error, UnsupportedZhihuUrlError):
        return str(error)
    return type(error).__name__
