# scraper/step_4_render.py
import argparse
from alive_progress import alive_bar
import csv
import json
import logging
import os
import re
import sys
from datetime import datetime
from functools import lru_cache
from urllib.parse import urljoin, unquote

from jinja2 import Environment, FileSystemLoader

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
import config
from scraper.utils import (
    atomic_write_text,
    get_board_path,
    load_board_manifest,
    sanitize_filename,
    update_board_manifest,
)


@lru_cache(maxsize=4)
def _template_environment(templates_dir):
    return Environment(loader=FileSystemLoader(templates_dir))


def _decode_link(match):
    """Decodes a 'jump-to.php' URL from a regex match."""
    url = match.group(1)
    return unquote(url)


def render_thread_to_html(thread_data, board_path, board_name, pages=None):
    """Renders a single thread into an HTML file."""
    if not thread_data or not thread_data.get('id'):
        return None

    templates_dir = getattr(config, 'TEMPLATES_DIR', 'templates')
    env = _template_environment(templates_dir)
    template = env.get_template('thread.html')

    # Process attachments to add local path and image flag
    for post in thread_data.get('posts', []):
        if post.get('content'):
            # Replace escaped newlines with HTML line breaks
            post['content'] = post['content'].replace('\n', '<br>\n')

            # Find and replace jump-to.php links
            jump_to_pattern = r'href="jump-to\.php\?url=([^"]+)"'
            post['content'] = re.sub(jump_to_pattern, lambda m: f'href="{_decode_link(m)}"', post['content'])

        if post.get('attachments'):
            for att in post['attachments']:
                att['is_image'] = att['filename'].lower().endswith(('.png', '.jpg', '.jpeg', '.gif', '.bmp'))

                # Check if the attachment file actually exists locally
                local_filepath = os.path.join(
                    board_path, config.ATTACHMENT_DIR_NAME, thread_data["id"], att["filename"])
                att['exists'] = os.path.exists(local_filepath)

                # Relative path from html/posts/xxx.html to attachments/thread_id/file
                att['local_path'] = f'../../{config.ATTACHMENT_DIR_NAME}/{thread_data["id"]}/{att["filename"]}'

    html_dir = os.path.join(board_path, config.HTML_DIR_NAME)
    posts_dir = os.path.join(html_dir, 'posts')
    os.makedirs(posts_dir, exist_ok=True)

    if thread_data.get('posts') and thread_data['posts'][0].get('post_time') != 'N/A':
        date = thread_data['posts'][0]['post_time'].split(' ')[0]
    else:
        date = 'nodate'
    sanitized_title = sanitize_filename(thread_data['title'])
    html_filename = f"{thread_data['id']}_{date}_{sanitized_title[:50]}.html"
    html_filepath = os.path.join(posts_dir, html_filename)

    logging.info(f"Rendering thread HTML to {html_filepath}")
    rendered_html = template.render(thread=thread_data, config=config, board_name=board_name)
    if pages is not None:
        pages[f"posts/{html_filename}"] = rendered_html
    else:
        atomic_write_text(html_filepath, rendered_html, mode=0o644)
    return html_filename


def render_indices(all_threads_metadata, board_path, board_name, board_url, pages=None, update_date="未知"):
    """Renders the main index and per-year index HTML files for a board."""
    if not all_threads_metadata:
        print("No thread metadata to render indices.")
        return

    templates_dir = getattr(config, 'TEMPLATES_DIR', 'templates')
    env = _template_environment(templates_dir)
    html_dir = os.path.join(board_path, config.HTML_DIR_NAME)
    years_dir = os.path.join(html_dir, 'years')
    os.makedirs(years_dir, exist_ok=True)

    # Group threads by year
    threads_by_year = {}
    for thread_meta in all_threads_metadata:
        try:
            year = datetime.strptime(thread_meta['post_date'], '%Y-%m-%d').year
            if year not in threads_by_year:
                threads_by_year[year] = []
            threads_by_year[year].append(thread_meta)
        except (ValueError, TypeError):
            continue

    sorted_years = sorted(threads_by_year.keys(), reverse=True)

    # Render per-year index files
    year_template = env.get_template('index_year.html')
    for year in sorted_years:
        year_index_filepath = os.path.join(years_dir, f'index_{year}.html')
        print(f"Rendering year index HTML to {year_index_filepath}")

        # Sort threads within the year by last reply date
        threads_for_year = sorted(threads_by_year[year], key=lambda x: x['last_reply_date'], reverse=True)

        rendered_html = year_template.render(
            threads=threads_for_year,
            board_name=board_name,
            year=year
        )
        if pages is not None:
            pages[f"years/index_{year}.html"] = rendered_html
        else:
            atomic_write_text(year_index_filepath, rendered_html, mode=0o644)

    # Render the main index file linking to the year files
    main_template = env.get_template('index_main.html')
    main_index_filepath = os.path.join(html_dir, 'index.html')
    print(f"Rendering main index HTML to {main_index_filepath}")
    rendered_main_html = main_template.render(
        board_name=board_name,
        years=sorted_years,
        board_url=board_url,
        update_date=update_date
    )
    if pages is not None:
        pages["index.html"] = rendered_main_html
    else:
        atomic_write_text(main_index_filepath, rendered_main_html, mode=0o644)


def build_board_pages(board_path, requested=None):
    from scraper.storage import Archive
    archive = Archive(board_path, readonly=True)
    manifest = archive.get("meta", "manifest", {})
    rows = archive.get("meta", "index", [])
    crawl_time = manifest.get("last_successful_crawl_at")
    if not crawl_time:
        threads_stage = manifest.get("stages", {}).get("threads", {})
        if threads_stage.get("status") == "complete":
            crawl_time = threads_stage.get("updated_at")
    if not crawl_time:
        legacy_name = manifest.get("latest_csv", "")
        if not legacy_name:
            with archive.connect() as db:
                legacy_row = db.execute("SELECT key FROM records WHERE kind='legacy_indexes' ORDER BY key DESC LIMIT 1").fetchone()
            legacy_name = legacy_row[0] if legacy_row else ""
        timestamp = re.search(r"_(\d{8})\d{6}\.csv$", legacy_name)
        if timestamp:
            crawl_time = datetime.strptime(timestamp.group(1), "%Y%m%d").date().isoformat()
    update_date = crawl_time[:10] if crawl_time else "未知"
    pages = {}
    rendered = []
    with archive.connect() as db:
        summaries = {
            key: (title, post_time)
            for key, title, post_time in db.execute(
                "SELECT key, json_extract(value, '$.title'), "
                "json_extract(value, '$.posts[0].post_time') FROM records WHERE kind='threads'"
            )
        }
    for row in rows:
        summary = summaries.get(str(row["id"]))
        if summary is None:
            continue
        title, post_time = summary
        date = post_time.split(" ")[0] if post_time and post_time != "N/A" else "nodate"
        filename = f"{row['id']}_{date}_{sanitize_filename(title)[:50]}.html"
        row = dict(row, html_filename=filename)
        if requested is None or requested == "posts/" + filename or (
            requested.startswith("posts/") and requested.split("/")[-1].split("_")[0] == str(row["id"])
        ):
            thread = archive.get("threads", str(row["id"]))
            render_thread_to_html(thread, str(board_path), manifest.get("board_name", "unknown"), pages)
        rendered.append(row)
    listed_ids = {str(row["id"]) for row in rows}
    requested_id = requested.split("/")[-1].split("_")[0] if requested and requested.startswith("posts/") else None
    for thread_id in summaries.keys() - listed_ids:
        if requested is None or requested_id == thread_id:
            render_thread_to_html(archive.get("threads", thread_id), str(board_path),
                                  manifest.get("board_name", "unknown"), pages)
    render_indices(rendered, str(board_path), manifest.get("board_name", "unknown"),
                   manifest.get("source_url", ""), pages, update_date=update_date)
    if "index.html" not in pages:
        pages["index.html"] = "<!doctype html><meta charset=utf-8><p>暂无已归档帖子</p>"
    return pages


def render_board(board_id):
    from scraper.browser import write_single_html
    board_path = get_board_path(board_id)
    return write_single_html(board_path, build_board_pages(board_path))


def main():
    from scraper.browser import write_single_html
    parser = argparse.ArgumentParser(description="Export a board as a single offline HTML.")
    parser.add_argument("--board_id", type=int, default=config.BOARD_ID)
    args = parser.parse_args()
    render_board(args.board_id)
    return 0


if __name__ == '__main__':
    sys.exit(main())
