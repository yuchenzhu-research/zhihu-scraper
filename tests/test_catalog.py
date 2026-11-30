import tempfile
import unittest
from pathlib import Path
from urllib.parse import unquote

from bs4 import BeautifulSoup

from zhihu_scraper.archive import ArchiveReceipt
from zhihu_scraper.catalog import CatalogEntry, write_catalog
from zhihu_scraper.settings import ArchiveSettings


class CatalogTests(unittest.TestCase):
    def test_catalogs_share_portable_content_links_in_their_own_order(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            workspace = Path(temporary_directory).resolve()
            root = workspace / "归档"
            article = root / "甲 #题"
            article.mkdir(parents=True)
            markdown = article / "正文.md"
            html = article / "正文.html"
            markdown.write_text("正文", encoding="utf-8")
            html.write_text("<p>正文</p>", encoding="utf-8")
            settings = ArchiveSettings(output_dir=root, html=True)
            shared = CatalogEntry(
                "甲 <题>",
                "https://zhuanlan.zhihu.com/p/1",
                ArchiveReceipt(article, markdown, html),
            )
            missing = CatalogEntry("待补抓", "https://www.zhihu.com/answer/2", status="失败")
            unavailable = CatalogEntry("想法", "javascript:alert(1)", status="暂不支持")

            first = write_catalog(
                settings,
                kind="collection",
                catalog_id="1",
                title="课程资料",
                source_url="https://www.zhihu.com/collection/1",
                entries=(shared, missing, unavailable),
            )
            second = write_catalog(
                settings,
                kind="collection",
                catalog_id="2",
                title="参考文献",
                source_url="https://www.zhihu.com/collection/2",
                entries=(missing, shared),
            )
            first_markdown = first.markdown_path.read_text(encoding="utf-8")
            self.assertIn("../../甲%20%23题/正文.md", first_markdown)
            self.assertIn("[待补抓](https://www.zhihu.com/answer/2) · 失败", first_markdown)
            self.assertIn("想法 · 暂不支持", first_markdown)
            self.assertNotIn("javascript:", first_markdown)
            self.assertTrue((second.entry_directory / "assets" / "archive.css").is_file())

            moved = root.rename(workspace / "迁移后")
            for index, expected_position in ((first, 0), (second, 1)):
                relocated = moved / index.html_path.relative_to(root)
                page = BeautifulSoup(relocated.read_text(encoding="utf-8"), "html.parser")
                anchor = page.ol.find_all("li")[expected_position].a
                self.assertEqual(anchor.get_text(), "甲 <题>")
                self.assertEqual(
                    (relocated.parent / unquote(anchor["href"])).resolve(),
                    moved / html.relative_to(root),
                )

    def test_same_titles_have_distinct_indexes_and_renames_keep_their_path(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            settings = ArchiveSettings(output_dir=Path(temporary_directory))

            def write(catalog_id, title):
                return write_catalog(
                    settings,
                    kind="collection",
                    catalog_id=catalog_id,
                    title=title,
                    source_url=f"https://www.zhihu.com/collection/{catalog_id}",
                    entries=(),
                )

            original = write("1", "同名")
            collision = write("2", "同名")
            renamed = write("1", "新标题")
            self.assertNotEqual(original.markdown_path, collision.markdown_path)
            self.assertEqual(original.markdown_path, renamed.markdown_path)
            self.assertTrue(
                renamed.markdown_path.read_text(encoding="utf-8").startswith("# 新标题")
            )

    def test_pdf_only_links_shared_pdf_from_the_catalog_in_archive_root(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory).resolve()
            article = root / "文章"
            article.mkdir()
            pdf = article / "正文.pdf"
            pdf.touch()
            outside = root.parent / "missing.pdf"
            recorded = []

            def export(documents, *, resource_root):
                self.assertEqual(resource_root, root)
                recorded.extend(documents)
                for document in documents:
                    document.destination.parent.mkdir(parents=True, exist_ok=True)
                    document.destination.touch()

            index = write_catalog(
                ArchiveSettings(output_dir=root, markdown=False, pdf=True),
                kind="author",
                catalog_id="coder",
                title="作者",
                source_url="https://www.zhihu.com/people/coder",
                entries=(
                    CatalogEntry("文章", None, ArchiveReceipt(article, None, None, pdf_path=pdf)),
                    CatalogEntry(
                        "缺失文件", None, ArchiveReceipt(root, None, None, pdf_path=outside)
                    ),
                ),
                pdf_exporter=export,
            )
            self.assertTrue(index.pdf_path.is_file())
            self.assertIsNone(index.html_path)
            self.assertIsNone(index.markdown_path)
            self.assertIn('href="../../文章/正文.pdf"', recorded[0].html)
            self.assertNotIn("missing.pdf", recorded[0].html)
