"""Build an independent SQLite and offline-HTML sharing snapshot."""
import argparse
import errno
import os
from pathlib import Path
import shutil
import tempfile
from datetime import datetime

from scraper.browser import write_single_html
from scraper.step_4_render import build_board_pages
from scraper.storage import Archive


def _link_or_copy(source, destination):
    if Path(source).is_symlink():
        raise ValueError(f'Attachment symlink requires review: {source}')
    try:
        os.link(source, destination)
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
        shutil.copy2(source, destination)
    return destination


def build_share(output_dir, destination, boards=('1090',)):
    source_root = Path(output_dir).resolve()
    destination = Path(destination).resolve()
    if destination.exists():
        raise FileExistsError(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix='.' + destination.name + '-', dir=destination.parent))
    summaries = []
    try:
        for board in boards:
            if not str(board).isdigit():
                raise ValueError(f'Invalid board ID: {board}')
            source = source_root / str(board)
            target = staging / str(board)
            target.mkdir()
            Archive(source, readonly=True).snapshot(target / 'archive.sqlite3')
            if (source / 'attachments').exists():
                shutil.copytree(source / 'attachments', target / 'attachments', copy_function=_link_or_copy, ignore=shutil.ignore_patterns('.DS_Store', '._*'))
            else:
                (target / 'attachments').mkdir()
            snapshot = Archive(target, readonly=True)
            with snapshot.connect() as db:
                if db.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                    raise ValueError(f'Invalid snapshot for board {board}')
            threads = snapshot.items('threads')
            post_count = sum(len(thread.get('posts', [])) for _, thread in threads)
            manifest = snapshot.get('meta', 'manifest', {})
            thread_stage = manifest.get('stages', {}).get('threads', {})
            captured = manifest.get('last_successful_crawl_at')
            if not captured and thread_stage.get('status') == 'complete':
                captured = thread_stage.get('updated_at')
            captured = captured or '未知'
            summaries.append(f"| {board} | {manifest.get('board_name', board)} | {len(threads)} | {post_count} | {captured[:10]} |")
            write_single_html(target, build_board_pages(target))
            # Render helpers also create empty legacy subdirectories.
            for child in (target / 'html').iterdir():
                if child.is_dir():
                    child.rmdir()
        template = Path(__file__).resolve().parent.parent / 'docs' / 'share-readme.md'
        readme = template.read_text(encoding='utf-8')
        readme = readme.replace('{{EXPORT_DATE}}', datetime.now().strftime('%Y-%m-%d'))
        readme = readme.replace('{{BOARD_STATS}}', '\n'.join(summaries))
        (staging / 'README.md').write_text(readme, encoding='utf-8')
        staging.rename(destination)
    except BaseException:
        shutil.rmtree(staging)
        raise
    return destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', default='output')
    parser.add_argument('--destination', required=True)
    parser.add_argument('--boards', nargs='+', default=['1090'])
    args = parser.parse_args()
    print(build_share(args.output_dir, args.destination, args.boards))


if __name__ == '__main__':
    main()
