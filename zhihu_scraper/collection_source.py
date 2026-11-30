"""Read collection metadata and ordered references from the Zhihu API."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from urllib.parse import quote, urlsplit

from .normalize import _field, _optional_int, _optional_text, _utc_datetime
from .source import InvalidZhihuPayloadError, _require_mapping, iter_payloads
from .urls import TargetKind, UnsupportedZhihuUrlError, ZhihuTarget, route_zhihu_url

_PUBLIC_HOSTS = {"zhihu.com", "www.zhihu.com", "zhuanlan.zhihu.com", "www.zhuanlan.zhihu.com"}


class _JsonClient(Protocol):
    def get_json(self, url_or_path: str) -> object: ...


@dataclass(frozen=True, slots=True)
class Collection:
    id: str
    title: str
    source_url: str
    description: str = ""
    total: int | None = None


@dataclass(frozen=True, slots=True)
class CollectionItem:
    title: str
    source_url: str | None
    target: ZhihuTarget | None
    updated_at: datetime | None = None


class CollectionSource:
    """Read the collections available to the configured Zhihu session."""

    def __init__(self, client: _JsonClient) -> None:
        self._client = client

    def fetch(self, collection_id: str) -> Collection:
        endpoint = _collection_endpoint(collection_id)
        payload = _require_mapping(self._client.get_json(endpoint), "收藏夹详情")
        if "collection" in payload:
            payload = _require_mapping(payload["collection"], "收藏夹详情")
        title = _optional_text(payload.get("title"))
        if not title:
            raise InvalidZhihuPayloadError("收藏夹详情缺少标题。")
        received_id = _optional_text(payload.get("id"))
        if received_id is not None and received_id != collection_id:
            raise InvalidZhihuPayloadError("收藏夹详情返回了不同的 ID。")
        return Collection(
            id=collection_id,
            title=title,
            description=_optional_text(payload.get("description")) or "",
            source_url=f"https://www.zhihu.com/collection/{collection_id}",
            total=_optional_int(_field(payload, "item_count", "items_count", "total_count")),
        )

    def iter_items(self, collection_id: str, *, page_size: int = 20) -> Iterator[CollectionItem]:
        endpoint = f"{_collection_endpoint(collection_id)}/items"
        if type(page_size) is not int or not 1 <= page_size <= 100:
            raise ValueError("分页大小必须在 1 到 100 之间。")
        # The collections endpoint accepts at most 20 rows per page.
        limit = min(page_size, 20)
        for payload in iter_payloads(
            self._client.get_json,
            endpoint=endpoint,
            first_url=f"{endpoint}?limit={limit}&offset=0",
            page_size=limit,
            payload_label="收藏夹条目列表",
            item_identity=_item_identity,
        ):
            yield _collection_item(payload)


def _collection_endpoint(collection_id: str) -> str:
    if not collection_id.isascii() or not collection_id.isdigit():
        raise ValueError("收藏夹 ID 格式无效。")
    return f"/api/v4/collections/{collection_id}"


def _item_content(row: Mapping[str, object]) -> Mapping[str, object]:
    content = row.get("content")
    return content if isinstance(content, Mapping) else row


def _item_identity(row: Mapping[str, object]) -> str:
    content = _item_content(row)
    kind = _optional_text(content.get("type"))
    identifier = _optional_text(content.get("id"))
    if kind and identifier:
        return f"content:{kind}:{identifier}"
    if item_id := _optional_text(row.get("id")):
        return f"entry:{item_id}"
    if url := _public_url(content.get("url")) or _public_url(row.get("url")):
        return f"url:{url}"
    # Some deleted entries have neither a live URL nor a content ID.
    serialized = json.dumps(dict(row), sort_keys=True, ensure_ascii=True).encode("ascii")
    return f"entry:{hashlib.sha256(serialized).hexdigest()}"


def _collection_item(row: Mapping[str, object]) -> CollectionItem:
    content = _item_content(row)
    kind = _optional_text(content.get("type"))
    identifier = _numeric_id(content.get("id"))
    question = content.get("question")
    question_id = _numeric_id(question.get("id")) if isinstance(question, Mapping) else None
    title = _optional_text(content.get("title")) or _optional_text(row.get("title"))
    if kind == "answer" and isinstance(question, Mapping):
        title = _optional_text(question.get("title")) or title

    url = _public_url(content.get("url")) or _public_url(row.get("url"))
    if identifier and kind == "article":
        url = f"https://zhuanlan.zhihu.com/p/{identifier}"
    elif identifier and kind == "answer":
        if question_id:
            url = f"https://www.zhihu.com/question/{question_id}/answer/{identifier}"
        else:
            url = f"https://www.zhihu.com/answer/{identifier}"
    elif identifier and kind in {"pin", "question", "zvideo"}:
        url = f"https://www.zhihu.com/{kind}/{identifier}"

    target = None
    if url and kind in {"article", "answer", None} and content.get("is_deleted") is not True:
        try:
            routed = route_zhihu_url(url)
        except UnsupportedZhihuUrlError:
            pass
        else:
            if routed.kind in {TargetKind.ARTICLE, TargetKind.ANSWER} and kind in {
                routed.kind.value,
                None,
            }:
                target = routed
                url = routed.canonical_url

    updated = _field(content, "updated_time", "updated", "updated_at", "updatedTime", "updatedAt")
    try:
        updated_at = _utc_datetime(updated)
    except (ValueError, OverflowError, OSError):
        updated_at = None
    return CollectionItem(
        title=title or "未命名收藏条目",
        source_url=url,
        target=target,
        updated_at=updated_at,
    )


def _numeric_id(value: object) -> str | None:
    identifier = _optional_text(value)
    return identifier if identifier and identifier.isascii() and identifier.isdigit() else None


def _public_url(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        url = urlsplit(value.strip())
        if (
            url.scheme not in {"https", "http"}
            or url.hostname not in _PUBLIC_HOSTS
            or url.username is not None
            or url.password is not None
            or url.port not in {None, 443 if url.scheme == "https" else 80}
            or url.path.startswith("/api/")
        ):
            return None
    except ValueError:
        return None
    path = quote(url.path, safe="/%:._~-")
    return f"https://{url.hostname}{path}"
