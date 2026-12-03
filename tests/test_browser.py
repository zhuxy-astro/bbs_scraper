import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from bs4 import BeautifulSoup

from scraper.browser import write_single_html


class OfflineBrowserTests(unittest.TestCase):
    def test_failed_stream_export_preserves_previous_file(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / 'html/index.html'
            destination.parent.mkdir()
            destination.write_text('previous archive')
            def fail(_):
                yield '{'
                raise OSError('write interrupted')
            with patch.object(json.JSONEncoder, 'iterencode', side_effect=fail):
                with self.assertRaisesRegex(OSError, 'interrupted'):
                    write_single_html(directory, {'index.html': '<p>正文</p>'})
            self.assertEqual(destination.read_text(), 'previous archive')
            self.assertEqual(list(destination.parent.glob('*.tmp')), [])

    def test_last_updated_tracks_successful_crawl_not_export(self):
        from scraper.storage import Archive
        from scraper.step_4_render import build_board_pages
        with tempfile.TemporaryDirectory() as directory:
            archive = Archive(directory)
            archive.put('meta', 'manifest', {'updated_at': '2026-12-03T16:00:00', 'stages': {
                'threads': {'status': 'complete', 'updated_at': '2026-10-22T23:50:04'},
                'render': {'status': 'complete', 'updated_at': '2026-12-03T16:00:00'}
            }})
            archive.put('meta', 'index', [{'id': '42', 'post_date': '2020-01-01', 'last_reply_date': '2020-01-01'}])
            archive.put('threads', '42', {'id': '42', 'title': '主题', 'posts': [
                {'post_time': '2020-01-01 12:00:00', 'content': '正文'}
            ]})
            page = build_board_pages(directory, 'index.html')['index.html']
            self.assertIn('Last updated: 2026-10-22', page)
            self.assertNotIn('2026-12-03', page)

    def test_unlisted_archived_thread_remains_accessible(self):
        from scraper.storage import Archive
        from scraper.step_4_render import build_board_pages
        with tempfile.TemporaryDirectory() as directory:
            archive = Archive(directory)
            archive.put('threads', '42', {'id': '42', 'title': '保留的主题', 'posts': [
                {'post_time': '2020-01-01 12:00:00', 'content': '正文', 'author': 'user'}
            ]})
            pages = build_board_pages(directory, 'posts/42_oldtitle.html')
            self.assertIn('posts/42_2020-01-01_保留的主题.html', pages)
            self.assertIn('index.html', pages)
            self.assertIn('正文', pages['posts/42_2020-01-01_保留的主题.html'])

    def test_export_preserves_text_navigation_and_attachment_paths(self):
        pages = {
            'index.html': '<html><body><a href="years/2020.html">2020</a></body></html>',
            'years/2020.html': '<html><body><a href="../posts/1.html" target="_blank">thread</a></body></html>',
            'posts/1.html': '''<html><head><title>INITIAL PAYLOAD</title></head><body>
                <p>INITIAL PAYLOAD &lt;/script&gt; 中文</p>
                <a href="http://[broken">旧链接</a>
                <a href="../years/2020.html">返回</a>
                <img src="../../attachments/1/image%23one.jpg">
                <a href="../../attachments/1/document%20one.pdf">附件</a>
                </body></html>''',
        }
        with tempfile.TemporaryDirectory() as directory:
            destination = write_single_html(directory, pages)
            document = Path(destination).read_text()
        script = BeautifulSoup(document, 'html.parser').find_all('script')[-1].string
        payload = script.split('const pages=', 1)[1]
        embedded, _ = json.JSONDecoder().raw_decode(payload)
        article = BeautifulSoup(embedded['posts/1.html'], 'html.parser')
        self.assertEqual(article.title.string, 'INITIAL PAYLOAD')
        self.assertEqual(article.p.get_text(), 'INITIAL PAYLOAD </script> 中文')
        self.assertEqual(article.img['src'], '../attachments/1/image%23one.jpg')
        attachment = article.find('a', string='附件')
        self.assertEqual(attachment['href'], '../attachments/1/document%20one.pdf')
        back = article.find('a', string='返回')
        self.assertEqual(back['href'], 'index.html#years%2F2020.html')
        self.assertEqual(back['data-archive-page'], 'years/2020.html')
        year = BeautifulSoup(embedded['years/2020.html'], 'html.parser')
        self.assertEqual(year.a['target'], '_blank')
        self.assertEqual(year.a['href'], 'index.html#posts%2F1.html')
        self.assertIn("a.target==='_self'", year.script.string)
        # Archived text must stay inside the serialized payload, including tags
        # that would otherwise prematurely terminate the containing script.
        self.assertNotIn('</script>', payload)


if __name__ == '__main__':
    unittest.main()
