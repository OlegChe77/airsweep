"""Screenshots for the README (docs/en, docs/ru) from the real program, with personal data replaced.

How it works: the running program (default http://127.0.0.1:47811, start it with `python airsweep.py --no-window`) is
only READ. For each language a small proxy serves web/ and answers /api/* with the real answers after scrubbing:
addresses and names are replaced, the security findings of the home network are cut out, the Wi-Fi list around is
a made-up one, the speed history and the uptime calendar are filled with sample values. Nothing is ever written to
the real program (POST requests are answered like GET). Edge in headless mode takes the pictures.

Run: python\\python.exe tools\\shots.py [outdir]     (default: docs)
"""
import hashlib
import json
import os
import random
import re
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import diagnose  # noqa: E402
import wlan  # noqa: E402

REAL = os.environ.get('AIRSWEEP_REAL', 'http://127.0.0.1:47811')
RU = json.loads((ROOT / 'lang' / 'ru.json').read_text(encoding='utf-8'))
PAGES = ['home', 'speed', 'devices', 'air', 'trace', 'drops', 'fix', 'about']
SIZE_W = 1320
NOW = time.time()


# ---------------------------------------------------------------- scrubbing

def _h(s, n):
    return int(hashlib.md5(s.encode()).hexdigest(), 16) % n


MAC_RE = re.compile(r'\b([0-9a-fA-F]{2}(?:[:-][0-9a-fA-F]{2}){5})\b')
IP_RE = re.compile(r'\b(\d{1,3}(?:\.\d{1,3}){3})\b')
KEEP_IP = ('24.40.0.4', '1.1.1.1', '8.8.8.8', '8.8.4.4', '1.0.0.1', '9.9.9.9', '94.140.14.14', '94.140.15.15', '77.88.8.8', '77.88.8.1', '0.0.0.0', '255.255.255.0', '255.255.255.255')
WORDS = [('JSC Kazakhtelecom', 'Example Telecom'), ('Kazakhtelecom Megaline Almaty Network', 'Example Telecom Network'), ('Kazakhtelecom', 'Example Telecom'),
         ('Pavlodar Region', 'Springfield Region'), ('Pavlodar', 'Springfield'), ('Kazakhstan', 'Exampleland'), ('telecom.kz', 'example.net'),
         ('OlegChe', 'HomeNet'), ('WIN-EFE666SJ141', 'DESKTOP-4K7Q2LM'), ('Android-3', 'Android-phone')]


def fake_mac(m):
    parts = re.split('[:-]', m.group(1).lower())
    t = _h(m.group(1), 1 << 24)
    return ':'.join(parts[:3] + ['%02x' % (t >> 16 & 255), '%02x' % (t >> 8 & 255), '%02x' % (t & 255)])


def fake_ip(m):
    ip = m.group(1)
    if ip in KEEP_IP:
        return ip
    a = [int(x) for x in ip.split('.')]
    if a[0] == 192 and a[1] == 168:
        return '192.168.1.%d' % a[3]
    if a[0] in (10, 127) or (a[0] == 172 and 16 <= a[1] <= 31) or (a[0] == 169 and a[1] == 254):
        return ip
    return '203.0.113.%d' % (1 + _h(ip, 250))


def scrub_str(s):
    for a, b in WORDS:
        s = s.replace(a, b)
    return IP_RE.sub(fake_ip, MAC_RE.sub(fake_mac, s))


def scrub(v):
    if isinstance(v, str):
        return scrub_str(v)
    if isinstance(v, list):
        return [scrub(x) for x in v]
    if isinstance(v, dict):
        return {k: (x if k == 'version' else scrub(x)) for k, x in v.items()}   # driver version 24.40.0.4 looks like an IP
    return v


# ---------------------------------------------------------------- made-up data

def fake_networks():
    def net(ssid, ch, rssi, sec, gen, width, mine=False, vendor='', tkip=False, wps=False, clients=None):
        band = '2.4' if ch <= 14 else '5'
        bssid = ':'.join('%02x' % _h(ssid + str(i), 256) for i in range(6))
        return {'ssid': ssid, 'hidden': False, 'bssid': bssid, 'rssi': rssi, 'quality': max(0, min(100, 2 * (rssi + 100))),
                'channel': ch, 'band': band, 'freq': (2407 + 5 * ch) if band == '2.4' else 5000 + 5 * ch,
                'phy': {4: 'n', 5: 'ac', 6: 'ax'}[gen], 'gen': gen, 'width': width, 'security': sec,
                'weak': sec in ('open', 'WEP') or tkip, 'tkip': tkip, 'wps': wps, 'clients': clients, 'load': None,
                'country': 'RU', 'mine': mine, 'vendor': vendor}
    nets = [
        net('HomeNet', 11, -52, 'WPA2', 4, 20, True, 'HUAWEI TECHNOLOGIES CO.,LTD', tkip=True),
        net('Beeline_5_5G', 36, -68, 'WPA2', 5, 80, vendor='Sercomm Corporation.'),
        net('Keenetic-5231', 6, -61, 'WPA2', 4, 20, vendor='Keenetic Ltd', wps=True),
        net('MTS_Home_8841', 6, -72, 'WPA2', 4, 20, vendor='ZTE Corporation'),
        net('TP-Link_7A1C', 1, -66, 'WPA2', 4, 20, vendor='TP-LINK TECHNOLOGIES CO.,LTD.'),
        net('DIR-615-A3', 11, -77, 'WPA2', 4, 20, vendor='D-Link International'),
        net('Xiaomi_9F20', 149, -74, 'WPA3', 6, 80, vendor='Xiaomi Communications Co Ltd'),
        net('ASUS_5G', 100, -81, 'WPA2', 5, 80, vendor='ASUSTek COMPUTER INC.'),
        net('Guest_free', 3, -84, 'open', 4, 20, vendor='Tenda Technology Co.,Ltd.Dongguan branch'),
        net('Kymbat2', 44, -88, 'WPA2', 5, 40, vendor='HUAWEI TECHNOLOGIES CO.,LTD'),
    ]
    return nets


def fake_scan():
    nets = fake_networks()
    mine = [n for n in nets if n['mine']]
    others = [n for n in nets if not n['mine']]
    nets.sort(key=lambda n: (not n['mine'], -n['rssi']))
    rank = {}
    for b in ('2.4', '5'):
        width = max((n['width'] for n in mine if n['band'] == b), default=80) if b == '5' else 20
        lst = wlan.best_channels(others, b, width)
        rank[b] = {'width': width, 'list': lst, 'pick': wlan.recommend(lst), 'own': any(n['band'] == b for n in mine)}
    return {'networks': nets, 'channels': diagnose.channel_report(nets, mine), 'driver': wlan.drivers(), 'rank': rank,
            'events': [], 'time': NOW}


def fake_history(real):
    rnd = random.Random(7)
    speed = []
    for d in range(6, -1, -1):
        for hour in (8, 13, 19, 22):
            t = NOW - d * 86400 - ((time.localtime(NOW).tm_hour - hour) % 24) * 3600 + rnd.randint(-900, 900)
            if t > NOW - 600:
                continue
            evening = hour >= 19
            down = rnd.uniform(150, 175) if evening else rnd.uniform(195, 215)
            speed.append({'down': round(down, 1), 'up': round(rnd.uniform(70, 205) if evening else rnd.uniform(195, 210), 1),
                          'ping': round(rnd.uniform(29, 36), 1), 'ping_loaded': round(rnd.uniform(30, 60 if evening else 38), 1), 'time': round(t)})
    out = dict(real)
    out['speed'] = speed
    out['checks'] = [dict(c, problems=[p for p in c.get('problems', []) if not re.search('Telnet|Android', str(p))]) for c in real.get('checks', [])]
    return out


def fake_uptime():
    rnd = random.Random(3)
    days = []
    for i in range(29, -1, -1):
        t = time.localtime(NOW - i * 86400)
        key = time.strftime('%Y-%m-%d', t)
        if i > 22:
            days.append({'day': key, 'watched': 0, 'uptime': None, 'drops': 0})
            continue
        drops = 1 if i in (18, 9) else (2 if i == 4 else 0)
        up = 100.0 if not drops else round(100 - 0.2 * drops - rnd.uniform(0, 0.4), 2)
        days.append({'day': key, 'watched': 86400 if i else 40000, 'uptime': up, 'drops': drops})
    return {'days': days}


def sanitize(path, data):
    if path == '/api/diagnose' and isinstance(data, dict) and data.get('report'):
        rep = data['report']
        # the real home network has open Telnet and an open debug port: not for a public picture
        ext = rep.get('facts', {}).get('external')
        if isinstance(ext, dict):
            ext.update(isp='Example Telecom', org='Example Telecom Network', city='Springfield', region='Springfield Region', country='Exampleland')
            ext['as'] = 'AS64500 Example Telecom'
        facts = rep.get('facts', {})
        facts['router_ports'] = [p for p in facts.get('router_ports', []) if p.get('port') not in (23, 5555)]
        for d in facts.get('devices', []):
            d['ports'] = [p for p in d.get('ports', []) if p.get('port') not in (23, 5555)]
        rep['findings'] = [f for f in rep['findings'] if not re.search('Telnet|Android|debugging', json.dumps(f, ensure_ascii=False))]
    if path == '/api/devices' and isinstance(data, dict):
        for d in data.get('devices') or []:
            d['ports'] = [p for p in d.get('ports', []) if p.get('port') not in (23, 5555)]
    if path == '/api/history':
        data = fake_history(data)
    if path == '/api/uptime':
        data = fake_uptime()
    if path == '/api/wifi/scan':
        data = fake_scan()
    if path == '/api/status' and isinstance(data, dict):
        data.update(monitor=True, mtr=True, mtr_alarm=False, devices_alarm=False)
    return scrub(data)


# ---------------------------------------------------------------- proxy

SHOT_JS = """
(function () {
  function done() {
    var m = Array.prototype.filter.call(document.querySelectorAll('section.page'), function (x) { return x.offsetParent !== null; })[0];
    var h = m ? Math.ceil(m.getBoundingClientRect().bottom + 50) : 800;
    document.documentElement.setAttribute('data-h', String(Math.max(h, 600)));
  }
  window.addEventListener('load', function () {
    if (location.hash === '#home') setTimeout(function () { var b = document.getElementById('run-check'); if (b) b.click(); }, 1500);
    setTimeout(done, 4500); setTimeout(done, 6500);
  });
})();
"""


def make_handler(lang):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype):
            self.send_response(code)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _real(self, path):
            try:
                with urllib.request.urlopen(REAL + path, timeout=60) as r:
                    return json.loads(r.read())
            except Exception as e:  # noqa: BLE001
                return {'error': str(e)}

        def _any(self):
            path = self.path.split('#')[0]
            clean = path.split('?')[0]
            if self.command == 'POST':
                n = int(self.headers.get('Content-Length') or 0)
                self.rfile.read(n)
            if clean == '/lang.js':
                js = 'window.I18N=' + json.dumps({'lang': lang, 'dict': RU if lang == 'ru' else {}}, ensure_ascii=False) + ';'
                return self._send(200, js.encode('utf-8'), 'application/javascript; charset=utf-8')
            if clean == '/_shot.js':
                return self._send(200, SHOT_JS.encode(), 'application/javascript')
            if clean.startswith('/api/'):
                if clean in ('/api/update', '/api/update/apply'):
                    data = {'current': '1.0', 'latest': None, 'available': False, 'news': [], 'checking': False, 'applying': False}
                elif clean == '/api/lang':
                    data = {'lang': lang, 'dict': RU if lang == 'ru' else {}}
                elif clean == '/api/status':
                    data = sanitize(clean, self._real(path))
                    data['lang'] = lang
                elif clean in ('/api/visible', '/api/ping'):
                    data = {'ok': True}
                else:
                    data = sanitize(clean, self._real(path))
                return self._send(200, json.dumps(data, ensure_ascii=False).encode('utf-8'), 'application/json; charset=utf-8')
            rel = 'index.html' if clean in ('/', '') else clean.lstrip('/')
            f = (ROOT / 'web' / rel).resolve()
            if (ROOT / 'web') not in f.parents or not f.is_file():
                return self._send(404, b'not found', 'text/plain')
            body = f.read_bytes()
            if f.name == 'index.html':
                body = body.replace(b'<html lang="en"', ('<html lang="%s"' % lang).encode(), 1)
                body = body.replace(b'</body>', b'<script src="/_shot.js"></script></body>', 1)
            ctype = {'.html': 'text/html', '.js': 'application/javascript', '.css': 'text/css', '.svg': 'image/svg+xml', '.ico': 'image/x-icon'}.get(f.suffix, 'application/octet-stream')
            return self._send(200, body, ctype + ('; charset=utf-8' if f.suffix in ('.html', '.js', '.css') else ''))

        do_GET = do_POST = _any
    return H


# ---------------------------------------------------------------- Edge

def find_edge():
    for root in (os.environ.get('ProgramFiles(x86)'), os.environ.get('ProgramFiles')):
        if root:
            p = Path(root) / 'Microsoft' / 'Edge' / 'Application' / 'msedge.exe'
            if p.exists():
                return str(p)
    raise SystemExit('Edge not found')


def edge(args, profile):
    return subprocess.run([find_edge(), '--headless=new', '--disable-gpu', '--hide-scrollbars', '--no-first-run',
                           '--disable-features=Translate', f'--user-data-dir={profile}'] + args,
                          capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=120)


def leak_check(dom):
    """What must never reach a public picture: real names/addresses of the author's network."""
    bad = ['Kazakh', 'Pavlodar', 'telecom.kz', 'WIN-EFE', 'Android-3', '192.168.100', 'Telnet', 'debugging']
    found = [w for w in bad if w.lower() in dom.lower()]
    if re.search('OlegChe(?!77|</dd>)', dom):
        found.append('OlegChe')
    for ip in set(IP_RE.findall(dom)):
        if not (ip.startswith(('192.168.1.', '203.0.113.', '127.', '169.254.', '10.')) or ip in KEEP_IP or ip == '1.0'):
            if re.match(r'^\d+\.\d+\.\d+\.\d+$', ip) and not re.match(r'^0\.\d', ip):
                found.append(ip)
    return found


def shoot(url, out, theme, profile):
    scheme = ['--blink-settings=preferredColorScheme=' + ('1' if theme == 'light' else '0')]
    dom = edge(scheme + [f'--window-size={SIZE_W},2400', '--virtual-time-budget=9000', '--dump-dom', url], profile).stdout
    leaks = leak_check(dom)
    if leaks:
        print('LEAK in', url, leaks, flush=True)
    m = re.search(r'data-h="(\d+)"', dom)
    h = int(m.group(1)) if m else 900
    edge(scheme + [f'--window-size={SIZE_W},{h}', '--virtual-time-budget=9000', f'--screenshot={out}', url], profile)
    return h


def main():
    outdir = (Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / 'docs').resolve()
    profile = Path(os.environ.get('TEMP', '.')) / 'airsweep-shots-profile'
    ports = {'en': 47901, 'ru': 47902}
    for lang, port in ports.items():
        srv = ThreadingHTTPServer(('127.0.0.1', port), make_handler(lang))
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    only = sys.argv[2:]   # optional: names of pages
    jobs = [(p, 'dark', p) for p in PAGES] + [('home', 'light', 'home-light')]
    for lang, port in ports.items():
        (outdir / lang).mkdir(parents=True, exist_ok=True)
        for page, theme, name in jobs:
            if only and name not in only:
                continue
            # the theme is chosen by the system scheme (headless: --blink-settings); the language by the proxy
            out = outdir / lang / (name + '.png')
            h = shoot(f'http://127.0.0.1:{port}/#{page}', str(out), theme, str(profile) + theme)
            print(lang, name, h, out.stat().st_size if out.exists() else 'MISSING', flush=True)


if __name__ == '__main__':
    main()
