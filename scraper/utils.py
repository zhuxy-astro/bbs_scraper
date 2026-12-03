# scraper/utils.py
import hashlib
import http.cookiejar
import csv
import json
import os
import re
import tempfile
import time
import requests
from bs4 import BeautifulSoup
try:
    from curl_cffi import requests as curl_requests
except ImportError:
    curl_requests = None

REQUEST_EXCEPTIONS = (requests.exceptions.RequestException,)
if curl_requests is not None:
    REQUEST_EXCEPTIONS += (curl_requests.exceptions.RequestException,)

# Assuming config is in the parent directory.
# This is a bit of a hack to make it work when running scripts from the root directory.
import sys
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
import config

HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/104.0.0.0 Safari/537.36'
}

_session = None
_logged_in = False
PAGE_RETRY_DELAYS = tuple(getattr(config, "PAGE_RETRY_DELAYS", (0, 2, 8)))
ATTACHMENT_RETRY_DELAYS = tuple(
    getattr(config, "ATTACHMENT_RETRY_DELAYS", (0, 2, 8, 20))
)
LEGACY_ATTACHMENT_HOSTS = {
    "bdwm.net",
    "www.bdwm.net",
    "pkubbs.net",
    "www.pkubbs.net",
    "attach.bdwm.net",
    "attach1.bdwm.net",
    "attach2.bdwm.net",
    "attach3.bdwm.net",
    "attach4.bdwm.net",
}


class FetchRetryError(RuntimeError):
    def __init__(self, url, attempts, last_error):
        super().__init__(f"Failed after {attempts} attempt(s): {url}: {last_error}")
        self.url = url
        self.attempts = attempts
        self.last_error = last_error


def _http_status_from_error(error):
    response = getattr(error, "response", None)
    return getattr(response, "status_code", None)


def _is_retryable_error(error):
    status = _http_status_from_error(error)
    if status is None:
        return True
    return status in {408, 429} or 500 <= status < 600


def _load_dotenv(path=".env"):
    """Loads simple KEY=VALUE pairs into os.environ if not already set."""
    if not os.path.exists(path):
        return

    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _is_login_page(response):
    content_type = (response.headers.get("content-type") or "").lower()
    response_path = response.url.split("?", 1)[0]
    if not (
        response_path.endswith("/login.php")
        or "html" in content_type
    ):
        return False
    return (
        response_path.endswith("/login.php")
        or 'id="page-login"' in response.text
        or 'data-action="login"' in response.text
    )


def _get_global_time(html):
    match = re.search(r'id="global-time">\s*(\d+)\s*<', html)
    if not match:
        raise RuntimeError("Could not find BBS global-time on login page.")
    return match.group(1)


def get_session():
    """Returns a shared requests session with persisted BBS cookies."""
    global _session

    if _session is not None:
        return _session

    # bbs.pku.edu.cn currently rejects the TLS ClientHello produced by some
    # Python/OpenSSL combinations (notably Python 3.13 on macOS).  curl_cffi
    # keeps the requests-like API while using a browser-compatible TLS stack.
    session = (
        curl_requests.Session(impersonate="chrome")
        if curl_requests is not None
        else requests.Session()
    )
    session.headers.update(HEADERS)
    cookie_file = getattr(config, "BBS_COOKIE_FILE", ".bbs_cookies")
    cookie_jar = http.cookiejar.MozillaCookieJar(cookie_file)
    if curl_requests is not None and isinstance(session, curl_requests.Session):
        session.cookies.jar = cookie_jar
    else:
        session.cookies = cookie_jar
    if os.path.exists(cookie_file):
        try:
            cookie_jar.load(ignore_discard=True, ignore_expires=True)
        except http.cookiejar.LoadError:
            pass

    _session = session
    return _session


def reset_session(clear_login=False):
    """Drops the shared session so the next fetch starts fresh."""
    global _session, _logged_in
    _session = None
    if clear_login:
        _logged_in = False


def login(force=False):
    """Logs in to BBS with credentials from environment or .env."""
    global _logged_in

    _load_dotenv()
    username = os.environ.get("BBS_USERNAME")
    password = os.environ.get("BBS_PASSWORD")
    keepalive = os.environ.get("BBS_KEEPALIVE", "1")

    if not username or not password:
        raise RuntimeError("BBS_USERNAME and BBS_PASSWORD must be set in environment or .env.")

    if _logged_in and not force:
        return True

    session = get_session()
    login_page = session.get(config.BBS_LOGIN_URL, timeout=30)
    login_page.raise_for_status()
    global_time = _get_global_time(login_page.text)
    token = hashlib.md5(f"{password}{username}{global_time}{password}".encode("utf-8")).hexdigest()

    response = session.post(
        config.BBS_LOGIN_API_URL,
        data={
            "username": username,
            "password": password,
            "keepalive": 1 if str(keepalive).lower() in {"1", "true", "yes"} else 0,
            "time": global_time,
            "t": token,
        },
        timeout=30,
    )
    response.raise_for_status()
    result = response.json()
    if not result.get("success"):
        raise RuntimeError(f"BBS login failed with error code {result.get('error')}.")

    _logged_in = True
    cookie_file = getattr(config, "BBS_COOKIE_FILE", ".bbs_cookies")
    try:
        cookie_jar = getattr(session.cookies, "jar", session.cookies)
        cookie_jar.save(cookie_file, ignore_discard=True, ignore_expires=True)
    except Exception:
        pass
    return True


def fetch(url, timeout=30, require_login=True, **kwargs):
    """Fetches a URL, logging in and retrying once if BBS redirects to login."""
    session = get_session()
    response = session.get(url, timeout=timeout, **kwargs)
    if require_login and _is_login_page(response):
        login(force=True)
        response = session.get(url, timeout=timeout, **kwargs)
    response.raise_for_status()
    return response


def fetch_with_retry(url, delays=PAGE_RETRY_DELAYS, **kwargs):
    """Fetches with bounded retries for DNS, timeouts, 408/429 and 5xx errors."""
    last_error = None
    for attempt, delay in enumerate(delays, start=1):
        if delay:
            time.sleep(delay)
        try:
            return fetch(url, **kwargs), attempt
        except Exception as exc:
            last_error = exc
            if not _is_retryable_error(exc) or attempt == len(delays):
                break
            print(
                f"Transient fetch failure ({attempt}/{len(delays)}) for {url}: {exc}"
            )
            reset_session(clear_login=True)
    raise FetchRetryError(url, attempt, last_error) from last_error


def fetch_soup_with_retry(url, timeout=30, delays=PAGE_RETRY_DELAYS, validator=None):
    """Fetches and parses HTML, optionally retrying suspicious page content."""
    last_error = None
    for attempt, delay in enumerate(delays, start=1):
        if delay:
            time.sleep(delay)
        try:
            response = fetch(url, timeout=timeout)
            soup = BeautifulSoup(response.text, "html.parser")
            if validator:
                valid, reason = validator(soup)
                if not valid:
                    raise RuntimeError(reason or "page validation failed")
            return soup, attempt
        except Exception as exc:
            last_error = exc
            status = _http_status_from_error(exc)
            retryable = _is_retryable_error(exc)
            # Validator failures have no HTTP status and are safe to retry.
            if (status is not None and not retryable) or attempt == len(delays):
                break
            print(
                f"Transient page failure ({attempt}/{len(delays)}) for {url}: {exc}"
            )
            reset_session(clear_login=True)
    raise FetchRetryError(url, attempt, last_error) from last_error


def get_soup(url, timeout=30, delays=PAGE_RETRY_DELAYS):
    """Fetches a URL and returns a BeautifulSoup object."""
    try:
        soup, _ = fetch_soup_with_retry(url, timeout=timeout, delays=delays)
        return soup
    except REQUEST_EXCEPTIONS + (RuntimeError,) as e:
        print(f"Error fetching {url}: {e}")
        return None


def atomic_write_bytes(path, payload, mode=None):
    """Atomically replaces a file with bytes written in the same directory."""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix=".tmp-", dir=directory)
    try:
        with os.fdopen(fd, "wb") as file:
            if mode is not None:
                os.fchmod(file.fileno(), mode)
            file.write(payload)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp_path, path)
    except Exception:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise


def atomic_write_text(path, text, encoding="utf-8", mode=None):
    atomic_write_bytes(path, text.encode(encoding), mode=mode)


def atomic_write_json(path, data, indent=2):
    atomic_write_text(
        path, json.dumps(data, ensure_ascii=False, indent=indent) + "\n"
    )


def atomic_write_csv(path, fieldnames, rows):
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix=".tmp-", dir=directory)
    try:
        with os.fdopen(fd, "w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(rows)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp_path, path)
    except Exception:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise


def load_board_manifest(board_path):
    from scraper.storage import Archive
    if Archive.available(board_path):
        return Archive(board_path).get("meta", "manifest", {})
    path = os.path.join(board_path, "manifest.json")
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as file:
            return json.load(file)
    except (OSError, json.JSONDecodeError):
        return {}


def update_board_manifest(
    board_path,
    board_id,
    board_name=None,
    source_url=None,
    latest_csv=None,
    stage=None,
    status=None,
    details=None,
):
    from scraper.storage import Archive
    previous = load_board_manifest(board_path)
    def change(current):
        manifest = current if current is not None else previous
        manifest.update(
            {
                "format_version": 1,
                "archive_type": "board",
                "board_id": str(board_id),
            }
        )
        if board_name:
            manifest["board_name"] = board_name
        if source_url:
            manifest["source_url"] = source_url
        if latest_csv:
            manifest["latest_csv"] = os.path.basename(latest_csv)
        manifest["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        if stage:
            stages = manifest.setdefault("stages", {})
            stage_data = {
                "status": status or "complete",
                "updated_at": manifest["updated_at"],
            }
            if details:
                stage_data.update(details)
            stages[stage] = stage_data
            if stage == "threads" and stage_data["status"] == "complete":
                manifest["last_successful_crawl_at"] = manifest["updated_at"]
        return manifest
    return Archive(board_path).update("meta", "manifest", change)


def normalize_attachment_url(url):
    """Maps retired bdwm.net attachment hosts to bbs.pku.edu.cn."""
    from urllib.parse import urlparse

    # Some archived HTML wraps long URLs across physical lines. Whitespace is
    # never significant in these attachment URLs and otherwise becomes %0A.
    url = re.sub(r"\s+", "", url or "")
    parsed = urlparse(url)
    legacy_host = parsed.netloc.lower()
    if legacy_host not in LEGACY_ATTACHMENT_HOSTS and legacy_host != "bbs":
        return url
    current = urlparse(config.BASE_URL)
    path = parsed.path if parsed.path.startswith("/attach/") else f"/attach{parsed.path}"
    if legacy_host == "bbs":
        path = parsed.path
    return parsed._replace(scheme="https", netloc=current.netloc, path=path).geturl()

def get_board_path(board_id):
    """Constructs and creates the main output path for a board."""
    board_folder_name = str(board_id)
    path = os.path.join(config.OUTPUT_DIR, board_folder_name)
    os.makedirs(path, exist_ok=True)
    return path

def sanitize_filename(filename):
    """Removes invalid characters from a filename."""
    return re.sub(r'[\\/*?:"<>|]', "", filename)
