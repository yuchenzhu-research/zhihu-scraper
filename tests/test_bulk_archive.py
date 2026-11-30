from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from zhihu_scraper import ArchiveSettings, archive_urls


class Client:
    def __init__(self):
        self.requests = []

    def get_json(self, url):
        path = urlsplit(url).path
        self.requests.append(path)
        if path in ("/api/v4/collections/1", "/api/v4/collections/2"):
            identity = path.rsplit("/", 1)[-1]
            return {"id": identity, "title": f"收藏夹 {identity}"}
        if path.endswith("/items"):
            return {
                "data": [
                    {"content": {"type": "article", "id": 7, "title": "共同文章"}},
                    {"content": {"type": "pin", "id": 8, "url": "https://www.zhihu.com/pin/8"}},
                ],
                "paging": {"is_end": True},
            }
        if path == "/api/v4/articles/7":
            return {"id": 7, "title": "共同文章", "content": "<p>正文</p>"}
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
