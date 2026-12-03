import csv
import json
from pathlib import Path
import tempfile
import unittest

from scraper.migrate import migrate_directory
from scraper.share import build_share
from scraper.storage import Archive


class ShareTests(unittest.TestCase):
    def test_independent_snapshot_and_regular_hardlinked_attachments(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'output' / '1090'
            archive = Archive(source)
            archive.put('meta', 'manifest', {'board_name': 'MANYATTA', 'last_successful_crawl_at': '2026-10-22T23:00:00'})
            archive.put('meta', 'index', [{'id': '42', 'post_date': '2020-01-01', 'last_reply_date': '2020-01-01'}])
            archive.put('threads', '42', {'id': '42', 'title': '活动', 'posts': [{'post_time': '2020-01-01 12:00:00', 'content': '正文'}]})
            attachment = source / 'attachments/42/中文.pdf'
            attachment.parent.mkdir(parents=True)
            attachment.write_bytes(b'example')
            (attachment.parent / '.DS_Store').write_bytes(b'mac metadata')
            (attachment.parent / '._中文.pdf').write_bytes(b'mac metadata')
            destination = build_share(source.parent, root / 'share', ['1090'])
            self.assertEqual({p.name for p in (destination / '1090').iterdir()}, {'archive.sqlite3', 'attachments', 'html'})
            copied = destination / '1090/attachments/42/中文.pdf'
            self.assertFalse((copied.parent / '.DS_Store').exists())
            self.assertFalse((copied.parent / '._中文.pdf').exists())
            self.assertFalse(copied.is_symlink())
            self.assertEqual(copied.stat().st_ino, attachment.stat().st_ino)
            self.assertEqual(copied.read_bytes(), b'example')
            self.assertEqual({p.name for p in (destination / '1090/html').iterdir()}, {'index.html'})
            self.assertIn('2026-10-22', (destination / '1090/html/index.html').read_text())
            self.assertIn('records', (destination / 'README.md').read_text())
            archive.put('threads', '42', {'id': '42', 'posts': []})
            self.assertEqual(len(Archive(destination / '1090', readonly=True).get('threads', '42')['posts']), 1)

    def test_old_research_package_imports_source_manifest_and_index_alias(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / '1090'
            (root / 'jsons').mkdir(parents=True)
            manifest = {'board_id': '1090', 'board_name': 'MANYATTA', 'latest_csv': '1090_MANYATTA_20261022235201.csv'}
            (root / 'source_manifest.json').write_text(json.dumps(manifest))
            (root / 'jsons/42.json').write_text(json.dumps({'id': '42', 'posts': []}))
            with (root / 'index.csv').open('w') as file:
                writer = csv.DictWriter(file, fieldnames=['id', 'title'])
                writer.writeheader()
                writer.writerow({'id': '42', 'title': '活动'})
            migrate_directory(root)
            archive = Archive(root, readonly=True)
            self.assertEqual(archive.get('meta', 'manifest'), manifest)
            self.assertEqual(archive.get('meta', 'index')[0]['id'], '42')
            self.assertEqual(archive.get('threads', '42')['id'], '42')
