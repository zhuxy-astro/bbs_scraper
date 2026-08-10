# scraper/step_3_download_attachments.py
import argparse
from alive_progress import alive_bar
import base64
import json
import logging
import os
import sys

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
import config
from scraper.utils import (
    ATTACHMENT_RETRY_DELAYS,
    atomic_write_bytes,
    atomic_write_json,
    fetch_with_retry,
    get_board_path,
    normalize_attachment_url,
    sanitize_filename,
    update_board_manifest,
)


def download_attachments(thread_data, board_path, run_mode, failure_sink=None):
    """Downloads attachments for a given thread."""
    if not thread_data or not thread_data.get('id'):
        return False

    # Flatten the list of all attachments from all posts
    all_attachments = [att for post in thread_data.get('posts', []) for att in post.get('attachments', [])]

    if not all_attachments:
        return False  # No attachments in this thread, so do nothing.

    # Create directory only if there are attachments
    attachment_dir = os.path.join(board_path, config.ATTACHMENT_DIR_NAME, thread_data['id'])
    os.makedirs(attachment_dir, exist_ok=True)
    modified = False

    for attachment in all_attachments:
        filename = sanitize_filename(attachment['filename'])
        attachment['filename'] = filename
        filepath = os.path.join(attachment_dir, filename)

        if run_mode == 'update' and os.path.exists(filepath):
            logging.info(f"Attachment {filename} already exists. Skipping download in update mode.")
            os.chmod(filepath, 0o644)
            attachment['saved'] = True
            attachment.pop('error', None)
            if attachment.get('type') == 'base64' and attachment.pop('data', None):
                attachment['type'] = 'inline_file'
            modified = True
            continue

        try:
            if attachment['type'] == 'url':
                old_url = attachment['url']
                attachment['url'] = normalize_attachment_url(old_url)
                if old_url != attachment['url']:
                    attachment.setdefault('original_url', old_url)
                logging.info(f"Downloading attachment {attachment['url']} to {filepath}")
                response, attempts = fetch_with_retry(
                    attachment['url'],
                    timeout=60,
                    delays=ATTACHMENT_RETRY_DELAYS,
                )
                atomic_write_bytes(filepath, response.content, mode=0o644)
            elif attachment['type'] == 'base64':
                logging.info(f"Saving base64 attachment to {filepath}")
                header, encoded = attachment['data'].split(',', 1)
                data = base64.b64decode(encoded)
                atomic_write_bytes(filepath, data, mode=0o644)
                attempts = 1
                attachment.pop('data', None)
                attachment['type'] = 'inline_file'
            attachment['saved'] = True
            attachment['attempts'] = attempts
            attachment.pop('error', None)
            modified = True
        except Exception as e:
            attempts = getattr(e, 'attempts', 1)
            attachment['saved'] = False
            attachment['attempts'] = attempts
            attachment['error'] = str(e)
            modified = True
            failure = {
                'thread_id': thread_data['id'],
                'filename': filename,
                'url': attachment.get('url'),
                'original_url': attachment.get('original_url'),
                'attempts': attempts,
                'error': str(e),
            }
            if failure_sink is not None:
                failure_sink.append(failure)
            logging.error(
                "Failed attachment %s after %s attempt(s): %s",
                attachment.get('url', 'N/A'),
                attempts,
                e,
            )

    return modified


def main():
    parser = argparse.ArgumentParser(description="Step 3: Download attachments from JSON files.")
    parser.add_argument("--board_id", type=int, default=config.BOARD_ID, help="The board ID.")
    parser.add_argument("--mode", type=str, default=config.RUN_MODE, choices=['overwrite', 'update'],
                        help="Run mode: 'overwrite' or 'update'.")
    args = parser.parse_args()

    logging.basicConfig(filename=f'output/{args.board_id}/step_3.log', filemode='w', encoding='utf-8',
                        level=logging.DEBUG, format='%(asctime)s %(levelname)s %(funcName)s(%(lineno)d) %(message)s')

    print("--- Running Step 3: Download Attachments ---")

    board_path = get_board_path(args.board_id)
    json_dir = os.path.join(board_path, config.JSON_DIR_NAME)

    if not os.path.isdir(json_dir):
        print(f"JSON directory not found at {json_dir}. Please run Step 2 first.")
        return 1

    json_files = [f for f in os.listdir(json_dir) if f.endswith('.json')]

    failures = []
    changed_threads = 0
    with alive_bar(len(json_files)) as bar:
        for i, json_filename in enumerate(json_files):
            logging.info(f"\n--- Processing file {i + 1}/{len(json_files)}: {json_filename} ---")
            json_filepath = os.path.join(json_dir, json_filename)

            with open(json_filepath, 'r', encoding='utf-8') as f:
                thread_data = json.load(f)

            modified = download_attachments(
                thread_data, board_path, args.mode, failure_sink=failures
            )
            if modified:
                atomic_write_json(json_filepath, thread_data, indent=4)
                changed_threads += 1

            bar()

    failure_path = os.path.join(board_path, 'attachment_failures.json')
    if failures:
        from datetime import datetime
        atomic_write_json(
            failure_path,
            {
                'updated_at': datetime.now().isoformat(timespec='seconds'),
                'failures': failures,
            },
        )
    elif os.path.exists(failure_path):
        os.remove(failure_path)

    update_board_manifest(
        board_path,
        args.board_id,
        stage='attachments',
        status='failed' if failures else 'complete',
        details={
            'threads_scanned': len(json_files),
            'threads_changed': changed_threads,
            'failed': len(failures),
        },
    )
    print(
        f"\nStep 3 finished: {len(failures)} attachment(s) failed."
        + (f" Details: {failure_path}" if failures else "")
        + "\n"
    )
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
