import csv
import json
from pathlib import Path
import tempfile
import unittest

from scraper.migrate import migrate_directory
from scraper.storage import Archive


class StorageTests(unittest.TestCase):
    def test_migration_preserves_history_body_and_subsequent_updates(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root) / '1090'
            (directory / 'jsons').mkdir(parents=True)
            body = {'id': '42', 'posts': [{'content': '中文正文', 'attachments': []}]}
            original = json.dumps(body, ensure_ascii=False)
            (directory / 'jsons/42.json').write_text(original)
            for timestamp, title in [('20200101', 'old'), ('20210101', 'new')]:
                with (directory / f'1090_board_{timestamp}.csv').open('w') as file:
                    writer = csv.DictWriter(file, fieldnames=['id', 'title'])
                    writer.writeheader()
                    writer.writerow({'id': '42', 'title': title})
            with self.assertRaisesRegex(RuntimeError, "migrate"):
                Archive(directory)
            self.assertFalse(Archive.available(directory))
            result = migrate_directory(directory)
            self.assertEqual(result['status'], 'verified')
            archive = Archive(directory)
            self.assertEqual(archive.get('threads', '42'), body)
            self.assertEqual(archive.get('meta', 'index')[0]['title'], 'new')
            self.assertEqual(len(archive.items('legacy_indexes')), 2)
            archive.put('threads', '42', {'id': '42', 'posts': ['updated']})
            migrate_directory(directory)
            self.assertEqual(archive.get('threads', '42')['posts'], ['updated'])
            self.assertEqual((directory / 'jsons/42.json').read_text(), original)

    def test_failed_import_preserves_sources_and_never_publishes_database(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            (directory / 'jsons').mkdir()
            (directory / 'jsons/broken.json').write_text('{')
            with self.assertRaises(json.JSONDecodeError):
                migrate_directory(directory)
            self.assertFalse(Archive.available(directory))
            self.assertTrue((directory / 'jsons/broken.json').exists())

    def test_snapshot_is_consistent_and_independent(self):
        with tempfile.TemporaryDirectory() as root:
            source = Archive(Path(root) / 'source')
            source.put('meta', 'index', [{'id': '1'}])
            source.put('threads', '1', {'content': 'snapshot body'})
            destination = Path(root) / 'mirror/archive.sqlite3'
            source.snapshot(destination)
            mirror = Archive(destination.parent, readonly=True)
            self.assertEqual(mirror.get('meta', 'index'), [{'id': '1'}])
            self.assertEqual(mirror.get('threads', '1'), {'content': 'snapshot body'})
            source.put('threads', '1', {'content': 'later'})
            self.assertEqual(mirror.get('threads', '1'), {'content': 'snapshot body'})
            source.snapshot(destination)
            self.assertEqual(mirror.get('threads', '1'), {'content': 'later'})
            self.assertEqual(list(destination.parent.glob('*.tmp')), [])
            with mirror.connect() as db:
                self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')

    def test_record_update_rolls_back_on_failure(self):
        with tempfile.TemporaryDirectory() as root:
            archive = Archive(root)
            archive.put('meta', 'manifest', {'stages': {}})
            def fail(value):
                value['stages']['index'] = 'partial'
                raise RuntimeError('interrupted')
            with self.assertRaises(RuntimeError):
                archive.update('meta', 'manifest', fail)
            self.assertEqual(archive.get('meta', 'manifest'), {'stages': {}})
