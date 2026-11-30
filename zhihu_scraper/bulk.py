"""Archive ordered catalogs through the existing standalone archive workflow."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from .application import ArchiveReport
from .archive import ArchiveReceipt, LocalArchive
from .catalog import CatalogEntry, write_catalog
from .collection_source import CollectionSource, _JsonClient
from .http import AuthenticationError, RateLimitError, ZhihuHttpError
from .retry import RetryWaitError
from .settings import ArchiveSettings
from .urls import TargetKind, UnsupportedZhihuUrlError, ZhihuTarget, route_zhihu_url


@dataclass(frozen=True, slots=True)
class BulkFailure:
    source: str
    reason: str


@dataclass(frozen=True, slots=True)
class BulkArchiveReport:
    receipts: tuple[ArchiveReceipt, ...]
    saved: int
    reused: int
    failures: tuple[BulkFailure, ...]


class BulkArchive:
    def __init__(
        self,
        settings: ArchiveSettings,
        *,
        client: _JsonClient,
        archive: Callable[[str], ArchiveReport],
        storage: LocalArchive,
    ) -> None:
        self._settings = settings
        self._client = client
        self._archive = archive
        self._existing = storage.existing_documents()
        self._completed: dict[tuple[str, str], tuple[ArchiveReceipt | None, str]] = {}
        self._saved = 0
        self._reused = 0
        self._failures: list[BulkFailure] = []

    def run(self, urls: Iterable[str]) -> BulkArchiveReport:
        receipts: list[ArchiveReceipt] = []
        seen: set[tuple[str, str]] = set()
        for url in urls:
            try:
                target = route_zhihu_url(url)
                identity = (target.kind.value, target.content_id)
                if identity in seen:
                    continue
                seen.add(identity)
                if target.kind is not TargetKind.COLLECTION:
                    raise UnsupportedZhihuUrlError("多链接归档当前只接受收藏夹。")
                receipts.append(self._collection(target))
            except (AuthenticationError, RateLimitError, RetryWaitError):
                raise
            except Exception as error:
                self._failures.append(BulkFailure(url, _failure_reason(error)))
        return BulkArchiveReport(tuple(receipts), self._saved, self._reused, tuple(self._failures))

    def _collection(self, target: ZhihuTarget) -> ArchiveReceipt:
        source = CollectionSource(self._client)
        collection = source.fetch(target.content_id)
        entries: list[CatalogEntry] = []
        for item in source.iter_items(target.content_id, page_size=self._settings.page_size):
            receipt = None
            status = "暂不支持或条目不可用"
            if item.target is not None:
                receipt, status = self._save(item.target)
            entries.append(CatalogEntry(item.title, item.source_url, receipt, status))
        return write_catalog(
            self._settings,
            kind="collection",
            catalog_id=collection.id,
            title=collection.title,
            source_url=collection.source_url,
            entries=entries,
        )

    def _save(self, target: ZhihuTarget) -> tuple[ArchiveReceipt | None, str]:
        identity = (target.kind.value, target.content_id)
        if identity in self._completed:
            return self._completed[identity]
        if existing := self._existing.get(identity):
            self._reused += 1
            self._completed[identity] = (existing, "")
            return existing, ""
        try:
            receipt = self._archive(target.canonical_url).receipt
        except (AuthenticationError, RateLimitError, RetryWaitError):
            raise
        except Exception as error:
            reason = _failure_reason(error)
            self._failures.append(BulkFailure(target.canonical_url, reason))
            self._completed[identity] = (None, reason)
        else:
            self._saved += 1
            self._completed[identity] = (receipt, "")
        return self._completed[identity]


def _failure_reason(error: Exception) -> str:
    if isinstance(error, ZhihuHttpError):
        return f"知乎 HTTP {error.status_code}"
    if isinstance(error, UnsupportedZhihuUrlError):
        return str(error)
    return type(error).__name__
