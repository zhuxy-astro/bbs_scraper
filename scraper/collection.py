"""Crawl and render a PKU BBS collection (精华区) independently of board threads."""

import argparse
import base64
import copy
import hashlib
import html
import json
import logging
import mimetypes
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path, PurePosixPath
from urllib.parse import parse_qs, unquote, urljoin, urlparse

from alive_progress import alive_bar
from bs4 import BeautifulSoup
from jinja2 import Environment, FileSystemLoader

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
import config
from scraper.storage import Archive
from scraper.step_2_thread import extract_inline_images
from scraper.utils import (
    ATTACHMENT_RETRY_DELAYS,
    FetchRetryError,
    PAGE_RETRY_DELAYS,
    atomic_write_bytes,
    atomic_write_json,
    atomic_write_text,
    fetch_with_retry,
    normalize_attachment_url,
    sanitize_filename,
)


COLLECTION_URL = urljoin(config.BASE_URL, "collection.php")
COLLECTION_READ_URL = urljoin(config.BASE_URL, "collection-read.php")
COLLECTION_FORMAT_VERSION = 2


def normalize_collection_path(raw_path):
    """Return a safe, canonical BBS collection path."""
    path = unquote((raw_path or "").strip()).strip("/")
    parts = PurePosixPath(path).parts
    if not path or any(part in {"", ".", ".."} for part in parts):
        raise ValueError(f"Invalid collection path: {raw_path!r}")
    return "/".join(parts)


def node_id(path):
    return hashlib.sha1(path.encode("utf-8")).hexdigest()[:16]


def collection_slug(path):
    readable = sanitize_filename(path.replace("/", "_")).strip("._")
    return readable or node_id(path)


def get_collection_path(root_path, output_dir=None):
    base = output_dir or os.path.join(config.OUTPUT_DIR, "collections")
    path = os.path.join(base, collection_slug(normalize_collection_path(root_path)))
    os.makedirs(path, exist_ok=True)
    return path


def _path_from_href(href):
    values = parse_qs(urlparse(href or "").query).get("path")
    return normalize_collection_path(values[0]) if values else None


def parse_directory_page(html, current_path):
    """Parse one collection directory page into directly contained entries."""
    soup = BeautifulSoup(html, "html.parser")
    if soup.select_one("#page-login"):
        raise RuntimeError("BBS returned the login page.")

    title = None
    breadcrumb_links = soup.select(".breadcrumb-trail a[href*='collection.php']")
    if breadcrumb_links:
        title = breadcrumb_links[-1].get_text(" ", strip=True)
    if not title and soup.title:
        title = soup.title.get_text(" ", strip=True).split(" - ")[0]

    entries = []
    for index, item in enumerate(soup.select(".collection-item"), start=1):
        link = item.select_one("a.item-name[href]")
        if not link:
            continue
        href = link.get("href", "")
        child_path = _path_from_href(href)
        if not child_path or child_path == current_path:
            continue
        parsed_path = urlparse(href).path.rsplit("/", 1)[-1]
        if parsed_path == "collection.php":
            entry_type = "directory"
        elif parsed_path == "collection-read.php":
            entry_type = "article"
        else:
            continue

        author_link = item.select_one("a.item-author")
        time_link = item.select_one("a.item-time")
        id_link = item.select_one("a.item-id")
        entries.append(
            {
                "id": node_id(child_path),
                "type": entry_type,
                "path": child_path,
                "title": link.get_text(" ", strip=True) or PurePosixPath(child_path).name,
                "author": author_link.get_text(" ", strip=True) if author_link else "",
                "time": time_link.get_text(" ", strip=True) if time_link else "",
                "position": (
                    id_link.get_text(" ", strip=True) if id_link else str(index)
                ),
                "url": urljoin(config.BASE_URL, href),
            }
        )
    return title or PurePosixPath(current_path).name, entries


def _attachment_filename(url, label, fallback_index):
    name = sanitize_filename((label or "").strip())
    if not name:
        name = sanitize_filename(os.path.basename(unquote(urlparse(url).path)))
    if not name:
        name = f"attachment_{fallback_index}"
    return name


def _url_attachment(url, label, index):
    normalized_url = normalize_attachment_url(url)
    attachment = {
        "type": "url",
        "url": normalized_url,
        "filename": _attachment_filename(normalized_url, label, index),
    }
    if normalized_url != url:
        attachment["original_url"] = url
    return attachment


def parse_article_page(html, path, url=None):
    """Parse a collection article. Collection articles have no replies."""
    soup = BeautifulSoup(html, "html.parser")
    container = soup.select_one("#collection-read")
    if not container:
        raise ValueError("Missing #collection-read article container.")

    title_element = container.select_one("header h3")
    body = container.select_one(".file-read")
    if not title_element or not body:
        raise ValueError("Incomplete collection article.")

    author = ""
    author_link = container.select_one("header .sender a")
    if author_link:
        author = author_link.get_text(" ", strip=True)
    sender = container.select_one("header .sender")
    if not author and sender:
        author = re.sub(r"^\s*创建人[：:]\s*", "", sender.get_text(" ", strip=True))

    modified_time = ""
    right_text = container.select_one("header .right")
    if right_text:
        match = re.search(
            r"(\d{4}-\d{1,2}-\d{1,2}\s+\d{2}:\d{2}:\d{2})",
            right_text.get_text(" ", strip=True),
        )
        modified_time = match.group(1) if match else ""

    attachments = extract_inline_images(body, 1)
    seen_urls = set()
    for element in body.select("a[href], img[src]"):
        attr = "href" if element.name == "a" else "src"
        raw_url = element.get(attr)
        if not raw_url or raw_url.startswith(("data:", "#", "javascript:")):
            continue
        absolute_url = urljoin(url or COLLECTION_READ_URL, raw_url)
        parsed = urlparse(absolute_url)
        looks_like_attachment = (
            "attach" in parsed.path.lower()
            or "attachment" in parsed.path.lower()
            or element.has_attr("download")
        )
        if not looks_like_attachment or absolute_url in seen_urls:
            continue
        seen_urls.add(absolute_url)
        label = element.get_text(" ", strip=True) if element.name == "a" else ""
        attachments.append(
            _url_attachment(absolute_url, label, len(attachments) + 1)
        )

    # Normal collection attachments are siblings of .file-read rather than
    # descendants of it.  The second highslide link for images is only a
    # preview duplicate and must not become another attachment.
    for link in container.select(".attachment li a[href]"):
        if "highslide" in link.get("class", []):
            continue
        absolute_url = urljoin(url or COLLECTION_READ_URL, link["href"])
        normalized_url = normalize_attachment_url(absolute_url)
        if absolute_url in seen_urls or normalized_url in seen_urls:
            continue
        seen_urls.add(absolute_url)
        seen_urls.add(normalized_url)
        attachments.append(
            _url_attachment(
                absolute_url,
                link.get_text(" ", strip=True),
                len(attachments) + 1,
            )
        )

    return {
        "parser_version": COLLECTION_FORMAT_VERSION,
        "id": node_id(path),
        "type": "article",
        "path": path,
        "url": url or f"{COLLECTION_READ_URL}?path={path}",
        "title": title_element.get_text(" ", strip=True),
        "author": author,
        "modified_time": modified_time,
        "content": body.decode_contents().strip(),
        "attachments": attachments,
    }


def _write_json(path, data):
    atomic_write_json(path, data)


def _reuse_previous_subtree(previous_nodes, nodes, root_id, parent_id, listed_meta):
    """Copy a complete previous subtree, returning the number of reused nodes."""
    subtree_ids = []
    pending = [root_id]
    seen = set()
    while pending:
        current_id = pending.pop()
        if current_id in seen:
            continue
        previous_node = previous_nodes.get(current_id)
        if previous_node is None:
            return 0
        seen.add(current_id)
        subtree_ids.append(current_id)
        if previous_node.get("type") == "directory":
            pending.extend(previous_node.get("children", []))

    for current_id in subtree_ids:
        nodes[current_id] = copy.deepcopy(previous_nodes[current_id])

    root = nodes[root_id]
    root["parent_id"] = parent_id
    for key in ("path", "url", "title", "author", "time", "position"):
        if key in listed_meta:
            root[key] = listed_meta[key]
    return len(subtree_ids)


def crawl_collection(
    root_path, output_dir=None, mode="update", delay=0.5, fast=False
):
    root_path = normalize_collection_path(root_path)
    if fast and mode != "update":
        raise ValueError("Fast collection crawl is only available in update mode.")
    collection_path = get_collection_path(root_path, output_dir)
    store = _collection_store(collection_path)
    previous = store.get("meta", "manifest", {}) if mode == "update" else {}
    previous_nodes = previous.get("nodes", {})

    nodes = {}
    visited = set()
    stack = [(root_path, None, None)]
    while stack:
        current_path, parent_id, listed_meta = stack.pop()
        current_id = node_id(current_path)
        if current_path in visited:
            continue
        visited.add(current_path)

        directory_url = f"{COLLECTION_URL}?path={current_path}"
        logging.info("Crawling collection directory %s", directory_url)
        try:
            response, _ = fetch_with_retry(directory_url, timeout=180)
            directory_title, children = parse_directory_page(
                response.text, current_path
            )
            node = {
                "id": current_id,
                "type": "directory",
                "path": current_path,
                "url": response.url,
                "title": (
                    listed_meta.get("title")
                    if listed_meta
                    else directory_title
                ),
                "author": listed_meta.get("author", "") if listed_meta else "",
                "time": listed_meta.get("time", "") if listed_meta else "",
                "parent_id": parent_id,
                "children": [child["id"] for child in children],
                "empty": not children,
                "error": None,
            }
        except Exception as exc:
            logging.exception("Failed collection directory %s", current_path)
            node = {
                "id": current_id,
                "type": "directory",
                "path": current_path,
                "url": directory_url,
                "title": (
                    listed_meta.get("title")
                    if listed_meta
                    else PurePosixPath(current_path).name
                ),
                "author": listed_meta.get("author", "") if listed_meta else "",
                "time": listed_meta.get("time", "") if listed_meta else "",
                "parent_id": parent_id,
                "children": [],
                "empty": False,
                "error": str(exc),
                "attempts": getattr(exc, "attempts", 1),
            }
            children = []
        nodes[current_id] = node

        for child in reversed(children):
            child["parent_id"] = current_id
            if child["type"] == "directory":
                previous_child = previous_nodes.get(child["id"], {})
                if (
                    fast
                    and current_path == root_path
                    and bool(child.get("time"))
                    and not previous_child.get("error")
                    and previous_child.get("time") == child.get("time")
                ):
                    reused = _reuse_previous_subtree(
                        previous_nodes,
                        nodes,
                        child["id"],
                        current_id,
                        child,
                    )
                    if reused:
                        logging.info(
                            "Fast update: reused %s nodes below unchanged "
                            "first-level directory %s",
                            reused,
                            child["path"],
                        )
                        continue
                stack.append((child["path"], current_id, child))
                continue

            article = None
            listing_changed = (
                previous_nodes.get(child["id"], {}).get("time") != child.get("time")
            )
            if mode == "update" and not listing_changed:
                article = store.get("articles", child["id"])
                if article and article.get("parser_version") != COLLECTION_FORMAT_VERSION:
                    article = None
            if article is None:
                try:
                    logging.info("Crawling collection article %s", child["url"])
                    response, _ = fetch_with_retry(child["url"], timeout=180)
                    article = parse_article_page(
                        response.text, child["path"], response.url
                    )
                    store.put("articles", child["id"], article)
                except Exception as exc:
                    logging.exception("Failed collection article %s", child["path"])
                    child["error"] = str(exc)
                    child["attempts"] = getattr(exc, "attempts", 1)
            child["parent_id"] = current_id
            child["error"] = child.get("error")
            if article:
                child["title"] = article.get("title") or child["title"]
                child["author"] = article.get("author") or child["author"]
                child["time"] = article.get("modified_time") or child["time"]
                child["attachments"] = len(article.get("attachments", []))
            elif child["id"] in previous_nodes:
                child["attachments"] = previous_nodes[child["id"]].get(
                    "attachments", 0
                )
            nodes[child["id"]] = child
            if delay:
                time.sleep(delay)
        if delay and children:
            time.sleep(delay)

    manifest = {
        "format_version": COLLECTION_FORMAT_VERSION,
        "root_path": root_path,
        "root_id": node_id(root_path),
        "title": nodes[node_id(root_path)]["title"],
        "source_url": f"{COLLECTION_URL}?path={root_path}",
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "update_strategy": "first_level_fast" if fast else "full_recursive",
        "nodes": nodes,
    }
    store.put("meta", "manifest", manifest)
    return manifest, collection_path


def _unique_filepath(directory, filename, used):
    filename = sanitize_filename(filename) or "attachment"
    stem, suffix = os.path.splitext(filename)
    candidate = filename
    counter = 2
    while candidate.lower() in used:
        candidate = f"{stem}_{counter}{suffix}"
        counter += 1
    used.add(candidate.lower())
    return os.path.join(directory, candidate), candidate


def download_collection_attachments(root_path, output_dir=None, mode="update"):
    collection_path = get_collection_path(root_path, output_dir)
    if not Archive.available(collection_path):
        raise RuntimeError("Collection database missing. Run migrate or crawl first.")
    store = _collection_store(collection_path)
    manifest = store.get("meta", "manifest")
    if manifest is None:
        raise ValueError("Collection has no manifest. Run crawl first.")

    article_nodes = [
        node for node in manifest["nodes"].values() if node["type"] == "article"
    ]
    downloaded_count = 0
    skipped_count = 0
    failed = []
    with alive_bar(len(article_nodes)) as bar:
        for node in article_nodes:
            article = store.get("articles", node["id"])
            if article is None:
                bar()
                continue
            attachment_dir = os.path.join(
                collection_path, config.ATTACHMENT_DIR_NAME, node["id"]
            )
            used = set()
            modified = False
            for attachment in article.get("attachments", []):
                original_url = attachment.get("url")
                if original_url:
                    attachment["url"] = normalize_attachment_url(original_url)
                    if attachment["url"] != original_url:
                        attachment.setdefault("original_url", original_url)
                filepath, filename = _unique_filepath(
                    attachment_dir, attachment.get("filename", ""), used
                )
                attachment["filename"] = filename
                attachment["local_filename"] = filename
                if mode == "update" and os.path.exists(filepath):
                    os.chmod(filepath, 0o644)
                    attachment["saved"] = True
                    attachment.pop("data", None)
                    attachment.pop("error", None)
                    modified = True
                    skipped_count += 1
                    continue
                os.makedirs(attachment_dir, exist_ok=True)
                try:
                    if attachment.get("type") == "base64":
                        _, encoded = attachment["data"].split(",", 1)
                        payload = base64.b64decode(encoded)
                    else:
                        response, attempts = fetch_with_retry(
                            attachment["url"],
                            delays=ATTACHMENT_RETRY_DELAYS,
                            timeout=180,
                        )
                        payload = response.content
                    atomic_write_bytes(filepath, payload, mode=0o644)
                    attachment["saved"] = True
                    attachment["attempts"] = (
                        attempts if attachment.get("type") != "base64" else 1
                    )
                    attachment.pop("data", None)
                    attachment.pop("error", None)
                    modified = True
                    downloaded_count += 1
                except Exception as exc:
                    attempts = getattr(exc, "attempts", 1)
                    logging.error(
                        "Failed attachment %s after %s attempt(s): %s",
                        attachment.get("url") or attachment.get("filename"),
                        attempts,
                        exc,
                    )
                    attachment["saved"] = False
                    attachment["attempts"] = attempts
                    attachment["error"] = str(exc)
                    modified = True
                    failed.append(
                        {
                            "article": node["path"],
                            "filename": filename,
                            "url": attachment.get("url"),
                            "original_url": attachment.get("original_url"),
                            "attempts": attempts,
                            "error": str(exc),
                        }
                    )
            if modified:
                store.put("articles", node["id"], article)
            bar()
    store.put("meta", "attachment_failures", {
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "failures": failed,
    })
    print(
        "Attachments: "
        f"{downloaded_count} downloaded, {skipped_count} already present, "
        f"{len(failed)} failed."
    )
    if failed:
        print(f"Failure details are stored in {store.db_path}")
    return len(failed)


def _breadcrumbs(node, nodes):
    result = []
    current = node
    seen = set()
    while current and current["id"] not in seen:
        seen.add(current["id"])
        result.append(current)
        current = nodes.get(current.get("parent_id"))
    return list(reversed(result))


def _prepare_article_html(article, collection_path):
    article = copy.deepcopy(article)
    soup = BeautifulSoup(f"<div>{article.get('content', '')}</div>", "html.parser")
    wrapper = soup.div
    by_url = {
        attachment.get("url"): attachment
        for attachment in article.get("attachments", [])
        if attachment.get("url")
    }
    for element in wrapper.select("[href], [src]"):
        attr = "href" if element.has_attr("href") else "src"
        raw = element.get(attr)
        absolute = urljoin(article.get("url", COLLECTION_READ_URL), raw)
        attachment = by_url.get(absolute)
        if attachment and attachment.get("saved"):
            element[attr] = (
                f"../../{config.ATTACHMENT_DIR_NAME}/{article['id']}/"
                f"{attachment['local_filename']}"
            )
        elif raw and not raw.startswith(("data:", "#", "javascript:")):
            element[attr] = absolute
    article["content"] = wrapper.decode_contents()

    for attachment in article.get("attachments", []):
        filename = attachment.get("local_filename") or attachment.get("filename", "")
        attachment["is_image"] = (
            mimetypes.guess_type(filename)[0] or ""
        ).startswith("image/")
        attachment["local_path"] = (
            f"../../{config.ATTACHMENT_DIR_NAME}/{article['id']}/{filename}"
        )
        attachment["exists"] = bool(
            attachment.get("saved")
            and os.path.exists(
                os.path.join(
                    collection_path,
                    config.ATTACHMENT_DIR_NAME,
                    article["id"],
                    filename,
                )
            )
        )
    return article


def _collection_store(collection_path):
    if not Archive.available(collection_path) and os.path.exists(
        os.path.join(collection_path, "manifest.json")
    ):
        raise RuntimeError("Legacy collection found. Run python -m scraper.migrate first.")
    return Archive(collection_path)


def build_collection_pages(root_path, output_dir=None, page=None):
    collection_path = get_collection_path(root_path, output_dir)
    if not Archive.available(collection_path):
        raise RuntimeError("Collection database missing. Run migrate or crawl first.")
    store = Archive(collection_path, readonly=True)
    manifest = store.get("meta", "manifest")
    if manifest is None:
        raise ValueError("Collection has no manifest. Run crawl first.")
    nodes = manifest["nodes"]
    env = Environment(loader=FileSystemLoader(config.TEMPLATES_DIR), autoescape=True)
    folder_template = env.get_template("collection_folder.html")
    article_template = env.get_template("collection_article.html")
    pages = {}
    root_target = f"folders/{manifest['root_id']}.html"
    for node in nodes.values():
        filename = f"{'folders' if node['type'] == 'directory' else 'posts'}/{node['id']}.html"
        if page is not None and filename != page and not (page == "index.html" and filename == root_target):
            continue
        crumbs = _breadcrumbs(node, nodes)
        if node["type"] == "directory":
            children = [nodes[key] for key in node.get("children", []) if key in nodes]
            rendered = folder_template.render(
                manifest=manifest, folder=node, children=children,
                breadcrumbs=crumbs, is_root=node["id"] == manifest["root_id"],
            )
        else:
            article = store.get("articles", node["id"])
            if article is None:
                continue
            rendered = article_template.render(
                manifest=manifest, node=node,
                article=_prepare_article_html(article, collection_path), breadcrumbs=crumbs,
            )
        pages[filename] = rendered
    # Render the actual root folder as the index too, avoiding redirect-only pages
    # in the single-file reader.
    if root_target in pages:
        pages["index.html"] = pages[root_target].replace('href="../', 'href="').replace('src="../', 'src="')
    return collection_path, pages


def render_collection(root_path, output_dir=None):
    from scraper.browser import write_single_html
    collection_path, pages = build_collection_pages(root_path, output_dir)
    return write_single_html(collection_path, pages)


def main():
    parser = argparse.ArgumentParser(description="Crawl and render a BBS collection.")
    parser.add_argument(
        "command", choices=["crawl", "attachments", "render", "all"]
    )
    parser.add_argument(
        "--path",
        required=True,
        help="Collection path from the source URL (example placeholder: groups/EXAMPLE_GROUP/MANYATTA)",
    )
    parser.add_argument("--output_dir", help="Override output/collections.")
    parser.add_argument(
        "--mode",
        choices=["overwrite", "update"],
        default=config.RUN_MODE,
    )
    parser.add_argument("--delay", type=float, default=0.5)
    parser.add_argument(
        "--fast",
        action="store_true",
        help=(
            "In update mode, trust first-level directory timestamps and reuse "
            "unchanged subtrees without recursively checking them."
        ),
    )
    args = parser.parse_args()
    if args.fast and args.mode != "update":
        parser.error("--fast can only be used with --mode update")

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )
    exit_code = 0
    if args.command in {"crawl", "all"}:
        manifest, target = crawl_collection(
            args.path, args.output_dir, args.mode, args.delay, args.fast
        )
        print(f"Crawled {len(manifest['nodes'])} collection nodes into {target}")
        crawl_failures = sum(
            bool(node.get("error")) for node in manifest["nodes"].values()
        )
        if crawl_failures:
            print(f"Collection crawl finished with {crawl_failures} failed node(s).")
            exit_code = 1
    if args.command in {"attachments", "all"}:
        attachment_failures = download_collection_attachments(
            args.path, args.output_dir, args.mode
        )
        if attachment_failures:
            exit_code = 1
    if args.command in {"render", "all"}:
        index = render_collection(args.path, args.output_dir)
        print(f"Rendered collection HTML: {index}")
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
