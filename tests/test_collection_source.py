from datetime import UTC, datetime

import pytest

from zhihu_scraper.collection_source import CollectionSource
from zhihu_scraper.source import InvalidZhihuPayloadError, PaginationLoopError
from zhihu_scraper.urls import TargetKind


class CollectionClient:
    def __init__(self, responses: list[object]) -> None:
        self.responses = iter(responses)
        self.calls: list[str] = []

    def get_json(self, url_or_path: str) -> object:
        self.calls.append(url_or_path)
        return next(self.responses)


def test_reads_metadata_and_preserves_collection_order_across_pages():
    article = {"content": {"id": 21, "type": "article", "title": "文章", "updated": 12345}}
    answer = {"content": {"id": 21, "type": "answer", "question": {"id": 12, "title": "问题"}}}
    pin = {"content": {"id": 3, "type": "pin", "title": "想法"}}
    client = CollectionClient(
        [
            {"collection": {"id": 83, "title": "收藏资料", "description": "描述", "item_count": 3}},
            {
                "data": [article, answer],
                "paging": {"is_end": False, "next": "?limit=2&offset=2"},
            },
            {"data": [answer, pin], "paging": {"is_end": True}},
        ]
    )
    source = CollectionSource(client)

    collection = source.fetch("83")
    entries = list(source.iter_items(collection.id, page_size=2))

    assert (collection.title, collection.description, collection.total) == ("收藏资料", "描述", 3)
    assert collection.source_url == "https://www.zhihu.com/collection/83"
    assert client.calls == [
        "/api/v4/collections/83",
        "/api/v4/collections/83/items?limit=2&offset=0",
        "/api/v4/collections/83/items?limit=2&offset=2",
    ]
    assert [entry.title for entry in entries] == ["文章", "问题", "想法"]
    assert entries[0].target is not None
    assert entries[0].target.kind is TargetKind.ARTICLE
    assert entries[0].updated_at == datetime.fromtimestamp(12345, tz=UTC)
    assert entries[1].target is not None
    assert entries[1].target.kind is TargetKind.ANSWER
    assert entries[1].source_url == "https://www.zhihu.com/question/12/answer/21"
    assert entries[2].target is None
    assert entries[2].source_url == "https://www.zhihu.com/pin/3"


def test_keeps_unavailable_items_and_rejects_non_zhihu_fallback_urls():
    client = CollectionClient(
        [
            {
                "data": [
                    {"id": 1, "title": "已删除的条目", "content": None},
                    {"content": {"title": "外部链接", "url": "https://www.zhihu.com@other.test/"}},
                    {"content": {"type": "answer", "id": 21, "updated_time": "9999999999999"}},
                    {"content": {"type": "article", "id": 22, "is_deleted": True}},
                ],
                "paging": {"is_end": True},
            }
        ]
    )
    unavailable, external, answer, deleted = CollectionSource(client).iter_items("83")

    assert unavailable.title == "已删除的条目"
    assert unavailable.target is None and unavailable.source_url is None
    assert external.target is None and external.source_url is None
    assert answer.target is not None
    assert answer.source_url == "https://www.zhihu.com/answer/21"
    assert answer.updated_at is None
    assert deleted.target is None
    assert deleted.source_url == "https://zhuanlan.zhihu.com/p/22"


def test_caps_collection_page_size():
    client = CollectionClient([{"data": [], "paging": {"is_end": True}}])

    assert list(CollectionSource(client).iter_items("83", page_size=100)) == []
    assert client.calls == ["/api/v4/collections/83/items?limit=20&offset=0"]


@pytest.mark.parametrize(
    "next_url", ["https://example.com/api/v4/collections/83/items", "/api/v4/collections/84/items"]
)
def test_rejects_next_links_outside_the_requested_collection(next_url: str):
    client = CollectionClient([{"data": [], "paging": {"is_end": False, "next": next_url}}])

    with pytest.raises(InvalidZhihuPayloadError, match="不是预期"):
        list(CollectionSource(client).iter_items("83"))

    assert len(client.calls) == 1


def test_stops_when_cursor_changes_without_new_items():
    article = {"content": {"id": 21, "type": "article", "title": "文章"}}
    client = CollectionClient(
        [
            {"data": [article], "paging": {"is_end": False, "next": f"?offset={offset}"}}
            for offset in (1, 2, 3)
        ]
    )

    with pytest.raises(PaginationLoopError, match="连续两页"):
        list(CollectionSource(client).iter_items("83"))
