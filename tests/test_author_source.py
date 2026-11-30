from datetime import UTC, date, datetime
from urllib.parse import parse_qs, urlsplit

import pytest

from zhihu_scraper.author_source import AuthorSource
from zhihu_scraper.source import InvalidZhihuPayloadError

_PROFILE = "/api/v4/members/example-user"


class ProfileClient:
    def __init__(self, pages: dict[tuple[str, int], object]) -> None:
        self.pages = pages
        self.calls: list[tuple[str, int]] = []

    def get_json(self, url_or_path: str) -> object:
        url = urlsplit(url_or_path)
        offset = int(parse_qs(url.query).get("offset", ["0"])[0])
        self.calls.append((url.path, offset))
        return self.pages[(url.path, offset)]


def test_author_publication_window_and_limit_apply_to_both_kinds_across_pages():
    client = ProfileClient(
        {
            (_PROFILE, 0): {"name": "测试作者"},
            (_PROFILE + "/articles", 0): {
                "data": [
                    {"id": 13, "title": "晚一天", "created": "2026-11-30T00:00:01Z"},
                    {"id": 12, "title": "新文章", "created": "2026-11-29T12:00:00Z"},
                ],
                "paging": {"next": "?limit=2&offset=2", "is_end": False},
            },
            (_PROFILE + "/articles", 2): {
                "data": [
                    {"id": 12, "title": "重复文章", "created": "2026-11-29T12:00:00Z"},
                    {
                        "id": 11,
                        "title": "旧文章",
                        "created": "2026-11-27T12:00:00Z",
                        "updated": "2026-11-29T12:00:00Z",
                    },
                ],
                "paging": {"is_end": True},
            },
            (_PROFILE + "/answers", 0): {
                "data": [
                    {
                        "id": 12,
                        "question": {"id": 3, "title": "新回答"},
                        "created_time": "2026-11-29T18:00:00Z",
                        "updated_time": "2026-11-30T01:00:00Z",
                    },
                    {"id": 21, "created_time": "2026-11-28T00:00:00Z"},
                    {"id": 23, "created_time": "2026-11-28T00:00:00Z"},
                    {"id": 22, "updated_time": "2026-11-28T00:00:00Z"},
                ],
                "paging": {"is_end": True},
            },
        }
    )
    listing = AuthorSource(client).fetch_author(
        "example-user",
        since=date(2026, 11, 28),
        until=date(2026, 11, 29),
        limit=3,
        page_size=2,
    )

    assert listing.title == "测试作者"
    assert listing.source_url == "https://www.zhihu.com/people/example-user"
    assert [item.target.canonical_url for item in listing.items] == [
        "https://www.zhihu.com/question/3/answer/12",
        "https://zhuanlan.zhihu.com/p/12",
        "https://www.zhihu.com/answer/21",
    ]
    assert listing.items[0].published_at == datetime(2026, 11, 29, 18, tzinfo=UTC)
    assert listing.items[0].updated_at == datetime(2026, 11, 30, 1, tzinfo=UTC)
    assert listing.items[2].published_at == datetime(2026, 11, 28, tzinfo=UTC)
    assert client.calls == [
        (_PROFILE, 0),
        (_PROFILE + "/articles", 0),
        (_PROFILE + "/articles", 2),
        (_PROFILE + "/answers", 0),
    ]


def test_selecting_articles_only_retains_unknown_publication_days_after_known_ones():
    client = ProfileClient(
        {
            (_PROFILE, 0): {},
            (_PROFILE + "/articles", 0): {
                "data": [
                    {"id": 3, "created": float("inf")},
                    {"id": 4, "created": "2026-11-24T01:00:00+08:00"},
                ],
                "paging": {"is_end": True},
            },
        }
    )

    listing = AuthorSource(client).fetch_author("example-user", kind="article")

    assert listing.title == "example-user"
    assert [item.target.content_id for item in listing.items] == ["4", "3"]
    assert listing.items[0].published_at == datetime(2026, 11, 23, 17, tzinfo=UTC)
    assert listing.items[1].published_at is None
    assert client.calls == [(_PROFILE, 0), (_PROFILE + "/articles", 0)]


def test_invalid_author_filter_raises_before_network_access():
    client = ProfileClient({})

    with pytest.raises(ValueError, match="开始日期不能晚于结束日期"):
        AuthorSource(client).fetch_author(
            "example-user", since=date(2026, 11, 30), until=date(2026, 11, 29)
        )
    with pytest.raises(ValueError, match="条数必须为正整数"):
        AuthorSource(client).fetch_author("example-user", limit=0)
    with pytest.raises(ValueError, match="作者标识无效"):
        AuthorSource(client).fetch_author("../someone")
    assert not client.calls


def test_author_pagination_cannot_switch_to_a_different_profile_or_origin():
    client = ProfileClient(
        {
            (_PROFILE, 0): {"name": "测试作者"},
            (_PROFILE + "/answers", 0): {
                "data": [{"id": "3"}],
                "paging": {
                    "next": "https://example.com/api/v4/members/other/answers?offset=1",
                    "is_end": False,
                },
            },
        }
    )

    with pytest.raises(InvalidZhihuPayloadError, match="分页 next"):
        AuthorSource(client).fetch_author("example-user", kind="answer")
    assert client.calls == [(_PROFILE, 0), (_PROFILE + "/answers", 0)]
