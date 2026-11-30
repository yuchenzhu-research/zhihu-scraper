"""List an author's published articles and answers without fetching their bodies."""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from heapq import nlargest
from typing import Literal, Protocol
from urllib.parse import urlencode

from .normalize import _utc_datetime
from .source import InvalidZhihuPayloadError, _require_mapping, iter_payloads
from .urls import ZhihuTarget, route_zhihu_url

AuthorKind = Literal["all", "article", "answer"]
_ItemKind = Literal["article", "answer"]
_OLDEST = datetime.min.replace(tzinfo=UTC)


class _JsonClient(Protocol):
    def get_json(self, url_or_path: str) -> object: ...


@dataclass(frozen=True, slots=True)
class AuthorItem:
    target: ZhihuTarget
    title: str
    published_at: datetime | None
    updated_at: datetime | None


@dataclass(frozen=True, slots=True)
class AuthorListing:
    token: str
    title: str
    source_url: str
    items: tuple[AuthorItem, ...]


class AuthorSource:
    def __init__(self, client: _JsonClient) -> None:
        self._client = client

    def fetch_author(
        self,
        token: str,
        *,
        kind: AuthorKind = "all",
        since: date | None = None,
        until: date | None = None,
        limit: int | None = None,
        page_size: int = 20,
    ) -> AuthorListing:
        """Return the newest public items, using inclusive UTC publication days."""
        if not re.fullmatch(r"[A-Za-z0-9_-]+", token):
            raise ValueError("作者标识无效。")
        if kind not in ("all", "article", "answer"):
            raise ValueError("作者内容类型必须是 all、article 或 answer。")
        if since is not None and until is not None and since > until:
            raise ValueError("作者归档的开始日期不能晚于结束日期。")
        if limit is not None and (type(limit) is not int or limit < 1):
            raise ValueError("作者归档条数必须为正整数。")
        if type(page_size) is not int or not 1 <= page_size <= 100:
            raise ValueError("分页大小必须在 1 到 100 之间。")

        endpoint = f"/api/v4/members/{token}"
        profile = _require_mapping(self._client.get_json(endpoint), "知乎作者")
        title = _text(profile.get("name")) or token
        kinds: tuple[_ItemKind, ...] = ("article", "answer") if kind == "all" else (kind,)
        items = (
            item
            for item_kind in kinds
            for item in self._iter_items(endpoint, item_kind, page_size=page_size)
            if _within_dates(item.published_at, since=since, until=until)
        )
        if limit is None:
            selected = sorted(items, key=_publication_order, reverse=True)
        else:
            selected = nlargest(limit, items, key=_publication_order)
        return AuthorListing(
            token=token,
            title=title,
            source_url=f"https://www.zhihu.com/people/{token}",
            items=tuple(selected),
        )

    def _iter_items(
        self, author_endpoint: str, kind: _ItemKind, *, page_size: int
    ) -> Iterator[AuthorItem]:
        endpoint = f"{author_endpoint}/{kind}s"
        fields = (
            "data[*].created,updated"
            if kind == "article"
            else "data[*].created_time,updated_time,question"
        )
        query = urlencode(
            {"limit": page_size, "offset": 0, "order_by": "created", "include": fields}
        )
        for payload in iter_payloads(
            self._client.get_json,
            endpoint=endpoint,
            first_url=f"{endpoint}?{query}",
            page_size=page_size,
            payload_label="作者文章列表" if kind == "article" else "作者回答列表",
        ):
            yield _author_item(payload, kind)


def _author_item(payload: Mapping[str, object], kind: _ItemKind) -> AuthorItem:
    item_id = _identifier(payload.get("id"))
    if not item_id:
        raise InvalidZhihuPayloadError("知乎作者内容缺少数字 ID。")
    if kind == "article":
        source_url = f"https://zhuanlan.zhihu.com/p/{item_id}"
        title = _text(payload.get("title")) or f"文章 {item_id}"
    else:
        question = payload.get("question")
        question_id = _identifier(question.get("id")) if isinstance(question, Mapping) else ""
        question_title = _text(question.get("title")) if isinstance(question, Mapping) else ""
        source_url = (
            f"https://www.zhihu.com/question/{question_id}/answer/{item_id}"
            if question_id
            else f"https://www.zhihu.com/answer/{item_id}"
        )
        title = question_title or f"回答 {item_id}"
    return AuthorItem(
        target=route_zhihu_url(source_url),
        title=title,
        published_at=_timestamp(
            payload, "created_time", "created", "created_at", "createdTime", "createdAt"
        ),
        updated_at=_timestamp(
            payload, "updated_time", "updated", "updated_at", "updatedTime", "updatedAt"
        ),
    )


def _identifier(value: object) -> str:
    if not isinstance(value, (str, int)) or isinstance(value, bool):
        return ""
    token = str(value).strip()
    return token if re.fullmatch(r"[0-9]+", token) else ""


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _timestamp(payload: Mapping[str, object], *keys: str) -> datetime | None:
    for key in keys:
        try:
            if timestamp := _utc_datetime(payload.get(key)):
                return timestamp
        except (OSError, OverflowError, ValueError):
            continue
    return None


def _within_dates(published: datetime | None, *, since: date | None, until: date | None) -> bool:
    if since is None and until is None:
        return True
    if published is None:
        return False
    day = published.date()
    return (since is None or day >= since) and (until is None or day <= until)


def _publication_order(item: AuthorItem) -> datetime:
    return item.published_at or _OLDEST
