"""Shared offline exporter and SQLite-backed HTTP browser."""
import argparse
import html
import json
import mimetypes
import os
import tempfile
import posixpath
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit, quote

from bs4 import BeautifulSoup



def write_single_html(archive_path, pages):
    """Embed complete pages, preserving their styles and relative attachments."""
    converted = {}
    for name, document in pages.items():
        soup = BeautifulSoup(document, 'html.parser')
        for element in soup.select('[href], [src]'):
            for attr in ('href', 'src'):
                value = element.get(attr)
                if not value or value.startswith(('#', 'data:', 'javascript:')):
                    continue
                try:
                    url = urlsplit(value)
                except ValueError:
                    # Retain malformed source links without blocking the archive.
                    continue
                if url.scheme or url.netloc:
                    continue
                target = posixpath.normpath(posixpath.join(posixpath.dirname(name), unquote(url.path)))
                if target in pages and attr == 'href':
                    element['href'] = 'index.html#' + quote(target, safe='')
                    element['data-archive-page'] = target
                    element['data-archive-fragment'] = url.fragment
                else:
                    element[attr] = quote(target, safe='/') + ('?' + url.query if url.query else '') + ('#' + url.fragment if url.fragment else '')
        # The collection landing page previously used an automatic redirect.
        refresh = soup.find('meta', attrs={'http-equiv': 'refresh'})
        if refresh:
            refresh.decompose()
        script = soup.new_tag('script')
        script.string = """document.addEventListener('click', function(e) {
 const a=e.target.closest('a[data-archive-page]');
 if(a && (!a.target || a.target==='_self') && !e.ctrlKey && !e.metaKey && !e.shiftKey && e.button===0) {
 e.preventDefault(); parent.openArchivePage(a.dataset.archivePage,a.dataset.archiveFragment);
 }
});"""
        (soup.body or soup).append(script)
        converted[name] = str(soup)
    initial = 'index.html'
    # Open the root directory directly, just as the old redirect did.
    source = BeautifulSoup(pages.get(initial, ''), 'html.parser')
    refresh = source.find('meta', attrs={'http-equiv': 'refresh'})
    if refresh:
        target = refresh.get('content', '').split('url=')[-1].strip()
        if target in converted:
            initial = target
    document = '''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<title> BBS 归档 </title><style>html,body{margin:0;height:100%;overflow:hidden}iframe{width:100%;height:100%;border:0;display:block}</style>
<iframe id="reader" title="归档内容"></iframe><script>
const pages=PAYLOAD;
const reader=document.getElementById('reader');
const positions={}; let current=''; let fragment='';
function remember(){if(current && reader.contentWindow) positions[current]=reader.contentWindow.scrollY;}
function openArchivePage(page, anchor){remember();fragment=anchor||''; if(location.hash.slice(1)===encodeURIComponent(page)) show(); else location.hash=encodeURIComponent(page);}
function show(){remember();let page;try{page=decodeURIComponent(location.hash.slice(1));}catch(e){} current=pages[page]?page:INITIAL;reader.srcdoc=pages[current];}
reader.addEventListener('load',()=>{document.title=reader.contentDocument.title||'BBS 归档';if(fragment){reader.contentDocument.getElementById(fragment)?.scrollIntoView();fragment='';}else reader.contentWindow.scrollTo(0,positions[current]||0);});
window.addEventListener('hashchange',show);show();
</script></html>'''.replace('INITIAL', json.dumps(initial))
    destination = Path(archive_path) / 'html' / 'index.html'
    destination.parent.mkdir(parents=True, exist_ok=True)
    prefix, suffix = document.split('PAYLOAD', 1)
    descriptor, temporary = tempfile.mkstemp(prefix='.index-', suffix='.tmp', dir=destination.parent)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
            stream.write(prefix)
            for chunk in json.JSONEncoder(ensure_ascii=False).iterencode(converted):
                stream.write(chunk.replace('<', '\\u003c'))
            stream.write(suffix)
            stream.flush()
            os.fsync(stream.fileno())
            os.fchmod(stream.fileno(), 0o644)
        os.replace(temporary, destination)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return str(destination)


def build_pages(path, requested=None):
    from scraper.storage import Archive
    archive = Archive(path, readonly=True)
    manifest = archive.get('meta', 'manifest', {})
    if manifest.get('root_path'):
        from scraper.collection import build_collection_pages
        _, pages = build_collection_pages(manifest['root_path'], str(path.parent), page=requested)
        return pages
    from scraper.step_4_render import build_board_pages
    return build_board_pages(path, requested)


def main():
    parser = argparse.ArgumentParser(description='Browse SQLite BBS archives.')
    parser.add_argument('--output-dir', default='output')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8090)
    args = parser.parse_args()
    root = Path(args.output_dir).resolve()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.respond(False)

        def do_HEAD(self):
            self.respond(True)

        def respond(self, head):
            request_path = unquote(urlsplit(self.path).path).lstrip('/')
            path = (root / request_path).resolve()
            if not path.is_relative_to(root):
                self.send_error(403)
                return
            try:
                if path == root:
                    links = []
                    for db in sorted(root.glob('**/archive.sqlite3')):
                        archive_path = db.parent
                        relative = archive_path.relative_to(root).as_posix()
                        from scraper.storage import Archive
                        manifest = Archive(archive_path, readonly=True).get('meta', 'manifest', {})
                        title = manifest.get('board_name') or manifest.get('title') or relative
                        links.append(f'<li><a href="{html.escape(relative, quote=True)}/html/index.html">{html.escape(title)}</a></li>')
                    data = ('<!doctype html><meta charset=utf-8><title>BBS 归档</title><ul>' + ''.join(links) + '</ul>').encode()
                    content_type = 'text/html; charset=utf-8'
                elif 'attachments' in path.relative_to(root).parts and path.is_file():
                    self.send_response(200)
                    self.send_header('Content-Type', mimetypes.guess_type(path.name)[0] or 'application/octet-stream')
                    self.send_header('Content-Length', str(path.stat().st_size))
                    self.end_headers()
                    if not head:
                        with path.open('rb') as file:
                            import shutil
                            shutil.copyfileobj(file, self.wfile)
                    return
                else:
                    archive_path = next((p for p in (path, *path.parents) if p.is_relative_to(root) and (p / 'archive.sqlite3').is_file()), None)
                    if archive_path is None:
                        self.send_error(404)
                        return
                    relative = path.relative_to(archive_path).as_posix()
                    page = relative.removeprefix('html/')
                    if page in ('', '.', 'html'):
                        self.send_response(302)
                        self.send_header('Location', '/' + archive_path.relative_to(root).as_posix() + '/html/index.html')
                        self.end_headers()
                        return
                    if not page.endswith('.html'):
                        self.send_error(404)
                        return
                    pages = build_pages(archive_path, page)
                    if page not in pages and page.startswith('posts/'):
                        # Ordinary board titles may have changed since a bookmark was made.
                        thread_id = page.split('/')[-1].split('_')[0]
                        page = next((key for key in pages if key.startswith('posts/' + thread_id + '_')), page)
                    if page not in pages:
                        self.send_error(404)
                        return
                    data = pages[page].encode()
                    content_type = 'text/html; charset=utf-8'
                self.send_response(200)
                self.send_header('Content-Type', content_type)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                if not head:
                    self.wfile.write(data)
            except (OSError, ValueError, KeyError) as exc:
                self.log_error('%s', exc)
                self.send_error(500)

    print(f'Browse http://{args.host}:{args.port}/', flush=True)
    ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()


if __name__ == '__main__':
    main()
