"""Airsweep — local server and the program window.

Сервер слушает только 127.0.0.1, страница — web/. Окно — Edge в режиме приложения со своим профилем
(cache\\edge): закрыли окно → процесс Edge завершился → программа выходит. Нет Edge — открываем
браузер по умолчанию, и тогда программа выходит, когда страница 3 минуты не выходит на связь.
Личное (имена устройств, журналы) — в data\\.
"""
import json
import mimetypes
import os
import re
import socket
import subprocess
import sys
import threading
import time
import traceback
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import diagnose
import mtr
import net
import updater
import wlan
import i18n
from i18n import T, P, N, PL

BASE = Path(__file__).resolve().parent
WEB, DATA, CACHE = BASE / 'web', BASE / 'data', BASE / 'cache'
VERSION = (BASE / 'VERSION').read_text(encoding='utf-8').strip()
APP_ID = 'airsweep'


def load(name, default):
    try:
        return json.loads((DATA / name).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return default


_save_lock = threading.Lock()


def save(name, value):
    with _save_lock:  # пишут разные потоки (журнал обрывов, трассировка)
        DATA.mkdir(exist_ok=True)
        tmp = DATA / (name + '.tmp')
        tmp.write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding='utf-8')
        os.replace(tmp, DATA / name)


def log(text):
    CACHE.mkdir(exist_ok=True)
    with open(CACHE / 'program.log', 'a', encoding='utf-8') as f:
        f.write(time.strftime('%Y-%m-%d %H:%M:%S ') + text + '\n')


# ---------- журнал обрывов ----------

TRACE_TARGET = '1.1.1.1'  # куда снимать трассу при обрыве


class Monitor:
    """Раз в 2 секунды пингует роутер и интернет. Обрыв = 3 неудачи подряд. Пишет события в data\\outages.json."""

    def __init__(self):
        self.samples = deque(maxlen=1800)  # час по 2 с
        self.events = load('outages.json', [])
        self.on = False
        self.since = None
        self.gateway = None
        self.thread = None
        self.fails = {'router': 0, 'internet': 0}
        self.open = {}
        # снимок трассы при обрыве (поле trace события): на каком хопе пропал ответ; рабочий путь для
        # сравнения — из фоновой трассировки, а без неё Monitor снимает его сам раз в 10 минут
        self.baseline = None
        self.tracing = False
        # аптайм по дням: {'2026-12-01': {'w': секунд слежки, 'r': без роутера, 'i': без интернета}}
        self.days = load('uptime.json', {})
        # ping (ICMP) могут резать: если интернет молчит на ping, но отвечает по TCP 443 — проверяем через TCP
        self.icmp_miss = 0
        self.tcp_mode = 0

    def set(self, on):
        self.on = bool(on)
        if self.on and not (self.thread and self.thread.is_alive()):
            self.since = time.time()
            self.thread = threading.Thread(target=self._loop, daemon=True)
            self.thread.start()
        if not self.on:
            for kind in list(self.open):
                self._close(kind)

    def _loop(self):
        targets = ['1.1.1.1', '77.88.8.8']
        i = 0
        while self.on:
            t = time.time()
            if not self.gateway or i % 60 == 0:
                prim = net.primary(net.adapters())
                self.gateway = prim['gateway'] if prim else None
            r = net.ping_once(self.gateway, 1000) if self.gateway else None
            inet = self._internet(targets, i, r is not None)
            self.samples.append([round(t), r, inet])
            self._track('router', r is None and self.gateway is not None)
            self._track('internet', inet is None and r is not None)
            self._count(t)
            if i % 300 == 0 and inet is not None and not self.open and not MTR.baseline(TRACE_TARGET):
                self._trace(None)
            i += 1
            time.sleep(max(0.2, 2 - (time.time() - t)))
        save('uptime.json', self.days)

    def _internet(self, targets, i, router_ok):
        if self.tcp_mode > 0:  # ping режется — сразу TCP, раз в 5 минут пробуем ping снова
            self.tcp_mode -= 1
            return net.tcp_ping('1.1.1.1', 443, 1.5) or net.tcp_ping('77.88.8.8', 443, 1.5)
        inet = net.ping_once(targets[i % 2], 1500)
        if inet is None:
            inet = net.ping_once(targets[(i + 1) % 2], 1500)
        if inet is None and router_ok:
            inet = net.tcp_ping('1.1.1.1', 443, 1.5)
            self.icmp_miss = self.icmp_miss + 1 if inet is not None else 0
            if self.icmp_miss >= 5:
                self.icmp_miss, self.tcp_mode = 0, 150
                log('monitor: ping fails but TCP works — checking the internet over TCP')
        elif inet is not None:
            self.icmp_miss = 0
        return inet

    def _count(self, t):
        """Копим время слежки и время без связи по дням (для календаря аптайма)."""
        dt = min(5.0, t - getattr(self, '_last_t', t - 2))
        self._last_t = t
        d = self.days.setdefault(time.strftime('%Y-%m-%d', time.localtime(t)), {'w': 0, 'r': 0, 'i': 0})
        d['w'] += dt
        if 'router' in self.open:
            d['r'] += dt
        elif 'internet' in self.open:
            d['i'] += dt
        self._ticks = getattr(self, '_ticks', 0) + 1
        if self._ticks % 30 == 0:  # раз в минуту
            for k in sorted(self.days)[:-120]:  # храним 4 месяца
                del self.days[k]
            save('uptime.json', {k: {x: round(v) for x, v in day.items()} for k, day in self.days.items()})

    def calendar(self, n=35):
        """Последние n дней: доля времени со связью (из времени слежки)."""
        out = []
        today = time.time()
        for k in range(n - 1, -1, -1):
            key = time.strftime('%Y-%m-%d', time.localtime(today - k * 86400))
            d = self.days.get(key)
            ev = [e for e in self.events if time.strftime('%Y-%m-%d', time.localtime(e['start'])) == key]
            if d and d['w'] >= 60:
                out.append({'day': key, 'watched': round(d['w']), 'down_r': round(d['r']), 'down_i': round(d['i']),
                            'uptime': round(100 - (d['r'] + d['i']) * 100 / d['w'], 2), 'drops': len(ev)})
            else:
                out.append({'day': key, 'watched': round(d['w']) if d else 0, 'uptime': None, 'drops': len(ev)})
        return out

    def _track(self, kind, failed):
        if failed:
            self.fails[kind] += 1
            if self.fails[kind] == 3 and kind not in self.open:
                self.open[kind] = {'kind': kind, 'start': round(time.time() - 4), 'end': None}
                self.events.append(self.open[kind])
                save('outages.json', self.events[-500:])
                self._trace(self.open[kind])
                drop_alarm(kind, None)
        else:
            self.fails[kind] = 0
            if kind in self.open:
                self._close(kind)

    def _trace(self, ev):
        """В фоне: снимок трассы для события обрыва ev или (ev=None) рабочий путь для сравнения."""
        if self.tracing:
            return
        self.tracing = True

        def run():
            try:
                if ev is None:
                    tg = mtr.measure(TRACE_TARGET, 2, 0.3, mtr.TIMEOUT)
                    if tg.stable_len:
                        self.baseline = [{'ttl': k, 'ip': tg.hops[k].ip} for k in sorted(tg.hops) if k <= tg.stable_len]
                    return
                base = MTR.baseline(TRACE_TARGET) or self.baseline
                snap = mtr.snapshot(TRACE_TARGET, base)
                if base:
                    mtr.names_now([b['ip'] for b in base if b['ip']], 1)
                    snap['baseline'] = [{**b, 'name': mtr.name(b['ip'])} for b in base]
                ev['trace'] = snap
                save('outages.json', self.events[-500:])
            except Exception:  # noqa: BLE001
                log('trace: ' + traceback.format_exc())
            finally:
                self.tracing = False

        threading.Thread(target=run, daemon=True).start()

    def _close(self, kind):
        ev = self.open.pop(kind)
        ev['end'] = round(time.time())
        save('outages.json', self.events[-500:])
        if self.on:
            drop_alarm(kind, ev['end'] - ev['start'])

    def snapshot(self):
        s = list(self.samples)
        ok_r = [x for x in s if x[1] is not None]
        ok_i = [x for x in s if x[2] is not None]
        return {
            'on': self.on, 'since': self.since, 'gateway': self.gateway, 'samples': s[-900:],
            'events': self.events[-100:], 'tcp': self.tcp_mode > 0, 'notify': bool(SETTINGS.get('drop_notify')),
            'uptime': round(len(ok_i) * 100 / len(s), 2) if s else None,
            'avg_router': round(sum(x[1] for x in ok_r) / len(ok_r), 1) if ok_r else None,
            'avg_internet': round(sum(x[2] for x in ok_i) / len(ok_i), 1) if ok_i else None,
        }


# ---------- устройства ----------

KEEP_EVERY = 20      # Keep Alive: опрос отмеченных устройств раз в 20 с
KEEP_FAILS = 3       # пропало = 3 неудачи подряд (около минуты)
SCAN_EVERY = (0, 5, 10, 15, 30, 60)  # фоновый поиск, минуты (0 — выключен)


class Devices:
    """Устройства в сети: поиск (по кнопке и в фоне), история присутствия (data\\presence.json), Keep Alive."""

    def __init__(self):
        self.known = load('devices.json', {})
        self.vendors = net.Vendors(CACHE / 'vendors.txt')
        self.state = {'running': False}
        self.lock = threading.Lock()  # фоновый и ручной поиск не идут одновременно
        self.last_scan = 0
        self.presence = load('presence.json', {})
        for k in ('scans', 'events'):
            self.presence.setdefault(k, [])
        self.presence.setdefault('devices', {})
        self.keep = {}  # mac → {ok, fails, since, rtt, last_ok}

    def cfg(self):
        return SETTINGS.setdefault('devices', {})

    def start(self):
        if self.state.get('running'):
            return False
        self.state = {'running': True, 'progress': 0, 'step': T('Polling network addresses')}
        threading.Thread(target=self._run, daemon=True).start()
        return True

    def _run(self, background=False):
        with self.lock:
            try:
                self._scan(background)
            except Exception as e:  # noqa: BLE001
                log('devices: ' + traceback.format_exc())
                if not background:
                    self.state = {'running': False, 'error': str(e)}
            finally:
                self.last_scan = time.time()

    def _scan(self, background):
        import concurrent.futures as cf
        prim = net.primary(net.adapters())
        if not prim:
            raise OSError(T('the computer is not connected to a network'))
        first_time = not self.known

        def progress(done, total):
            if not background:
                self.state = {**self.state, 'progress': round(done * 70 / total)}

        with cf.ThreadPoolExecutor(1) as side:  # mDNS и SSDP слушаем, пока идёт опрос адресов
            f_names = side.submit(net.discover_names, prim['ip'])
            hosts, subnet = net.scan_hosts(prim['ip'], prim['prefix'] or 24, progress)
            if not background:
                self.state = {**self.state, 'progress': 75, 'step': T('Learning device names and services')}
            names = f_names.result()
        # в фоне подробно (порты, NetBIOS) описываем только новых и сменивших адрес — остальным хватит пинга
        prev = {d['mac']: d for d in self.state.get('devices') or []} if background else {}

        def describe(ip, mac):
            p = prev.get(mac)
            if p and p['ip'] == ip:
                return {**p, 'ping': net.ping_once(ip, 600)}
            return net.describe_host(ip, mac)

        with cf.ThreadPoolExecutor(16) as ex:
            devs = list(ex.map(lambda kv: describe(*kv), hosts.items()))
        now = round(time.time())
        fresh = []
        for d in devs:
            k = self.known.get(d['mac'])
            d['vendor'] = self.vendors.lookup(d['mac'])
            found = net.merge_names(d, names.get(d['ip']))
            if not (d['label'] or d['model']) and k:  # устройство промолчало на этот раз — берём прошлое
                d['label'], d['model'] = k.get('label', ''), k.get('model', '')
            # сначала порты и понятное имя/модель, потом объявленные службы, потом имя хоста и производитель
            # (у телевизора на Android имя хоста «Android-3» — не телефон)
            d['kind'], d['kind_label'] = net.guess_type(f"{d['label']} {d['model']}", d['ports'])
            if d['kind'] == 'unknown':
                d['kind'], d['kind_label'] = found or net.guess_type(f"{d['hostname']} {d['vendor']}", [])
            elif found and found[0] != 'router' and d['kind'] in ('pc', 'net'):
                d['kind'], d['kind_label'] = found
            if d['kind'] == 'unknown' and d['random_mac']:
                d['kind'], d['kind_label'] = 'phone', T('Phone or laptop')
            d['self'] = d['ip'] == prim['ip']
            d['gateway'] = d['ip'] == prim['gateway']
            if d['gateway']:
                d['kind'], d['kind_label'] = 'router', T('Router')
            if d['self']:
                d['kind'], d['kind_label'] = 'pc', T('This computer')
            if k is None:
                k = self.known[d['mac']] = {'first_seen': now, 'name': '', 'new': not first_time}
                if not first_time:
                    fresh.append(d)
            k.update(last_seen=now, ip=d['ip'], hostname=d['hostname'] or k.get('hostname', ''),
                     vendor=d['vendor'] or k.get('vendor', ''), kind=d['kind'], kind_label=d['kind_label'],
                     label=d['label'], model=d['model'])
            d['name'] = k.get('name', '')
            d['new'] = bool(k.get('new'))
            d['first_seen'] = k['first_seen']
        save('devices.json', self.known)
        devs.sort(key=lambda d: (not d['gateway'], not d['self'], tuple(int(x) for x in d['ip'].split('.'))))
        self._record({d['mac'] for d in devs}, now)
        result = {'running': False, 'progress': 100, 'devices': devs, 'subnet': subnet, 'time': now,
                  'background': background, 'vendors': self.vendors.loaded(), 'offline': self._offline(devs)}
        if self.state.get('running') and background:  # пока шёл фоновый, нажали «Найти» — он ждёт своей очереди
            result.update(running=True, progress=self.state.get('progress', 0), step=self.state.get('step', ''))
        self.state = result
        if fresh:
            new_device_alarm(fresh)

    def _record(self, macs, t):
        """История присутствия: отрезки [с, по] — поиск в момент t «покрывает» ± полшага фонового поиска."""
        every = self.cfg().get('every') or 0
        half = every * 30 if every else 150
        p = self.presence

        def extend(lst):
            if lst and lst[-1][1] >= t - half - 90:  # был виден и на прошлом поиске
                lst[-1][1] = t + half
            else:
                lst.append([t - half, t + half])

        extend(p['scans'])
        for m in macs:
            extend(p['devices'].setdefault(m, []))
        cut = t - 8 * 86400
        p['scans'] = [x for x in p['scans'] if x[1] >= cut]
        p['devices'] = {m: v for m, v in ((m, [x for x in v if x[1] >= cut]) for m, v in p['devices'].items()) if v}
        p['events'] = [e for e in p['events'] if (e.get('end') or t) >= cut][-300:]
        save('presence.json', p)

    def _offline(self, devs):
        online = {d['mac'] for d in devs}
        out = [{'mac': m, **v} for m, v in self.known.items() if m not in online]
        return sorted(out, key=lambda x: -x.get('last_seen', 0))[:50]

    def title(self, mac):
        k = self.known.get(mac) or {}
        return k.get('name') or k.get('label') or k.get('hostname') or k.get('vendor') or T(k.get('kind_label') or '') or mac

    def rename(self, mac, name):
        if mac in self.known:
            self.known[mac]['name'] = name.strip()[:60]
            self.known[mac].pop('new', None)  # дали имя — значит, знакомое
            save('devices.json', self.known)
            for d in self.state.get('devices') or []:
                if d['mac'] == mac:
                    d['name'], d['new'] = self.known[mac]['name'], False

    def ack(self, mac=None):
        """Снять отметку «новое» с одного устройства или со всех."""
        for m, k in self.known.items():
            if mac in (None, m):
                k.pop('new', None)
        save('devices.json', self.known)
        for d in self.state.get('devices') or []:
            if mac in (None, d['mac']):
                d['new'] = False

    def forget(self, mac):
        self.known.pop(mac, None)
        save('devices.json', self.known)
        self.set_keep(mac, False)
        if self.state.get('offline'):
            self.state['offline'] = [d for d in self.state['offline'] if d['mac'] != mac]

    # --- фоновый поиск и Keep Alive ---

    def background(self):
        while True:
            time.sleep(15)
            try:
                every = self.cfg().get('every') or 0
                if every and not self.state.get('running') and time.time() - self.last_scan >= every * 60:
                    self._run(background=True)
            except Exception:  # noqa: BLE001
                log('devices bg: ' + traceback.format_exc())

    def set_keep(self, mac, on):
        keep = [m for m in self.cfg().get('keep') or [] if m != mac]
        if on and mac in self.known:
            keep.append(mac)
        self.cfg()['keep'] = keep
        self.keep.pop(mac, None)
        save_settings()

    def _check(self, mac):
        ip = (self.known.get(mac) or {}).get('ip')
        if not ip:
            return False, None
        rtt = net.ping_once(ip, 1000)
        # живость — по ARP: телефоны и ПК часто молчат на ping, а заодно видно, что на адресе то же устройство
        return net.arp(ip) == mac, rtt

    def keepalive(self):
        while True:
            time.sleep(KEEP_EVERY)
            try:
                self._keep_round()
            except Exception:  # noqa: BLE001
                log('keepalive: ' + traceback.format_exc())

    def _keep_round(self):
        import concurrent.futures as cf
        keep = [m for m in self.cfg().get('keep') or [] if m in self.known]
        if not keep:
            return
        with cf.ThreadPoolExecutor(8) as ex:
            res = dict(zip(keep, ex.map(self._check, keep)))
        now = round(time.time())
        changed = False
        for mac, (alive, rtt) in res.items():
            st = self.keep.setdefault(mac, {'ok': None, 'fails': 0, 'since': now})
            st['checked'] = now
            if alive:
                if st['ok'] is False:
                    ev = next((e for e in reversed(self.presence['events']) if e['mac'] == mac and not e.get('end')), None)
                    if ev:
                        ev['end'] = now
                        keep_alarm(mac, now - ev['start'])
                        changed = True
                if st['ok'] is not True:
                    st['since'] = now
                st.update(ok=True, fails=0, rtt=rtt, last_ok=now)
                continue
            st['fails'] += 1
            st['rtt'] = None
            if st['fails'] >= KEEP_FAILS and st['ok'] is not False:
                start = st.get('last_ok') or now
                if st['ok'] is True:  # не было в сети уже при запуске — просто отмечаем, без уведомления
                    self.presence['events'].append({'mac': mac, 'start': start})
                    keep_alarm(mac, None)
                    changed = True
                st.update(ok=False, since=start)
        if changed:
            save('presence.json', self.presence)

    def watch(self):
        out = []
        for mac in self.cfg().get('keep') or []:
            k = self.known.get(mac)
            if not k:
                continue
            st = self.keep.get(mac) or {}
            ev = [e for e in self.presence['events'] if e['mac'] == mac]
            out.append({'mac': mac, 'title': self.title(mac), 'ip': k.get('ip', ''), 'kind': k.get('kind', 'unknown'),
                        'ok': st.get('ok'), 'since': st.get('since'), 'rtt': st.get('rtt'),
                        'drops_day': sum(1 for e in ev if e['start'] >= time.time() - 86400), 'last': ev[-1] if ev else None})
        return out

    def snapshot(self):
        c = self.cfg()
        return {**self.state, 'cfg': {'every': c.get('every') or 0, 'notify': bool(c.get('notify')), 'keep': c.get('keep') or []},
                'watch': self.watch(), 'presence': self.presence, 'now': round(time.time()),
                'new_count': sum(1 for k in self.known.values() if k.get('new'))}

    def alarm(self):
        """Для точки в меню: 'bad' — пропало устройство под присмотром, 'warn' — есть новые."""
        if any(st.get('ok') is False for m, st in self.keep.items() if m in (self.cfg().get('keep') or [])):
            return 'bad'
        return 'warn' if any(k.get('new') for k in self.known.values()) else None


# ---------- починка ----------

def fix(action, body):
    prim = net.primary(net.adapters())
    if action == 'flushdns':
        out, code = wlan.run('ipconfig /flushdns')
        return code == 0, T('DNS cache flushed.') if code == 0 else out.strip()[:200]
    # Действия с правами администратора — только обычный запрос Windows (UAC) и готовые команды netsh/ipconfig
    # без PowerShell; имя адаптера берём только из списка настоящих адаптеров.
    if action == 'renew':
        code = net.run_as_admin(['ipconfig /release', 'ipconfig /renew'])
        return code == 0, T('Address renewed.') if code == 0 else T('It did not work (maybe the permission request was cancelled).')
    if action == 'restart':
        name = body.get('adapter') or (prim or {}).get('name')
        if not name:
            return False, T('Adapter not found.')
        if name not in {a.get('name') for a in net.adapters()} or re.search(r'[%"&|<>^!]', name):
            return False, T('Adapter not found.')
        code = net.run_as_admin([f'netsh interface set interface name="{name}" admin=disabled',
                                 f'netsh interface set interface name="{name}" admin=enabled'])
        return code == 0, T('Adapter “{name}” restarted.', name=name) if code == 0 else T('It did not work (maybe the permission request was cancelled).')
    if action == 'reset':
        code = net.run_as_admin(['netsh winsock reset', 'netsh int ip reset'])
        return code == 0, T('Network settings reset. Restart the computer.') if code == 0 else T('It did not work.')
    if action == 'dns':
        if not prim:
            return False, T('No active connection.')
        servers = body.get('servers') or []
        idx = int(prim['index'])
        if servers == 'auto' or not servers:
            cmds = [f'netsh interface ipv4 set dnsservers name={idx} source=dhcp']
        else:
            if not all(re.fullmatch(r'\d{1,3}(\.\d{1,3}){3}', s) and all(int(x) < 256 for x in s.split('.')) for s in servers):
                return False, T('Invalid DNS address.')
            first, *rest = servers[:2]
            cmds = [f'netsh interface ipv4 set dnsservers name={idx} source=static address={first} validate=no']
            if rest:
                cmds.append(f'netsh interface ipv4 add dnsservers name={idx} address={rest[0]} index=2 validate=no')
        code = net.run_as_admin(cmds + ['ipconfig /flushdns'])
        return code == 0, T('DNS changed.') if code == 0 else T('It did not work (maybe the permission request was cancelled).')
    return False, T('Unknown action.')


# ---------- уведомления и отчёт ----------

TOAST_PS = r'''
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$e = [Security.SecurityElement]
$x = New-Object Windows.Data.Xml.Dom.XmlDocument
$x.LoadXml("<toast><visual><binding template='ToastGeneric'><text>" + $e::Escape($env:WC_TITLE) + "</text><text>" + $e::Escape($env:WC_TEXT) + "</text></binding></visual></toast>")
$n = New-Object Windows.UI.Notifications.ToastNotification $x
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe').Show($n)
'''


def notify(title, text):
    """Уведомление Windows (через PowerShell: своего AppUserModelID у программы нет). Не вышло — системный звук."""
    def run():
        try:
            env = {**os.environ, 'WC_TITLE': title, 'WC_TEXT': text}
            r = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', TOAST_PS],
                               env=env, capture_output=True, timeout=30, creationflags=0x08000000)
            if r.returncode == 0:
                return
            log('toast: ' + r.stderr.decode('cp866', 'replace')[:300])
        except Exception:  # noqa: BLE001
            log('toast: ' + traceback.format_exc())
        import winsound
        winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)

    threading.Thread(target=run, daemon=True).start()


def mtr_alarm(fired):
    # уведомляем, только когда окна не видно (свёрнуто или закрыто другими окнами) — иначе хватает красной точки
    if not (MTR.cfg.get('notify') and STATE['hidden']):
        return
    if len(fired) == 1:
        notify(T('Trace: alarm — {fired}', fired=fired[0][0]), fired[0][2])
    else:
        notify(T('Trace: alarm — ') + ', '.join(label for label, _, _ in fired),
               '\n'.join(f'{label}: {short}' for label, short, _ in fired))


def dur_text(s):
    s = round(s)
    return T('{s} s', s=s) if s < 60 else T('{s} min {s2} s', s=s // 60, s2=s % 60) if s < 3600 else T('{s} h {s2} min', s=s // 3600, s2=s % 3600 // 60)


def drop_alarm(kind, lasted):
    """Обрыв начался (lasted=None) или закончился. Уведомление — если включено и окна не видно."""
    if not (SETTINGS.get('drop_notify') and STATE['hidden']):
        return
    what = T('link to the router') if kind == 'router' else T('internet')
    if lasted is None:
        notify(T('Internet is down') if kind == 'internet' else T('No link to the router'),
               T('The router answers, but beyond it — silence. Looks like a problem at the provider.') if kind == 'internet'
               else T('The computer cannot reach the router: Wi-Fi, the cable or the router itself.'))
    else:
        notify(T('Connection is back'), T('There was no {what} for {lasted}. Details are on the “Outages” page.', what=what, lasted=dur_text(lasted)))


def new_device_alarm(devs):
    """Фоновый поиск нашёл незнакомые устройства. Уведомление — если включено и окна не видно."""
    if not (DEV.cfg().get('notify') and STATE['hidden']):
        return
    def who(d):
        return d['label'] or d['hostname'] or d['vendor'] or T(d['kind_label']) or T('unnamed')
    if len(devs) == 1:
        d = devs[0]
        notify(T('New device on the network'), T('{who}, address {ip}. If you do not know whose it is, check the “Devices” page.', who=who(d), ip=d['ip']))
    else:
        notify(T('New devices on the network: {devs}', devs=len(devs)), ', '.join(who(d) for d in devs[:5]) + T('. Details are on the “Devices” page.'))


def keep_alarm(mac, lasted):
    """Устройство под присмотром пропало (lasted=None) или вернулось."""
    if not (DEV.cfg().get('notify') and STATE['hidden']):
        return
    k = DEV.known.get(mac) or {}
    if lasted is None:
        notify(T('Device missing: {mac}', mac=DEV.title(mac)), T('No answer for over a minute (address {ip}). It was switched off, left the network or froze.', ip=k.get('ip', '?')))
    else:
        notify(T('Back on the network: {mac}', mac=DEV.title(mac)), T('It was away for {lasted}.', lasted=dur_text(lasted)))


def speed_done(s):
    """Замер закончился (с кнопки или по расписанию): в историю; ниже тарифа — отметка и уведомление."""
    if s.get('error') or not s.get('down') or s.get('saved'):
        return
    s['saved'] = True
    cfg = SETTINGS.get('speed') or {}
    tariff = cfg.get('tariff') or 0
    low = bool(tariff and s['down'] < tariff * 0.7)
    rec = {k: s.get(k) for k in ('down', 'up', 'ping', 'ping_loaded', 'ping_loaded_up', 'server', 'auto')}
    HISTORY['speed'].append(rec | {'time': round(time.time()), 'low': low})
    HISTORY['speed'] = HISTORY['speed'][-300:]
    save('history.json', HISTORY)
    if low and cfg.get('notify') and STATE['hidden']:
        notify(T('Speed below plan'), T('Download {down:g} Mbit/s with a {tariff:g} plan — under 70%. Measurements are on the “Speed” page.', down=s['down'], tariff=tariff))


def speed_scheduler():
    """Замер по расписанию: раз в speed.every часов, если сейчас не идёт другой замер или проверка."""
    while True:
        time.sleep(30)
        try:
            cfg = SETTINGS.get('speed') or {}
            every = float(cfg.get('every') or 0)
            if not every or SPEED.state.get('running') or DIAG.state.get('running'):
                continue
            last = max((x['time'] for x in HISTORY['speed']), default=0)
            last = max(last, SCHED.get('tried', 0))
            if time.time() - last >= every * 3600:
                SCHED['tried'] = time.time()  # и при ошибке замера не долбим сервер каждые 30 с
                SPEED.start(cfg.get('server', 'auto'), auto=True)
        except Exception:  # noqa: BLE001
            log('speed scheduler: ' + traceback.format_exc())


SCHED = {}


def downloads_dir():
    import ctypes
    guid = (ctypes.c_byte * 16)(*bytes.fromhex('90e24d373f126545916439c4925e467b'))  # FOLDERID_Downloads
    p = ctypes.c_wchar_p()
    try:
        if ctypes.windll.shell32.SHGetKnownFolderPath(guid, 0, None, ctypes.byref(p)) == 0:
            path = Path(p.value)
            ctypes.windll.ole32.CoTaskMemFree(p)
            if path.is_dir():
                return path
    except (OSError, AttributeError):
        pass
    d = Path.home() / 'Downloads'
    return d if d.is_dir() else Path.home()


PERIODS = ((N('at night'), 0, 6), (N('in the morning'), 7, 11), (N('in the daytime'), 12, 17), (N('in the evening'), 18, 23))


def report_summary(days=30):
    """Сводка для провайдера за последние дни: время без связи и обрывы по дням, скорость против тарифа
    и по времени суток. Ставится в начало отчёта — до подробных трасс."""
    def when(t, f='%d.%m.%Y %H:%M'):
        return time.strftime(f, time.localtime(t))

    since = time.time() - days * 86400
    out = ['=' * 100, T('Summary for {days} days', days=days), '']
    cal = [d for d in MON.calendar(days) if d['uptime'] is not None]
    ev = [e for e in MON.events if e['start'] >= since]
    if cal:
        watched = sum(d['watched'] for d in cal)
        down = sum(d['down_r'] + d['down_i'] for d in cal)
        out.append(T('The connection was watched on {cal} day(s), {watched} in total. Without a connection: {down} ({watched2:.2f}% of the watched time).', cal=len(cal), watched=dur_text(watched), down=dur_text(down), watched2=down * 100 / watched))
        r = sum(1 for e in ev if e['kind'] == 'router')
        lens = [e['end'] - e['start'] for e in ev if e.get('end')]
        out.append(T('Outages: {ev} — of them no internet with a working router: {r}, no link to the router (at home): {r2}.', ev=len(ev), r=len(ev) - r, r2=r) + (T(' The longest: {lens}.', lens=dur_text(max(lens))) if lens else ''))
        worst = sorted((d for d in cal if d['down_r'] + d['down_i'] > 0), key=lambda d: -(d['down_r'] + d['down_i']))[:7]
        if worst:
            out.append(T('Worst days:'))
            out += [T('  {day}.{day2}: outages {drops}, down {down_i}, the connection was up {uptime:g}% of the time', day=d['day'][8:10], day2=d['day'][5:7], drops=d['drops'], down_i=dur_text(d['down_r'] + d['down_i']), uptime=d['uptime']) for d in worst]
    else:
        out.append(T('Outages were not tracked for this period (“Outages” page → “Watch the connection”).'))
    out.append('')
    sp = [s for s in HISTORY['speed'] if s['time'] >= since and s.get('down')]
    tariff = (SETTINGS.get('speed') or {}).get('tariff') or 0
    if sp:
        downs = [s['down'] for s in sp]
        low = sum(1 for d in downs if tariff and d < tariff * 0.7)
        out.append(T('Speed tests: {sp}', sp=len(sp)) + (T(', plan {tariff:g} Mbit/s', tariff=tariff) if tariff else '') + '.')
        out.append(T('Download: average {downs:.1f}, minimum {downs2:.1f}, maximum {downs3:.1f} Mbit/s', downs=sum(downs) / len(downs), downs2=min(downs), downs3=max(downs)) + (T('; below 70% of the plan — {low} of {n} tests', low=low, n=len(sp)) if tariff else '') + '.')
        per = []
        for word, a, b in PERIODS:
            v = [s['down'] for s in sp if a <= time.localtime(s['time']).tm_hour <= b]
            if v:
                per.append(T('{word} ({a}–{b} h) {v:.1f} Mbit/s ({v2} tests)', word=T(word), a=a, b=b, v=sum(v) / len(v), v2=len(v)))
        if len(per) > 1:
            out.append(T('By time of day: ') + '; '.join(per) + '.')
        out.append(T('Worst tests:'))
        out += [T('  {time}: download {down:g}, upload {up:g} Mbit/s, latency {ping:g} ms', time=when(s['time']), down=s['down'], up=s.get('up') or 0, ping=s.get('ping') or 0) for s in sorted(sp, key=lambda s: s['down'])[:5]]
    else:
        out.append(T('There are no speed tests for this period.'))
    out.append('')
    return out


def save_report():
    text = MTR.report(list(MON.events), VERSION)
    head, _, rest = text.partition('\n\n')
    text = head + '\n\n' + '\n'.join(report_summary()) + '\n' + rest
    f = downloads_dir() / time.strftime('Airsweep report %Y-%m-%d %H-%M.txt')
    f.write_text(text, encoding='utf-8-sig')  # с BOM — чтобы Блокнот и почта не путали кодировку
    subprocess.Popen(['explorer', '/select,', str(f)])
    return str(f)


# ---------- HTTP ----------

STATE = {'last_seen': time.time(), 'hidden': False}
DIAG = diagnose.Diagnose()
SPEED = net.SpeedTest()
MON = Monitor()
DEV = Devices()
SETTINGS = load('settings.json', {'monitor': False})
i18n.set_lang(SETTINGS.get('lang') or i18n.detect())
HISTORY = load('history.json', {'speed': [], 'checks': []})


def save_settings():
    save('settings.json', SETTINGS)


def gateway():
    prim = net.primary(net.adapters())
    return prim['gateway'] if prim else None


MTR = mtr.Mtr(SETTINGS, save_settings, load, save, gateway)
DIAG.mtr = MTR
DIAG.settings = SETTINGS
DIAG.save_settings = save_settings
MTR.on_alarm = mtr_alarm
SPEED.on_done = speed_done


def remember_check():
    r = DIAG.state.get('report')
    if r and not DIAG.state.get('saved'):
        DIAG.state['saved'] = True
        HISTORY['checks'].append({'time': round(r['time']), 'verdict': r['verdict'],
                                  'problems': [f['title'] for f in r['findings'] if f['level'] in ('bad', 'warn')]})
        HISTORY['checks'] = HISTORY['checks'][-100:]
        save('history.json', HISTORY)


def overview():
    adapters = net.adapters()
    wifi = wlan.interfaces()
    return {'adapters': adapters, 'primary': net.primary(adapters), 'wifi': wifi[0] if wifi else None}


def wifi_scan(fresh):
    nets = wlan.scan(fresh=fresh)
    prim = net.primary(net.adapters())
    gw_mac = net.arp(prim['gateway']) if prim else None
    wifi = wlan.interfaces()
    mine = diagnose.own_networks(nets, gw_mac, wifi[0] if wifi else None)
    for n in nets:
        n['mine'] = n in mine
        n['vendor'] = DEV.vendors.lookup(n['bssid'])
    nets.sort(key=lambda n: (not n['mine'], -n['rssi']))
    air_log(nets, fresh)
    others = [n for n in nets if not n['mine']]
    rank = {}
    for b in ('2.4', '5'):
        # 5 ГГц — блоками под ширину вашей сети; своей сети 5 ГГц нет — блоками по 80 МГц (обычная настройка)
        width = max((n['width'] for n in mine if n['band'] == b), default=80) if b == '5' else 20
        lst = wlan.best_channels(others, b, width)
        rank[b] = {'width': width, 'list': lst, 'pick': wlan.recommend(lst), 'own': any(n['band'] == b for n in mine)}
    return {'networks': nets, 'channels': diagnose.channel_report(nets, mine), 'driver': wlan.drivers(),
            'rank': rank, 'events': AIR['events'][-60:], 'time': time.time()}


AIR = {'prev': load('air_last.json', {}), 'events': load('air_events.json', []), 't': 0}
AIR_LOCK = threading.Lock()


def air_log(nets, fresh):
    """Журнал «что менялось в эфире»: сравниваем свежие сканы не чаще раза в 25 с (страница «Сигнал»
    сканирует каждые несколько секунд — сигнал там скачет, и журнал забился бы мелочью)."""
    with AIR_LOCK:
        now = time.time()
        if not fresh or now - AIR['t'] < 25:
            return
        AIR['t'] = now
        AIR['prev'], ev = wlan.air_diff(AIR['prev'], nets, now)
        save('air_last.json', AIR['prev'])
        if ev:
            AIR['events'] = (AIR['events'] + ev)[-300:]
            save('air_events.json', AIR['events'])


def api(method, path, query, body):
    STATE['last_seen'] = time.time()
    if path == '/api/visible':
        STATE['hidden'] = bool(body.get('hidden'))
        return {'ok': True}
    if path == '/api/status':
        if 'hidden' in query:
            STATE['hidden'] = query['hidden'][0] == '1'
        return {'version': VERSION, 'lang': i18n.LANG, 'monitor': MON.on, 'vendors': DEV.vendors.loaded(),
                'mtr': MTR.on, 'mtr_alarm': MTR.alarm(), 'devices_alarm': DEV.alarm()}
    if path == '/api/ping':
        return {'ok': True}
    if path == '/api/update':
        return updater.status(i18n.LANG)
    if path == '/api/update/apply' and method == 'POST':
        ver, err = updater.apply()
        if err:
            pre = 'could not update: '
            raise RuntimeError(T(pre + '{e}', e=err[len(pre):]) if err.startswith(pre) else T(err))
        threading.Thread(target=restart_program, daemon=True).start()   # the answer goes out first
        return {'ok': True, 'version': ver}
    if path == '/api/lang':
        if method == 'POST':
            SETTINGS['lang'] = i18n.set_lang(body.get('lang'))
            save_settings()
        return {'lang': i18n.LANG, 'dict': i18n.RU if i18n.LANG == 'ru' else {}}
    if path == '/api/overview':
        return overview()
    if path == '/api/diagnose':
        if method == 'POST':
            DIAG.start(with_devices=body.get('devices', True))
        remember_check()
        return DIAG.state
    if path == '/api/speed':
        if method == 'POST':
            SPEED.start(body.get('server') or (SETTINGS.get('speed') or {}).get('server', 'auto'))
        return SPEED.state
    if path == '/api/speed/settings':
        cfg = SETTINGS.setdefault('speed', {})
        if method == 'POST':
            if body.get('server') in ('auto', *net.SPEED_SERVERS):
                cfg['server'] = body['server']
            if 'every' in body:
                cfg['every'] = float(body['every']) if float(body['every']) in (0, 1, 3, 6, 12, 24) else 0
            if 'tariff' in body:
                cfg['tariff'] = max(0.0, min(100000.0, float(body['tariff'] or 0)))
            if 'notify' in body:
                cfg['notify'] = bool(body['notify'])
            save_settings()
        last = max((x['time'] for x in HISTORY['speed']), default=0)
        every = float(cfg.get('every') or 0)
        return {'server': cfg.get('server', 'auto'), 'every': every, 'tariff': cfg.get('tariff') or 0,
                'notify': bool(cfg.get('notify')), 'next': (max(last, SCHED.get('tried', 0)) + every * 3600) if every else None,
                'servers': {k: v['label'] for k, v in net.SPEED_SERVERS.items()}}
    if path == '/api/layers':
        return net.site_layers(str(body.get('site', ''))[:200])
    if path == '/api/upnp':
        prim = net.primary(net.adapters())
        return net.upnp(prim['ip'] if prim else None)
    if path == '/api/history':
        return HISTORY
    if path == '/api/wifi/scan':
        return wifi_scan(query.get('fresh', ['1'])[0] == '1')
    if path == '/api/wifi/live':
        w = wlan.interfaces()
        return {'wifi': w[0] if w else None, 'time': time.time()}
    if path == '/api/wifi/events/clear':
        with AIR_LOCK:
            AIR['events'] = []
            save('air_events.json', [])
        return {'ok': True}
    if path == '/api/heatmap':
        # план квартиры (картинка data:URL, уже уменьшенная страницей) и точки замеров {x, y (0..1), rssi, net, t}
        hm = load('heatmap.json', {'plan': '', 'points': []})
        if method == 'POST':
            if 'plan' in body:
                hm.update(plan=str(body['plan'] or '')[:6_000_000], w=body.get('w'), h=body.get('h'))
            if 'points' in body:
                hm['points'] = list(body['points'] or [])[-2000:]
            save('heatmap.json', hm)
        return hm
    if path == '/api/wifi/profiles':
        return {'profiles': wlan.profiles()}   # без паролей
    if path == '/api/wifi/password':
        # пароль одной сети — только по явному нажатию «Показать/Копировать/QR» на странице «Мои сети»
        return wlan.profile_password(str(body.get('name', '')))
    if path == '/api/wifi/connect':
        out, code = wlan.connect(body['name'])
        return {'ok': code == 0, 'message': out.strip()}
    if path == '/api/wifi/disconnect':
        out, code = wlan.disconnect()
        return {'ok': code == 0, 'message': out.strip()}
    if path == '/api/wifi/delete':
        out, code = wlan.delete_profile(body['name'])
        return {'ok': code == 0, 'message': out.strip()}
    if path == '/api/wifi/add':
        out, code = wlan.add_and_connect(body['ssid'], body.get('password', ''), body.get('security', 'wpa2'))
        return {'ok': code == 0, 'message': out.strip()}
    if path == '/api/devices':
        if method == 'POST':
            DEV.start()
        return DEV.snapshot()
    if path == '/api/devices/settings':
        cfg = DEV.cfg()
        if 'every' in body:
            cfg['every'] = int(body['every']) if int(body['every']) in SCAN_EVERY else 0
        if 'notify' in body:
            cfg['notify'] = bool(body['notify'])
        save_settings()
        return DEV.snapshot()
    if path == '/api/devices/keep':
        DEV.set_keep(body['mac'], bool(body.get('on')))
        return DEV.snapshot()
    if path == '/api/devices/ack':
        DEV.ack(body.get('mac'))
        return {'ok': True}
    if path == '/api/devices/notify-test':
        notify(T('New device on the network'), T('This is how a notification looks while the program window is hidden.'))
        return {'ok': True}
    if path == '/api/devices/rename':
        DEV.rename(body['mac'], body.get('name', ''))
        return {'ok': True}
    if path == '/api/devices/forget':
        DEV.forget(body['mac'])
        return {'ok': True}
    if path == '/api/devices/ports':
        ip = body['ip']
        if not re.fullmatch(r'\d{1,3}(\.\d{1,3}){3}', ip):
            raise ValueError(T('invalid address'))
        return {'ports': net.ports_scan(ip)}
    if path == '/api/devices/wake':
        net.wake(body['mac'])
        return {'ok': True}
    if path == '/api/vendors':
        n = DEV.vendors.download()
        return {'ok': True, 'count': n}
    if path == '/api/monitor':
        if method == 'POST':
            if 'on' in body:
                MON.set(body.get('on'))
                SETTINGS['monitor'] = MON.on
            if 'notify' in body:
                SETTINGS['drop_notify'] = bool(body['notify'])
            save('settings.json', SETTINGS)
        return MON.snapshot()
    if path == '/api/uptime':
        return {'days': MON.calendar(35)}
    if path == '/api/monitor/clear':
        MON.events.clear()
        save('outages.json', [])
        return {'ok': True}
    if path == '/api/mtr':
        if method == 'POST':
            MTR.set(body.get('on'))
        return MTR.snapshot(query.get('target', [None])[0])
    if path == '/api/mtr/target':
        if body.get('add'):
            MTR.add_target(body['add'])
        if body.get('remove'):
            MTR.remove_target(body['remove'])
        return {'ok': True}
    if path == '/api/mtr/settings':
        MTR.set_cfg(body)
        return {'ok': True, 'cfg': MTR.cfg}
    if path == '/api/mtr/reset':
        MTR.reset()
        return {'ok': True}
    if path == '/api/mtr/clear':
        MTR.clear_events()
        return {'ok': True}
    if path == '/api/mtr/notify-test':
        notify(T('Trace: notification test'), T('This is how an alarm looks while the program window is hidden.'))
        return {'ok': True}
    if path == '/api/mtr/report':
        return {'ok': True, 'path': save_report()}
    if path == '/api/fix':
        ok, message = fix(body.get('action'), body)
        return {'ok': ok, 'message': message}
    if path == '/api/recheck':
        return diagnose.recheck(body.get('check'))
    if path == '/api/open':
        url = body.get('url', '')
        if re.fullmatch(r'https?://(192\.168|10|172\.(1[6-9]|2\d|3[01]))\.[\d.]+(:\d+)?/?', url):
            os.startfile(url)
            return {'ok': True}
        raise ValueError(T('only home network addresses are opened'))
    raise KeyError(path)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, data, ctype='application/json; charset=utf-8'):
        if not isinstance(data, bytes):
            data = json.dumps(i18n.deep(data), ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _handle(self, method):
        u = urlparse(self.path)
        if self.headers.get('Host', '').split(':')[0] not in ('127.0.0.1', 'localhost'):
            return self._send(403, {'error': T('no access')})
        if u.path.startswith('/api/'):
            body = {}
            if method == 'POST':
                # чужая страница из браузера не должна дёргать API (подключение к сетям, смена DNS)
                if self.headers.get('Content-Type', '').split(';')[0] != 'application/json':
                    return self._send(415, {'error': T('JSON needed')})
                n = int(self.headers.get('Content-Length') or 0)
                body = json.loads(self.rfile.read(n) or b'{}') if n else {}
            try:
                return self._send(200, api(method, u.path, parse_qs(u.query), body))
            except KeyError as e:
                return self._send(404 if str(e).strip("'") == u.path else 400, {'error': T('missing field {e}', e=e)})
            except Exception as e:  # noqa: BLE001
                log(f'{u.path}: ' + traceback.format_exc())
                return self._send(500, {'error': str(e)})
        if u.path == '/lang.js':   # словарь для страницы: window.I18N = {lang, dict}; для английского словарь пуст
            js = 'window.I18N=' + json.dumps({'lang': i18n.LANG, 'dict': i18n.RU if i18n.LANG == 'ru' else {}}, ensure_ascii=False) + ';'
            return self._send(200, js.encode('utf-8'), 'application/javascript; charset=utf-8')
        rel = 'index.html' if u.path in ('/', '') else u.path.lstrip('/')
        f = (WEB / rel).resolve()
        if WEB not in f.parents or not f.is_file():
            return self._send(404, b'not found', 'text/plain')
        ctype = mimetypes.guess_type(f.name)[0] or 'application/octet-stream'
        if ctype.startswith('text/') or ctype.endswith('javascript'):
            ctype += '; charset=utf-8'
        data = f.read_bytes()
        if f.name == 'index.html':   # язык страницы известен серверу — ставим сразу, чтобы Edge не предлагал перевод
            data = data.replace(b'<html lang="en"', f'<html lang="{i18n.LANG}"'.encode(), 1)
        self._send(200, data, ctype)

    def do_GET(self):
        self._handle('GET')

    def do_POST(self):
        self._handle('POST')


# ---------- запуск ----------

def running_port():
    """Программа уже запущена? Тогда её порт."""
    try:
        port = int((CACHE / 'ready.txt').read_text(encoding='utf-8').strip())
        with socket.create_connection(('127.0.0.1', port), timeout=1) as s:
            s.sendall(b'GET /api/status HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n')
            if b'"version"' in s.recv(4096):
                return port
    except (OSError, ValueError):
        pass
    return None


def free_port(preferred=47811):
    for port in [preferred] + list(range(preferred + 1, preferred + 40)):
        with socket.socket() as s:
            try:
                s.bind(('127.0.0.1', port))
                return port
            except OSError:
                continue
    return 0


def find_edge():
    for root in (os.environ.get('ProgramFiles(x86)'), os.environ.get('ProgramFiles'), os.environ.get('LOCALAPPDATA')):
        if root:
            p = Path(root) / 'Microsoft' / 'Edge' / 'Application' / 'msedge.exe'
            if p.exists():
                return p
    return None


def open_window(port):
    url = f'http://127.0.0.1:{port}/'
    edge = find_edge()
    if edge:
        profile = CACHE / 'edge'
        args = [str(edge), f'--app={url}', f'--user-data-dir={profile}', '--no-first-run',
                '--no-default-browser-check', '--disable-sync', '--window-size=1320,880',
                '--disable-features=Translate,msEdgeSidebarV2']
        return subprocess.Popen(args, creationflags=0x08000000)
    import webbrowser
    webbrowser.open(url)
    return None


def stop_all():
    MON.on = False
    MTR.on = False
    save('uptime.json', {k: {x: round(v) for x, v in day.items()} for k, day in MON.days.items()})


def restart_program():
    """After an update: start a new process (it waits for our port) and exit without waiting for anything."""
    time.sleep(1.0)
    stop_all()
    if not updater.spawn_relaunch():
        log('restart: could not start the new process')
        return
    os._exit(0)


def main():
    CACHE.mkdir(exist_ok=True)
    if '--restart' in sys.argv:   # started by the previous version after an update: wait until it lets go of the port
        for _ in range(60):
            if not running_port():
                break
            time.sleep(0.5)
    port = running_port()
    if port:
        open_window(port)
        return
    port = free_port()
    server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    server.daemon_threads = True
    (CACHE / 'ready.txt').write_text(str(port), encoding='utf-8')
    threading.Thread(target=server.serve_forever, daemon=True).start()
    log(f'start {VERSION}, port {port}')
    if SETTINGS.get('monitor'):
        MON.set(True)
    if (SETTINGS.get('mtr') or {}).get('on'):
        MTR.set(True)
    threading.Thread(target=speed_scheduler, daemon=True).start()
    threading.Thread(target=DEV.background, daemon=True).start()
    threading.Thread(target=DEV.keepalive, daemon=True).start()
    updater.start_background()   # compare the version with GitHub - in the background
    reopened = updater.restart_flag_fresh()   # restart after an update: the window is already open, it reloads itself
    if '--no-window' in sys.argv:
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            return
    proc = None if reopened else open_window(port)
    # Окно Edge закрыто → выходим. Edge мог передать окно уже работающему процессу со своим профилем и
    # сразу выйти — поэтому ещё ждём, пока страница перестанет выходить на связь (она пишет раз в 10 с).
    while True:
        time.sleep(3)
        idle = time.time() - STATE['last_seen']
        if (proc is None or proc.poll() is not None) and idle > (25 if proc else 180):
            break
    stop_all()
    server.shutdown()
    try:
        (CACHE / 'ready.txt').unlink()
    except OSError:
        pass


if __name__ == '__main__':
    main()
