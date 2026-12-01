"""Airsweep self-update: compare VERSION with the latest GitHub release, download the release ZIP,
replace the program files and restart. Standard library only.

The ZIP address is built from the release tag (v1.2 -> releases/download/v1.2/airsweep-update.zip), not taken
from the API answer: only a file of our own repository's release can be downloaded. If the API gives a SHA-256
digest for the asset, the download is checked against it.
"""
import hashlib
import io
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(ROOT, 'cache')
REPO = 'OlegChe77/airsweep'
ASSET = 'airsweep-update.zip'          # program without python\ (the full airsweep.zip is for the first install)
# AIRSWEEP_UPDATE_API / AIRSWEEP_UPDATE_ZIP - only for testing the update without a release (file:// addresses work)
API_URL = os.environ.get('AIRSWEEP_UPDATE_API') or f'https://api.github.com/repos/{REPO}/releases/latest'
ZIP_URL = os.environ.get('AIRSWEEP_UPDATE_ZIP') or f'https://github.com/{REPO}/releases/download/{{tag}}/{ASSET}'
UA = 'airsweep-updater'
TAG_RE = re.compile(r'^v?(\d{1,4}(?:\.\d{1,4}){0,3})$')
# what the update never touches (first component of the path inside the program folder): the user's own data
KEEP = {'cache', 'data', 'python', 'python.tmp', '.git', '__pycache__'}
NEED = ('airsweep.py', 'updater.py', 'VERSION', 'web/index.html')
MAX_ZIP = 100 * 1024 * 1024
MAX_UNPACKED = 300 * 1024 * 1024
RESTART_FLAG = os.path.join(CACHE, 'update_restart')   # "restarted after an update: do not open a second window"
RECHECK = 12 * 3600

_ctx = ssl.create_default_context()
_lock = threading.Lock()
_state = {'checking': False, 'latest': None, 'error': None, 'applying': False, 'news': {}}


def _log(*a):
    try:
        print(time.strftime('%H:%M:%S'), '[update]', *a, flush=True)
    except Exception:
        pass


def _ver(s):
    """'v1.2.3' -> (1, 2, 3); None if it is not a version number."""
    m = TAG_RE.match(str(s or '').strip())
    return tuple(int(x) for x in m.group(1).split('.')) if m else None


def current():
    try:
        with open(os.path.join(ROOT, 'VERSION'), encoding='utf-8') as f:
            v = f.read().strip()
        return v if _ver(v) else '0'
    except OSError:
        return '0'


def _get(url, timeout=20):
    req = urllib.request.Request(url, headers={'User-Agent': UA, 'Accept': 'application/vnd.github+json'})
    return urllib.request.urlopen(req, timeout=timeout, context=_ctx)


def _news(body):
    """Item titles from the release notes: '## What's new' (English) and '## Что нового' (Russian) lists.
    Only the short title of each item (bold part, or the text up to a colon or a full stop). -> {'en': [...], 'ru': [...]}"""
    out = {}
    for lang, head in (('en', r"What'?s new"), ('ru', r'Что нового')):
        sec = re.search(r'^#+\s*' + head + r'\s*$(.*?)(?=^#+\s|\Z)', str(body or ''), re.M | re.S | re.I)
        items = []
        for line in (sec.group(1) if sec else '').splitlines():
            m = re.match(r'\s*[-*]\s+(.+)', line)
            if not m:
                continue
            t = m.group(1).strip()
            b = re.match(r'\*\*(.+?)\*\*', t)
            t = b.group(1) if b else re.split(r'[:.]\s|[:.]$', t, maxsplit=1)[0]
            t = re.sub(r'[*_`]|\[([^\]]*)\]\([^)]*\)', lambda x: x.group(1) or '', t).strip(' :.')
            if t:
                items.append(t[:80])
        out[lang] = items[:8]
    return out


def check():
    """Asks GitHub for the latest release. The result goes to the state (see status)."""
    with _lock:
        if _state['checking']:
            return
        _state['checking'] = True
    try:
        with _get(API_URL) as r:
            rel = json.loads(r.read(1_000_000).decode('utf-8'))
        tag = str(rel.get('tag_name', ''))
        if not _ver(tag):
            raise ValueError('unclear version number: ' + tag[:40])
        digest = ''
        for a in rel.get('assets') or []:
            if a.get('name') == ASSET:
                d = str(a.get('digest') or '')
                digest = d[7:].lower() if d.startswith('sha256:') else ''
        _state.update(latest=tag.lstrip('v'), tag=tag, error=None, news=_news(rel.get('body')), digest=digest)
        _log('current', current(), 'latest', tag)
    except Exception as e:   # no network, GitHub rate limit, ... - not a problem, we check again later
        _state['error'] = str(e)[:200]
        _log('could not check:', e)
    finally:
        _state['checking'] = False


def status(lang='en'):
    cur, latest = current(), _state.get('latest')
    avail = bool(latest and (_ver(latest) or ()) > (_ver(cur) or ()))
    news = _state.get('news') or {}
    return {'current': cur, 'latest': latest if avail else None, 'available': avail,
            'news': (news.get(lang) or news.get('en') or []) if avail else [],
            'checking': _state['checking'], 'applying': _state['applying']}


def start_background():
    """Check at start and every 12 hours after that - in the background, the program does not wait for it."""
    def loop():
        while True:
            check()
            time.sleep(RECHECK)
    threading.Thread(target=loop, daemon=True, name='updater').start()


# ---------------------------------------------------------------- install

def _download(tag, digest=''):
    buf, total = io.BytesIO(), 0
    with _get(ZIP_URL.format(tag=tag), timeout=60) as r:
        while True:
            chunk = r.read(256 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_ZIP:
                raise ValueError('the archive is too big')
            buf.write(chunk)
    if digest and hashlib.sha256(buf.getvalue()).hexdigest() != digest:
        raise ValueError('the archive does not match its SHA-256')
    return buf


def _plan(zf):
    """[(name in the archive, relative path in the program folder)] without skipped and dangerous paths."""
    names = [i for i in zf.infolist() if not i.is_dir()]
    if sum(i.file_size for i in names) > MAX_UNPACKED:
        raise ValueError('the archive unpacks to too much data')
    firsts = {i.filename.replace('\\', '/').split('/', 1)[0] for i in names}
    # everything in the release archive lies in one folder (Airsweep/): strip it
    strip = len(firsts) == 1 and all('/' in i.filename for i in names)
    out = []
    for i in names:
        rel = i.filename.replace('\\', '/')
        if strip:
            rel = rel.split('/', 1)[1]
        parts = [p for p in rel.split('/') if p]
        if not parts or rel.startswith('/') or any(p in ('..', '.') or ':' in p for p in parts):
            raise ValueError('dangerous path in the archive: ' + i.filename[:80])
        if parts[0] in KEEP or rel.endswith('.pyc'):
            continue
        out.append((i, os.path.join(*parts)))
    have = {rel.replace('\\', '/') for _, rel in out}
    for need in NEED:
        if need not in have:
            raise ValueError('the archive has no ' + need)
    return out


def install(tag, digest=''):
    """Downloads the release ZIP and replaces the files. On failure puts the old ones back. Raises on error."""
    zf = zipfile.ZipFile(_download(tag, digest))
    plan = _plan(zf)
    stage = os.path.join(CACHE, 'update_new')
    backup = os.path.join(CACHE, 'update_old')
    for d in (stage, backup):
        shutil.rmtree(d, ignore_errors=True)
    # unpack aside first: a broken archive does not touch the program
    for info, rel in plan:
        dst = os.path.join(stage, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with zf.open(info) as src, open(dst, 'wb') as f:
            shutil.copyfileobj(src, f)
    done = []
    try:
        for _, rel in plan:
            dst, new = os.path.join(ROOT, rel), os.path.join(stage, rel)
            if os.path.exists(dst):
                bk = os.path.join(backup, rel)
                os.makedirs(os.path.dirname(bk), exist_ok=True)
                shutil.copy2(dst, bk)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            tmp = dst + '.upd'
            shutil.copy2(new, tmp)
            os.replace(tmp, dst)
            done.append(rel)
    except Exception:
        for rel in done:   # roll back
            bk, dst = os.path.join(backup, rel), os.path.join(ROOT, rel)
            try:
                if os.path.exists(bk):
                    shutil.copy2(bk, dst)
                else:
                    os.remove(dst)
            except OSError:
                pass
        raise
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    shutil.rmtree(backup, ignore_errors=True)
    _log('installed version', tag, 'files:', len(done))


def apply():
    """Checks the release again and installs it. Returns (version, None) or (None, error text)."""
    with _lock:
        if _state['applying']:
            return None, 'an update is already running'
        _state['applying'] = True
    try:
        _state['latest'] = None
        check()
        st = status()
        if not st['available']:
            return None, _state['error'] or 'there is no newer version'
        install(_state['tag'], _state.get('digest') or '')
        return st['latest'], None
    except Exception as e:
        _log('install error:', e)
        return None, 'could not update: ' + str(e)[:200]
    finally:
        _state['applying'] = False


# ---------------------------------------------------------------- restart

def restart_flag_fresh():
    """Was this start a restart after an update (fresh flag)? The flag is removed. Then we do not open a new
    window: the page that is already open reloads itself."""
    try:
        fresh = time.time() - os.path.getmtime(RESTART_FLAG) < 120
        os.remove(RESTART_FLAG)
        return fresh
    except OSError:
        return False


def spawn_relaunch():
    """Starts the program again as a separate process (it waits until this one has released the port).
    The caller must exit right after that. No PowerShell: Python starts Python."""
    os.makedirs(CACHE, exist_ok=True)
    with open(RESTART_FLAG, 'w') as f:
        f.write(str(time.time()))
    if sys.platform != 'win32':
        return False
    exe = os.path.join(ROOT, 'python', 'pythonw.exe')
    if not os.path.exists(exe):
        exe = sys.executable
    subprocess.Popen([exe, os.path.join(ROOT, 'airsweep.py'), '--restart', str(os.getpid())], cwd=ROOT,
                     creationflags=0x08000000 | 0x00000008 | 0x00000200,   # NO_WINDOW | DETACHED | NEW_PROCESS_GROUP
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    return True
