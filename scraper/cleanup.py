"""Verify and remove migrated legacy files after accepting the new browser."""
import argparse
import csv
import json
import re
from datetime import datetime
from pathlib import Path

from scraper.storage import Archive


def _crawl_timestamp(manifest, legacy_names):
    timestamp = manifest.get('last_successful_crawl_at')
    stage = manifest.get('stages', {}).get('threads', {})
    if not timestamp and stage.get('status') == 'complete':
        timestamp = stage.get('updated_at')
    if not timestamp:
        name = manifest.get('latest_csv') or max(legacy_names, default='')
        match = re.search(r'_(\d{14})\.csv$', name)
        if match:
            timestamp = datetime.strptime(match.group(1), '%Y%m%d%H%M%S').isoformat()
    return timestamp


def cleanup_directory(directory, apply=False, purge_index_history=False):
    directory = Path(directory).resolve()
    archive = Archive(directory, readonly=not apply)
    with archive.connect() as db:
        if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise ValueError(f'Invalid database: {archive.db_path}')
        history_names = [row[0] for row in db.execute("SELECT key FROM records WHERE kind='legacy_indexes'")]
    index_html = directory / 'html/index.html'
    if not index_html.is_file() or 'const pages=' not in index_html.read_text(encoding='utf-8'):
        raise ValueError(f'Generate and accept the single-file HTML before cleanup: {index_html}')
    files = []
    for dirname, kind in (('jsons', 'threads'), ('entries', 'articles')):
        for path in sorted((directory / dirname).glob('*.json')):
            if path.is_symlink():
                raise ValueError(f'Legacy data symlink needs review: {path}')
            old = json.loads(path.read_text(encoding='utf-8'))
            if archive.get(kind, path.stem) != old:
                raise ValueError(f'Legacy content differs from database: {path}')
            files.append(path)
    for path in sorted(directory.glob('*.csv')):
        with path.open(encoding='utf-8', newline='') as source:
            old = list(csv.DictReader(source))
        if archive.get('legacy_indexes', path.name) != old:
            raise ValueError(f'Legacy index missing or changed in database: {path}')
        files.append(path)
    for path in [directory / 'manifest.json', *sorted(directory.glob('*failures.json'))]:
        if not path.is_file():
            continue
        key = 'manifest' if path.name == 'manifest.json' else path.stem
        old = json.loads(path.read_text(encoding='utf-8'))
        current = archive.get('meta', key)
        if current != old:
            raise ValueError(f'Legacy metadata differs from database: {path}')
        files.append(path)
    for dirname in ('posts', 'years', 'folders'):
        files.extend(path for path in (directory / 'html' / dirname).rglob('*.html') if path.is_file())
    for path in files:
        if path.is_symlink() or not path.resolve().is_relative_to(directory):
            raise ValueError(f'Cleanup path needs review: {path}')
    files = sorted(set(files))
    manifest = archive.get('meta', 'manifest', {})
    timestamp = _crawl_timestamp(manifest, history_names)
    if purge_index_history and history_names and not timestamp and not manifest.get('root_path'):
        raise ValueError(f'Cannot retain last successful crawl date: {directory}')
    result = {
        'path': str(directory), 'applied': apply,
        'files': [str(path.relative_to(directory)) for path in files],
        'file_count': len(files), 'bytes': sum(path.stat().st_size for path in files),
        'index_history_records': len(history_names) if purge_index_history else 0,
        'last_successful_crawl_at': timestamp,
    }
    if apply:
        # Keep verification records intact until all source files are removed.
        # An interrupted run can validate the remaining files and resume.
        for path in files:
            path.unlink()
        with archive.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if timestamp:
                manifest['last_successful_crawl_at'] = timestamp
            manifest.pop('latest_csv', None)
            db.execute('INSERT OR REPLACE INTO records VALUES (?,?,?)',
                       ('meta', 'manifest', json.dumps(manifest, ensure_ascii=False)))
            if purge_index_history:
                db.execute("DELETE FROM records WHERE kind='legacy_indexes'")
        if purge_index_history:
            with archive.connect() as db:
                db.execute('VACUUM')
        for name in ('jsons', 'entries', 'html/posts', 'html/years', 'html/folders'):
            root = directory / name
            if root.exists():
                for path in sorted(root.rglob('*'), reverse=True):
                    if path.is_dir() and not path.is_symlink() and not any(path.iterdir()):
                        path.rmdir()
                if not any(root.iterdir()):
                    root.rmdir()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', default='output')
    parser.add_argument('--directory', help='Clean one archive directory')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--purge-index-history', action='store_true')
    args = parser.parse_args()
    root = Path(args.output_dir)
    directories = [Path(args.directory)] if args.directory else sorted({
        p.parent.resolve() for pattern in ('*/archive.sqlite3', 'collections/*/archive.sqlite3')
        for p in root.glob(pattern)
    })
    failed = False
    for directory in directories:
        try:
            result = cleanup_directory(directory, args.apply, args.purge_index_history)
        except Exception as exc:
            failed = True
            result = {'path': str(directory), 'error': str(exc), 'applied': False}
        print(json.dumps(result, ensure_ascii=False))
    return int(failed)


if __name__ == '__main__':
    raise SystemExit(main())
