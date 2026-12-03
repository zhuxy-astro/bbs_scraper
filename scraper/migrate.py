"""Import legacy archives without modifying source files; verify every imported value."""
import argparse
import csv
import json
import os
from pathlib import Path
from scraper.storage import Archive


def migrate_directory(directory):
    directory = Path(directory)
    if Archive.available(directory):
        with Archive(directory, readonly=True).connect() as db:
            if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise ValueError('Existing SQLite integrity check failed')
        return {'path': str(directory), 'status': 'existing database verified and preserved'}
    records = []
    legacy = []
    def add_file(path, kind, key):
        with path.open(encoding='utf-8') as file:
            value = json.load(file)
        records.append((kind, key, value))
        legacy.append(str(path))
        return value
    manifest = {}
    manifest_path = directory / 'manifest.json'
    if not manifest_path.exists():
        manifest_path = directory / 'source_manifest.json'
    if manifest_path.exists():
        manifest = add_file(manifest_path, 'meta', 'manifest')
    is_collection = 'root_path' in manifest or (directory / 'entries').is_dir()
    if is_collection and not manifest.get('nodes'):
        raise ValueError('Collection manifest has no directory tree; preserve legacy files and repair manifest before migration')
    subdir = directory / ('entries' if is_collection else 'jsons')
    for path in sorted(subdir.glob('*.json')):
        add_file(path, 'articles' if is_collection else 'threads', path.stem)
    if not is_collection:
        csv_paths = sorted(directory.glob('*.csv'))
        latest = directory / manifest.get('latest_csv', '')
        if latest not in csv_paths and csv_paths:
            latest = csv_paths[-1]
        for path in csv_paths:
            with path.open(encoding='utf-8', newline='') as file:
                rows = list(csv.DictReader(file))
            records.append(('legacy_indexes', path.name, rows))
            legacy.append(str(path))
            if path == latest:
                records.append(('meta', 'index', rows))
                if not manifest:
                    name = path.stem.split('_')[1] if '_' in path.stem else directory.name
                    records.append(('meta', 'manifest', {'board_id': directory.name, 'board_name': name, 'archive_type': 'board', 'source_url': f'https://bbs.pku.edu.cn/v2/thread.php?bid={directory.name}'}))
    for path in sorted(directory.glob('*failures.json')):
        value = add_file(path, 'meta', path.stem)
    if not records:
        return {'path': str(directory), 'status': 'no legacy data'}
    temp = directory / '.sqlite-migration'
    temp.mkdir(exist_ok=True)
    target = temp / 'archive.sqlite3'
    if target.exists():
        target.unlink()
    archive = Archive(temp)
    try:
        for kind, key, value in records:
            archive.put(kind, key, value)
        for kind, key, value in records:
            if archive.get(kind, key) != value:
                raise ValueError(f'Migration verification failed: {kind}/{key}')
        with archive.connect() as db:
            if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise ValueError('SQLite integrity check failed')
        os.replace(target, directory / 'archive.sqlite3')
    finally:
        if target.exists():
            target.unlink()
        temp.rmdir()
    return {'path': str(directory), 'status': 'verified', 'records': len(records), 'legacy_files_preserved': legacy}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', default='output')
    args = parser.parse_args()
    root = Path(args.output_dir)
    directories = sorted({p.parent for pattern in ('*/jsons', '*/manifest.json', 'collections/*/entries', 'collections/*/manifest.json') for p in root.glob(pattern)})
    failed = False
    for directory in directories:
        try:
            result = migrate_directory(directory)
        except Exception as exc:
            failed = True
            result = {'path': str(directory), 'status': 'failed', 'error': str(exc)}
        print(json.dumps(result, ensure_ascii=False))
    return int(failed)


if __name__ == '__main__':
    raise SystemExit(main())
