import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scraper.cleanup import cleanup_directory
from scraper.migrate import migrate_directory
from scraper.storage import Archive


class CleanupTests(unittest.TestCase):
    def create_legacy(self, directory):
        (directory / 'jsons').mkdir()
        body = {'id': '42', 'title': '正文', 'posts': [{'content': '保留'}]}
        (directory / 'jsons/42.json').write_text(json.dumps(body))
        with (directory / '1090_MANYATTA_20261022235001.csv').open('w') as output:
            writer = csv.DictWriter(output, fieldnames=['id'])
            writer.writeheader()
            writer.writerow({'id': '42'})
        migrate_directory(directory)
        (directory / 'html/posts').mkdir(parents=True)
        (directory / 'html/index.html').write_text('<script>const pages={};</script>')
        (directory / 'html/posts/42.html').write_text('old html')
        (directory / 'attachments/42').mkdir(parents=True)
        (directory / 'attachments/42/file.jpg').write_bytes(b'attachment')
        (directory / 'step_2.log').write_text('keep log')
        return body

    def test_cleanup_preserves_body_attachments_html_and_crawl_date(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            body = self.create_legacy(directory)
            preview = cleanup_directory(directory, purge_index_history=True)
            self.assertFalse(preview['applied'])
            self.assertTrue((directory / 'jsons/42.json').exists())
            result = cleanup_directory(directory, apply=True, purge_index_history=True)
            self.assertEqual(result['file_count'], 3)
            archive = Archive(directory)
            self.assertEqual(archive.get('threads', '42'), body)
            self.assertEqual(archive.items('legacy_indexes'), [])
            self.assertEqual(archive.get('meta', 'manifest')['last_successful_crawl_at'], '2026-10-22T23:50:01')
            self.assertFalse((directory / 'jsons').exists())
            self.assertFalse((directory / 'html/posts').exists())
            self.assertEqual((directory / 'attachments/42/file.jpg').read_bytes(), b'attachment')
            self.assertTrue((directory / 'html/index.html').exists())
            self.assertTrue((directory / 'step_2.log').exists())
            self.assertEqual(cleanup_directory(directory, apply=True, purge_index_history=True)['file_count'], 0)

    def test_interrupted_file_removal_can_resume(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            self.create_legacy(directory)
            original_unlink = Path.unlink
            removed = []
            def interrupt(path, *args, **kwargs):
                if len(removed) == 1:
                    raise OSError('interrupted removal')
                original_unlink(path, *args, **kwargs)
                removed.append(path)
            with patch.object(Path, 'unlink', interrupt):
                with self.assertRaisesRegex(OSError, 'interrupted'):
                    cleanup_directory(directory, apply=True, purge_index_history=True)
            self.assertEqual(len(Archive(directory).items('legacy_indexes')), 1)
            self.assertEqual(len(removed), 1)
            result = cleanup_directory(directory, apply=True, purge_index_history=True)
            self.assertEqual(result['file_count'], 2)
            self.assertEqual(Archive(directory).items('legacy_indexes'), [])
            self.assertEqual(Archive(directory).get('meta', 'manifest')['last_successful_crawl_at'], '2026-10-22T23:50:01')

    def test_mismatch_prevents_any_deletion(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            self.create_legacy(directory)
            (directory / 'jsons/42.json').write_text('{"id":"42","content":"new legacy content"}')
            with self.assertRaisesRegex(ValueError, 'differs'):
                cleanup_directory(directory, apply=True, purge_index_history=True)
            self.assertTrue((directory / 'jsons/42.json').exists())
            self.assertTrue((directory / 'html/posts/42.html').exists())
            self.assertEqual(len(Archive(directory).items('legacy_indexes')), 1)


if __name__ == '__main__':
    unittest.main()
