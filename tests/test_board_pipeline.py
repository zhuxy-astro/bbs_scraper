import json
import os
import stat
import tempfile
import unittest
from unittest.mock import Mock, patch

from scraper.step_2_thread import is_existing_thread_current
from scraper.step_3_download_attachments import download_attachments
from scraper.utils import (
    atomic_write_json,
    atomic_write_text,
    load_board_manifest,
    update_board_manifest,
)


class BoardPipelineTests(unittest.TestCase):
    def test_incremental_thread_check_detects_newer_index_date(self):
        meta = {
            "url": "https://example.invalid/thread?id=1",
            "replies": "0",
            "last_reply_date": "2024-02-02",
        }
        existing = {
            "url": meta["url"],
            "posts": [{"post_time": "2024-02-01 10:00:00"}],
        }
        self.assertFalse(is_existing_thread_current(meta, existing))
        meta["last_reply_date"] = "2024-02-01"
        self.assertTrue(is_existing_thread_current(meta, existing))

    def test_manifest_is_stable_and_atomically_updated(self):
        with tempfile.TemporaryDirectory() as temp:
            update_board_manifest(
                temp,
                1090,
                board_name="MANYATTA",
                latest_csv="/tmp/1090_MANYATTA.csv",
                stage="index",
                details={"threads": 2},
            )
            manifest = load_board_manifest(temp)
            self.assertEqual(manifest["board_name"], "MANYATTA")
            self.assertEqual(manifest["latest_csv"], "1090_MANYATTA.csv")
            self.assertEqual(manifest["stages"]["index"]["threads"], 2)

    @patch("scraper.step_3_download_attachments.fetch_with_retry")
    def test_normal_attachment_uses_retry_and_old_domain_mapping(self, mocked_fetch):
        response = Mock(content=b"image-bytes")
        mocked_fetch.return_value = (response, 2)
        thread = {
            "id": "1",
            "posts": [
                {
                    "attachments": [
                        {
                            "type": "url",
                            "url": "http://attach3.bdwm.net/attach/x/a.jpg",
                            "filename": "a.jpg",
                        }
                    ]
                }
            ],
        }
        with tempfile.TemporaryDirectory() as temp:
            failures = []
            changed = download_attachments(
                thread, temp, "overwrite", failure_sink=failures
            )
            self.assertTrue(changed)
            self.assertFalse(failures)
            attachment = thread["posts"][0]["attachments"][0]
            self.assertEqual(
                attachment["url"], "https://bbs.pku.edu.cn/attach/x/a.jpg"
            )
            self.assertEqual(attachment["attempts"], 2)
            with open(os.path.join(temp, "attachments", "1", "a.jpg"), "rb") as file:
                self.assertEqual(file.read(), b"image-bytes")
            attachment_path = os.path.join(temp, "attachments", "1", "a.jpg")
            self.assertEqual(stat.S_IMODE(os.stat(attachment_path).st_mode), 0o644)

    @patch("scraper.step_3_download_attachments.fetch_with_retry")
    def test_existing_attachment_becomes_web_readable_in_update_mode(self, mocked_fetch):
        thread = {
            "id": "1",
            "posts": [
                {
                    "attachments": [
                        {
                            "type": "url",
                            "url": "https://example.invalid/a.jpg",
                            "filename": "a.jpg",
                        }
                    ]
                }
            ],
        }
        with tempfile.TemporaryDirectory() as temp:
            attachment_dir = os.path.join(temp, "attachments", "1")
            os.makedirs(attachment_dir)
            attachment_path = os.path.join(attachment_dir, "a.jpg")
            with open(attachment_path, "wb") as file:
                file.write(b"existing")
            os.chmod(attachment_path, 0o600)

            download_attachments(thread, temp, "update", failure_sink=[])

            mocked_fetch.assert_not_called()
            self.assertEqual(stat.S_IMODE(os.stat(attachment_path).st_mode), 0o644)

    def test_atomic_json_never_leaves_temp_file(self):
        with tempfile.TemporaryDirectory() as temp:
            target = os.path.join(temp, "data.json")
            atomic_write_json(target, {"value": 1})
            with open(target, encoding="utf-8") as file:
                self.assertEqual(json.load(file), {"value": 1})
            self.assertEqual(os.listdir(temp), ["data.json"])

    def test_atomic_text_applies_requested_mode_on_every_replacement(self):
        with tempfile.TemporaryDirectory() as temp:
            target = os.path.join(temp, "index.html")
            atomic_write_text(target, "first", mode=0o644)
            self.assertEqual(stat.S_IMODE(os.stat(target).st_mode), 0o644)

            os.chmod(target, 0o600)
            atomic_write_text(target, "second", mode=0o644)
            self.assertEqual(stat.S_IMODE(os.stat(target).st_mode), 0o644)


if __name__ == "__main__":
    unittest.main()
