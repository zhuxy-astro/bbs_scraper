import json
import os
import tempfile
import unittest
from unittest.mock import Mock, patch

from scraper.step_2_thread import is_existing_thread_current
from scraper.step_3_download_attachments import download_attachments
from scraper.utils import atomic_write_json, load_board_manifest, update_board_manifest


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

    def test_atomic_json_never_leaves_temp_file(self):
        with tempfile.TemporaryDirectory() as temp:
            target = os.path.join(temp, "data.json")
            atomic_write_json(target, {"value": 1})
            with open(target, encoding="utf-8") as file:
                self.assertEqual(json.load(file), {"value": 1})
            self.assertEqual(os.listdir(temp), ["data.json"])


if __name__ == "__main__":
    unittest.main()
