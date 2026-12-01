"""Полная проверка: цепочка «компьютер → Wi-Fi/кабель → роутер → интернет → DNS → сайты»,
плюс безопасность роутера и сети. Итог — статусы звеньев и список находок с советами."""
import concurrent.futures as cf
import time

import mtr
import net
import wlan
from i18n import T, P, N, PL

OK, WARN, BAD, OFF = 'ok', 'warn', 'bad', 'off'


def same_device(mac_a, mac_b):
    """BSSID точки и MAC роутера в проводной сети обычно отличаются только последним байтом."""
    if not mac_a or not mac_b:
        return False
    return mac_a.lower()[:14] == mac_b.lower()[:14]


def own_networks(nets, gateway_mac, wifi_iface):
    """Сети, которые раздаёт ваш роутер: по MAC роутера или по сети, к которой подключён компьютер."""
    ssids = set()
    if wifi_iface and wifi_iface.get('connected'):
        ssids.add(wifi_iface.get('ssid'))
    mine = [n for n in nets if same_device(n['bssid'], gateway_mac) or (n['ssid'] and n['ssid'] in ssids)]
    # у роутера бывает несколько сетей (2.4 / 5 ГГц / гостевая): всё, что совпадает по первым 4 байтам MAC
    if mine:
        prefixes = {m['bssid'][:11] for m in mine}
        mine = [n for n in nets if n['bssid'][:11] in prefixes or n in mine]
    return mine


WEAK = ('open', 'WEP', 'WPA')
# службы, которые опасно держать открытыми (в сети и тем более в интернет через UPnP)
RISKY_PORTS = {21: 'FTP', 22: 'SSH', 23: 'Telnet', 445: N('Windows file sharing'), 3389: N('remote desktop'),
               5900: 'VNC', 554: N('camera video stream'), 5555: N('Android debugging')}


def split_twins(nets, mine, wifi_iface, gateway_mac):
    """Двойники вашей сети: то же имя, что у вашего роутера, но другая (обычно слабее) защита. Так выглядит
    поддельная точка доступа, которая ловит устройства. Mesh-системы и повторители раздают имя с той же защитой —
    они не двойники. Ответ: (ваши сети без двойников, двойники)."""
    ref = {}  # эталонная защита по имени сети: точка, к которой подключены, или точка с MAC роутера
    conn = (wifi_iface or {}).get('bssid', '').lower() if (wifi_iface or {}).get('connected') else ''
    for n in mine:
        if n['bssid'].lower() == conn or same_device(n['bssid'], gateway_mac):
            ref.setdefault(n['ssid'], n['security'])
    twins = [n for n in nets if n['ssid'] in ref and n['security'] != ref[n['ssid']]]
    return [n for n in mine if n not in twins], [{**n, 'expected': ref[n['ssid']]} for n in twins]


def channel_report(nets, mine):
    out = []
    for band in ('2.4', '5'):
        mine_b = [m for m in mine if m['band'] == band]
        if not mine_b:
            continue
        others = [n for n in nets if n not in mine]
        cur, width = mine_b[0]['channel'], mine_b[0]['width']
        ranking = wlan.best_channels(others, band, width)
        # занятость текущего канала (для 2.4 — с учётом соседних, для 5 ГГц — всего блока под ширину сети)
        lo, hi = wlan.span_of(mine_b[0]) if band == '5' else (cur, cur)  # как в оценке каналов 1/6/11
        cur_busy = sum(max(0.0, (n['rssi'] + 95) / 40) for n in others
                       if n['band'] == band and wlan.span_of(n)[0] <= hi and wlan.span_of(n)[1] >= lo)
        out.append({'band': band, 'channel': cur, 'busy': round(cur_busy, 2), 'width': width,
                    'best': wlan.recommend(ranking), 'neighbors': len([n for n in others if n['band'] == band]),
                    'dfs': band == '5' and wlan.is_dfs(lo, hi)})
    return out


def finding(level, title, text, fix=None, check=None, howto=None, arg=None):
    """fix — действия из «Починки», которые программа сделает сама (первое — главная кнопка);
    check — какую часть проверки повторить после исправления (см. recheck);
    howto — пошаговая подсказка «Как исправить» для того, что делается вручную (в роутере или на устройстве)."""
    f = {'level': level, 'title': title, 'text': text}
    if fix:
        f.update(fix=fix, check=check)
    if howto:
        f['howto'] = howto
    if arg:
        f['arg'] = arg
    return f


def check_ip(prim):
    if prim.get('ip', '').startswith('169.254.'):
        return {'status': BAD, 'value': prim.get('ip')}, [finding(
            BAD, P('The router did not give an address'),
            P('The computer did not get an IP address from the router. Renewing the address or restarting the adapter usually helps; '
            'if it does not, restart the router.'), ['renew', 'restart', 'reset'], 'ip')]
    return {'status': OK, 'value': prim.get('ip')}, []


def check_router(prim):
    via_wifi = bool(prim.get('wifi'))
    p_gw = net.ping_series(prim['gateway'], 20, 0.1)
    F = []
    if p_gw['avg'] is None:
        chain = {'status': BAD, 'value': P('no answer')}
        F.append(finding(WARN, P('The router does not answer pings'),
                         P('Some routers simply stay silent to pings — it is not always a fault. If there is no internet, restart the router.')))
    else:
        limit = 15 if via_wifi else 3
        st = BAD if p_gw['loss'] >= 10 else WARN if p_gw['loss'] > 0 or p_gw['avg'] > limit else OK
        loss_s = P(', loss {loss}%', loss=p_gw['loss']) if p_gw['loss'] else ''
        chain = {'status': st, 'value': P('{avg:g} ms{loss_s}', avg=p_gw['avg'], loss_s=loss_s)}
        if p_gw['loss']:
            F.append(finding(BAD if p_gw['loss'] >= 10 else WARN, P('Loss to the router {loss}%', loss=p_gw['loss']),
                             P('Packets are lost before they even reach the internet — it is Wi-Fi or the cable, not the provider. '
                             'Restarting the network adapter sometimes helps.'), ['restart'], 'router'))
        elif p_gw['avg'] > limit:
            F.append(finding(WARN, P('The router answers slowly: {avg:g} ms', avg=p_gw['avg']),
                             P('Inside the flat the answer should be quick. Causes: Wi-Fi interference, an overloaded router.')))
    return chain, F, p_gw


def check_dns(prim):
    bench = net.dns_bench(prim.get('dns') or [])
    mine = [b for b in bench if b['mine']]
    mine_ok = [b for b in mine if b['ok']]
    fastest = min((b for b in bench if b['ms'] and b['ok'] == b['total']), key=lambda b: b['ms'], default=None)
    F = []
    if mine and not mine_ok:
        chain = {'status': BAD, 'value': P('no answer')}
        F.append(finding(BAD, P('DNS does not answer'), P('Sites do not open by name. Switch to another DNS server.'),
                         ['dns', 'flushdns'], 'dns', arg={'dns': fastest['ip']} if fastest else None))
    else:
        ms = min((b['ms'] for b in mine_ok if b['ms']), default=None)
        st = OK
        if ms and fastest and not fastest['mine'] and ms > fastest['ms'] * 2 and ms - fastest['ms'] > 25:
            st = WARN
            F.append(finding(WARN, P('DNS {label} is faster than yours', label=fastest['label']),
                             P('Yours answers in {ms:g} ms, {label} ({ip}) in {ms2:g} ms. Sites will open a little quicker.', ms=ms, label=fastest['label'], ip=fastest['ip'], ms2=fastest['ms']), ['dns'], 'dns', arg={'dns': fastest['ip']}))
        chain = {'status': st, 'value': P('{ms:g} ms', ms=ms) if ms else '—'}
    return chain, F, bench


def check_sites():
    sites = net.sites_check()
    bad_sites = [s for s in sites if not s['ok']]
    chain = {'status': OK if not bad_sites else WARN if len(bad_sites) < len(sites) else BAD,
             'value': P('{ok} of {total}', ok=len(sites) - len(bad_sites), total=len(sites))}
    F = []
    if bad_sites and len(bad_sites) < len(sites):
        # почему не открываются: разбор по слоям (DNS, TCP, TLS, загрузка)
        with cf.ThreadPoolExecutor(len(bad_sites)) as ex:
            why = list(ex.map(lambda s: _layers(s['url']), bad_sites))
        for s, w in zip(bad_sites, why):
            s['layers'] = w
        reasons = [f"{s['name']}: {w['verdict']['text']}" for s, w in zip(bad_sites, why) if w and w['verdict']['kind'] != 'ok']
        dns_block = any(w and w['verdict']['kind'] == 'dns' for w in why)
        names = ', '.join(s['name'] for s in bad_sites)
        detail = ' '.join(reasons) if reasons else (P('These sites may be blocked or throttled by the provider. If a site moved recently, '
                                                    'flushing the DNS cache will help.'))
        F.append(finding(WARN, P('Not all sites open: {names}', names=names),
                         P('The others work, so the internet is there. {detail} Layer-by-layer details are on the “Repair” page → “Why a site will not open”.', detail=detail),
                         ['dns', 'flushdns'] if dns_block else ['flushdns'], 'sites',
                         arg={'dns': '1.1.1.1'} if dns_block else None))
    return chain, F, sites


def _layers(url):
    try:
        return net.site_layers(url)
    except Exception:  # noqa: BLE001
        return None


def check_trace(tg):
    """Находка по трассировке: с какого хопа начинаются потери (или где пропадает ответ) и чей это хоп.
    Потери на промежуточном узле, которые дальше не передаются, — не проблема: узел экономит на ответах."""
    hops, start = tg.hop_list()
    if not hops:
        return None
    mtr.names_now([h['ip'] for h in hops if h['ip']], 1.5)
    hops, start = tg.hop_list()
    dest = tg.dstat.out()
    target = tg.host
    if not tg.stable_len and not dest['recv']:
        stop = mtr.stop_point(hops, False)
        tail = P(' Restart the router; if that does not help, call your provider.') if stop['owner'] != 'router' else ''
        return finding(BAD, P('The trace to {target} breaks at hop {ttl}', target=target, ttl=stop["ttl"]), f'{stop["text"]}{tail}')
    if not start:
        return None
    who = start['ip'] + (f" ({start['name']})" if start['name'] and start['ip'] not in start['name'] else '')
    level = BAD if dest['loss'] >= 10 else WARN
    loss = f"{dest['loss']:g}%"
    if start['dest']:
        return finding('info', P('Loss only at the target itself, {target}: {loss}', target=target, loss=loss),
                       P('All nodes on the way answer without loss; only the target drops packets. Most likely this server '
                       'trims its ping replies. If sites open normally, this is not your problem.'))
    owner = start['owner']
    if owner == 'router':
        return finding(level, P('Loss starts at the router: {loss}', loss=loss),
                       P('Packets are already lost between the computer and your router — it is Wi-Fi, the cable or the router itself, '
                       'not the provider. Restarting the adapter helps; if not, restart the router.'),
                       ['restart'], 'router')
    if owner == 'home':
        return finding(level, P('Loss starts at hop {ttl} ({who}): {loss}', ttl=start['ttl'], who=who, loss=loss),
                       P('This is still your home network — a modem or a second router behind the main one. '
                       'Restart it and check the cable between it and the router.'))
    if owner == 'isp':
        return finding(level, P('Loss starts at the provider, on its first node: {loss}', loss=loss),
                       P('Your router answers without loss, but the first provider node ({who}) and everything after it drop packets — the problem is on the line to your home or at the provider. Call your provider and give them this address; the log from the “Trace” page will come in handy.', who=who))
    return finding(level, P('Loss starts at hop {ttl} ({who}): {loss}', ttl=start['ttl'], who=who, loss=loss),
                   P('Everything up to this node arrives without loss, but it and all the following ones drop packets — the problem is further along the route: '
                   'in the provider network or on the backbone. If it happens only to one target (check 8.8.8.8 on the “Trace” page), '
                   'the fault is in that target, not in your internet.'))


RECHECK = {'ip': ('pc', check_ip), 'router': ('router', check_router), 'dns': ('dns', check_dns)}


def recheck(kind):
    """Повторить одну часть проверки после «Исправить». Пустой список находок — проблема ушла."""
    prim = net.primary(net.adapters())
    if not prim:
        return {'node': 'pc', 'chain': {'status': BAD, 'value': P('not connected')},
                'findings': [{**finding(BAD, P('The computer is not connected to a network'),
                                        P('The connection has not come back yet. Wait a few seconds and press “Check everything”.')),
                              'check': kind}]}
    if kind == 'sites':
        node, chain, F = 'sites', *check_sites()[:2]
    elif kind in RECHECK:
        node, fn = RECHECK[kind]
        chain, F = fn(prim)[:2]
    else:
        raise ValueError(P('unknown check'))
    return {'node': node, 'chain': chain, 'findings': F}


class Diagnose:
    def __init__(self):
        self.state = {'running': False}
        self.mtr = None  # фоновая трассировка (app.MTR): если идёт давно, берём её статистику
        self.settings = None  # app.SETTINGS: запомненный MAC роутера (security.gw_mac) для проверки подмены
        self.save_settings = None

    def start(self, with_devices=True):
        if self.state.get('running'):
            return False
        self.state = {'running': True, 'step': P('Starting'), 'progress': 0, 'started': time.time()}
        import threading
        threading.Thread(target=self._run, args=(with_devices,), daemon=True).start()
        return True

    def _step(self, text, progress):
        self.state = {**self.state, 'step': text, 'progress': progress}

    def _run(self, with_devices):
        try:
            report = self.check(with_devices)
            self.state = {'running': False, 'progress': 100, 'report': report, 'finished': time.time()}
        except Exception as e:  # noqa: BLE001
            self.state = {'running': False, 'progress': 100, 'error': P('The check was interrupted: {e}', e=e)}

    def check(self, with_devices):
        F = []  # находки

        def find(level, title, text, **kw):
            F.append(finding(level, title, text, **kw))

        chain = {}
        facts = {}

        # 1. Подключение компьютера
        self._step(P('Looking at the computer connection'), 5)
        adapters = net.adapters()
        prim = net.primary(adapters)
        wifi_list = wlan.interfaces()
        wifi = wifi_list[0] if wifi_list else None
        drv = wlan.drivers() if wifi else None
        facts.update(adapter=prim, wifi=wifi, driver=drv)
        if not prim:
            chain['pc'] = {'status': BAD, 'value': P('not connected')}
            if wifi and not wifi.get('connected'):
                find(BAD, P('The computer is not connected to a network'),
                     P('There is a Wi-Fi adapter, but it is not connected to any network. Open “My networks” and connect.'))
            else:
                find(BAD, P('The computer is not connected to a network'), P('Check the cable or switch Wi-Fi on.'))
            return self._finish(chain, F, facts)
        via_wifi = bool(prim.get('wifi'))
        chain['pc'], found = check_ip(prim)
        F += found

        # 2. Звено до роутера
        if via_wifi and wifi and wifi.get('connected'):
            rssi = wifi.get('rssi')
            word = wlan.quality_word(rssi)
            st = OK if rssi is not None and rssi >= -67 else WARN if rssi is not None and rssi >= -75 else BAD
            chain['link'] = {'status': st, 'kind': 'wifi',
                             'value': P('{signal}%, {rssi} dBm', signal=wifi.get('signal'), rssi=rssi) if rssi is not None else f"{wifi.get('signal')}%"}
            if st != OK:
                find(st, P('Wi-Fi signal is {word}', word=word),
                     P('The farther from the router and the more walls, the lower the speed and the more drops. '
                     'Put the router higher and closer to the middle of the flat, or use the “Signal” page to see where it is better.'))
            rate = max(wifi.get('rx') or 0, wifi.get('tx') or 0)
            if rate and rate < 100:
                find(WARN, P('The link speed to the router is only {rate:g} Mbit/s', rate=rate),
                     P('This is a ceiling for everything you download over Wi-Fi. Causes: weak signal, 2.4 GHz or an old standard.'))
            if wifi.get('band') == '2.4' and drv and drv.get('band5'):
                find(WARN, P('Connected on the 2.4 GHz band'),
                     P('Your adapter can do 5 GHz — it is usually several times faster there and has less interference from neighbours. '
                     'If the router offers a 5 GHz network, connect to it (its name often contains “5G”).'))
        elif via_wifi:
            chain['link'] = {'status': WARN, 'kind': 'wifi', 'value': P('no data')}
        else:
            speed = prim.get('speed') or ''
            st = OK
            if 0 < (prim.get('speed_mbps') or 0) <= 100:
                st = WARN
                find(WARN, P('The cable runs at {speed}', speed=speed),
                     P('A cable normally gives 1 Gbit/s. 100 Mbit/s is a sign of a bad or old cable or port.'))
            chain['link'] = {'status': st, 'kind': 'cable', 'value': speed}

        # 3. Роутер
        self._step(P('Checking the link to the router'), 15)
        gw = prim['gateway']
        chain['router'], found, p_gw = check_router(prim)
        F += found
        gw_mac = net.arp(gw)
        facts.update(gateway=gw, gateway_mac=gw_mac, ping_router=p_gw)

        # 4. Интернет
        self._step(P('Checking the internet'), 30)
        with cf.ThreadPoolExecutor(2) as ex:
            p1 = ex.submit(net.ping_series, '1.1.1.1', 10, 0.15)
            p2 = ex.submit(net.ping_series, '77.88.8.8', 10, 0.15)
            p_inet = [p1.result(), p2.result()]
        facts['ping_internet'] = p_inet
        alive = [p for p in p_inet if p['avg'] is not None]
        # трассировка идёт в фоне, пока проверяются DNS, сайты и эфир
        tr_ip = min(alive, key=lambda p: p['avg'])['ip'] if alive else '1.1.1.1'
        live = self.mtr.live(tr_ip) if self.mtr else None
        tr_pool = cf.ThreadPoolExecutor(1)
        tr_job = tr_pool.submit(lambda: live or mtr.measure(tr_ip, 15 if alive else 3))
        tr_pool.shutdown(wait=False)
        inet_loss = None
        tcp = None
        if not alive:
            # ping (ICMP) могут резать роутер или провайдер — проверяем TCP-подключением к порту 443
            tcp = net.tcp_series('1.1.1.1', 443, 5, 0.15)
            if tcp['avg'] is None:
                tcp = net.tcp_series('ya.ru', 443, 5, 0.15)
            facts['tcp_internet'] = tcp
        if not alive and tcp and tcp['avg'] is not None:
            chain['internet'] = {'status': WARN if tcp['loss'] else OK, 'value': P('{avg:g} ms (TCP)', avg=tcp['avg'])}
            find('info', P('Ping does not get through, but the internet works'),
                 P('Nobody answers ping (ICMP), but ordinary connections to servers work in {avg:g} ms. So ping is cut by the router, an antivirus or the provider — it does not affect how the internet works. The outage log checks the connection over TCP in this case.', avg=tcp['avg']))
        elif not alive:
            chain['internet'] = {'status': BAD, 'value': P('no answer')}
        else:
            best = min(alive, key=lambda p: p['avg'])
            loss = min(p['loss'] for p in p_inet)
            st = BAD if loss >= 10 else WARN if loss > 0 or best['avg'] > 80 else OK
            loss_s = P(', loss {loss}%', loss=loss) if loss else ''
            chain['internet'] = {'status': st, 'value': P('{avg:g} ms{loss_s}', avg=best['avg'], loss_s=loss_s)}
            if loss:
                where = P('at the provider') if p_gw['loss'] == 0 else P('on the way')
                find(BAD if loss >= 10 else WARN, P('Loss on the internet {loss}%', loss=loss),
                     P('Everything reaches the router, but packets are lost further on — the problem is {where}. If it repeats, switch on “Outages” — the log will be useful when you call the provider.', where=where))
                inet_loss = F[-1]
            if best['avg'] > 80:
                find(WARN, P('High latency: {avg:g} ms', avg=best['avg']),
                     P('For games and video calls up to 40 ms is good. Run a speed test — it will show whether the channel is clogged.'))

        # 5. DNS и сайты
        self._step(P('Comparing DNS servers'), 45)
        chain['dns'], found, facts['dns'] = check_dns(prim)
        F += found

        self._step(P('Opening popular sites'), 55)
        chain['sites'], found, facts['sites'] = check_sites()
        F += found

        self._step(P('Checking DNS for tampering'), 58)
        hj = net.dns_hijack(prim.get('dns') or [])
        facts['dns_hijack'] = hj
        if hj['public'] and hj['public']['fake']:
            find(BAD, P('DNS requests are intercepted on the way'),
                 P('Even a request sent directly to Cloudflare (1.1.1.1) for a non-existent name got the address {ips} — so somebody on the way (the router or the provider) answers in place of the real DNS. That allows any site to be substituted. Check the DNS settings in the router; if they are clean, it is the provider.', ips=hj['public']['ips'][0]),
                 howto='dns_hijack')
        elif hj['system'] and hj['system']['fake']:
            find(WARN, P('Your DNS makes up addresses for non-existent sites'),
                 P('For an invented name the DNS {server} answered with the address {ips} instead of “no such name”. This is how providers usually show ads on a typo, but it also allows sites to be substituted. It is safer to switch to another DNS.', server=hj['system']['server'], ips=hj['system']['ips'][0]), ['dns', 'flushdns'], 'dns', arg={'dns': '1.1.1.1'})

        self._step(P('Finding out the provider'), 62)
        facts['external'] = net.external_ip()
        self._step(P('Asking the router over UPnP'), 64)
        try:
            up = net.upnp(prim['ip'])
        except Exception as e:  # noqa: BLE001
            up = {'found': False, 'error': str(e)}
        facts['upnp'] = up

        # 6. Wi-Fi вокруг и ваш роутер
        nets = []
        if wifi:
            self._step(P('Listening to the Wi-Fi air'), 68)
            try:
                nets = wlan.scan(fresh=True)
            except OSError as e:
                facts['scan_error'] = str(e)
        mine_nets, twins = split_twins(nets, own_networks(nets, gw_mac, wifi), wifi, gw_mac)
        facts['router_wifi'] = mine_nets
        facts['twins'] = twins
        for t in twins:
            weak = t['security'] in WEAK
            danger = P(' — if you connect to it, you hand all your traffic to a stranger') if weak else ''
            find(BAD if weak else WARN, P('Twin of the network “{ssid}”: {security} instead of {expected}', ssid=t['ssid'], security=wlan.sec_name(t['security']), expected=wlan.sec_name(t['expected'])),
                 P('There is an access point nearby with the same name as your network but different security ({bssid}, channel {channel}, signal {rssi} dBm). This is what a fake network that intercepts devices looks like{danger}. If it is not your second router or a repeater, do not connect to it and delete the saved open network on your phones. The most reliable fix is to give your network a unique name.', bssid=t['bssid'], channel=t['channel'], rssi=t['rssi'], danger=danger), howto='twin', arg={'ssid': t['ssid']})
        facts['channels'] = channel_report(nets, mine_nets)
        facts['neighbors'] = len(nets) - len(mine_nets)
        for m in mine_nets:
            label = P('“{network}” ({band} GHz)', network=m['ssid'] or P('hidden network'), band=m['band'])
            if m['security'] in ('open', 'WEP', 'WPA'):
                find(BAD, P('The network {label} is almost unprotected: {security}', label=label, security=wlan.sec_name(m["security"])),
                     P('Anyone can connect and watch the traffic. Switch on WPA2 or WPA3 in the router settings.'),
                     howto='security', arg={'ssid': m['ssid'], 'band': m['band']})
            elif m['tkip'] or m['security'] == 'WPA/WPA2':
                find(WARN, P('The network {label} still allows the old TKIP encryption', label=label),
                     P('A device that picks TKIP is protected more weakly and will not go faster than 54 Mbit/s. '
                     'In the router Wi-Fi settings choose “AES” (or “WPA2-PSK AES”) instead of “TKIP/AES” or “Auto”.'),
                     howto='tkip', arg={'ssid': m['ssid'], 'band': m['band']})
            if m['wps']:
                find(WARN, P('WPS is on for the network {label}', label=label),
                     P('The WPS quick-connect button is a known hole: the PIN can be guessed within hours. Switch WPS off in the router settings.'),
                     howto='wps')
        for ch in facts['channels']:
            best = ch['best']
            if ch['band'] == '2.4' and best and ch['busy'] > 1.0 and best['channel'] != ch['channel'] \
                    and best['busy'] < ch['busy'] / 2:
                find(WARN, P('Channel {channel} (2.4 GHz) is busy with neighbours', channel=ch['channel']),
                     P('Channel {channel} is freer. Change it in the router Wi-Fi settings — less interference and fewer drops.', channel=best['channel']),
                     howto='channel', arg={'channel': best['channel'], 'band': ch['band']})
            if ch['band'] == '2.4' and ch['width'] >= 40 and ch['neighbors'] >= 4:
                find(WARN, P('Channel width is 40 MHz in 2.4 GHz'),
                     P('With neighbours a wide channel picks up more interference. Set 20 MHz — in practice it is often faster.'), howto='width')
        if mine_nets and not any(m['band'] == '5' for m in mine_nets) and drv and drv.get('band5'):
            find(WARN if len(nets) > 6 else 'info', P('The router does not broadcast 5 GHz Wi-Fi'),
                 P('If the router is dual-band, switch on 5 GHz in its settings. If not, a new one is worth considering for speed.'), howto='band5')

        # 7. Роутер снаружи: открытые службы
        self._step(P('Checking the router for open doors'), 78)
        gw_ports = net.ports_scan(gw, [21, 22, 23, 80, 443, 1900, 8080, 8443, 7547])
        facts['router_ports'] = gw_ports
        p = {x['port'] for x in gw_ports}
        if 23 in p:
            find(WARN, P('Telnet is open on the router'),
                 P('An old way of managing without encryption: routers are often hacked through it. '
                 'Switch Telnet off in the router settings and change the administrator password if it is the default one.'), howto='telnet')
        if 21 in p:
            find('info', P('FTP is running on the router'), P('If you do not share files from a USB drive through the router, switch it off.'), howto='ftp')
        if 7547 in p:
            find('info', P('The provider remote-management port is open (TR-069)'), P('This is usually a provider setting.'))
        if (80 in p or 8080 in p) and not ({443, 8443} & p):
            find('info', P('The router settings open without encryption (http)'),
                 P('The administrator password travels over the network in plain text — any device on your network could see it '
                 '(an infected one, for example). If the router has “HTTPS for the web interface”, switch it on. And set your own '
                 'administrator password instead of the default one from the sticker.'), howto='admin_http')

        # 7а. Подмена роутера (ARP): MAC роутера сменился или тот же MAC у других адресов
        self._step(P('Checking whether the router has been replaced'), 80)
        table = net.arp_table()
        facts['arp'] = len(table)
        twins_ip = net.arp_suspects(gw, gw_mac, table)
        known = self.settings.setdefault('security', {}).setdefault('gw_mac', {}) if self.settings is not None else {}
        old = known.get(gw)
        if twins_ip:
            find(BAD, P('A sign of router spoofing (ARP)'),
                 P('The router MAC address {gw_mac} also belongs to other addresses on the network: {twins_ip}. This happens when a foreign device pretends to be the router to pass all the traffic through itself. If it is not a repeater or a second router in bridge mode, disconnect unfamiliar devices (the “Devices” page) and restart the router.', gw_mac=gw_mac, twins_ip=', '.join(twins_ip[:3])),
                 howto='arp')
        elif old and gw_mac and old != gw_mac and not same_device(old, gw_mac):
            find(WARN, P('The router MAC address changed'),
                 P('The router {gw} used to answer with MAC {old}, now it is {gw_mac}. If you replaced the router or the provider installed a new one, everything is fine and the program will remember the new one. If not, this is what a router replaced by a foreign device looks like.', gw=gw, old=old, gw_mac=gw_mac),
                 howto='arp')
        if gw_mac and self.settings is not None and not twins_ip:
            known[gw] = gw_mac
            if self.save_settings:
                self.save_settings()

        # 7б. UPnP и тип адреса (белый, серый от провайдера, двойной NAT)
        up = facts.get('upnp') or {}
        if up.get('found'):
            maps = up.get('mappings') or []
            facts['router_upnp'] = True
            risky = [m for m in maps if m['port'] in RISKY_PORTS]
            if risky:
                ports_s = ', '.join(f"{m['ext']} → {m['client']}" for m in risky[:3])
                svc = ', '.join(sorted({T(RISKY_PORTS[m['port']]) for m in risky}))
                find(WARN, P('The router forwarded risky ports to the internet: {ports_s}', ports_s=ports_s),
                     P('Through UPnP a program on a device opened access from the internet to the service {svc}. Such services are a frequent target of attacks. If you did not set up remote access on purpose, switch this feature off in the program on the device or switch UPnP off in the router. The list of all forwarded ports is on the “Devices” page.', svc=svc), howto='upnp')
            elif maps:
                find('info', P('The router keeps {maps} ports open at the request of programs (UPnP)', maps=len(maps)),
                     P('Games, torrents and messengers ask the router to open a port on their own — that is normal. If among the programs '
                     '(the list is on the “Devices” page) there are unfamiliar ones, scan that device with an antivirus.'))

        # 8. Устройства в сети
        if with_devices:
            self._step(P('Looking for devices on the network'), 85)
            hosts, _ = net.scan_hosts(prim['ip'], prim['prefix'] or 24)
            with cf.ThreadPoolExecutor(16) as ex:
                devs = list(ex.map(lambda kv: net.describe_host(*kv), hosts.items()))
            facts['devices'] = devs
            for d in devs:
                ports = {x['port'] for x in d['ports']}
                who = d['hostname'] or d['ip']
                if 5555 in ports:
                    find(WARN, P('{who}: Android debugging over the network is open', who=who),
                         P('Through port 5555 anyone on your network can control this device (often a TV box). '
                         'Switch off “Network debugging” / “ADB” in the developer settings of the device.'), howto='adb', arg={'device': who})
                if 23 in ports and d['ip'] != gw:
                    find(WARN, P('{who}: Telnet is open', who=who), P('An insecure way to log in without encryption. Switch it off if you do not use it.'),
                         howto='dev_telnet', arg={'device': who})
                if 3389 in ports and d['ip'] != prim['ip']:
                    find('info', P('{who}: remote desktop is on', who=who), P('If you do not use it, switch it off.'), howto='rdp', arg={'device': who})
                if d['ip'] in (gw, prim['ip']):
                    continue
                if 5900 in ports:
                    find(WARN, P('{who}: VNC is open (remote screen control)', who=who),
                         P('VNC gives full control of the computer, and its password is often short or empty. '
                         'If you do not use it, switch the remote access program off on this device.'),
                         howto='vnc', arg={'device': who})
                if 21 in ports:
                    find('info', P('{who}: FTP is running', who=who),
                         P('Files and the password travel over FTP unencrypted. Unless this is your network drive that you '
                         'share on purpose, switch FTP off in the device settings.'), howto='dev_ftp', arg={'device': who})
                if 554 in ports:
                    find('info', P('{who}: the camera serves video over the network (RTSP)', who=who),
                         P('The camera stream is available to anyone on the home network. Make sure the camera has its own password, not the factory one, '
                         'and that it is not forwarded to the internet.'), howto='camera', arg={'device': who})

        self._step(P('Looking at the hop-by-hop trace'), 97)
        try:
            tg = tr_job.result(timeout=40)
            hop_finding = check_trace(tg)
            facts['trace'] = {'target': tg.host, 'hops': tg.hop_list()[0]}
            if hop_finding:
                if inet_loss in F and hop_finding['level'] != 'info':
                    F.remove(inet_loss)  # находка по хопам точнее общей «потери в интернете»
                F.append(hop_finding)
        except Exception as e:  # noqa: BLE001
            facts['trace_error'] = str(e)

        # тип адреса: по адресу WAN из UPnP, а без него — по второму хопу трассы
        hop_ips = []
        for h in (facts.get('trace') or {}).get('hops') or []:
            while len(hop_ips) < h['ttl'] - 1:
                hop_ips.append(None)
            hop_ips.append(h['ip'])
        nat = net.nat_info(up.get('wan_ip'), (facts.get('external') or {}).get('ip'), hop_ips)
        facts['nat'] = nat
        if nat['kind'] == 'double':
            where = nat.get('wan') or nat.get('hop')
            find(WARN, P('Double NAT: there is another router in front of your router'),
                 P('Your router gets the address {where} from the home network — so there is another router in front of it (often the provider modem in router mode). The internet works, but port forwarding, UPnP, online games and video calls may misbehave, and latency is a little higher. Put the modem into bridge mode or connect the computers to one router.', where=where), howto='double_nat')
        elif nat['kind'] in ('cgnat', 'gray'):
            gray_where = P('The router gets the address {wan}', wan=nat['wan']) if nat.get('wan') else P('Right behind the router is the node {hop}', hop=nat.get('hop'))
            find('info', P('Grey address: the provider gives one external address to many customers'),
                 P('{gray_where}, and from outside you appear under a shared provider address (CGNAT). Sites and video work, but you cannot reach your home from the internet (cameras, NAS, remote desktop, torrent seeding). If you need that, order a “white” (static or public) IP address from the provider.', gray_where=gray_where))

        self._step(P('Done'), 100)
        return self._finish(chain, F, facts)

    def _finish(self, chain, findings, facts):
        order = {BAD: 0, WARN: 1, 'info': 2, OK: 3}
        findings.sort(key=lambda f: order.get(f['level'], 9))
        worst = min([order.get(c['status'], 3) for c in chain.values()] +
                    [order.get(f['level'], 3) for f in findings], default=3)
        if not findings or all(f['level'] == 'info' for f in findings):
            findings.insert(0, {'level': OK, 'title': P('All good'),
                                'text': P('No serious problems were found. You can test the speed separately.')})
        return {'time': time.time(), 'chain': chain, 'findings': findings, 'facts': facts,
                'verdict': {0: BAD, 1: WARN}.get(worst, OK)}
