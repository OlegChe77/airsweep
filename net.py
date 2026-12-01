"""Сеть: настройки адаптеров, пинг, DNS, сайты, внешний IP, замер скорости, устройства в сети, Wake-on-LAN.

Пинг и ARP — через iphlpapi (ctypes): прав администратора не нужно, от языка Windows не зависит.
Настройки адаптеров — одним вызовом PowerShell (Get-NetAdapter и соседи) в JSON.
"""
import concurrent.futures as cf
import ctypes
import ctypes.wintypes as wt
import ipaddress
import json
import random
import re
import socket
import ssl
import statistics
import struct
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
import i18n
from i18n import T, P, N, PL

NO_WINDOW = 0x08000000
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Airsweep/1.0'

_ip = ctypes.windll.iphlpapi
_ip.IcmpCreateFile.restype = wt.HANDLE
_ip.IcmpSendEcho.argtypes = [wt.HANDLE, wt.ULONG, ctypes.c_void_p, wt.WORD, ctypes.c_void_p, ctypes.c_void_p,
                             wt.DWORD, wt.DWORD]
_ip.IcmpSendEcho.restype = wt.DWORD
_ip.IcmpCloseHandle.argtypes = [wt.HANDLE]
_ip.SendARP.argtypes = [wt.ULONG, wt.ULONG, ctypes.c_void_p, ctypes.POINTER(wt.ULONG)]
_ip.SendARP.restype = wt.DWORD


def _addr(ip):
    return struct.unpack('<I', socket.inet_aton(ip))[0]


def resolve(host):
    try:
        return socket.gethostbyname(host)
    except OSError:
        return None


def ping_once(ip, timeout=1000, size=32):
    """Время ответа в мс (дробное) или None."""
    h = _ip.IcmpCreateFile()
    if not h or h == wt.HANDLE(-1).value:
        return None
    try:
        data = b'airsweep-' * (size // 9 + 1)
        buf = ctypes.create_string_buffer(64 + size + 16)
        with ICMP_SLOTS:  # делим лимит с трассировкой (см. probe_ttl)
            t = time.perf_counter()
            n = _ip.IcmpSendEcho(h, _addr(ip), data[:size], size, None, buf, len(buf), timeout)
            dt = (time.perf_counter() - t) * 1000
        if n and struct.unpack_from('<I', buf, 4)[0] == 0:
            return round(dt, 1)
        return None
    finally:
        _ip.IcmpCloseHandle(h)


class IP_OPTION_INFORMATION(ctypes.Structure):
    _fields_ = [('Ttl', ctypes.c_ubyte), ('Tos', ctypes.c_ubyte), ('Flags', ctypes.c_ubyte),
                ('OptionsSize', ctypes.c_ubyte), ('OptionsData', ctypes.c_void_p)]


IP_TTL_EXPIRED = (11013, 11014)        # IP_TTL_EXPIRED_TRANSIT / _REASSEM: ответил промежуточный узел
IP_UNREACHABLE = (11002, 11003, 11004, 11005)
_LOCAL = set()


def local_ips():
    if not _LOCAL:
        try:
            _LOCAL.update(socket.gethostbyname_ex(socket.gethostname())[2])
        except OSError:
            pass
        _LOCAL.update(('0.0.0.0', '127.0.0.1'))
    return _LOCAL


# Windows не любит много эхо-запросов разом: при ~60 одновременных часть сразу (за десятки мс, не дождавшись
# таймаута) возвращается с IP_REQ_TIMED_OUT. Поэтому пробы трассировки идут не больше ICMP_SLOTS за раз,
# а «таймаут» раньше половины срока считаем сбоем отправки (повтор, потом 'error' — не потеря).
ICMP_SLOTS = threading.BoundedSemaphore(24)


def probe_ttl(ip, ttl, timeout=800):
    """Один эхо-запрос с ограниченным TTL (для трассировки).
    Ответ: ('reply' | 'ttl' | 'unreach', адрес ответившего, мс), ('error', None, None) — запрос не ушёл,
    или None, если тишина."""
    for attempt in range(2):
        with ICMP_SLOTS:
            r = _probe_ttl(ip, ttl, timeout)
        if r != 'early':
            return r
        time.sleep(0.05)
    return 'error', None, None


def _probe_ttl(ip, ttl, timeout):
    h = _ip.IcmpCreateFile()
    if not h or h == wt.HANDLE(-1).value:
        return 'early'
    try:
        opt = IP_OPTION_INFORMATION(Ttl=ttl)
        data = b'airsweep-trace'
        buf = ctypes.create_string_buffer(256 + len(data))
        t = time.perf_counter()
        # при «TTL истёк» функция может вернуть 0, но ответ в буфере всё равно лежит — смотрим статус в нём
        _ip.IcmpSendEcho(h, _addr(ip), data, len(data), ctypes.byref(opt), buf, len(buf), timeout)
        dt = (time.perf_counter() - t) * 1000
        addr_raw, status, kernel_rtt = struct.unpack_from('<4sII', buf, 0)
        addr = socket.inet_ntoa(addr_raw)
        if status == 11010 and dt < timeout / 2:
            return 'early'
        if addr == '0.0.0.0':
            return None
        # своё время точнее до долей мс, но поток мог ждать GIL — не больше времени ядра (целые мс) + 1
        rtt = round(min(dt, kernel_rtt + 1), 1)
        if status == 0:
            return 'reply', addr, rtt
        if status in IP_TTL_EXPIRED:
            return 'ttl', addr, rtt
        if status in IP_UNREACHABLE and addr not in local_ips():
            return 'unreach', addr, rtt
        return None
    finally:
        _ip.IcmpCloseHandle(h)


def ping_series(host, count=10, interval=0.2, timeout=1000):
    ip = resolve(host) if not re.fullmatch(r'[\d.]+', host) else host
    if not ip:
        return {'host': host, 'ip': None, 'sent': count, 'lost': count, 'loss': 100, 'avg': None, 'min': None,
                'max': None, 'jitter': None, 'error': T('name not found')}
    rtts = []
    for i in range(count):
        rtts.append(ping_once(ip, timeout))
        if i < count - 1:
            time.sleep(interval)
    ok = [r for r in rtts if r is not None]
    lost = count - len(ok)
    return {
        'host': host, 'ip': ip, 'sent': count, 'lost': lost, 'loss': round(lost * 100 / count),
        'avg': round(statistics.mean(ok), 1) if ok else None,
        'min': min(ok) if ok else None, 'max': max(ok) if ok else None,
        'jitter': round(statistics.mean(abs(a - b) for a, b in zip(ok, ok[1:])), 1) if len(ok) > 1 else None,
        'samples': rtts,
    }


def arp(ip, timeout_hint=None):
    mac = (ctypes.c_ubyte * 8)()
    ln = wt.ULONG(6)
    if _ip.SendARP(_addr(ip), 0, mac, ctypes.byref(ln)) == 0 and ln.value == 6:
        return ':'.join(f'{b:02x}' for b in mac[:6])
    return None


# ---------- настройки адаптеров ----------

PS_CONFIG = r'''
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$ErrorActionPreference = 'SilentlyContinue'
Get-NetAdapter | Where-Object { $_.Status -ne 'Not Present' } | ForEach-Object {
  $i = $_.ifIndex
  $ip = Get-NetIPAddress -InterfaceIndex $i -AddressFamily IPv4 | Select-Object -First 1
  $v6 = @(Get-NetIPAddress -InterfaceIndex $i -AddressFamily IPv6 | Where-Object { $_.PrefixOrigin -ne 'WellKnown' -and $_.IPAddress -notlike 'fe80*' }).Count
  $gw = Get-NetRoute -InterfaceIndex $i -DestinationPrefix '0.0.0.0/0' | Sort-Object RouteMetric | Select-Object -First 1
  $ipif = Get-NetIPInterface -InterfaceIndex $i -AddressFamily IPv4
  [pscustomobject]@{
    index = $i; name = $_.Name; desc = $_.InterfaceDescription; status = "$($_.Status)"; mac = $_.MacAddress
    speed = $_.LinkSpeed; media = "$($_.PhysicalMediaType)"; hardware = [bool]$_.HardwareInterface; virtual = [bool]$_.Virtual
    ip = $ip.IPAddress; prefix = $ip.PrefixLength; gateway = $gw.NextHop
    metric = [int]$gw.RouteMetric + [int]$ipif.InterfaceMetric
    dns = @((Get-DnsClientServerAddress -InterfaceIndex $i -AddressFamily IPv4).ServerAddresses)
    dhcp = "$($ipif.Dhcp)"; mtu = $ipif.NlMtu; ipv6 = $v6
  }
} | ConvertTo-Json -Depth 3
'''


def powershell(script, timeout=30):
    """Читающий запрос к Windows (без прав администратора): скрипт — наш константный текст, обычным `-Command`."""
    p = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', script],
                       stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout, creationflags=NO_WINDOW)
    return p.stdout.decode('utf-8-sig', 'replace'), p.returncode


class SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [('cbSize', wt.DWORD), ('fMask', ctypes.c_ulong), ('hwnd', wt.HWND), ('lpVerb', wt.LPCWSTR),
                ('lpFile', wt.LPCWSTR), ('lpParameters', wt.LPCWSTR), ('lpDirectory', wt.LPCWSTR),
                ('nShow', ctypes.c_int), ('hInstApp', wt.HINSTANCE), ('lpIDList', ctypes.c_void_p),
                ('lpClass', wt.LPCWSTR), ('hkeyClass', wt.HKEY), ('dwHotKey', wt.DWORD),
                ('hIcon', wt.HANDLE), ('hProcess', wt.HANDLE)]


def run_as_admin(commands, timeout=90):
    """Выполнить цепочку команд Windows с правами администратора → код выхода последней (-1 — отказ в UAC).

    Обычный запрос прав через ShellExecute «runas»: Windows сама показывает окно UAC с именем программы.
    Запускаем только cmd.exe с готовыми командами из нашего кода (без PowerShell и без кодированных строк);
    окно запущенной команды видно (свёрнуто, без фокуса) — ничего не прячем.
    commands — список строк, соединяются через « & ».
    """
    SEE_MASK_NOCLOSEPROCESS, SW_SHOWMINNOACTIVE = 0x40, 7
    k = ctypes.windll.kernel32
    k.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
    k.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
    k.CloseHandle.argtypes = [wt.HANDLE]
    ctypes.windll.shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(SHELLEXECUTEINFOW)]
    info = SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = SEE_MASK_NOCLOSEPROCESS
    info.lpVerb = 'runas'
    info.lpFile = 'cmd.exe'
    info.lpParameters = '/d /c "' + ' & '.join(commands) + '"'
    info.nShow = SW_SHOWMINNOACTIVE
    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(info)) or not info.hProcess:
        return -1
    try:
        if k.WaitForSingleObject(info.hProcess, timeout * 1000) != 0:
            return -1
        code = wt.DWORD()
        k.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
        return code.value
    finally:
        k.CloseHandle(info.hProcess)


def adapters():
    out, _ = powershell(PS_CONFIG)
    try:
        data = json.loads(out or '[]')
    except json.JSONDecodeError:
        return []
    if isinstance(data, dict):
        data = [data]
    for a in data:
        a['mac'] = (a.get('mac') or '').replace('-', ':').lower()
        a['dns'] = [d for d in (a.get('dns') or []) if d]
        m = re.match(r'([\d.,]+)\s*([KMG])bps', a.get('speed') or '')
        if m:
            val = float(m.group(1).replace(',', '.'))
            a['speed_mbps'] = val * {'K': 0.001, 'M': 1, 'G': 1000}[m.group(2)]
            a['speed'] = P('{n} {unit}', n=m.group(1), unit={'K': P('Kbit/s'), 'M': P('Mbit/s'), 'G': P('Gbit/s')}[m.group(2)])
        a['wifi'] = bool(re.search(r'802\.11|wireless|wi-?fi|беспровод', f"{a.get('media')} {a.get('desc')} {a.get('name')}", re.I))
    data.sort(key=lambda a: (not a.get('gateway'), a.get('status') != 'Up', a.get('metric') or 9999))
    return data


def primary(adapters_list):
    """Адаптер, через который идёт интернет (есть шлюз, меньшая метрика)."""
    for a in adapters_list:
        if a.get('gateway') and a.get('status') == 'Up' and a.get('ip'):
            return a
    return None


# ---------- DNS ----------

PUBLIC_DNS = [('Yandex', '77.88.8.8'), ('Cloudflare', '1.1.1.1'), ('Google', '8.8.8.8'), ('AdGuard', '94.140.14.14')]


def dns_query(server, name, timeout=2.0):
    tid = random.randint(0, 0xFFFF)
    q = struct.pack('>HHHHHH', tid, 0x0100, 1, 0, 0, 0)
    q += b''.join(bytes([len(p)]) + p.encode() for p in name.split('.')) + b'\0' + struct.pack('>HH', 1, 1)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    try:
        t = time.perf_counter()
        s.sendto(q, (server, 53))
        while True:
            data, _ = s.recvfrom(1500)
            if len(data) >= 12 and struct.unpack('>H', data[:2])[0] == tid:
                break
        dt = (time.perf_counter() - t) * 1000
        rcode = data[3] & 0x0F
        answers = struct.unpack('>H', data[6:8])[0]
        return {'ok': rcode == 0 and answers > 0, 'ms': round(dt, 1), 'rcode': rcode, 'ips': _a_records(data)}
    except OSError:
        return {'ok': False, 'ms': None, 'rcode': None, 'ips': []}
    finally:
        s.close()


def _skip_name(data, i):
    while i < len(data):
        n = data[i]
        if n == 0:
            return i + 1
        if n & 0xC0 == 0xC0:
            return i + 2
        i += n + 1
    return i


def _a_records(data):
    """IPv4-адреса из ответа DNS (записи A)."""
    try:
        qd, an = struct.unpack('>HH', data[4:8])
        i = 12
        for _ in range(qd):
            i = _skip_name(data, i) + 4
        out = []
        for _ in range(an):
            i = _skip_name(data, i)
            typ, _cls, _ttl, ln = struct.unpack('>HHIH', data[i:i + 10])
            i += 10
            if typ == 1 and ln == 4:
                out.append(socket.inet_ntoa(data[i:i + 4]))
            i += ln
        return out
    except (struct.error, OSError):
        return []


def dns_hijack(system_dns):
    """Подмена DNS: на несуществующее имя честный сервер отвечает «нет такого» (NXDOMAIN).
    Если ваш DNS выдаёт адрес — провайдер или роутер подставляет свою страницу. Если адрес выдаёт даже
    запрос к 1.1.1.1 — запросы DNS перехватываются по дороге."""
    name = 'wc-' + ''.join(random.choice('abcdefghijklmnopqrstuvwxyz0123456789') for _ in range(14)) + '.com'
    out = {'name': name, 'system': None, 'public': None}
    for d in system_dns[:1]:
        r = dns_query(d, name, 3)
        if r['rcode'] is not None:
            out['system'] = {'server': d, 'fake': bool(r['ips']), 'ips': r['ips']}
    r = dns_query('1.1.1.1', name, 3)
    if r['rcode'] is not None:
        out['public'] = {'server': '1.1.1.1', 'fake': bool(r['ips']), 'ips': r['ips']}
    return out


def dns_bench(system_dns):
    names = ['ya.ru', 'vk.com', 'google.com', 'wikipedia.org', 'github.com']
    servers = [('', d) for d in system_dns[:2]] + PUBLIC_DNS  # пустое имя — DNS из настроек компьютера
    seen, out = set(), []
    for label, ip in servers:
        if ip in seen:
            continue
        seen.add(ip)
        res = [dns_query(ip, n) for n in names]
        ok = [r['ms'] for r in res if r['ok']]
        out.append({'label': label or P('Your DNS'), 'mine': not label, 'ip': ip, 'ok': len(ok), 'total': len(names),
                    'ms': round(statistics.median(ok), 1) if ok else None})
    return out


# ---------- сайты, внешний IP ----------

SITES = [('Yandex', 'https://ya.ru'), ('VK', 'https://vk.com'), ('Gosuslugi', 'https://www.gosuslugi.ru'),
         ('Google', 'https://www.google.com'), ('YouTube', 'https://www.youtube.com'),
         ('Telegram', 'https://telegram.org'), ('GitHub', 'https://github.com'), ('Wikipedia', 'https://ru.wikipedia.org')]


def http_check(url, timeout=8):
    req = urllib.request.Request(url, headers={'User-Agent': UA})
    t = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            r.read(32768)
            return {'ok': True, 'code': r.status, 'ms': round((time.perf_counter() - t) * 1000)}
    except urllib.error.HTTPError as e:
        # сайт ответил (пусть и ошибкой) — значит, доступен
        return {'ok': e.code < 500, 'code': e.code, 'ms': round((time.perf_counter() - t) * 1000)}
    except Exception as e:  # noqa: BLE001
        msg = str(getattr(e, 'reason', e))
        return {'ok': False, 'code': None, 'ms': None, 'error': T('did not answer in time') if 'timed out' in msg else msg[:120]}


def sites_check():
    with cf.ThreadPoolExecutor(len(SITES)) as ex:
        res = list(ex.map(lambda s: http_check(s[1]), SITES))
    return [{'name': n, 'url': u, **r} for (n, u), r in zip(SITES, res)]


def get_json(url, timeout=6):
    req = urllib.request.Request(url, headers={'User-Agent': UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def external_ip():
    try:
        d = get_json(f'http://ip-api.com/json/?lang={i18n.LANG}&fields=status,query,isp,org,as,city,regionName,country')
        if d.get('status') == 'success':
            return {'ip': d['query'], 'isp': d.get('isp', ''), 'org': d.get('org', ''), 'as': d.get('as', ''),
                    'city': d.get('city', ''), 'region': d.get('regionName', ''), 'country': d.get('country', '')}
    except Exception:  # noqa: BLE001
        pass
    try:
        d = get_json(f'https://ipwho.is/?lang={i18n.LANG}')
        c = d.get('connection') or {}
        return {'ip': d.get('ip'), 'isp': c.get('isp', ''), 'org': c.get('org', ''), 'as': f"AS{c.get('asn', '')}",
                'city': d.get('city', ''), 'region': d.get('region', ''), 'country': d.get('country', '')}
    except Exception:  # noqa: BLE001
        return None


# ---------- замер скорости ----------

# Серверы замера: Cloudflare (основной) и Selectel (Москва) — запасной, если Cloudflare у провайдера режется.
# down — адрес файла для скачивания (Selectel отдаёт файл целиком, поэтому большой), up — куда слать POST.
SPEED_SERVERS = {
    'cloudflare': {'label': 'Cloudflare', 'down': 'https://speed.cloudflare.com/__down?bytes=50000000',
                   'up': 'https://speed.cloudflare.com/__up'},
    'selectel': {'label': N('Selectel, Moscow'), 'down': 'https://speedtest.selectel.ru/1GB',
                 'up': 'https://speedtest.selectel.ru/empty.php'},
}


def server_alive(key, timeout=4):
    """Сервер отдаёт данные: прочитать 256 КБ за timeout секунд."""
    req = urllib.request.Request(SPEED_SERVERS[key]['down'], headers={'User-Agent': UA, 'Range': 'bytes=0-262143'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            got = 0
            t = time.time()
            while got < 262144 and time.time() - t < timeout:
                chunk = r.read(65536)
                if not chunk:
                    break
                got += len(chunk)
            return got >= 65536
    except Exception:  # noqa: BLE001
        return False


class SpeedTest:
    """Замер в фоне: state читает страница. Скачивание и отдача по 8 с в 4 потока, плюс задержка
    в покое и под нагрузкой (раздувание буфера роутера — частая причина «лагов» при закачках).
    server: 'auto' — Cloudflare, а если не отвечает — Selectel; или ключ из SPEED_SERVERS."""

    def __init__(self):
        self.state = {'running': False}
        self.lock = threading.Lock()
        self.on_done = None  # app: сохранить в историю (замер мог запустить планировщик, а не страница)

    def start(self, server='auto', auto=False):
        with self.lock:
            if self.state.get('running'):
                return False
            self.state = {'running': True, 'phase': 'ping', 'down': None, 'up': None, 'ping': None,
                          'ping_loaded': None, 'ping_loaded_up': None, 'live': 0, 'progress': 0, 'error': None,
                          'started': time.time(), 'server': None, 'auto': auto}
        threading.Thread(target=self._run, args=(server,), daemon=True).start()
        return True

    def _set(self, **kw):
        self.state = {**self.state, **kw}

    def _pick(self, server):
        if server in SPEED_SERVERS:
            return server, None
        if server_alive('cloudflare'):
            return 'cloudflare', None
        if server_alive('selectel'):
            return 'selectel', T('Cloudflare did not answer — measured through Selectel')
        raise OSError(T('the speed test servers do not answer: neither Cloudflare nor Selectel'))

    def _run(self, server):
        try:
            idle = [r for r in (ping_once('1.1.1.1') for _ in range(8)) if r is not None]
            self._set(ping=round(statistics.median(idle), 1) if idle else None, progress=3, phase='pick')
            key, note = self._pick(server)
            self.srv = SPEED_SERVERS[key]
            self._set(server=key, server_label=self.srv['label'], note=note, phase='down', progress=5)
            down, loaded = self._transfer('down', 8)
            self._set(down=down, ping_loaded=loaded, phase='up', progress=55)
            up, loaded_up = self._transfer('up', 8)
            if not down:
                raise OSError(T('the speed test server ({label}) sent no data: your provider may be limiting it', label=self.srv['label']))
            self._set(up=up, ping_loaded_up=loaded_up, phase='done', progress=100)
        except Exception as e:  # noqa: BLE001
            self._set(error=str(e) or T('the speed test failed'), phase='done')
        finally:
            self._set(running=False, live=0, finished=time.time())
            if self.on_done:
                try:
                    self.on_done(self.state)
                except Exception:  # noqa: BLE001
                    pass

    def _transfer(self, kind, seconds):
        total = [0]
        stop = threading.Event()
        lock = threading.Lock()

        def down_worker():
            while not stop.is_set():
                req = urllib.request.Request(self.srv['down'], headers={'User-Agent': UA})
                try:
                    with urllib.request.urlopen(req, timeout=10) as r:
                        while not stop.is_set():
                            chunk = r.read(65536)
                            if not chunk:
                                break
                            with lock:
                                total[0] += len(chunk)
                except Exception:  # noqa: BLE001
                    time.sleep(0.3)

        def up_worker():
            body = random.randbytes(2_000_000)
            while not stop.is_set():
                req = urllib.request.Request(self.srv['up'], data=body, headers={'User-Agent': UA,
                                                                          'Content-Type': 'application/octet-stream'})
                try:
                    with urllib.request.urlopen(req, timeout=15) as r:
                        r.read()
                    with lock:
                        total[0] += len(body)
                except Exception:  # noqa: BLE001
                    time.sleep(0.3)

        threads = [threading.Thread(target=down_worker if kind == 'down' else up_worker, daemon=True) for _ in range(4)]
        for t in threads:
            t.start()
        t0 = time.time()
        warm_bytes, warm_t = None, None
        pings = []
        last_b, last_t = 0, t0
        base = 5 if kind == 'down' else 55
        while (now := time.time()) - t0 < seconds:
            time.sleep(0.25)
            now = time.time()
            with lock:
                b = total[0]
            if warm_bytes is None and now - t0 >= 1.5:  # первые полторы секунды — разгон, их не считаем
                warm_bytes, warm_t = b, now
            inst = (b - last_b) * 8 / max(now - last_t, 1e-3) / 1e6
            last_b, last_t = b, now
            self._set(live=round(inst, 1), progress=base + round((now - t0) / seconds * 50))
            if now - t0 >= 1 and int((now - t0) * 4) % 2 == 0:  # задержка под нагрузкой — после разгона
                r = ping_once('1.1.1.1', 1500)
                if r is not None:
                    pings.append(r)
        stop.set()
        with lock:
            b = total[0]
        end = time.time()
        if warm_bytes is None or end - warm_t <= 0:
            mbps = b * 8 / max(end - t0, 1e-3) / 1e6
        else:
            mbps = (b - warm_bytes) * 8 / (end - warm_t) / 1e6
        loaded = round(statistics.median(pings), 1) if pings else None
        return (round(mbps, 1) if b else None), loaded


# ---------- устройства в сети ----------

PORTS = {
    80: N('web'), 443: N('web (https)'), 8080: N('web'), 22: 'SSH', 23: 'Telnet', 445: N('Windows file sharing'),
    139: 'NetBIOS', 3389: N('remote desktop'), 5900: 'VNC', 554: N('video stream (camera)'), 9100: N('printing'),
    631: N('printing (IPP)'), 8008: 'Chromecast / TV', 8009: 'Chromecast / TV', 62078: 'iPhone / iPad',
    5555: N('Android debugging (ADB)'), 1900: 'UPnP', 53: 'DNS', 21: 'FTP', 548: N('Apple file sharing'), 32400: 'Plex',
    8123: 'Home Assistant', 1883: 'MQTT', 7000: 'AirPlay', 9000: 'web',
}
QUICK_PORTS = [80, 443, 22, 23, 445, 3389, 554, 9100, 8008, 62078, 5555, 7000, 8080]


def port_open(ip, port, timeout=0.4):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        return s.connect_ex((ip, port)) == 0
    except OSError:
        return False
    finally:
        s.close()


def ports_scan(ip, ports=None):
    ports = ports or sorted(PORTS)
    with cf.ThreadPoolExecutor(32) as ex:
        res = list(ex.map(lambda p: port_open(ip, p), ports))
    return [{'port': p, 'what': PORTS.get(p, '')} for p, ok in zip(ports, res) if ok]


def nbname(ip, timeout=0.8):
    """Имя компьютера по NetBIOS (Windows-ПК и часть NAS отвечают)."""
    q = struct.pack('>HHHHHH', random.randint(0, 0xFFFF), 0, 1, 0, 0, 0) + b'\x20' + b'CKAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA' + \
        b'\x00' + struct.pack('>HH', 0x21, 1)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    try:
        s.sendto(q, (ip, 137))
        data, _ = s.recvfrom(1024)
        pos = 12
        while pos < len(data) and data[pos]:  # пропускаем имя в вопросе
            pos += data[pos] + 1
        pos += 1 + 4 + 4 + 2 + 1  # конец имени, тип/класс, TTL, длина данных, число имён
        count = data[pos - 1]
        for i in range(count):
            entry = data[pos + i * 18: pos + i * 18 + 18]
            name, kind, flags = entry[:15].decode('ascii', 'replace').strip(), entry[15], entry[16]
            if kind == 0 and not flags & 0x80:
                return name
    except (OSError, IndexError):
        return None
    finally:
        s.close()
    return None


def rdns(ip):
    try:
        name = socket.gethostbyaddr(ip)[0]
        return None if name == ip else name
    except OSError:
        return None


def random_mac(mac):
    """Случайный (частный) адрес: так прячутся телефоны и ноутбуки с включённой защитой."""
    try:
        return bool(int(mac.split(':')[0], 16) & 0x02)
    except (ValueError, IndexError):
        return False


TYPE_HINTS = [
    (r'iphone|ipad|apple', 'iphone', 'Apple'),
    (r'android|galaxy|redmi|xiaomi|poco|honor|huawei-?p|samsung-?sm|oneplus|realme|oppo|vivo|pixel', 'phone', N('Phone')),
    (r'tv|bravia|webos|tizen|chromecast|androidtv|kivi|yandex-?module|mibox|tcl', 'tv', N('TV / set-top box')),
    (r'printer|epson|canon|brother|hp[- ]?(laser|ink|desk|office)|kyocera|xerox|pantum', 'printer', N('Printer')),
    (r'cam|hikvision|dahua|ezviz|imou|ipc', 'camera', N('Camera')),
    (r'espressif|esp32|esp8266|tuya|sonoff|shelly|yeelight|aqara|smart', 'iot', N('Smart home')),
    (r'xbox|playstation|ps[45]|nintendo|switch', 'console', N('Game console')),
    (r'station|alice|алиса|echo|homepod|nest', 'speaker', N('Speaker')),
    (r'desktop|laptop|pc|notebook|macbook|imac|-pc$|intel|realtek|micro-star|asustek|gigabyte|lenovo|dell|hewlett', 'pc', N('Computer')),
    (r'synology|qnap|nas|keenetic|tp-?link|mikrotik|zyxel|asus|netgear|tenda|d-?link|router|huawei|zte|eltex|sercomm', 'net', N('Network device')),
]


def guess_type(text, ports):
    p = {x['port'] for x in ports}
    if 62078 in p:
        return 'iphone', 'iPhone / iPad'
    if 9100 in p or 631 in p:
        return 'printer', T('Printer')
    if 554 in p:
        return 'camera', T('Camera')
    if 8008 in p or 8009 in p:
        return 'tv', T('TV / set-top box')
    if 3389 in p or 445 in p:
        return 'pc', T('Computer')
    for pattern, kind, label in TYPE_HINTS:
        if re.search(pattern, text or '', re.I):
            return kind, label
    return 'unknown', ''


def scan_hosts(own_ip, prefix, progress=lambda done, total: None):
    """Все живые адреса подсети: ARP-запрос на каждый адрес (отвечают даже те, кто не отвечает на пинг)."""
    net = ipaddress.IPv4Network(f'{own_ip}/{prefix}', strict=False)
    if net.num_addresses > 1024:  # большая сеть — смотрим только свою /24
        net = ipaddress.IPv4Network(f'{own_ip}/24', strict=False)
    hosts = [str(h) for h in net.hosts()]
    found, done = {}, [0]
    lock = threading.Lock()

    def probe(ip):
        mac = arp(ip)
        with lock:
            done[0] += 1
            if mac and mac != '00:00:00:00:00:00':
                found[ip] = mac
            if done[0] % 8 == 0:
                progress(done[0], len(hosts))

    with cf.ThreadPoolExecutor(96) as ex:
        list(ex.map(probe, hosts))
    progress(len(hosts), len(hosts))
    return found, str(net)


def describe_host(ip, mac):
    with cf.ThreadPoolExecutor(3) as ex:
        f_r, f_n, f_p = ex.submit(rdns, ip), ex.submit(nbname, ip), ex.submit(ports_scan, ip, QUICK_PORTS)
        try:
            name_r = f_r.result(timeout=3)
        except cf.TimeoutError:
            name_r = None
        name_n, ports = f_n.result(), f_p.result()
    rtt = ping_once(ip, 600)
    name_m = None if name_n else mdns_name(ip)
    return {'ip': ip, 'mac': mac, 'hostname': name_n or name_m or name_r or '', 'ports': ports, 'ping': rtt,
            'random_mac': random_mac(mac)}


# ---------- имена и тип устройств: mDNS (Bonjour) и SSDP (UPnP) ----------

MDNS_ADDR = ('224.0.0.251', 5353)
# службы → (что показать, тип устройства или None)
MDNS_SERVICES = {
    '_airplay._tcp': ('AirPlay', 'tv'), '_raop._tcp': ('AirPlay audio', 'speaker'), '_googlecast._tcp': ('Chromecast', 'tv'),
    '_androidtvremote2._tcp': ('Android TV', 'tv'), '_amzn-wplay._tcp': ('Fire TV', 'tv'), '_spotify-connect._tcp': ('Spotify', 'speaker'),
    '_ipp._tcp': (N('printing (IPP)'), 'printer'), '_ipps._tcp': (N('printing (IPP)'), 'printer'), '_printer._tcp': (N('printing'), 'printer'),
    '_pdl-datastream._tcp': (N('printing'), 'printer'), '_scanner._tcp': (N('scanner'), 'printer'), '_uscan._tcp': (N('scanner'), 'printer'),
    '_smb._tcp': (N('file sharing'), None), '_afpovertcp._tcp': (N('Apple file sharing'), None), '_nfs._tcp': ('NFS', None),
    '_companion-link._tcp': ('Apple', 'iphone'), '_apple-mobdev2._tcp': ('Apple', 'iphone'), '_hap._tcp': ('HomeKit', 'iot'),
    '_homekit._tcp': ('HomeKit', 'iot'), '_matter._tcp': ('Matter', 'iot'), '_miio._udp': ('Xiaomi', 'iot'),
    '_esphomelib._tcp': ('ESPHome', 'iot'), '_home-assistant._tcp': ('Home Assistant', 'iot'), '_mqtt._tcp': ('MQTT', 'iot'),
    '_rtsp._tcp': (N('video stream'), 'camera'), '_onvif._tcp': ('ONVIF camera', 'camera'), '_workstation._tcp': (N('computer'), 'pc'),
    '_rdp._tcp': (N('remote desktop'), 'pc'), '_ssh._tcp': ('SSH', None), '_sftp-ssh._tcp': ('SFTP', None), '_http._tcp': (N('web'), None),
    '_device-info._tcp': ('', None), '_sleep-proxy._udp': ('', None), '_yandexio._tcp': ('Yandex Station', 'speaker'),
    '_daap._tcp': (N('media library'), None), '_plexmediasvr._tcp': ('Plex', None), '_adisk._tcp': ('Time Machine', None),
}


def _read_name(data, i, depth=0):
    """Имя из DNS-пакета с учётом сжатия: (имя, позиция после него)."""
    parts, end = [], None
    while i < len(data) and depth < 20:
        n = data[i]
        if n == 0:
            i += 1
            break
        if n & 0xC0 == 0xC0:
            if end is None:
                end = i + 2
            i = ((n & 0x3F) << 8) | data[i + 1]
            depth += 1
            continue
        parts.append(data[i + 1:i + 1 + n].decode('utf-8', 'replace'))
        i += n + 1
    return '.'.join(parts), (end if end is not None else i)


def _dns_packet(questions, tid=0):
    """Запрос DNS: questions = [(имя, тип)]. Тип: 1 A, 12 PTR, 16 TXT, 33 SRV, 255 ANY."""
    q = struct.pack('>HHHHHH', tid, 0, len(questions), 0, 0, 0)
    for name, typ in questions:
        q += b''.join(bytes([len(p.encode())]) + p.encode() for p in name.split('.') if p) + b'\0' + struct.pack('>HH', typ, 1)
    return q


def _dns_records(data):
    """Все записи ответа (ответы + дополнительные): [(имя, тип, значение)]."""
    out = []
    try:
        qd, an, ns, ar = struct.unpack('>HHHH', data[4:12])
        i = 12
        for _ in range(qd):
            i = _read_name(data, i)[1] + 4
        for _ in range(an + ns + ar):
            name, i = _read_name(data, i)
            typ, _cls, _ttl, ln = struct.unpack('>HHIH', data[i:i + 10])
            i += 10
            rd = data[i:i + ln]
            if typ == 1 and ln == 4:
                out.append((name, 1, socket.inet_ntoa(rd)))
            elif typ == 12:
                out.append((name, 12, _read_name(data, i)[0]))
            elif typ == 33 and ln > 6:
                out.append((name, 33, _read_name(data, i + 6)[0]))
            elif typ == 16:
                txt, j = {}, 0
                while j < len(rd):
                    s = rd[j + 1:j + 1 + rd[j]].decode('utf-8', 'replace')
                    k, _, v = s.partition('=')
                    if k:
                        txt[k.lower()] = v
                    j += rd[j] + 1
                out.append((name, 16, txt))
            i += ln
    except (struct.error, IndexError, OSError):
        pass
    return out


def _mdns_socket(own_ip=None):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
    if own_ip:
        s.bind((own_ip, 0))
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(own_ip))
    return s


def _collect(s, timeout, handle):
    end = time.time() + timeout
    while (left := end - time.time()) > 0:
        s.settimeout(left)
        try:
            data, (src, _) = s.recvfrom(9000)
        except OSError:
            break
        handle(data, src)


def mdns_name(ip, timeout=0.7):
    """Имя .local по адресу: обратный запрос прямо устройству на порт 5353 (так отвечают Apple, Android, Linux)."""
    rev = '.'.join(reversed(ip.split('.'))) + '.in-addr.arpa'
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.settimeout(timeout)
        s.sendto(_dns_packet([(rev, 12)], random.randint(1, 0xFFFF)), (ip, 5353))
        data, _ = s.recvfrom(4096)
        for name, typ, val in _dns_records(data):
            if typ == 12 and name.lower() == rev:
                return val.removesuffix('.local').removesuffix('.') or None
    except OSError:
        return None
    finally:
        s.close()
    return None


def _clean_instance(name, stype):
    inst = name[:-len(stype) - 7] if name.lower().endswith(stype + '.local') else name.split('._')[0]
    inst = inst.rstrip('.').replace('\\032', ' ').replace('\\', '')
    # googlecast: «Chromecast-1a2b…» без пользы; Apple: «AA:BB:CC:DD:EE:FF@Имя» — оставляем имя
    inst = inst.split('@', 1)[-1]
    return '' if re.fullmatch(r'[0-9a-f-]{16,}|[0-9A-F]{12}', inst) else inst


def mdns_browse(own_ip=None, timeout=2.5):
    """Устройства, которые объявляют о себе по mDNS: {ip: {host, label, model, services:[...], kinds:[...]}}.

    Шлём запросы с обычного (не 5353) порта — по RFC 6762 это «устаревший» одноадресный запрос, и устройство
    отвечает прямо нам. Сначала спрашиваем список служб и частые службы сразу, вторым кругом — экземпляры служб.
    """
    by_ip, host_ip, inst_host, inst_type, types = {}, {}, {}, {}, set(MDNS_SERVICES)
    lock = threading.Lock()

    def entry(ip):
        return by_ip.setdefault(ip, {'host': '', 'label': '', 'model': '', 'services': set(), 'kinds': set()})

    def handle(data, src):
        if not _private(src):
            return
        with lock:
            for name, typ, val in _dns_records(data):
                low = name.lower()
                if typ == 1:
                    host_ip[low] = val
                    if low.endswith('.local') and val == src:
                        entry(src)['host'] = entry(src)['host'] or name[:-6]
                elif typ == 12 and low == '_services._dns-sd._udp.local':
                    t = val.lower().removesuffix('.local')
                    if re.fullmatch(r'_[\w-]+\._(tcp|udp)', t):
                        types.add(t)
                elif typ == 12:
                    stype = low.removesuffix('.local')
                    inst_type[val] = stype
                    inst_host.setdefault(val, src)
                    e = entry(src)
                    label, kind = MDNS_SERVICES.get(stype, ('', None))
                    if label:
                        e['services'].add(label)
                    if kind:
                        e['kinds'].add(kind)
                    nice = _clean_instance(val, stype)
                    if nice and stype in ('_googlecast._tcp', '_airplay._tcp', '_raop._tcp', '_ipp._tcp', '_printer._tcp',
                                          '_companion-link._tcp', '_hap._tcp', '_smb._tcp', '_device-info._tcp', '_workstation._tcp',
                                          '_yandexio._tcp', '_spotify-connect._tcp', '_androidtvremote2._tcp'):
                        if not e['label'] or stype in ('_googlecast._tcp', '_airplay._tcp', '_companion-link._tcp'):
                            e['label'] = re.sub(r'\s*\[[0-9a-f:]+\]$', '', nice, flags=re.I)
                elif typ == 33:
                    inst_host[name] = val
                    tgt = val.lower()
                    if tgt in host_ip and host_ip[tgt] == src:
                        entry(src)['host'] = entry(src)['host'] or val.removesuffix('.local').rstrip('.')
                elif typ == 16:
                    e = entry(src)
                    if val.get('fn'):  # googlecast: понятное имя
                        e['label'] = val['fn']
                    for k in ('md', 'model', 'ty', 'usb_mdl', 'product', 'am'):
                        if val.get(k) and not e['model']:
                            e['model'] = val[k].strip('()')

    s = _mdns_socket(own_ip)
    try:
        first = ['_services._dns-sd._udp.local'] + [t + '.local' for t in MDNS_SERVICES]
        for i in range(0, len(first), 12):  # пакеты небольшие — часть устройств не любит длинные запросы
            s.sendto(_dns_packet([(n, 12) for n in first[i:i + 12]]), MDNS_ADDR)
        _collect(s, timeout * 0.6, handle)
        extra = sorted(types - set(MDNS_SERVICES))
        for i in range(0, len(extra), 12):
            s.sendto(_dns_packet([(t + '.local', 12) for t in extra[i:i + 12]]), MDNS_ADDR)
        if extra:
            _collect(s, timeout * 0.4, handle)
    finally:
        s.close()
    out = {}
    for ip, e in by_ip.items():
        if e['host'] or e['label'] or e['model'] or e['services']:
            out[ip] = {**e, 'services': sorted(x for x in e['services']), 'kinds': sorted(e['kinds'])}
    return out


SSDP_KINDS = [(r'MediaRenderer|MediaPlayer|DIAL|dial-multiscreen', 'tv'), (r'InternetGatewayDevice|WFADevice|WLANAccessPoint', 'router'),
              (r'Printer|Scanner', 'printer'), (r'MediaServer', None), (r'DigitalSecurityCamera|NetworkVideo', 'camera')]


def ssdp_devices(own_ip=None, timeout=2.5):
    """Устройства с UPnP: {ip: {label, model, maker, kinds}} — имя и модель из XML-описания устройства."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
    locs = {}
    try:
        if own_ip:
            s.bind((own_ip, 0))
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(own_ip))
        for st in ('upnp:rootdevice', 'ssdp:all'):
            msg = f'M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: "ssdp:discover"\r\nMX: 2\r\nST: {st}\r\n\r\n'
            s.sendto(msg.encode(), ('239.255.255.250', 1900))

        def handle(data, src):
            for ln in data.decode('utf-8', 'replace').split('\r\n')[1:]:
                k, _, v = ln.partition(':')
                if k.strip().lower() == 'location':
                    v = v.strip()
                    if urllib.parse.urlparse(v).hostname == src and _private(src):
                        locs.setdefault(src, set()).add(v)

        _collect(s, timeout, handle)
    finally:
        s.close()

    def describe(item):
        ip, urls = item
        res = {'label': '', 'model': '', 'maker': '', 'kinds': set()}
        for url in sorted(urls)[:4]:
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': UA}), timeout=2) as r:
                    root = ET.fromstring(r.read(200000))
            except Exception:  # noqa: BLE001
                continue
            dev = next((e for e in root.iter() if _local(e.tag) == 'device'), None)
            if dev is None:
                continue
            # заглушки из SDK производителя («FriendlyNameHere», «Model Name Here») — не имя
            f = {_local(c.tag): v for c in dev if len(c) == 0
                 if (v := (c.text or '').strip()) and not re.search(r'here$|^(unknown|default|none|n/?a)$', v, re.I)}
            res['label'] = res['label'] or f.get('friendlyName', '')
            res['maker'] = res['maker'] or f.get('manufacturer', '')
            model = ' '.join(dict.fromkeys(x for x in (f.get('modelName'), f.get('modelNumber')) if x))
            res['model'] = res['model'] or model or f.get('modelDescription', '')
            for e in root.iter():
                if _local(e.tag) in ('deviceType', 'serviceType') and e.text:
                    for pattern, kind in SSDP_KINDS:
                        if kind and re.search(pattern, e.text):
                            res['kinds'].add(kind)
        res['kinds'] = sorted(res['kinds'])
        return ip, res

    with cf.ThreadPoolExecutor(8) as ex:
        found = dict(ex.map(describe, locs.items()))
    return {ip: v for ip, v in found.items() if v['label'] or v['model'] or v['kinds']}


KIND_LABELS = {kind: label for _, kind, label in TYPE_HINTS} | {'iphone': 'Apple', 'router': N('Network device')}
KIND_ORDER = ['printer', 'camera', 'tv', 'speaker', 'console', 'iphone', 'iot', 'pc', 'router']


def merge_names(d, info):
    """Дописывает к устройству найденное по mDNS/SSDP: label (понятное имя), model, services, hostname.
    Возвращает (тип, подпись) по объявленным службам или None."""
    m, u = (info or {}).get('mdns') or {}, (info or {}).get('ssdp') or {}
    d['label'] = m.get('label') or u.get('label') or ''
    maker = u.get('maker', '')
    model = u.get('model') or m.get('model') or ''
    same = maker.lower().replace(' ', '') in model.lower().replace(' ', '')
    d['model'] = model if not maker or same else f'{maker} {model}'.strip()
    d['services'] = m.get('services') or []
    if not d.get('hostname') and m.get('host'):
        d['hostname'] = m['host']
    kinds = set(u.get('kinds') or []) | set(m.get('kinds') or [])
    kind = next((k for k in KIND_ORDER if k in kinds), None)
    return (kind, KIND_LABELS[kind]) if kind else None


def discover_names(own_ip=None):
    """mDNS и SSDP одновременно: {ip: {'mdns': {...}, 'ssdp': {...}}}."""
    with cf.ThreadPoolExecutor(2) as ex:
        fm, fs = ex.submit(mdns_browse, own_ip), ex.submit(ssdp_devices, own_ip)
        try:
            m = fm.result()
        except OSError:
            m = {}
        try:
            u = fs.result()
        except OSError:
            u = {}
    return {ip: {'mdns': m.get(ip), 'ssdp': u.get(ip)} for ip in set(m) | set(u)}


# ---------- производители по MAC ----------

class Vendors:
    """Справочник «первые 3 байта MAC → производитель». Файл скачивается один раз по кнопке."""
    SOURCES = ['https://www.wireshark.org/download/automated/data/manuf',
               'https://standards-oui.ieee.org/oui/oui.csv']

    def __init__(self, path: Path):
        self.path = path
        self.table = None

    def loaded(self):
        return self.path.exists()

    def _load(self):
        if self.table is not None or not self.path.exists():
            return
        t = {}
        for line in self.path.read_text(encoding='utf-8', errors='replace').splitlines():
            parts = line.split('\t')
            if len(parts) >= 2 and re.fullmatch(r'[0-9A-Fa-f]{2}:[0-9A-Fa-f]{2}:[0-9A-Fa-f]{2}', parts[0]):
                t[parts[0].lower()] = (parts[2] if len(parts) > 2 and parts[2] else parts[1]).strip()
        self.table = t

    def lookup(self, mac):
        self._load()
        if not self.table or not mac:
            return ''
        return self.table.get(mac[:8].lower(), '')

    def download(self):
        last = None
        for url in self.SOURCES:
            try:
                req = urllib.request.Request(url, headers={'User-Agent': UA})
                with urllib.request.urlopen(req, timeout=30) as r:
                    raw = r.read(20 << 20).decode('utf-8', 'replace')
                lines = []
                if url.endswith('.csv'):
                    import csv
                    import io
                    for row in csv.reader(io.StringIO(raw)):
                        if len(row) >= 3 and row[0] == 'MA-L' and re.fullmatch(r'[0-9A-F]{6}', row[1]):
                            a = row[1].lower()
                            lines.append(f'{a[0:2]}:{a[2:4]}:{a[4:6]}\t{row[2]}')
                else:
                    for line in raw.splitlines():
                        parts = line.split('\t')
                        if len(parts) >= 2 and re.fullmatch(r'[0-9A-Fa-f]{2}:[0-9A-Fa-f]{2}:[0-9A-Fa-f]{2}', parts[0]):
                            lines.append('\t'.join(parts[:3]))
                if len(lines) < 10000:
                    raise ValueError(T('the vendor list arrived incomplete'))
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text('\n'.join(lines), encoding='utf-8')
                self.table = None
                return len(lines)
            except Exception as e:  # noqa: BLE001
                last = e
        raise OSError(T('could not download the vendor list: {last}', last=last))


# ---------- Wake-on-LAN ----------

def wake(mac, broadcast='255.255.255.255'):
    raw = bytes.fromhex(re.sub(r'[^0-9a-fA-F]', '', mac))
    if len(raw) != 6:
        raise ValueError(T('a MAC address must be 6 bytes'))
    packet = b'\xff' * 6 + raw * 16
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    try:
        for port in (9, 7):
            s.sendto(packet, (broadcast, port))
    finally:
        s.close()


# ---------- TCP-пинг (когда ICMP режется) ----------

def tcp_ping(host, port=443, timeout=2.0):
    """Время установки TCP-соединения в мс или None. Работает там, где ping (ICMP) режут."""
    ip = host if re.fullmatch(r'[\d.]+', host) else resolve(host)
    if not ip:
        return None
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        t = time.perf_counter()
        s.connect((ip, port))
        return round((time.perf_counter() - t) * 1000, 1)
    except OSError:
        return None
    finally:
        s.close()


def tcp_series(host, port=443, count=5, interval=0.2):
    rtts = []
    for i in range(count):
        rtts.append(tcp_ping(host, port))
        if i < count - 1:
            time.sleep(interval)
    ok = [r for r in rtts if r is not None]
    return {'host': host, 'port': port, 'sent': count, 'lost': count - len(ok),
            'loss': round((count - len(ok)) * 100 / count), 'avg': round(statistics.mean(ok), 1) if ok else None}


# ---------- таблица ARP (признаки подмены) ----------

def arp_table():
    """[(ip, mac)] из `arp -a` (широковещательные и групповые — мимо)."""
    try:
        p = subprocess.run(['arp', '-a'], capture_output=True, timeout=10, creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return []
    txt = p.stdout.decode('cp866', 'replace')
    rows = []
    for ip, mac in re.findall(r'(\d+\.\d+\.\d+\.\d+)\s+([0-9a-f]{2}(?:-[0-9a-f]{2}){5})', txt, re.I):
        mac = mac.lower().replace('-', ':')
        if mac == 'ff:ff:ff:ff:ff:ff' or mac.startswith(('01:00:5e', '33:33')) or ip.endswith('.255'):
            continue
        rows.append((ip, mac))
    return rows


def arp_suspects(gateway, gateway_mac, table):
    """Другие адреса сети с тем же MAC, что у роутера: так выглядит ARP-подмена (кто-то выдаёт себя за роутер)."""
    if not gateway_mac:
        return []
    net24 = gateway.rsplit('.', 1)[0] + '.'
    return sorted({ip for ip, mac in table if mac == gateway_mac and ip != gateway and ip.startswith(net24)})


# ---------- UPnP: роутер, проброшенные порты, адрес WAN ----------

SSDP_TARGETS = ['urn:schemas-upnp-org:device:InternetGatewayDevice:1', 'urn:schemas-upnp-org:device:InternetGatewayDevice:2',
                'urn:schemas-upnp-org:service:WANIPConnection:1', 'urn:schemas-upnp-org:service:WANPPPConnection:1']


def _private(ip):
    try:
        return ipaddress.ip_address(ip).is_private
    except ValueError:
        return False


def ip_kind(ip):
    """'cgnat' (100.64.0.0/10 — общий адрес провайдера), 'private' (серый), 'public' (белый)."""
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return None
    if a in ipaddress.ip_network('100.64.0.0/10'):
        return 'cgnat'
    return 'private' if a.is_private else 'public'


def ssdp_search(own_ip=None, timeout=2.5):
    """Ответы роутеров на поиск UPnP: [{location, server}]. Только адреса домашней сети."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
    try:
        if own_ip:
            s.bind((own_ip, 0))
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(own_ip))
        for st in SSDP_TARGETS:
            msg = f'M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: "ssdp:discover"\r\nMX: 2\r\nST: {st}\r\n\r\n'
            s.sendto(msg.encode(), ('239.255.255.250', 1900))
        found, end = {}, time.time() + timeout
        while (left := end - time.time()) > 0:
            s.settimeout(left)
            try:
                data, (src, _) = s.recvfrom(4096)
            except OSError:
                break
            head = {}
            for ln in data.decode('utf-8', 'replace').split('\r\n')[1:]:
                k, _, v = ln.partition(':')
                if k:
                    head[k.strip().lower()] = v.strip()
            loc = head.get('location', '')
            host = urllib.parse.urlparse(loc).hostname or ''
            if loc and _private(host) and loc not in found:
                found[loc] = {'location': loc, 'server': head.get('server', ''), 'from': src}
        return list(found.values())
    finally:
        s.close()


def _local(tag):
    return tag.rsplit('}', 1)[-1]


def _soap(url, service, action, args=None, timeout=3):
    args = args or {}
    inner = ''.join(f'<{k}>{v}</{k}>' for k, v in args.items())
    body = ('<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
            f'<u:{action} xmlns:u="{service}">{inner}</u:{action}></s:Body></s:Envelope>')
    req = urllib.request.Request(url, data=body.encode(), headers={
        'Content-Type': 'text/xml; charset="utf-8"', 'SOAPAction': f'"{service}#{action}"', 'User-Agent': UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            root = ET.fromstring(r.read())
    except urllib.error.HTTPError:
        return None  # ошибка UPnP (например, записи с таким номером нет)
    return {_local(e.tag): (e.text or '').strip() for e in root.iter() if len(e) == 0}


def upnp(own_ip=None):
    """Роутер по UPnP: имя, адрес WAN и проброшенные порты. {'found': False}, если UPnP выключен."""
    for dev in ssdp_search(own_ip):
        try:
            with urllib.request.urlopen(urllib.request.Request(dev['location'], headers={'User-Agent': UA}), timeout=3) as r:
                root = ET.fromstring(r.read())
        except Exception:  # noqa: BLE001
            continue
        base = next((e.text for e in root.iter() if _local(e.tag) == 'URLBase' and e.text), dev['location'])
        info = {}
        for e in root.iter():
            if _local(e.tag) == 'device':
                for c in e:
                    if _local(c.tag) in ('friendlyName', 'manufacturer', 'modelName', 'modelNumber') and c.text:
                        info.setdefault(_local(c.tag), c.text.strip())
        svc = None
        for e in root.iter():
            if _local(e.tag) != 'service':
                continue
            f = {_local(c.tag): (c.text or '').strip() for c in e}
            if re.search(r'WAN(IP|PPP)Connection', f.get('serviceType', '')):
                svc = f
                break
        out = {'found': True, 'name': info.get('friendlyName', ''), 'maker': info.get('manufacturer', ''),
               'model': ' '.join(x for x in (info.get('modelName'), info.get('modelNumber')) if x),
               'server': dev['server'], 'host': urllib.parse.urlparse(dev['location']).hostname,
               'wan_ip': None, 'mappings': [], 'control': bool(svc)}
        if not svc:
            continue  # не шлюз в интернет (например, служба WPS роутера) — смотрим другие ответы
        url = urllib.parse.urljoin(base, svc.get('controlURL', ''))
        st = svc['serviceType']
        try:
            r = _soap(url, st, 'GetExternalIPAddress')
            out['wan_ip'] = (r or {}).get('NewExternalIPAddress') or None
            for i in range(64):
                r = _soap(url, st, 'GetGenericPortMappingEntry', {'NewPortMappingIndex': i})
                if not r or not r.get('NewExternalPort'):
                    break
                out['mappings'].append({
                    'ext': int(r['NewExternalPort']), 'proto': r.get('NewProtocol', ''),
                    'client': r.get('NewInternalClient', ''), 'port': int(r.get('NewInternalPort') or 0),
                    'desc': r.get('NewPortMappingDescription', ''), 'enabled': r.get('NewEnabled', '1') in ('1', 'true'),
                    'lease': int(r.get('NewLeaseDuration') or 0), 'remote': r.get('NewRemoteHost', '')})
        except Exception as e:  # noqa: BLE001
            out['error'] = str(e)[:120]
        return out
    return {'found': False}


def nat_info(wan_ip, external, hop_ips):
    """Какой у вас адрес снаружи. kind: 'public' — белый (до вас можно достучаться снаружи), 'cgnat' — общий
    адрес провайдера, 'double' — перед роутером ещё один роутер или модем, 'gray' — роутер получает серый адрес,
    None — не понять. hop_ips — адреса трассы по порядку (хоп 1 — роутер)."""
    hop2 = hop_ips[1] if len(hop_ips) > 1 else None
    home2 = bool(hop2 and ip_kind(hop2) == 'private' and hop2.startswith('192.168.'))
    if wan_ip:
        k = ip_kind(wan_ip)
        if external and wan_ip == external:
            return {'kind': 'public', 'wan': wan_ip, 'by': 'upnp'}
        if k == 'cgnat':
            return {'kind': 'cgnat', 'wan': wan_ip, 'by': 'upnp'}
        if k == 'private':
            return {'kind': 'double' if home2 or wan_ip.startswith('192.168.') else 'gray', 'wan': wan_ip, 'by': 'upnp'}
        return {'kind': 'cgnat', 'wan': wan_ip, 'by': 'upnp'}  # белый адрес на роутере, а снаружи виден другой
    if home2:
        return {'kind': 'double', 'wan': None, 'by': 'trace', 'hop': hop2}
    if hop2 and ip_kind(hop2) == 'cgnat':
        return {'kind': 'cgnat', 'wan': None, 'by': 'trace', 'hop': hop2}
    if hop2 and ip_kind(hop2) == 'public':
        # сразу за роутером публичный узел провайдера — у роутера почти наверняка тоже белый адрес
        return {'kind': 'public', 'wan': None, 'by': 'trace', 'hop': hop2, 'guess': True}
    return {'kind': None, 'wan': None, 'by': None}


# ---------- почему не открывается сайт: разбор по слоям ----------

def quic_probe(ip, timeout=2.0):
    """Отвечает ли сервер по QUIC (HTTP/3, UDP 443): шлём пакет с выдуманной версией — живой сервер
    обязан ответить списком своих версий (Version Negotiation)."""
    pkt = bytes([0xC0 | random.randint(0, 15)]) + b'\x1a\x2a\x3a\x4a' + b'\x08' + random.randbytes(8) + b'\x08' + random.randbytes(8)
    pkt += b'\x00' * (1200 - len(pkt))
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    try:
        s.sendto(pkt, (ip, 443))
        data, _ = s.recvfrom(2048)
        return bool(len(data) >= 5 and data[0] & 0x80 and data[1:5] == b'\0\0\0\0')
    except OSError:
        return False
    finally:
        s.close()


def _tls(ip, sni, version=None, verify=True, timeout=5):
    """TLS-рукопожатие с сервером ip под именем sni. ('ok', версия) или (код ошибки, текст)."""
    ctx = ssl.create_default_context()
    if not verify:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    if version == '1.3':
        ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    elif version == '1.2':
        ctx.maximum_version = ssl.TLSVersion.TLSv1_2
    raw = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    raw.settimeout(timeout)
    try:
        raw.connect((ip, 443))
        with ctx.wrap_socket(raw, server_hostname=sni) as s:
            return 'ok', s.version()
    except ssl.SSLCertVerificationError as e:
        return 'cert', (e.verify_message or str(e))[:120]
    except (ConnectionResetError, ConnectionAbortedError):
        return 'reset', T('connection reset')
    except (socket.timeout, TimeoutError):
        return 'timeout', T('did not answer in time')
    except ssl.SSLError as e:
        return 'ssl', (e.reason or str(e))[:120]
    except OSError as e:
        return 'error', str(e)[:120]
    finally:
        raw.close()


def _download(host, ip, path='/', limit=262144, timeout=6, hops=2):
    """GET https://host/path прямо на ip: сколько байт пришло и не зависло ли посреди. Короткое перенаправление
    (301/302 на https://www.host/…) проходим — иначе нечем проверить зависание после первых КБ."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    raw = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    raw.settimeout(timeout)
    got, t0, buf = 0, time.time(), b''
    try:
        raw.connect((ip, 443))
        with ctx.wrap_socket(raw, server_hostname=host) as s:
            s.sendall(f'GET {path} HTTP/1.1\r\nHost: {host}\r\nUser-Agent: {UA}\r\nAccept: */*\r\nConnection: close\r\n\r\n'.encode())
            while got < limit and time.time() - t0 < 12:
                chunk = s.recv(65536)
                if not chunk:
                    break
                got += len(chunk)
                if len(buf) < 8192:
                    buf += chunk
    except (socket.timeout, TimeoutError):
        return {'bytes': got, 'stalled': True, 'host': host}
    except OSError as e:
        return {'bytes': got, 'stalled': got > 0, 'error': str(e)[:120], 'host': host}
    finally:
        raw.close()
    m = re.match(rb'HTTP/1\.\d (30[1278])', buf)
    loc = re.search(rb'\r\nlocation:\s*(\S+)', buf, re.I)
    if m and loc and hops and got < 16384:
        u = urllib.parse.urlparse(urllib.parse.urljoin(f'https://{host}{path}', loc.group(1).decode('latin-1')))
        if u.scheme == 'https' and u.hostname:
            nip = ip if u.hostname == host else resolve(u.hostname)
            if nip:
                return _download(u.hostname, nip, (u.path or '/') + (f'?{u.query}' if u.query else ''), limit, timeout, hops - 1)
    return {'bytes': got, 'stalled': False, 'host': host}


_TLS_TEXT = {'cert': N('foreign certificate: {}'), 'reset': N('connection reset in the middle of the handshake'),
             'timeout': N('the handshake hung'), 'ssl': N('error: {}'), 'error': N('error: {}')}


def site_layers(target):
    """Почему не открывается сайт: DNS → TCP → TLS 1.3/1.2 (и с чужим именем) → загрузка → QUIC.
    Ответ: host, ip, steps [{layer, status ok|bad|off, text}], verdict {kind, text}."""
    target = target.strip()
    host = (urllib.parse.urlparse(target if '://' in target else 'https://' + target).hostname or '').lower()
    if not re.fullmatch(r'[a-z0-9.-]+\.[a-z0-9-]{2,}', host):
        raise ValueError(T('that does not look like a site address'))
    steps = []

    def step(layer, status, text):
        steps.append({'layer': layer, 'status': status, 'text': text})

    def done(kind, text, ip=None):
        return {'host': host, 'ip': ip, 'steps': steps, 'verdict': {'kind': kind, 'text': text}}

    # 1. DNS: свой и публичные. Разные адреса бывают и у CDN, но «не знает» или внутренний адрес только у своего — блокировка
    try:
        sys_ips = sorted({a[4][0] for a in socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)})
    except OSError:
        sys_ips = []
    with cf.ThreadPoolExecutor(2) as ex:
        pub_ips = sorted({ip for r in ex.map(lambda s: dns_query(s, host, 3), ['77.88.8.8', '1.1.1.1']) for ip in r['ips']})
    bogus = [ip for ip in sys_ips if _private(ip) or ip.startswith('0.')]
    verdict = None
    if not sys_ips and pub_ips:
        step('DNS', 'bad', T('your DNS does not know {host}, but public ones do ({pub_ips})', host=host, pub_ips=pub_ips[0]))
        verdict = ('dns', T('The site is blocked through DNS. Switch to another DNS (the “Repair” page) — it will most likely open.'))
    elif not sys_ips:
        step('DNS', 'bad', T('neither your DNS nor the public ones know this name'))
        return done('nxdomain', T('There is no site with this name — check the address.'))
    elif bogus:
        step('DNS', 'bad', T('your DNS returns an internal address {bogus} — that is a stub; the real one: {unknown}', bogus=bogus[0], unknown=", ".join(pub_ips[:2]) or "unknown"))
        verdict = ('dns', T('Your DNS substitutes the site address. Switch to another DNS (the “Repair” page).'))
    else:
        same = bool(set(sys_ips) & set(pub_ips)) or not pub_ips
        step('DNS', 'ok', ', '.join(sys_ips[:3]) + ('' if same else T(' (public DNS servers return other addresses — normal for big sites)')))
    ip = sys_ips[0] if sys_ips and not bogus else (pub_ips[0] if pub_ips else None)
    if not ip:
        return done(*verdict)

    # 2. TCP
    tcp = tcp_ping(ip, 443, 4) or tcp_ping(ip, 443, 4)
    if tcp is None:
        port80 = tcp_ping(ip, 80, 3)
        step('TCP', 'bad', T('{ip}:443 does not answer', ip=ip) + (T(', while port 80 does — secure connections are being cut') if port80 else ''))
        return done(*(verdict or ('ip', T('The server does not accept connections: blocking by IP address, or the site is down right now.'))), ip)
    step('TCP', 'ok', T('connected to {ip}:443 in {tcp:g} ms', ip=ip, tcp=tcp))

    # 3. TLS 1.3 и 1.2; не проходит — то же с чужим именем: прошло — режут по имени сайта (DPI по SNI)
    res = {v: _tls(ip, host, v) for v in ('1.3', '1.2')}
    for v, (code, text) in res.items():
        if code == 'ok':
            step(f'TLS {v}', 'ok', T('handshake succeeded'))
        elif code == 'ssl' and 'VERSION' in text.upper():
            step(f'TLS {v}', 'off', T('the server does not support this version'))
        else:
            step(f'TLS {v}', 'bad', _TLS_TEXT.get(code, '{}').format(text))
    tls_ok = any(code == 'ok' for code, _ in res.values())
    if not tls_ok:
        if any(code == 'cert' for code, _ in res.values()):
            verdict = verdict or ('stub', T('A foreign server with a different certificate answers instead of the site — a provider stub or a substitution.'))
        elif _tls(ip, 'ya.ru', None, verify=False)[0] == 'ok':
            step(T('Site name'), 'bad', T('the same server answers to a foreign name (ya.ru) — it is cut by the name {host}', host=host))
            verdict = verdict or ('sni', T('Blocking by site name: the provider equipment (DPI) drops the connection '
                                         'as soon as it sees the name. The server itself is reachable.'))
        else:
            step(T('Site name'), 'bad', T('the server does not answer to a foreign name either'))
            verdict = verdict or ('tls', T('The secure connection cannot be established — blocking (DPI) or a server failure.'))

    # 4. Загрузка: зависание после первых ~16–80 КБ — характерное замедление через DPI
    if tls_ok:
        d = _download(host, ip)
        kb = d['bytes'] // 1024
        if d['stalled'] and 1 <= kb <= 80:
            step(T('Download'), 'bad', T('{kb} KB arrived, then the connection hung', kb=kb))
            verdict = verdict or ('throttle', T('Throttling: the page starts to load, but after {kb} KB everything stops. This is how a DPI-based limit at the provider works.', kb=kb))
        elif d['bytes'] == 0:
            step(T('Download'), 'bad', T('the server sent nothing') + (f" ({d['error']})" if d.get('error') else ''))
            verdict = verdict or ('http', T('The connection is there, but no data arrives.'))
        else:
            step(T('Download'), 'ok', (T('{kb} KB', kb=kb) if kb else T('{bytes} bytes', bytes=d['bytes'])) + (T(' (from {host})', host=d['host']) if d['host'] != host else '') + (T(' — did not wait for the rest') if d['stalled'] else ''))

    # 5. QUIC (HTTP/3) — справочно: если режут, браузер сам переходит на обычное подключение
    q = quic_probe(ip)
    step('QUIC', 'ok' if q else 'off', T('answers (HTTP/3)') if q else T('does not answer: the server cannot do it or it is cut — the browser will manage without it'))
    return done(*(verdict or ('ok', T('All layers pass — the site is reachable. If it still will not open in the browser, flush the DNS cache '
                                    'or try another browser.'))), ip)
