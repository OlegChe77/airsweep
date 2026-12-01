"""Wi-Fi: адаптер, текущее подключение, сети вокруг, сохранённые сети.

Сети вокруг — через WLAN API (ctypes): от языка Windows не зависит, даёт RSSI в дБм и «паспорт» точки
из её маяка (стандарт Wi-Fi, ширина канала, защита, WPS, число клиентов). Текущее подключение и драйвер —
через netsh: подписи у него бывают английские и русские, поэтому ключи сверяются по таблице FIELDS.
Сохранённые сети — через WLAN API (профили XML; список без паролей, пароль одной сети — по запросу пользователя).
"""
import ctypes
import ctypes.wintypes as wt
import re
import shutil
import struct
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from xml.sax.saxutils import escape
from i18n import T, P, N, PL

NO_WINDOW = 0x08000000


def decode(raw):
    if not raw:
        return ''
    try:
        return raw.decode('utf-8')
    except UnicodeDecodeError:
        pass
    try:
        return raw.decode(f'cp{ctypes.windll.kernel32.GetOEMCP()}')
    except (LookupError, UnicodeDecodeError, OSError):
        return raw.decode('cp866', 'replace')


def run(cmd, timeout=20):
    """Команда без окна → (текст, код возврата). cmd — строка: netsh сам разбирает кавычки в name="..."."""
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as e:
        return str(e), -1
    return decode(p.stdout) + decode(p.stderr), p.returncode


# ---------- netsh: подписи на двух языках ----------

FIELDS = {
    'name': ['name', 'имя'],
    'description': ['description', 'описание'],
    'mac': ['physical address', 'физический адрес'],
    'state': ['state', 'состояние'],
    'ssid': ['ssid'],
    'bssid': ['bssid', 'ap bssid'],
    'radio': ['radio type', 'тип радиомодуля', 'тип радио'],
    'auth': ['authentication', 'проверка подлинности'],
    'cipher': ['cipher', 'шифр'],
    'mode': ['connection mode', 'режим подключения'],
    'band': ['band', 'диапазон'],
    'channel': ['channel', 'канал'],
    'rx': ['receive rate (mbps)', 'скорость приема (мбит/с)', 'скорость приёма (мбит/с)'],
    'tx': ['transmit rate (mbps)', 'скорость передачи (мбит/с)'],
    'signal': ['signal', 'сигнал'],
    'rssi': ['rssi'],
    'profile': ['profile', 'профиль'],
    'radio_status': ['radio status', 'состояние радио', 'cостояние радио', 'состояние радиомодуля'],  # 2-я: латинская c
    'driver': ['driver', 'драйвер'],
    'vendor': ['vendor', 'поставщик'],
    'date': ['date', 'дата'],
    'version': ['version', 'версия'],
    'radios': ['radio types supported', 'поддерживаемые типы радиомодулей', 'поддерживаемые типы радио'],
    'hosted': ['hosted network supported', 'поддержка размещенной сети', 'поддержка размещённой сети'],
    'display': ['wireless display supported', 'поддержка беспроводного дисплея'],
}
LABEL = {label: key for key, labels in FIELDS.items() for label in labels}


def pairs(text):
    for line in text.splitlines():
        m = re.match(r'^\s*([^:]+?)\s*:\s?(.*)$', line)
        if m:
            yield m.group(1).strip().lower(), m.group(2).strip()


def _num(text, kind=float):
    m = re.search(r'-?\d+(?:[.,]\d+)?', text or '')
    return kind(float(m.group().replace(',', '.'))) if m else None


def band_of(channel, band_text=''):
    if band_text:
        m = re.search(r'(2[.,]4|5|6)\s*(GHz|ГГц)', band_text, re.I)
        if m:
            return m.group(1).replace(',', '.')
    if not channel:
        return ''
    return '2.4' if channel <= 14 else '5'


def parse_interfaces(text):
    items, cur = [], None
    for k, v in pairs(text):
        f = LABEL.get(k)
        if f == 'name':
            cur = {'name': v}
            items.append(cur)
        elif cur is not None and f and f not in cur:
            cur[f] = v
    for it in items:
        it['connected'] = bool(it.get('ssid'))
        it['signal'] = _num(it.get('signal'), int)
        it['rssi'] = _num(it.get('rssi'), int)
        it['rx'] = _num(it.get('rx'))
        it['tx'] = _num(it.get('tx'))
        it['channel'] = _num(it.get('channel'), int)
        it['band'] = band_of(it['channel'], it.get('band', ''))
        it['radio_off'] = bool(re.search(r'\b(off|выкл)', it.get('radio_status', ''), re.I))
        if it['rssi'] is None and it['signal'] is not None:
            it['rssi_estimated'] = True
            it['rssi'] = round(it['signal'] / 2 - 100)
    return items


def interfaces():
    text, _ = run('netsh wlan show interfaces')
    return parse_interfaces(text)


def parse_drivers(text):
    d = {}
    for k, v in pairs(text):
        f = LABEL.get(k)
        if f and f not in d:
            d[f] = v
    # подпись «Поддерживаемые типы радиомодулей» в русской Windows разбита на две строки — берём строку,
    # где больше всего 802.11-стандартов
    radios = max((re.findall(r'802\.11\w+', line) for line in text.splitlines()), key=len, default=[])
    return {
        'driver': d.get('driver', ''), 'vendor': d.get('vendor', ''), 'date': d.get('date', ''),
        'version': d.get('version', ''), 'radios': radios,
        'wifi7': '802.11be' in radios, 'wifi6': '802.11ax' in radios, 'wifi5': '802.11ac' in radios,
        'band5': any(r in radios for r in ('802.11a', '802.11ac', '802.11ax', '802.11be')),
        'wpa3': 'WPA3' in text,
        'hosted': d.get('hosted', ''),
        'display': d.get('display', ''),
    }


def drivers():
    text, _ = run('netsh wlan show drivers')
    if 'wlansvc' in text.lower() or not text.strip():
        return None
    return parse_drivers(text)


# ---------- сохранённые сети ----------

NS = {'w': 'http://www.microsoft.com/networking/WLAN/profile/v1'}


def parse_profile_xml(data):
    root = ET.fromstring(data)
    name = root.findtext('w:name', '', NS)
    key = root.findtext('.//w:keyMaterial', None, NS)
    protected = (root.findtext('.//w:protected', 'false', NS) or '').lower() == 'true'
    return {
        'name': name,
        'ssid': root.findtext('w:SSIDConfig/w:SSID/w:name', '', NS) or name,
        'auth': root.findtext('.//w:authentication', '', NS),
        'cipher': root.findtext('.//w:encryption', '', NS),
        'auto': root.findtext('w:connectionMode', '', NS) == 'auto',
        'hidden': (root.findtext('w:SSIDConfig/w:nonBroadcast', 'false', NS) or '').lower() == 'true',
        'password': None if protected else key,
        'password_hidden': protected,
    }


class WLAN_PROFILE_INFO(ctypes.Structure):
    _fields_ = [('name', ctypes.c_wchar * 256), ('flags', wt.DWORD)]


class WLAN_PROFILE_INFO_LIST(ctypes.Structure):
    _fields_ = [('n', wt.DWORD), ('index', wt.DWORD), ('items', WLAN_PROFILE_INFO * 1)]


PLAINTEXT_KEY = 4   # WLAN_PROFILE_GET_PLAINTEXT_KEY


def _saved_xml(plain_for=None):
    """Профили Windows через WLAN API (без netsh и временных файлов) → список XML-строк.

    Без plain_for пароли в XML зашифрованы (protected=true) — расшифровывается только пароль одной сети
    по её имени plain_for (флаг WLAN_PROFILE_GET_PLAINTEXT_KEY; нужны те же права, что у `netsh ... key=clear`)."""
    w = _api()
    w.WlanGetProfileList.argtypes = [wt.HANDLE, ctypes.POINTER(GUID), ctypes.c_void_p,
                                     ctypes.POINTER(ctypes.POINTER(WLAN_PROFILE_INFO_LIST))]
    w.WlanGetProfile.argtypes = [wt.HANDLE, ctypes.POINTER(GUID), wt.LPCWSTR, ctypes.c_void_p,
                                 ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.DWORD)]
    h, ver = wt.HANDLE(), wt.DWORD()
    if w.WlanOpenHandle(2, None, ctypes.byref(ver), ctypes.byref(h)) != 0:
        return []
    out = []
    try:
        plist = ctypes.POINTER(WLAN_INTERFACE_INFO_LIST)()
        if w.WlanEnumInterfaces(h, None, ctypes.byref(plist)) != 0:
            return []
        try:
            n = plist.contents.n
            base = ctypes.addressof(plist.contents) + WLAN_INTERFACE_INFO_LIST.items.offset
            ifaces = [WLAN_INTERFACE_INFO.from_address(base + i * ctypes.sizeof(WLAN_INTERFACE_INFO)) for i in range(n)]
            for ifc in ifaces:
                guid = GUID.from_buffer_copy(ifc.guid)
                pl = ctypes.POINTER(WLAN_PROFILE_INFO_LIST)()
                if w.WlanGetProfileList(h, ctypes.byref(guid), None, ctypes.byref(pl)) != 0:
                    continue
                try:
                    pbase = ctypes.addressof(pl.contents) + WLAN_PROFILE_INFO_LIST.items.offset
                    names = [WLAN_PROFILE_INFO.from_address(pbase + i * ctypes.sizeof(WLAN_PROFILE_INFO)).name
                             for i in range(pl.contents.n)]
                finally:
                    w.WlanFreeMemory(pl)
                for name in names:
                    if plain_for is not None and name != plain_for:
                        continue
                    px, flags, granted = ctypes.c_void_p(), wt.DWORD(PLAINTEXT_KEY if plain_for else 0), wt.DWORD()
                    if w.WlanGetProfile(h, ctypes.byref(guid), name, None, ctypes.byref(px),
                                        ctypes.byref(flags), ctypes.byref(granted)) != 0:
                        if plain_for is not None:   # прав на пароль нет — отдаём профиль без расшифровки
                            px, flags = ctypes.c_void_p(), wt.DWORD(0)
                            if w.WlanGetProfile(h, ctypes.byref(guid), name, None, ctypes.byref(px),
                                                ctypes.byref(flags), ctypes.byref(granted)) != 0:
                                continue
                        else:
                            continue
                    try:
                        out.append(ctypes.wstring_at(px.value))
                    finally:
                        w.WlanFreeMemory(px)
        finally:
            w.WlanFreeMemory(plist)
    finally:
        w.WlanCloseHandle(h, None)
    return out


def profiles():
    """Сохранённые сети БЕЗ паролей: `secured` — у сети есть пароль (его показываем отдельным запросом)."""
    out, seen = [], set()
    for xml in _saved_xml():
        try:
            p = parse_profile_xml(xml)
        except ET.ParseError:
            continue
        if p['name'] in seen:
            continue
        seen.add(p['name'])
        p['secured'] = p['password'] is not None or p['password_hidden']
        p['password'] = None
        p.pop('password_hidden')
        out.append(p)
    return sorted(out, key=lambda p: p['name'].lower())


def profile_password(name):
    """Пароль ОДНОЙ сети по клику пользователя → {'password': str|None, 'hidden': bool}. Нигде не сохраняется."""
    for xml in _saved_xml(plain_for=name):
        try:
            p = parse_profile_xml(xml)
        except ET.ParseError:
            continue
        return {'password': p['password'], 'hidden': p['password_hidden']}
    raise ValueError(T('this network name is not allowed'))


def _safe(name):
    if not name or '"' in name or '\n' in name:
        raise ValueError(T('this network name is not allowed'))
    return name


def connect(profile):
    return run(f'netsh wlan connect name="{_safe(profile)}"')


def disconnect():
    return run('netsh wlan disconnect')


def delete_profile(profile):
    return run(f'netsh wlan delete profile name="{_safe(profile)}"')


def add_and_connect(ssid, password, security):
    """Новая сеть: пишем профиль Windows и подключаемся. security: 'open' | 'wpa2' | 'wpa3'."""
    _safe(ssid)
    if security == 'open':
        sec = '<authEncryption><authentication>open</authentication><encryption>none</encryption>' \
              '<useOneX>false</useOneX></authEncryption>'
    else:
        if not 8 <= len(password or '') <= 63:
            raise ValueError(T('a Wi-Fi password must be 8 to 63 characters'))
        auth = 'WPA3SAE' if security == 'wpa3' else 'WPA2PSK'
        sec = (f'<authEncryption><authentication>{auth}</authentication><encryption>AES</encryption>'
               f'<useOneX>false</useOneX></authEncryption><sharedKey><keyType>passPhrase</keyType>'
               f'<protected>false</protected><keyMaterial>{escape(password)}</keyMaterial></sharedKey>')
    xml = (f'<?xml version="1.0"?><WLANProfile xmlns="{NS["w"]}"><name>{escape(ssid)}</name>'
           f'<SSIDConfig><SSID><name>{escape(ssid)}</name></SSID></SSIDConfig>'
           f'<connectionType>ESS</connectionType><connectionMode>auto</connectionMode>'
           f'<MSM><security>{sec}</security></MSM></WLANProfile>')
    tmp = Path(tempfile.mkdtemp(prefix='airsweep-'))
    try:
        f = tmp / 'profile.xml'
        f.write_text(xml, encoding='utf-8')
        text, code = run(f'netsh wlan add profile filename="{f}" user=current')
        if code != 0:
            return text, code
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return connect(ssid)


# ---------- WLAN API: сети вокруг ----------

class GUID(ctypes.Structure):
    _fields_ = [('Data1', wt.DWORD), ('Data2', wt.WORD), ('Data3', wt.WORD), ('Data4', ctypes.c_ubyte * 8)]


class WLAN_INTERFACE_INFO(ctypes.Structure):
    _fields_ = [('guid', GUID), ('desc', ctypes.c_wchar * 256), ('state', ctypes.c_int)]


class WLAN_INTERFACE_INFO_LIST(ctypes.Structure):
    _fields_ = [('n', wt.DWORD), ('index', wt.DWORD), ('items', WLAN_INTERFACE_INFO * 1)]


class DOT11_SSID(ctypes.Structure):
    _fields_ = [('length', wt.ULONG), ('ssid', ctypes.c_ubyte * 32)]


class WLAN_RATE_SET(ctypes.Structure):
    _fields_ = [('length', wt.ULONG), ('rates', wt.USHORT * 126)]


class WLAN_BSS_ENTRY(ctypes.Structure):
    _fields_ = [('ssid', DOT11_SSID), ('phy_id', wt.ULONG), ('bssid', ctypes.c_ubyte * 6),
                ('bss_type', ctypes.c_int), ('phy_type', ctypes.c_int), ('rssi', wt.LONG),
                ('link_quality', wt.ULONG), ('in_reg_domain', ctypes.c_ubyte), ('beacon_period', wt.USHORT),
                ('timestamp', ctypes.c_ulonglong), ('host_timestamp', ctypes.c_ulonglong),
                ('capability', wt.USHORT), ('freq', wt.ULONG), ('rate_set', WLAN_RATE_SET),
                ('ie_offset', wt.ULONG), ('ie_size', wt.ULONG)]


class WLAN_BSS_LIST(ctypes.Structure):
    _fields_ = [('total_size', wt.DWORD), ('n', wt.DWORD), ('entries', WLAN_BSS_ENTRY * 1)]


assert ctypes.sizeof(WLAN_BSS_ENTRY) == 360

PHY = {4: 'a', 5: 'b', 6: 'g', 7: 'n', 8: 'ac', 10: 'ax', 11: 'be'}
GEN_BY_PHY = {7: 4, 8: 5, 10: 6, 11: 7}


def _api():
    w = ctypes.windll.wlanapi
    w.WlanOpenHandle.argtypes = [wt.DWORD, ctypes.c_void_p, ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.HANDLE)]
    w.WlanEnumInterfaces.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.POINTER(ctypes.POINTER(WLAN_INTERFACE_INFO_LIST))]
    w.WlanScan.argtypes = [wt.HANDLE, ctypes.POINTER(GUID), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    w.WlanGetNetworkBssList.argtypes = [wt.HANDLE, ctypes.POINTER(GUID), ctypes.c_void_p, ctypes.c_int, wt.BOOL,
                                        ctypes.c_void_p, ctypes.POINTER(ctypes.POINTER(WLAN_BSS_LIST))]
    w.WlanFreeMemory.argtypes = [ctypes.c_void_p]
    w.WlanCloseHandle.argtypes = [wt.HANDLE, ctypes.c_void_p]
    return w


def freq_to_channel(khz):
    mhz = khz // 1000
    if 2412 <= mhz <= 2472:
        return (mhz - 2407) // 5, '2.4'
    if mhz == 2484:
        return 14, '2.4'
    if 5150 <= mhz <= 5925:
        return (mhz - 5000) // 5, '5'
    if 5925 < mhz <= 7125:
        return (mhz - 5950) // 5, '6'
    return 0, ''


AKM = {1: '802.1X', 2: 'PSK', 3: 'FT-802.1X', 4: 'FT-PSK', 5: '802.1X', 6: 'PSK', 8: 'SAE', 9: 'FT-SAE',
       11: '802.1X', 12: '802.1X', 18: 'OWE', 24: 'SAE', 25: 'FT-SAE'}
CIPHER = {1: 'WEP', 2: 'TKIP', 4: 'CCMP', 5: 'WEP', 8: 'GCMP', 9: 'GCMP-256', 10: 'CCMP-256'}


def _rsn(body):
    """RSN: какие способы входа (AKM) и шифры. Битый элемент → что успели прочитать."""
    akms, ciphers = set(), set()
    try:
        pos = 6  # version and group cipher (TKIP is there for old devices — we do not count it as a weakness)
        n = struct.unpack_from('<H', body, pos)[0]
        pos += 2
        for _ in range(n):
            ciphers.add(CIPHER.get(body[pos + 3], '?'))
            pos += 4
        n = struct.unpack_from('<H', body, pos)[0]
        pos += 2
        for _ in range(n):
            akms.add(AKM.get(body[pos + 3], '?'))
            pos += 4
    except (IndexError, struct.error):
        pass
    return akms, ciphers


def _width(ht, vht, he6):
    if he6 is not None:
        return {0: 20, 1: 40, 2: 80, 3: 160}.get(he6, 20)
    if vht and vht[0] in (1, 2, 3):
        if vht[0] == 1 and vht[2]:
            return 160  # 160 or 80+80 — the same thing for us
        return 160 if vht[0] in (2, 3) else 80
    if ht and len(ht) > 1 and (ht[1] & 0x03) in (1, 3) and ht[1] & 0x04:
        return 40
    return 20


def parse_ies(ie, capability=0, band=''):
    """Разбирает «паспорт» точки из её маяка."""
    info = {'gen': 0, 'width': 20, 'wps': False, 'clients': None, 'load': None, 'country': '', 'ssid_ie': None}
    ht = vht = he6 = None
    rsn = wpa1 = False
    akms, ciphers = set(), set()
    pos = 0
    while pos + 2 <= len(ie):
        eid, ln = ie[pos], ie[pos + 1]
        body = ie[pos + 2:pos + 2 + ln]
        pos += 2 + ln
        if len(body) < ln:
            break
        if eid == 0:
            info['ssid_ie'] = body
        elif eid == 7 and ln >= 2:
            info['country'] = body[:2].decode('ascii', 'replace').strip()
        elif eid == 11 and ln >= 3:
            info['clients'] = struct.unpack_from('<H', body)[0]
            info['load'] = round(body[2] * 100 / 255)
        elif eid == 45:
            info['gen'] = max(info['gen'], 4)
        elif eid == 61 and ln >= 2:
            ht = body
        elif eid == 191 and band != '2.4':
            info['gen'] = max(info['gen'], 5)
        elif eid == 192 and ln >= 3 and band != '2.4':
            vht = body
        elif eid == 48:
            rsn = True
            a, c = _rsn(body)
            akms |= a
            ciphers |= c
        elif eid == 221 and ln >= 4:
            oui, kind = bytes(body[:3]), body[3]
            if oui == b'\x00\x50\xf2' and kind == 1:
                wpa1 = True
                ciphers.add('TKIP')
            elif oui == b'\x00\x50\xf2' and kind == 4:
                info['wps'] = True
        elif eid == 255 and ln >= 1:
            ext = body[0]
            if ext == 35:
                info['gen'] = max(info['gen'], 6)
            elif ext == 108:
                info['gen'] = max(info['gen'], 7)
            elif ext == 36 and ln >= 7 and band == '6':
                params = body[1] | body[2] << 8 | body[3] << 16
                p = 1 + 3 + 1 + 2
                if params & (1 << 14):
                    p += 3
                if params & (1 << 15):
                    p += 1
                if params & (1 << 17) and len(body) >= p + 2:
                    he6 = body[p + 1] & 0x03
    info['width'] = _width(ht, vht, he6)
    # защита
    if 'SAE' in akms and 'PSK' in akms:
        sec = 'WPA2/WPA3'
    elif 'SAE' in akms or 'FT-SAE' in akms:
        sec = 'WPA3'
    elif 'OWE' in akms:
        sec = 'OWE'
    elif any('802.1X' in a for a in akms):
        sec = 'WPA2-Enterprise'
    elif rsn and wpa1:
        sec = 'WPA/WPA2'
    elif rsn:
        sec = 'WPA2'
    elif wpa1:
        sec = 'WPA'
    elif capability & 0x10:
        sec = 'WEP'
    else:
        sec = 'open'
    info['security'] = sec
    info['tkip'] = 'TKIP' in ciphers
    info['weak'] = sec in ('WEP', 'WPA', 'WPA/WPA2', 'open') or info['tkip']
    return info


def sec_name(s):
    """Код защиты → текст для человека (код 'open' — сеть без пароля; остальные названия одинаковы на всех языках)."""
    return P('No password') if s == 'open' else s


def scan(fresh=True, wait=4.0):
    """Сети вокруг. fresh — сначала попросить адаптер обновить список (пара секунд)."""
    w = _api()
    ver, h = wt.DWORD(), wt.HANDLE()
    if w.WlanOpenHandle(2, None, ctypes.byref(ver), ctypes.byref(h)) != 0:
        raise OSError(T('the Wi-Fi service (WLAN AutoConfig) is not running or there is no adapter'))
    try:
        plist = ctypes.POINTER(WLAN_INTERFACE_INFO_LIST)()
        if w.WlanEnumInterfaces(h, None, ctypes.byref(plist)) != 0:
            raise OSError(T('could not get the list of Wi-Fi adapters'))
        try:
            n = plist.contents.n
            base = ctypes.addressof(plist.contents) + WLAN_INTERFACE_INFO_LIST.items.offset
            ifaces = [WLAN_INTERFACE_INFO.from_address(base + i * ctypes.sizeof(WLAN_INTERFACE_INFO)) for i in range(n)]
            guids = [GUID.from_buffer_copy(i.guid) for i in ifaces]
        finally:
            w.WlanFreeMemory(plist)
        if not guids:
            raise OSError(T('Wi-Fi adapter not found'))
        if fresh:
            for g in guids:
                w.WlanScan(h, ctypes.byref(g), None, None, None)
            time.sleep(wait)
        out = []
        for g in guids:
            pbss = ctypes.POINTER(WLAN_BSS_LIST)()
            if w.WlanGetNetworkBssList(h, ctypes.byref(g), None, 3, False, None, ctypes.byref(pbss)) != 0:
                continue
            try:
                lst = pbss.contents
                base = ctypes.addressof(lst) + WLAN_BSS_LIST.entries.offset
                for i in range(lst.n):
                    addr = base + i * ctypes.sizeof(WLAN_BSS_ENTRY)
                    e = WLAN_BSS_ENTRY.from_address(addr)
                    ie = ctypes.string_at(addr + e.ie_offset, e.ie_size) if e.ie_size else b''
                    out.append(_entry(e, ie))
            finally:
                w.WlanFreeMemory(pbss)
        return out
    finally:
        w.WlanCloseHandle(h, None)


def _entry(e, ie):
    raw = bytes(e.ssid.ssid[:min(e.ssid.length, 32)])
    ssid = decode(raw).strip('\x00') if raw.strip(b'\x00') else ''
    channel, band = freq_to_channel(e.freq)
    info = parse_ies(ie, e.capability, band)
    gen = max(info['gen'], GEN_BY_PHY.get(e.phy_type, 0))
    return {
        'ssid': ssid,
        'hidden': not ssid,
        'bssid': ':'.join(f'{b:02x}' for b in e.bssid),
        'rssi': int(e.rssi),
        'quality': int(e.link_quality),
        'channel': channel,
        'band': band,
        'freq': e.freq // 1000,
        'phy': PHY.get(e.phy_type, ''),
        'gen': gen,
        'width': info['width'],
        'security': info['security'],
        'weak': info['weak'],
        'tkip': info['tkip'],
        'wps': info['wps'],
        'clients': info['clients'],
        'load': info['load'],
        'country': info['country'],
    }


def quality_word(rssi):
    if rssi is None:
        return ''
    if rssi >= -55:
        return P('excellent')
    if rssi >= -67:
        return P('good')
    if rssi >= -75:
        return P('weak')
    return P('very weak')


CH5 = [36, 40, 44, 48, 52, 56, 60, 64, 100, 104, 108, 112, 116, 120, 124, 128, 132, 136, 140, 144,
       149, 153, 157, 161, 165]


def is_dfs(lo, hi=None):
    """Каналы 52–144 — DFS: роутер обязан уходить с них, услышав радар (на минуту-другую Wi-Fi пропадает)."""
    return lo <= 144 and (hi or lo) >= 52


def span_of(n):
    """Какие каналы занимает сеть: (первый, последний) по номерам каналов."""
    ch, w = n['channel'], n['width']
    if n['band'] == '2.4':
        return (ch - 6, ch + 6) if w >= 40 else (ch - 2, ch + 2)  # 20 MHz in 2.4 GHz touches neighbours ±2
    if w > 20:
        group = w // 20
        base = 149 if ch >= 149 else 36
        first = base + ((ch - base) // (4 * group)) * 4 * group
        return first, first + 4 * (group - 1)
    return ch, ch


def _blocks(band, width):
    if band == '2.4':
        return [(c, c) for c in (1, 6, 11)]
    g = max(1, width // 20)
    out = []
    for base, end in ((36, 64), (100, 144), (149, 165)):
        first = base
        while first + 4 * (g - 1) <= end:
            last = first + 4 * (g - 1)
            if all(c in CH5 for c in range(first, last + 1, 4)):
                out.append((first, last))
            first += 4 * g
    return out


def best_channels(nets, band, width=20):
    """Насколько занят каждый канал (в 5 ГГц — блок каналов под ширину вашей сети): сумма «веса» соседей,
    чьи каналы перекрываются. Вес: -55 дБм и сильнее → 1, -95 → 0. Меньше — лучше."""
    out = []
    for lo, hi in _blocks(band, width if band == '5' else 20):
        busy, cnt = 0.0, 0
        for n in nets:
            if n['band'] != band:
                continue
            a, b = span_of(n)
            if a <= hi and b >= lo:
                busy += max(0.0, (n['rssi'] + 95) / 40)
                cnt += 1
        out.append({'channel': lo, 'last': hi, 'busy': round(busy, 2), 'nets': cnt,
                    'dfs': band == '5' and is_dfs(lo, hi)})
    return sorted(out, key=lambda x: (x['busy'], x['dfs'], x['channel']))


def recommend(ranking):
    """Лучший канал из оценки: без DFS, если такой есть и не намного хуже (DFS-канал при радаре пропадает)."""
    if not ranking:
        return None
    plain = [r for r in ranking if not r['dfs']]
    if plain and plain[0]['busy'] <= ranking[0]['busy'] + 0.5:
        return plain[0]
    return ranking[0]


AIR_KEYS = ('ssid', 'rssi', 'channel', 'band', 'width', 'security')


def air_diff(prev, nets, now):
    """Что изменилось в эфире с прошлого сравнения. prev — {bssid: снимок + 'miss'} → (новый снимок, события).
    Слабые сети (тише -80 дБм) то слышно, то нет — их появление и пропажу не пишем. Пропала = нет в двух
    сравнениях подряд. Сигнал «упал» — на 15 дБ и больше от уверенного (-75 и сильнее)."""
    events, out = [], {}

    def ev(n, kind, text):
        events.append({'time': round(now), 'bssid': n['bssid'], 'ssid': n['ssid'], 'band': n['band'],
                       'mine': bool(n.get('mine')), 'kind': kind, 'text': text})

    for n in nets:
        b = n['bssid']
        p = prev.get(b)
        if p is None:
            if prev and n['rssi'] >= -80:
                ev(n, 'new', P('appeared: channel {channel} ({band} GHz), {rssi} dBm, {security}', channel=n['channel'], band=n['band'], rssi=n['rssi'], security=sec_name(n['security'])))
        else:
            if p.get('ssid') != n['ssid'] and (p.get('ssid') or n['ssid']):
                ev(n, 'rename', P('changed its name: “{hidden}” → “{hidden2}”', hidden=p.get('ssid') or P('hidden'), hidden2=n['ssid'] or P('hidden')))
            if p.get('channel') != n['channel']:
                ev(n, 'channel', P('changed channel: {channel} → {channel2}', channel=p.get('channel'), channel2=n['channel']))
            if p.get('width') != n['width']:
                ev(n, 'width', P('changed channel width: {width} → {width2} MHz', width=p.get('width'), width2=n['width']))
            if p.get('security') != n['security']:
                ev(n, 'security', P('changed security: {security} → {security2}', security=sec_name(p.get('security')), security2=sec_name(n['security'])))
            if p.get('rssi', -100) >= -75 and n['rssi'] <= p['rssi'] - 15:
                ev(n, 'drop', P('signal dropped: {rssi} → {rssi2} dBm', rssi=p['rssi'], rssi2=n['rssi']))
        out[b] = {k: n[k] for k in AIR_KEYS} | {'mine': bool(n.get('mine')), 'miss': 0}
    for b, p in prev.items():
        if b in out:
            continue
        p = dict(p, miss=p.get('miss', 0) + 1)
        if p['miss'] >= 2:
            if p.get('rssi', -100) >= -80:
                ev(p | {'bssid': b}, 'gone', P('vanished (was on channel {channel}, {rssi} dBm)', channel=p.get('channel'), rssi=p.get('rssi')))
            continue
        out[b] = p
    return out, events
