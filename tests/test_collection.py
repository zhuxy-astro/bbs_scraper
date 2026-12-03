import json
import os
import tempfile
import unittest
from unittest.mock import Mock, patch

import requests

from scraper.collection import (
    _reuse_previous_subtree,
    node_id,
    normalize_collection_path,
    parse_article_page,
    parse_directory_page,
    render_collection,
    build_collection_pages,
    normalize_attachment_url,
    fetch_with_retry,
    FetchRetryError,
)


DIRECTORY_HTML = """
<html><head><title>测试目录 - 精华区</title></head><body>
<div class="breadcrumb-trail">
  <a href="collection.php?path=groups%2FEXAMPLE_GROUP%2FMANYATTA">MANYATTA</a>
</div>
<div class="collection-item">
  <a class="item-id" href="collection.php?path=groups%2FEXAMPLE_GROUP%2FMANYATTA%2FD1">1</a>
  <a class="item-name" href="collection.php?path=groups%2FEXAMPLE_GROUP%2FMANYATTA%2FD1">子目录</a>
  <a class="item-author" href="#">alice</a>
  <a class="item-time" href="#">2020-01-01 00:00:00</a>
</div>
<div class="collection-item">
  <a class="item-id" href="collection-read.php?path=groups%2FEXAMPLE_GROUP%2FMANYATTA%2FM.1.A">2</a>
  <a class="item-name" href="collection-read.php?path=groups%2FEXAMPLE_GROUP%2FMANYATTA%2FM.1.A">一篇文章</a>
  <a class="item-author" href="#">bob</a>
  <a class="item-time" href="#">2020-01-02 00:00:00</a>
</div>
</body></html>
"""


ARTICLE_HTML = """
<div id="collection-read" class="collection-body">
  <div class="content">
    <header>
      <div class="title"><h3>文章标题</h3><p class="sender">创建人：<a>bob</a></p></div>
      <div class="right"><p>最后修改于 2020-01-02 03:04:05</p></div>
    </header>
    <div class="file-read">
      <p>正文</p>
      <a href="attach.php?file=test.pdf">test.pdf</a>
    </div>
    <div class="attachment">
      <ul>
        <li><a href="https://bbs.pku.edu.cn/attach/a/b/photo.jpg">photo.jpg</a></li>
        <li><a class="highslide" href="https://bbs.pku.edu.cn/attach/a/b/photo.jpg"><img></a></li>
      </ul>
    </div>
  </div>
</div>
"""


class CollectionParserTests(unittest.TestCase):
    @patch("scraper.utils.fetch")
    def test_fetch_retries_transient_errors(self, mocked_fetch):
        successful_response = Mock()
        mocked_fetch.side_effect = [
            RuntimeError("dns"),
            RuntimeError("timeout"),
            successful_response,
        ]
        response, attempts = fetch_with_retry(
            "https://example.invalid", delays=(0, 0, 0)
        )
        self.assertIs(response, successful_response)
        self.assertEqual(attempts, 3)

    @patch("scraper.utils.fetch")
    def test_fetch_stops_after_retry_budget(self, mocked_fetch):
        mocked_fetch.side_effect = RuntimeError("dns")
        with self.assertRaises(FetchRetryError) as caught:
            fetch_with_retry("https://example.invalid", delays=(0, 0, 0))
        self.assertEqual(caught.exception.attempts, 3)
        self.assertEqual(mocked_fetch.call_count, 3)

    @patch("scraper.utils.fetch")
    def test_fetch_does_not_retry_permanent_404(self, mocked_fetch):
        response = Mock(status_code=404)
        mocked_fetch.side_effect = requests.exceptions.HTTPError(
            "not found", response=response
        )
        with self.assertRaises(FetchRetryError) as caught:
            fetch_with_retry("https://example.invalid/missing", delays=(0, 0, 0))
        self.assertEqual(caught.exception.attempts, 1)
        self.assertEqual(mocked_fetch.call_count, 1)

    def test_normalize_rejects_parent_segments(self):
        self.assertEqual(
            normalize_collection_path("/groups/EXAMPLE_GROUP/MANYATTA/"),
            "groups/EXAMPLE_GROUP/MANYATTA",
        )
        with self.assertRaises(ValueError):
            normalize_collection_path("groups/../secret")

    def test_directory_distinguishes_folder_and_article(self):
        title, entries = parse_directory_page(
            DIRECTORY_HTML, "groups/EXAMPLE_GROUP/MANYATTA"
        )
        self.assertEqual(title, "MANYATTA")
        self.assertEqual([entry["type"] for entry in entries], ["directory", "article"])
        self.assertEqual(entries[1]["author"], "bob")

    def test_article_has_body_metadata_and_attachment(self):
        path = "groups/EXAMPLE_GROUP/MANYATTA/M.1.A"
        article = parse_article_page(
            ARTICLE_HTML,
            path,
            "https://bbs.pku.edu.cn/v2/collection-read.php?path=x",
        )
        self.assertEqual(article["title"], "文章标题")
        self.assertEqual(article["author"], "bob")
        self.assertEqual(article["modified_time"], "2020-01-02 03:04:05")
        self.assertIn("正文", article["content"])
        self.assertEqual(article["attachments"][0]["filename"], "test.pdf")
        self.assertEqual(article["attachments"][1]["filename"], "photo.jpg")
        self.assertEqual(len(article["attachments"]), 2)

    def test_legacy_attachment_host_is_rewritten(self):
        self.assertEqual(
            normalize_attachment_url(
                "http://attach3.bdwm.net/attach/boards/MANYATTA/M.1.A/07.jpg"
            ),
            "https://bbs.pku.edu.cn/attach/boards/MANYATTA/M.1.A/07.jpg",
        )
        self.assertEqual(
            normalize_attachment_url(
                "http://pkubbs.net/attach/boards/MANYATTA/M.1.A/a.jpg"
            ),
            "https://bbs.pku.edu.cn/attach/boards/MANYATTA/M.1.A/a.jpg",
        )
        self.assertEqual(
            normalize_attachment_url(
                "http://attach1.bdwm.net/attach/path/long\n  name.jpg"
            ),
            "https://bbs.pku.edu.cn/attach/path/longname.jpg",
        )
        self.assertEqual(
            normalize_attachment_url("http://bbs/cgi-bin/showattach?token"),
            "https://bbs.pku.edu.cn/cgi-bin/showattach?token",
        )

    def test_reuse_previous_subtree_requires_and_copies_complete_tree(self):
        previous = {
            "folder": {
                "id": "folder",
                "type": "directory",
                "title": "旧标题",
                "time": "2020-01-01",
                "parent_id": "old-root",
                "children": ["article"],
            },
            "article": {
                "id": "article",
                "type": "article",
                "title": "文章",
                "parent_id": "folder",
            },
        }
        nodes = {}
        reused = _reuse_previous_subtree(
            previous,
            nodes,
            "folder",
            "new-root",
            {"title": "当前标题", "time": "2020-01-01"},
        )
        self.assertEqual(reused, 2)
        self.assertEqual(nodes["folder"]["parent_id"], "new-root")
        self.assertEqual(nodes["folder"]["title"], "当前标题")
        nodes["article"]["title"] = "已修改副本"
        self.assertEqual(previous["article"]["title"], "文章")

        incomplete = {"folder": previous["folder"]}
        self.assertEqual(
            _reuse_previous_subtree(
                incomplete, {}, "folder", "new-root", {"time": "2020-01-01"}
            ),
            0,
        )

    def test_migration_preserves_collection_article_and_attachment_paths(self):
        from pathlib import Path
        from scraper.migrate import migrate_directory
        from scraper.storage import Archive
        from scraper.collection import _prepare_article_html
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp)
            (target / "entries").mkdir()
            (target / "attachments" / "article").mkdir(parents=True)
            image = target / "attachments" / "article" / "photo.jpg"
            image.write_bytes(b"existing image bytes")
            manifest = {"root_path": "groups/example", "nodes": {"empty": {"children": []}}}
            article = {
                "id": "article", "url": "https://bbs.pku.edu.cn/v2/collection-read.php",
                "content": '<img src="https://bbs.pku.edu.cn/attach/photo.jpg">',
                "attachments": [{"url": "https://bbs.pku.edu.cn/attach/photo.jpg",
                                 "filename": "photo.jpg", "saved": True,
                                 "local_filename": "photo.jpg"}],
            }
            (target / "manifest.json").write_text(json.dumps(manifest))
            (target / "entries" / "article.json").write_text(json.dumps(article))
            self.assertEqual(migrate_directory(target)["status"], "verified")
            store = Archive(target)
            self.assertEqual(store.get("meta", "manifest"), manifest)
            self.assertEqual(store.get("articles", "article"), article)
            prepared = _prepare_article_html(store.get("articles", "article"), str(target))
            self.assertIn('../../attachments/article/photo.jpg', prepared["content"])
            self.assertTrue(prepared["attachments"][0]["exists"])
            self.assertEqual(image.read_bytes(), b"existing image bytes")
            store.put("articles", "article", {**article, "content": "new"})
            migrate_directory(target)
            self.assertEqual(store.get("articles", "article")["content"], "new")

    def test_render_preserves_empty_folder(self):
        root_path = "groups/EXAMPLE_GROUP/MANYATTA"
        root = node_id(root_path)
        empty_path = f"{root_path}/EMPTY"
        empty = node_id(empty_path)
        article_path = f"{root_path}/M.1.A"
        article_id = node_id(article_path)
        manifest = {
            "format_version": 1,
            "root_path": root_path,
            "root_id": root,
            "title": "测试版",
            "source_url": "https://example.invalid",
            "updated_at": "2020-01-01T00:00:00",
            "nodes": {
                root: {
                    "id": root,
                    "type": "directory",
                    "path": root_path,
                    "url": "https://example.invalid/root",
                    "title": "测试版",
                    "author": "",
                    "time": "",
                    "parent_id": None,
                    "children": [empty, article_id],
                    "empty": False,
                    "error": None,
                },
                empty: {
                    "id": empty,
                    "type": "directory",
                    "path": empty_path,
                    "url": "https://example.invalid/empty",
                    "title": "空目录",
                    "author": "",
                    "time": "",
                    "position": "1",
                    "parent_id": root,
                    "children": [],
                    "empty": True,
                    "error": None,
                },
                article_id: {
                    "id": article_id,
                    "type": "article",
                    "path": article_path,
                    "url": "https://example.invalid/article",
                    "title": "文章",
                    "author": "bob",
                    "time": "2020-01-01",
                    "position": "2",
                    "parent_id": root,
                    "error": None,
                },
            },
        }
        article = {
            "id": article_id,
            "type": "article",
            "path": article_path,
            "url": "https://example.invalid/article",
            "title": "文章",
            "author": "bob",
            "modified_time": "2020-01-01 00:00:00",
            "content": "<p>正文</p>",
            "attachments": [],
        }
        with tempfile.TemporaryDirectory() as temp:
            target = os.path.join(temp, "groups_EXAMPLE_GROUP_MANYATTA")
            from scraper.storage import Archive
            store = Archive(target)
            store.put("meta", "manifest", manifest)
            store.put("articles", article_id, article)
            _, pages = build_collection_pages(root_path, temp)
            self.assertIn("这个文件夹是空的", pages[f"folders/{empty}.html"])
            self.assertIn("正文", pages[f"posts/{article_id}.html"])
            index = render_collection(root_path, temp)
            self.assertTrue(os.path.exists(index))
            with open(index, encoding="utf-8") as file:
                exported = file.read()
            self.assertIn("这个文件夹是空的", exported)
            self.assertIn("正文", exported)
            self.assertFalse(os.path.exists(os.path.join(target, "html", "posts")))



if __name__ == "__main__":
    unittest.main()
