"""Трассировка по хопам в режиме MTR: каждый круг — полный traceroute (все TTL параллельно),
по каждому хопу копится статистика. Тревога — только по самой цели: промежуточный роутер,
который отвечает на ping по остаточному принципу, тревогу не поднимает.

Хопы считаем по номеру (TTL), как MTR. Смена маршрута — когда на хопе 3 круга подряд отвечает
другой адрес или 3 круга подряд другая длина пути (чередование адресов — балансировка, не смена).
"""
import concurrent.futures as cf
import copy
import ipaddress
import socket
import statistics
import threading
import time
from collections import Counter, deque

import net
from i18n import T, P, N, PL, deep, render

MAX_HOPS = 30
TIMEOUT = 800        # мс на один хоп: круг идёт параллельно, поэтому длится не дольше таймаута
INTERVAL = 2.0       # с между кругами
KEEP = 1800          # точек истории цели: час при круге в 2 с
DEFAULT = ['router', '1.1.1.1', '8.8.8.8']
WINDOWS = (60, 300, 900, 3600)

PROBES = cf.ThreadPoolExecutor(128, thread_name_prefix='mtr-probe')
ROUNDS = cf.ThreadPoolExecutor(8, thread_name_prefix='mtr-round')
NAMES = cf.ThreadPoolExecutor(4, thread_name_prefix='mtr-rdns')

OWNER_WORD = {'router': N('your router'), 'home': N('home network'), 'isp': N('first hop of your provider'),
              'beyond': N('further along the route')}
OWNER_SHORT = {'router': N('router'), 'home': N('home'), 'isp': N('provider'), 'beyond': N('beyond')}
_HOME_NETS = [ipaddress.ip_network('192.168.0.0/16'), ipaddress.ip_network('172.16.0.0/12')]


# ---------- имена хопов (rDNS) ----------

_names, _pending, _nlock = {}, {}, threading.Lock()


def name(ip):
    """Имя из кэша; если ещё не знаем — ставим в очередь и пока отдаём None."""
    if not ip:
        return None
    with _nlock:
        if ip in _names:
            return _names[ip]
        if ip not in _pending:
            _pending[ip] = NAMES.submit(_resolve, ip)
    return None


def _resolve(ip):
    n = net.rdns(ip)
    with _nlock:
        _names[ip] = n
        _pending.pop(ip, None)
    return n


def names_now(ips, wait=2.0):
    """Дождаться имён (для снимков), но не дольше wait секунд."""
    for ip in ips:
        name(ip)
    with _nlock:
        futs = [_pending[ip] for ip in ips if ip in _pending]
    if futs:
        cf.wait(futs, timeout=wait)


# ---------- чей хоп ----------

def is_home(ip):
    try:
        a = ipaddress.ip_address(ip)
        return any(a in n for n in _HOME_NETS)
    except ValueError:
        return False


def owner_of(ips, ttl):
    """Чей хоп номер ttl: 'router' (хоп 1), 'home' (модем или второй роутер в квартире — частные адреса
    сразу за роутером), 'isp' (первый хоп после дома), 'beyond' (дальше). ips — адреса хопов по порядку."""
    if ttl <= 1:
        return 'router'
    for i in range(1, ttl):
        ip = ips[i] if i < len(ips) else None
        if not (ip and is_home(ip)):
            return 'isp' if i == ttl - 1 else 'beyond'
    return 'home'


# ---------- один круг ----------

def trace_round(ip, limit, timeout=TIMEOUT):
    """Все TTL 1..limit разом. Ответ {ttl: ('reply'|'ttl'|'unreach', адрес, мс) или None},
    обрезанный по первому ответу самой цели (или «недоступно»)."""
    futs = {ttl: PROBES.submit(net.probe_ttl, ip, ttl, timeout) for ttl in range(1, limit + 1)}
    out = {}
    for ttl in range(1, limit + 1):
        try:
            r = futs[ttl].result()
        except Exception:  # noqa: BLE001
            r = None
        out[ttl] = r
        if r and r[0] in ('reply', 'unreach'):
            for f in list(futs.values())[ttl:]:
                f.cancel()
            break
    return out


# ---------- статистика ----------

class Stat:
    __slots__ = ('sent', 'recv', 'last', 'best', 'worst', 'total', 'jsum', 'jn', 'prev')

    def __init__(self):
        self.sent = self.recv = self.jn = 0
        self.total = self.jsum = 0.0
        self.last = self.best = self.worst = self.prev = None

    def add(self, rtt):
        self.sent += 1
        self.last = rtt
        if rtt is None:
            return
        self.recv += 1
        self.total += rtt
        self.best = rtt if self.best is None else min(self.best, rtt)
        self.worst = rtt if self.worst is None else max(self.worst, rtt)
        if self.prev is not None:
            self.jsum += abs(rtt - self.prev)
            self.jn += 1
        self.prev = rtt

    def out(self):
        return {'sent': self.sent, 'recv': self.recv,
                'loss': round((self.sent - self.recv) * 100 / self.sent, 1) if self.sent else None,
                'last': self.last, 'best': self.best, 'worst': self.worst,
                'avg': round(self.total / self.recv, 1) if self.recv else None,
                'jitter': round(self.jsum / self.jn, 1) if self.jn else None}


def series_stat(points):
    """Статистика по точкам (t, мс|None) — для окна тревоги."""
    ok = [r for _, r in points if r is not None]
    n = len(points)
    return {'sent': n, 'lost': n - len(ok), 'loss': round((n - len(ok)) * 100 / n, 1) if n else None,
            'avg': round(statistics.mean(ok), 1) if ok else None, 'best': min(ok) if ok else None,
            'worst': max(ok) if ok else None,
            'jitter': round(statistics.mean(abs(a - b) for a, b in zip(ok, ok[1:])), 1) if len(ok) > 1 else None}


class Hop:
    def __init__(self, ttl):
        self.ttl = ttl
        self.stat = Stat()
        self.ips = Counter()
        self.ip = None

    def add(self, r):
        self.stat.add(r[2] if r else None)
        if r:
            self.ip = r[1]
            self.ips[r[1]] += 1


class Target:
    def __init__(self, tid, host, label, custom=False):
        self.id, self.host, self.label, self.custom = tid, host, label, custom
        self.ip = None
        self.error = None
        self.reset()

    def reset(self):
        self.hops = {}                       # ttl → Hop
        self.dest = deque(maxlen=KEEP)       # (t, мс|None) — ответы самой цели
        self.first = deque(maxlen=KEEP)      # (t, мс|None) — хоп 1 (ваш роутер)
        self.dstat = Stat()
        self.rounds = 0
        self.reached = None                  # на каком хопе цель ответила в последнем круге
        self.stable, self.cand = {}, {}      # ttl → адрес; ttl → (адрес, сколько кругов подряд)
        self.stable_len, self.cand_len = None, (None, 0)
        self.alarm = None

    def limit(self):
        # первый круг — до 16 хопов (обычный путь короче), чтобы не слать много запросов разом
        return min(MAX_HOPS, self.stable_len + 2) if self.stable_len else 16 if not self.rounds else MAX_HOPS

    def update(self, res, t):
        """Учесть круг. Возвращает тексты событий смены маршрута."""
        reached = next((ttl for ttl, r in res.items() if r and r[0] == 'reply'), None)
        failed = {ttl for ttl, r in res.items() if r and r[0] == 'error'}  # запрос не ушёл — не потеря
        if not reached:
            # цель промолчала: хопы дальше известной длины пути — те же пакеты к цели, их не считаем
            answered = [ttl for ttl, r in res.items() if r and ttl not in failed]
            end = max([self.stable_len or 0] + answered) or max(res)
            res = {ttl: r for ttl, r in res.items() if ttl <= end}
        res = {ttl: r for ttl, r in res.items() if ttl not in failed}
        for ttl, r in res.items():
            self.hops.setdefault(ttl, Hop(ttl)).add(r)
        if reached or not failed:  # без ответа цели и со сбоями отправки круг для цели не считаем
            d = res[reached][2] if reached else None
            self.dest.append((round(t, 1), d))
            self.dstat.add(d)
        if 1 in res:
            self.first.append((round(t, 1), res[1][2] if res[1] else None))
        self.reached = reached
        self.rounds += 1
        # сбой отправки на хопе до цели — длина пути в этом круге недостоверна
        return self._detect(res, None if any(f < (reached or 0) for f in failed) else reached)

    def _detect(self, res, reached):
        changes = []
        for ttl, r in res.items():
            if not r or r[0] == 'reply':
                continue
            ip, old = r[1], self.stable.get(ttl)
            if ip == old:
                self.cand.pop(ttl, None)
                continue
            if old is None:                  # хоп впервые ответил — знакомство, а не смена
                self.stable[ttl] = ip
                continue
            c = self.cand.get(ttl)
            n = c[1] + 1 if c and c[0] == ip else 1
            self.cand[ttl] = (ip, n)
            if n >= 3:
                self.stable[ttl] = ip
                self.cand.pop(ttl, None)
                changes.append(T('hop {ttl}: {old} → {ip}', ttl=ttl, old=_label(old), ip=_label(ip)))
        ev = []
        if changes:
            ev.append(P('Route changed: {changes}', changes='; '.join(changes)))
        if reached:
            if reached == self.stable_len:
                self.cand_len = (None, 0)
            else:
                c = self.cand_len
                n = c[1] + 1 if c[0] == reached else 1
                self.cand_len = (reached, n)
                if self.stable_len is None or n >= 3:
                    old, self.stable_len = self.stable_len, reached
                    self.cand_len = (None, 0)
                    for ttl in [k for k in self.hops if k > reached]:
                        del self.hops[ttl]
                        self.stable.pop(ttl, None)
                        self.cand.pop(ttl, None)
                    if old:
                        word = T('longer') if reached > old else T('shorter')
                        ev.append(P('The path became {word}: {old} → {reached} {reached2}', word=word, old=old, reached=reached, reached2=_hops(reached)))
        return ev

    def window(self, seconds):
        now = time.time()
        return series_stat([p for p in self.dest if p[0] >= now - seconds])

    def check_alarm(self, cfg):
        """Тревога по самой цели за окно. Возвращает текст события при включении/выключении."""
        w = self.window(cfg['window'])
        why = []
        if w['sent'] >= min(20, cfg['window'] / INTERVAL / 2):  # по 2–3 кругам не судим
            if w['loss'] > cfg['loss']:
                why.append(T('loss {loss:g}%', loss=w['loss']))
            if w['avg'] is not None and w['avg'] > cfg['ms']:
                why.append(T('latency {avg:g} ms', avg=w['avg']))
        was = self.alarm
        self.alarm = ', '.join(why) or None
        if self.alarm and not was:
            return 'alarm', P('Alarm: {alarm} over {window}', alarm=self.alarm, window=_win(cfg["window"]))
        if was and not self.alarm:
            return 'ok', P('Alarm cleared: the connection to the target is back to normal')
        return None

    def hop_list(self):
        """Хопы по порядку с оценкой: где молчат, где только экономят на ответах, где начинаются потери."""
        ttls = sorted(self.hops)
        if not ttls:
            return [], None
        ips = [self.hops[t].ip if t in self.hops else None for t in range(1, ttls[-1] + 1)]
        dest_ttl = self.stable_len if self.stable_len in self.hops else None
        out = []
        for t in ttls:
            h = self.hops[t]
            s = h.stat.out()
            is_dest = t == dest_ttl
            if is_dest:
                s.update(self.dstat.out())     # у цели — честная статистика по кругам
            others = [ip for ip, _ in h.ips.most_common(4) if ip != h.ip][:3]
            out.append({'ttl': t, 'ip': h.ip, 'name': name(h.ip), 'others': others, 'dest': is_dest,
                        'owner': owner_of(ips, t), **s})
        last_resp = max((h['ttl'] for h in out if h['recv']), default=0)
        for i, h in enumerate(out):
            later = [x['loss'] for x in out[i + 1:] if x['recv']]
            if h['dest']:
                h['note'] = None
            elif not h['recv']:
                h['note'] = 'silent' if h['ttl'] < last_resp else 'gone'
            elif h['loss'] and later and min(later) < h['loss'] * 0.5:
                h['note'] = 'ratelimit'      # дальше пакеты проходят — узел просто экономит на ответах
            else:
                h['note'] = None
        start = loss_start(out)
        if start:
            start['note'] = 'start'
        return out, start


def loss_start(hops):
    """Хоп, с которого начинаются настоящие потери: у цели потери есть, и у этого хопа и всех
    следующих (которые вообще отвечают) — не меньше половины потерь цели."""
    dest = next((h for h in hops if h['dest']), None)
    if not dest or not dest['sent'] or (dest['sent'] - dest['recv']) < 2 or dest['loss'] < 2:
        return None
    floor = max(1.0, dest['loss'] * 0.5)
    start = None
    for h in reversed([h for h in hops if h['recv']]):
        if h['loss'] >= floor:
            start = h
        else:
            break
    return start


def stop_point(hops, reached, baseline=None):
    """Где пропал ответ, если цель молчит. baseline — хопы обычного (рабочего) пути [{ttl, ip}]."""
    if reached:
        return {'owner': None, 'text': P('At the time of the snapshot the trace reached the target — the connection has returned or the outage was short.')}
    last = max((h['ttl'] for h in hops if h.get('recv', h.get('ok'))), default=0)
    base = sorted(baseline or [], key=lambda b: b['ttl'])
    nxt = next((b for b in base if b['ttl'] > last and b.get('ip')), None)
    ttl = nxt['ttl'] if nxt else last + 1
    ips = [None] * max(ttl, len(hops))
    for b in (base or hops):
        if b['ttl'] <= len(ips):
            ips[b['ttl'] - 1] = b.get('ip')
    owner = owner_of(ips, ttl)
    ip = nxt['ip'] if nxt else None
    who = f' ({_label(ip)})' if ip else ''
    prev = next((h for h in hops if h['ttl'] == last), None)
    prev_s = f' ({_label(prev["ip"])})' if prev and prev.get('ip') else ''
    text = {
        'router': P('The router itself no longer answers (hop 1) — an outage at home: Wi-Fi, cable or the router.'),
        'home': P('The router answers, but the next home device{who} does not: a modem or a second router.', who=who),
        'isp': P('The router answers, but the first hop of the provider{who} does not: a break on the line to your home or at the provider.', who=who),
        'beyond': P('Hops up to {last}{prev_s} answer, further ones do not: a break further along the route, in the provider network or on the internet.', last=last, prev_s=prev_s),
    }[owner]
    return {'owner': owner, 'ttl': ttl, 'ip': ip, 'last': last, 'text': text}


def measure(ip, rounds=15, interval=0.3, timeout=700):
    """Короткая трассировка: несколько кругов подряд. Возвращает Target с накопленной статистикой."""
    tg = Target(ip, ip, ip)
    tg.ip = ip
    for _ in range(rounds):
        t = time.time()
        tg.update(trace_round(ip, tg.limit(), timeout), t)
        time.sleep(max(0.0, interval - (time.time() - t)))
    return tg


def snapshot(ip, baseline=None, rounds=3):
    """Снимок трассы на момент обрыва: какие хопы отвечают и где пропал ответ."""
    tg = measure(ip, rounds, 0.3, TIMEOUT)
    hops, _ = tg.hop_list()
    reached = any(r is not None for _, r in tg.dest)
    resp = [h['ttl'] for h in hops if h['recv']]
    keep = max(resp, default=0) + 1
    hops = [h for h in hops if h['ttl'] <= keep]
    names_now([h['ip'] for h in hops if h['ip']])
    return {'time': round(time.time()), 'target': ip, 'reached': reached,
            'hops': [{'ttl': h['ttl'], 'ip': h['ip'], 'name': name(h['ip']), 'ok': h['recv'] > 0, 'avg': h['avg']}
                     for h in hops],
            'stop': stop_point(hops, reached, baseline)}


def _label(ip):
    n = name(ip)
    # имена вида 95.59.172.98.static.telecom.kz ничего не добавляют к адресу
    return f'{ip} {n}' if n and ip not in n and ip.replace('.', '-') not in n else str(ip)


def _hops(n):
    return PL(n, 'hop', 'hops')


def _win(sec):
    return T('{sec} min', sec=sec // 60) if sec < 3600 else T('1 hour')


# ---------- фоновая трассировка ----------

class Mtr:
    """Фоновый MTR по нескольким целям. Цели по умолчанию — роутер, 1.1.1.1, 8.8.8.8; свои — в настройках."""

    def __init__(self, settings, save_settings, load, save, gateway):
        self.settings, self._save_settings = settings, save_settings
        self._load, self._save = load, save
        self._gateway = gateway
        cfg = settings.get('mtr') or {}
        self.cfg = {'window': cfg.get('window', 300), 'loss': cfg.get('loss', 2), 'ms': cfg.get('ms', 150),
                    'notify': cfg.get('notify', True)}
        self.on_alarm = None   # [(цель, текст)] — airsweep.py показывает уведомление Windows
        self.targets = {}
        for host in DEFAULT + list(cfg.get('custom') or []):
            self._add(host, custom=host not in DEFAULT)
        self.events = self._load('trace_events.json', [])
        self.on = False
        self.since = None
        self.lock = threading.RLock()
        self.thread = None

    def _add(self, host, custom=False):
        label = P('Router') if host == 'router' else host
        self.targets[host] = Target(host, None if host == 'router' else host, label, custom)

    def _persist(self):
        self.settings['mtr'] = {**self.cfg, 'on': self.on,
                                'custom': [t.host for t in self.targets.values() if t.custom]}
        self._save_settings()

    def set(self, on):
        self.on = bool(on)
        if self.on and not (self.thread and self.thread.is_alive()):
            self.since = time.time()
            self.thread = threading.Thread(target=self._loop, daemon=True)
            self.thread.start()
        self._persist()

    def add_target(self, host):
        host = host.strip().lower()
        if not host or len(host) > 120 or not all(c.isalnum() or c in '.-' for c in host):
            raise ValueError(T('enter an address or a site name, for example ya.ru'))
        if host in self.targets:
            return
        if len([t for t in self.targets.values() if t.custom]) >= 5:
            raise ValueError(T('no more than five custom targets'))
        ip = net.resolve(host)
        if not ip:
            raise ValueError(T('the name {host} cannot be resolved', host=host))
        with self.lock:
            self._add(host, custom=True)
            self.targets[host].ip = ip
        self._persist()

    def remove_target(self, tid):
        with self.lock:
            t = self.targets.get(tid)
            if t and t.custom:
                del self.targets[tid]
        self._persist()

    def set_cfg(self, body):
        w = int(body.get('window', self.cfg['window']))
        self.cfg['window'] = w if w in WINDOWS else 300
        self.cfg['loss'] = max(0.0, min(100.0, float(body.get('loss', self.cfg['loss']))))
        self.cfg['ms'] = max(1, min(5000, int(float(body.get('ms', self.cfg['ms'])))))
        self.cfg['notify'] = bool(body.get('notify', self.cfg['notify']))
        self._persist()

    def reset(self):
        with self.lock:
            for t in self.targets.values():
                t.reset()
            self.since = time.time()

    def clear_events(self):
        self.events = []
        self._save('trace_events.json', [])

    def _event(self, tg, kind, text):
        self.events.append({'time': round(time.time()), 'target': tg.label, 'kind': kind, 'text': text})
        self.events = self.events[-300:]
        self._save('trace_events.json', self.events)

    def _resolve(self):
        for t in list(self.targets.values()):
            if t.id == 'router':
                gw = self._gateway()
                if gw != t.ip:
                    with self.lock:
                        t.reset()
                        t.ip = gw
                t.error = None if gw else T('not connected')
            else:
                ip = net.resolve(t.host) if not t.host.replace('.', '').isdigit() else t.host
                if ip and t.ip and ip != t.ip:
                    with self.lock:
                        t.reset()
                if ip:
                    t.ip = ip
                t.error = None if t.ip else T('name not found')

    def _loop(self):
        i = 0
        while self.on:
            t0 = time.time()
            if i % 30 == 0:
                try:
                    self._resolve()
                except Exception:  # noqa: BLE001
                    pass
            fired = []
            work = [(tg, ROUNDS.submit(trace_round, tg.ip, tg.limit())) for tg in list(self.targets.values()) if tg.ip]
            for tg, fut in work:
                try:
                    res = fut.result()
                except Exception:  # noqa: BLE001
                    continue
                with self.lock:
                    if self.targets.get(tg.id) is not tg or tg.ip is None:
                        continue
                    for text in tg.update(res, t0):
                        self._event(tg, 'route', text)
                    a = tg.check_alarm(self.cfg)
                if a:
                    self._event(tg, *a)
                    if a[0] == 'alarm':
                        fired.append((tg.label, tg.alarm, render(a[1])))
            if fired and self.on_alarm:   # одно уведомление на круг, даже если тревога сразу по нескольким целям
                try:
                    self.on_alarm(fired)
                except Exception:  # noqa: BLE001
                    pass
            i += 1
            time.sleep(max(0.2, INTERVAL - (time.time() - t0)))

    def alarm(self):
        return any(t.alarm for t in self.targets.values())

    def baseline(self, ip):
        """Рабочий путь до ip, если трассировка его уже знает: [{ttl, ip}]."""
        with self.lock:
            t = next((t for t in self.targets.values() if t.ip == ip and t.stable_len), None)
            if not t:
                return None
            return [{'ttl': k, 'ip': t.stable.get(k) or t.hops[k].ip} for k in sorted(t.hops) if k <= t.stable_len]

    def live(self, ip, min_rounds=30):
        """Цель с накопленной статистикой (для «Проверить всё»), если трассировка идёт достаточно долго."""
        with self.lock:
            t = next((t for t in self.targets.values() if self.on and t.ip == ip and t.rounds >= min_rounds), None)
            return copy.deepcopy(t) if t else None  # копия: фоновый круг меняет хопы на ходу

    def snapshot(self, tid=None):
        with self.lock:
            tlist = []
            for t in self.targets.values():
                w = t.window(self.cfg['window'])
                tlist.append({'id': t.id, 'label': t.label, 'host': t.host, 'ip': t.ip, 'custom': t.custom,
                              'error': t.error, 'rounds': t.rounds, 'alarm': t.alarm, 'window': w,
                              'path': t.stable_len, 'reached': t.reached})
            sel = self.targets.get(tid) or next(iter(self.targets.values()))
            hops, start = sel.hop_list()
            span = max(self.cfg['window'], 300)
            now = time.time()
            detail = {'id': sel.id, 'hops': hops, 'start': start['ttl'] if start else None,
                      'dest': sel.dstat.out(),
                      'series': [list(p) for p in sel.dest if p[0] >= now - span],
                      'first': [list(p) for p in sel.first if p[0] >= now - span] if sel.id != 'router' else [],
                      'span': span}
        return {'on': self.on, 'since': self.since, 'cfg': self.cfg, 'targets': tlist, 'detail': detail,
                'events': self.events[-100:], 'alarm': self.alarm(), 'now': now}

    def report(self, outages, version=''):
        """Текстовый отчёт для провайдера: таблицы хопов по всем целям, события, трассы при обрывах."""
        outages = deep(outages)
        def v(x, unit=''):
            return '—' if x is None else f'{x:g}{unit}'

        def when(t, fmt='%d.%m.%Y %H:%M:%S'):
            return time.strftime(fmt, time.localtime(t))

        out = [T('Connection quality report — {M}', M=when(time.time(), "%d.%m.%Y %H:%M")),
               T('MTR-style trace: every 2 seconds the path to the target is checked again, '
               'and statistics build up for every node (hop).')]
        out.append((T('Tracing since ') + when(self.since) if self.on and self.since else T('Tracing is off right now'))
                   + T('. Alarm threshold: loss above {loss:g}% or latency above {ms} ms over {window}.', loss=self.cfg["loss"], ms=self.cfg["ms"], window=_win(self.cfg["window"])))
        if version:
            out.append(f'Airsweep {version}')
        out.append('')
        head = (f'{"#":>2}  {T("Node"):<15}  {T("Owner"):<10}{T("Loss"):>8}{T("Now"):>8}{T("Average"):>9}{T("Best"):>8}'
                    f'{T("Worst"):>8}{T("Jitter"):>9}{T("Sent"):>7}  {T("Name / note")}')
        with self.lock:
            targets = [t for t in self.targets.values() if t.rounds]
            for t in targets:
                hops, start = t.hop_list()
                w = t.window(self.cfg['window'])
                d = t.dstat.out()
                out.append('=' * 100)
                out.append(T('Target: {label}', label=t.label) + (f' ({t.ip})' if t.ip and t.ip != t.label else '')
                           + T(' · rounds: {rounds}', rounds=t.rounds) + (T(' · ALARM: {alarm}', alarm=t.alarm) if t.alarm else ''))
                out.append(T('Overall: loss {loss}, average {ms}, jitter {ms2}. Over {window}: loss {loss2}, average {ms3}, jitter {ms4}.', loss=v(d["loss"], "%"), ms=v(d["avg"], T(" ms")), ms2=v(d["jitter"], T(" ms")), window=_win(self.cfg["window"]), loss2=v(w["loss"], "%"), ms3=v(w["avg"], T(" ms")), ms4=v(w["jitter"], T(" ms"))))
                if start:
                    out.append(T('Loss starts at hop {ttl} ({ip}) — {owner}.', ttl=start["ttl"], ip=_label(start["ip"]), owner=T(OWNER_WORD[start["owner"]])))
                out.append('')
                out.append(head)
                gone = 0
                for h in hops:
                    if h['note'] == 'gone':
                        gone += 1
                        continue
                    note = {'silent': T('silent to ping (this is normal)'),
                            'ratelimit': T('not loss: packets get through further on'),
                            'start': T('<- loss starts here')}.get(h['note'], '')
                    nm = name(h['ip'])
                    nm = nm if nm and h['ip'] and h['ip'] not in nm and h['ip'].replace('.', '-') not in nm else ''
                    extra = '; '.join(x for x in (nm, T('target') if h['dest'] else '', note,
                                                    'also: ' + ', '.join(h['others']) if h['others'] else '') if x)
                    loss = '—' if h['note'] == 'silent' else v(h['loss'], '%')
                    out.append(f'{h["ttl"]:>2}  {h["ip"] or "* * *":<15}  {T(OWNER_SHORT[h["owner"]]):<10}'
                               f'{loss:>8}{v(h["last"]):>8}{v(h["avg"]):>9}{v(h["best"]):>8}{v(h["worst"]):>8}'
                               f'{v(h["jitter"]):>9}{h["sent"]:>7}  {extra}'.rstrip())
                if gone:
                    out.append(T('    further {gone} {gone2} do not answer — the target was not reached', gone=gone, gone2=_hops(gone)))
                out.append('')
            if not targets:
                out += [T('No trace statistics yet: switch on “Trace” and let it run for a while.'), '']
            events = deep(list(self.events))
        out.append('=' * 100)
        out.append(T('Trace events (route changes, alarms)'))
        out += [f'{when(e["time"])}  {e["target"]}: {e["text"]}' for e in events[-200:]] or [T('none')]
        out.append('')
        out.append('=' * 100)
        out.append(T('Outages and the trace taken during them (up to ') + str(next(
            (e['trace']['target'] for e in outages if e.get('trace')), '1.1.1.1')) + ')')
        for e in outages[-100:]:
            what = T('no link to the router (at home)') if e['kind'] == 'router' else T('no internet while the router works')
            end = when(e['end'], '%H:%M:%S') if e.get('end') else T('ongoing')
            dur = T(' ({secs} s)', secs=round(e["end"] - e["start"])) if e.get('end') else ''
            out.append('')
            out.append(f'{when(e["start"])} — {end}{dur}: {what}')
            tr = e.get('trace')
            if not tr:
                continue
            stop = tr.get('stop') or {}
            out.append(T('  Trace at {S}: {text}', S=when(tr["time"], "%H:%M:%S"), text=stop.get("text", "")))
            for h in tr['hops']:
                ip = h['ip'] or ('* * *' + (T(' (usually {ip})', ip=stop["ip"]) if h['ttl'] == stop.get('ttl') and stop.get('ip') else ''))
                nm = f'  {h["name"]}' if h.get('name') and h['ip'] and h['ip'] not in h['name'] else ''
                out.append(f'  {h["ttl"]:>2}. {ip}{nm} — ' + (T('{avg} ms', avg=v(h["avg"])) if h['ok'] else T('no answer')))
            base = tr.get('baseline')
            if base:
                out.append(T('  Usual path: ') + ' → '.join(b['ip'] or '*' for b in base))
        if not outages:
            out.append(T('none'))
        return '\n'.join(out) + '\n'
