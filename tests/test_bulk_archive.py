from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from zhihu_scraper import ArchiveSettings, BrowserFallback, archive_urls
from zhihu_scraper.cli import run_cli
from zhihu_scraper.http import ZhihuHttpError


class Client:
    def __init__(self):
        self.requests = []
        self.updated = 1700000000
        self.body = "正文"
        self.available = True

    def get_json(self, url):
        path = urlsplit(url).path
        self.requests.append(path)
        if path in ("/api/v4/collections/1", "/api/v4/collections/2"):
            identity = path.rsplit("/", 1)[-1]
            return {"id": identity, "title": f"收藏夹 {identity}"}
        if path == "/api/v4/columns/demo":
            return {"id": "demo", "title": "测试专栏"}
        if path == "/api/v4/columns/demo/items":
            return {
                "data": [
                    {"type": "article", "id": 7, "title": "共同文章", "updated": self.updated}
                ],
                "paging": {"is_end": True},
            }
        if path == "/api/v4/members/author":
            return {"name": "示例作者"}
        if path == "/api/v4/members/author/articles":
            return {
                "data": [
                    {
                        "id": 7,
                        "title": "共同文章",
                        "created": 1700000000,
                        "updated": self.updated,
                    }
                ],
                "paging": {"is_end": True},
            }
        if path.endswith("/items"):
            return {
                "data": [
                    {
                        "content": {
                            "type": "article",
                            "id": 7,
                            "title": "共同文章",
                            "updated": self.updated,
                        }
                    },
                    {"content": {"type": "pin", "id": 8, "url": "https://www.zhihu.com/pin/8"}},
                ],
                "paging": {"is_end": True},
            }
        if path == "/api/v4/articles/7":
            if not self.available:
                raise ZhihuHttpError(404, "不可用")
            return {
                "id": 7,
                "title": "共同文章",
                "content": f"<p>{self.body}</p>",
                "updated": self.updated,
            }
        raise AssertionError(f"unexpected request: {url}")

    def close(self):
        pass


def test_multiple_collections_reuse_one_body_and_keep_both_indexes(tmp_path: Path):
    urls = ["https://www.zhihu.com/collection/1", "https://www.zhihu.com/collection/2"]
    settings = ArchiveSettings(output_dir=tmp_path, html=True, media_download=False)
    client = Client()
    with patch("zhihu_scraper.facade._http_client", return_value=client):
        first = archive_urls(urls, settings)
        again = archive_urls(urls, settings)

    assert not first.failures and not again.failures
    assert first.saved == 1 and again.reused == 1
    assert client.requests.count("/api/v4/articles/7") == 1
    assert len(first.receipts) == 2 and len(again.receipts) == 2
    for receipt in first.receipts:
        markdown = receipt.markdown_path.read_text(encoding="utf-8")
        assert "../../共同文章/共同文章.md" in markdown
        assert "https://www.zhihu.com/pin/8" in markdown
    assert len(list(tmp_path.glob("*/共同文章.md"))) == 1


def test_incremental_column_and_collection_share_updates_and_keep_old_body(tmp_path: Path):
    urls = ["https://www.zhihu.com/collection/1", "https://www.zhihu.com/column/demo"]
    settings = ArchiveSettings(
        output_dir=tmp_path, media_download=False, browser_fallback=BrowserFallback.NEVER
    )
    client = Client()
    document = tmp_path / "共同文章" / "共同文章.md"
    with patch("zhihu_scraper.facade._http_client", return_value=client):
        assert archive_urls(urls, settings).saved == 1
        assert archive_urls(urls, settings).reused == 1
        client.updated += 100
        client.available = False
        failed = archive_urls(urls, settings)
        assert len(failed.failures) == 1
        assert "正文" in document.read_text(encoding="utf-8")
        assert "HTTP 404" in failed.progress_path.read_text(encoding="utf-8")
        for receipt in failed.receipts:
            assert "../../共同文章/共同文章.md" in receipt.markdown_path.read_text(encoding="utf-8")
        client.available = True
        client.body = "改过的正文"
        assert archive_urls(urls, settings).saved == 1
    assert "改过的正文" in document.read_text(encoding="utf-8")
    assert client.requests.count("/api/v4/articles/7") == 3


def test_cli_link_file_continues_after_invalid_url(tmp_path: Path):
    link_file = tmp_path / "links.txt"
    link_file.write_text(
        "# 任务\n\nhttps://example.org/not-zhihu\nhttps://zhuanlan.zhihu.com/p/7\n"
    )
    output = tmp_path / "output"
    with patch("zhihu_scraper.facade._http_client", return_value=Client()):
        assert (
            run_cli(["fetch", "--from-file", str(link_file), "-o", str(output), "--no-media"]) == 1
        )
    assert (output / "共同文章" / "共同文章.md").is_file()
    progress = (output / "链接归档进度.md").read_text(encoding="utf-8")
    assert "example.org/not-zhihu：失败" in progress
    assert "https://zhuanlan.zhihu.com/p/7：已保存" in progress


def test_author_cli_filters_share_body_with_collection(tmp_path: Path):
    client = Client()
    with patch("zhihu_scraper.facade._http_client", return_value=client):
        assert (
            run_cli(
                [
                    "fetch",
                    "-o",
                    str(tmp_path),
                    "--no-media",
                    "--type",
                    "article",
                    "--since",
                    "2023-11-14",
                    "--limit",
                    "1",
                    "https://www.zhihu.com/people/author",
                    "https://www.zhihu.com/collection/1",
                ],
            )
            == 0
        )
    assert client.requests.count("/api/v4/articles/7") == 1
    assert "/api/v4/members/author/answers" not in client.requests
    author_index = tmp_path / "作者" / "示例作者" / "示例作者.md"
    assert "../../共同文章/共同文章.md" in author_index.read_text(encoding="utf-8")
