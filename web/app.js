'use strict';
const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const LOCALE = LANG === 'ru' ? 'ru-RU' : 'en-GB';  // day-month order and a 24-hour clock
// Labels that the server sends in English (device types, port and service names) are translated here, on display.
const tl = s => s ? __(s) : s;
// Wi-Fi security arrives as a code: 'open' means a network without a password; the other names are the same in every language.
const secName = s => s === 'open' ? __('No password') : s;
const fmt = (v, d = 1) => v == null ? '—' : (Math.round(v * 10 ** d) / 10 ** d).toLocaleString(LOCALE);
const time = t => new Date(t * 1000).toLocaleTimeString(LOCALE, { hour: '2-digit', minute: '2-digit' });
const dateTime = t => new Date(t * 1000).toLocaleString(LOCALE, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
const sleep = ms => new Promise(r => setTimeout(r, ms));
// The program was called "wifi-check" at first: keep the saved spots and the chosen trace target.
for (const k of ['spots', 'mtr']) {
  try { const o = localStorage.getItem('wifi-check-' + k); if (o != null && localStorage.getItem('airsweep-' + k) == null) localStorage.setItem('airsweep-' + k, o); } catch (e) { /* storage may be blocked */ }
}

async function api(path, body) {
  const opt = body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
  const r = await fetch(path, opt);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || `error ${r.status}`);
  return data;
}
function toast(text) {
  const t = document.createElement('div');
  t.className = 'toast'; t.textContent = text; t.setAttribute('role', 'status');
  document.body.append(t);
  setTimeout(() => t.remove(), 3200);
}
function confirmBox(text, yes = __('Yes'), opt = {}) {
  const d = $('#confirm-dialog');
  $('#confirm-title').hidden = !opt.title; $('#confirm-title').textContent = opt.title || '';
  $('#confirm-text').textContent = text; $('#confirm-yes').textContent = yes;
  $('#confirm-yes').className = 'btn ' + (opt.danger ? 'danger' : 'primary');
  $('#confirm-extra').innerHTML = opt.extra || '';
  d.returnValue = '';
  d.showModal();
  return new Promise(res => d.addEventListener('close', () => res(d.returnValue === 'yes'), { once: true }));
}
const rssiStatus = r => r == null ? 'off' : r >= -67 ? 'ok' : r >= -75 ? 'warn' : 'bad';
const rssiWord = r => r == null ? '—' : r >= -55 ? __('excellent') : r >= -67 ? __('good') : r >= -75 ? __('weak') : __('very weak');
const bar = (pct, st) => `<span class="bar"><i class="bg-${st}" style="width:${Math.max(4, Math.min(100, pct))}%"></i></span>`;

// ---------- графики ----------
// SVG графика рисуется под ширину контейнера (иначе при масштабировании ужимается текст). draw() запоминает,
// как нарисовать график, и он перерисовывается, если ширина контейнера изменилась (окно, переход на страницу).
const charts = new Set();
let resizeTimer = null;
const chartObserver = new ResizeObserver(() => { clearTimeout(resizeTimer); resizeTimer = setTimeout(redrawCharts, 120); });
function draw(el, fn) {
  if (!charts.has(el)) { charts.add(el); chartObserver.observe(el); }
  el._draw = fn;
  el._w = el.clientWidth;
  el.innerHTML = fn();
}
function redrawCharts() {
  for (const el of charts) if (el.offsetParent && el.clientWidth !== el._w) draw(el, el._draw);
}

// ---------- навигация ----------
const pages = {};
let curPage = 'home';

// ---------- theme ----------
// The theme is chosen before the first paint (see index.html); here only the switch.
function applyTheme(t, save = true) {
  document.documentElement.dataset.theme = t;
  if (save) { try { localStorage.setItem('airsweep-theme', t); } catch (e) { /* storage may be blocked */ } }
  $('#theme-label').textContent = t === 'dark' ? __('Light theme') : __('Dark theme');
  for (const el of charts) el._w = -1;  // series colours come from CSS, so redraw everything
  redrawCharts();
  pages[curPage]?.();
}
// ---------- language ----------
// The language is chosen on the server (it also decides the language of notifications and reports); the page reloads to apply it.
$$('#lang-sw button').forEach(b => {
  b.setAttribute('aria-pressed', String(b.dataset.lang === LANG));
  b.addEventListener('click', async () => {
    if (b.dataset.lang === LANG) return;
    try { await api('/api/lang', { lang: b.dataset.lang }); } catch (e) { toast(e.message); return; }
    location.reload();
  });
});
$('#theme-toggle').addEventListener('click', () => applyTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark'));
$('#theme-label').textContent = document.documentElement.dataset.theme === 'dark' ? __('Light theme') : __('Dark theme');

function go(name) {
  curPage = name;
  $$('.page').forEach(p => { p.hidden = p.id !== 'page-' + name; });
  $$('.nav').forEach(b => { if (b.dataset.page === name) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current'); });
  location.hash = name;
  redrawCharts();
  pages[name]?.();
}
$$('.nav').forEach(b => b.addEventListener('click', () => go(b.dataset.page)));

// ---------- сводка ----------
const ICONS = {
  pc: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="4" width="18" height="12" rx="1.5"/><path d="M8 20h8M12 16v4"/></svg>',
  router: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><rect x="3" y="13" width="18" height="7" rx="1.5"/><path d="M7 13 5.5 7M17 13l1.5-6M7 16.5h.01M10.5 16.5h.01"/></svg>',
  internet: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c2.8 3 2.8 15 0 18M12 3c-2.8 3-2.8 15 0 18"/></svg>',
  dns: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M4 7h16M4 12h10M4 17h7"/><circle cx="17.5" cy="16.5" r="2.5"/><path d="m19.5 18.5 2 2"/></svg>',
  sites: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="4" width="18" height="16" rx="1.5"/><path d="M3 9h18M6.5 6.5h.01M9 6.5h.01"/></svg>',
};
let lastReport = null, linkKind = null;

function renderTrace(chain = {}, running = false) {
  const nodes = [['pc', __('Computer')], ['router', __('Router')], ['internet', __('Internet')], ['dns', 'DNS'], ['sites', __('Sites')]];
  const link = chain.link || {};
  const linkName = (link.kind || linkKind) === 'cable' ? __('Cable') : (link.kind || linkKind) === 'wifi' ? 'Wi-Fi' : __('Link');
  let h = '';
  nodes.forEach(([id, title], i) => {
    const c = chain[id] || {};
    if (i > 0) {
      const seg = i === 1 ? link : c;
      const label = i === 1 ? `${linkName}${link.value ? ', ' + link.value : ''}` : '';
      h += `<div class="seg ${i === 1 ? 'link' : ''}" data-s="${seg.status || ''}"><i></i>${label ? `<em>${esc(label)}</em>` : ''}</div>`;
    }
    h += `<div class="node" data-s="${c.status || ''}"><div class="ring">${ICONS[id]}</div><b>${title}</b><span>${esc(c.value || '')}</span></div>`;
  });
  const t = $('#trace');
  t.innerHTML = h;
  t.classList.toggle('running', running);
}

const LEVEL_WORD = { bad: __('There are problems'), warn: __('Works, but with remarks'), ok: __('All good') };

// ---------- «Исправить» и «Как исправить» у замечаний ----------
const SHIELD = `<svg class="shield" viewBox="0 0 14 16" aria-label="${esc(__('administrator rights needed'))}"><path fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" d="M7 1.2 1.8 3v4.6c0 3.3 2.2 6 5.2 7.2 3-1.2 5.2-3.9 5.2-7.2V3Z"/></svg>`;
const adapterName = () => lastReport?.facts?.adapter?.name || __('network');
// what — что будет сделано; admin — спросит ли Windows разрешение (UAC); undo — можно ли отменить;
// wait — сколько секунд дать сети прийти в себя перед повторной проверкой, tries — сколько раз проверить.
const FIXES = {
  flushdns: {
    btn: __('flush the DNS cache'), title: __('Flush the DNS cache'), admin: false, wait: 1, tries: 1,
    what: () => __('Windows will forget the remembered site addresses and ask the DNS server for them again the next time you open a site.'),
    undo: __('Nothing to undo: the cache fills up again by itself in a couple of minutes.'),
  },
  renew: {
    btn: __('renew the address'), title: __('Renew the IP address'), admin: true, wait: 3, tries: 4,
    what: () => __('Adapter “{adapterName}” will release its current IP address and ask the router for a new one. The connection will drop for a few seconds.', {adapterName: adapterName()}),
    undo: __('No need to undo: no settings change, it is like reconnecting.'),
  },
  restart: {
    btn: __('restart the adapter'), title: __('Restart the network adapter'), admin: true, wait: 8, tries: 4,
    what: () => __('Adapter “{adapterName}” will switch off and on again — like unplugging and replugging a cable. The internet will drop for 5–20 seconds, downloads and calls will break.', {adapterName: adapterName()}),
    undo: __('No need to undo: the adapter settings do not change.'),
  },
  dns: {
    btn: __('change DNS'), title: __('Change the DNS server'), admin: true, wait: 1, tries: 1,
    what: () => __('Adapter “{adapterName}” will look up site addresses on the chosen server, and the DNS cache will be flushed.', {adapterName: adapterName()}),
    undo: __('Yes: choose “As given by the router” — here or on the “Repair” page → “Change DNS”.'),
  },
  reset: {
    btn: __('network reset'), title: __('Reset the Windows network settings'), admin: true, danger: true, tries: 0,
    what: () => __('Windows will put its network settings (Winsock and TCP/IP) back to defaults. A last resort if nothing else helped. The computer must be restarted afterwards.'),
    undo: __('No. VPN, manual IP addresses and DNS will have to be set up again.'),
  },
};

const ROUTER_STEP = __('Open the router settings with the button below. The login and password are usually on a sticker under the router.');
const HOWTO = {
  security: {
    title: __('Switch on Wi-Fi protection'), router: true, steps: a => [ROUTER_STEP,
      __('Section “Wireless” (Wi-Fi) → “Security”{band}.', {band: a.band ? __(' for the {band} GHz network', {band: a.band}) : ''}),
      __('Security type — “WPA2-PSK” with “AES” encryption, or “WPA2/WPA3” if available.'),
      __('Set a password of at least 12 characters — not a name or a birthday.'),
      __('Save. Devices will have to reconnect with the new password — the “My networks” page has a QR code for phones.')],
  },
  tkip: {
    title: __('Remove TKIP encryption'), router: true, steps: a => [ROUTER_STEP,
      __('Section “Wireless” (Wi-Fi) → “Security”{band}.', {band: a.band ? __(' for the {band} GHz network', {band: a.band}) : ''}),
      __('Security type — “WPA2-PSK” (or “WPA2/WPA3”), encryption — “AES” (CCMP), not “TKIP”, “TKIP/AES” or “Auto”.'),
      __('Save. The password stays the same, devices will reconnect by themselves in a few seconds.'),
      __('If a very old device stops connecting, it only supports TKIP. It is better to replace it or put it on the guest network.')],
  },
  wps: {
    title: __('Switch WPS off'), router: true, steps: () => [ROUTER_STEP,
      __('Find “WPS” — a separate menu item or inside “Wireless” / “Advanced”.'),
      __('Switch WPS off. If there is a separate “WPS PIN”, switch that off too.'),
      __('Save. Connecting with a password works as before.')],
  },
  telnet: {
    title: __('Switch Telnet off on the router'), router: true, steps: () => [ROUTER_STEP,
      __('Section “System” / “Administration” / “Remote management”.'),
      __('Switch Telnet off. Switch “Management from the internet” off as well if you do not use it.'),
      __('If the administrator password is the default one (admin or from the sticker), change it there too.'),
      __('Save. If there is no Telnet item, the provider firmware turned it on: update the firmware or ask the provider.')],
  },
  channel: {
    title: a => __('Change the Wi-Fi channel to {channel}', {channel: a.channel}), router: true, steps: a => [ROUTER_STEP,
      __('Section “Wireless” → “Basic settings” (Wireless → Basic) for 2.4 GHz.'),
      __('Channel — {channel} instead of the current one or “Auto”.', {channel: a.channel}),
      __('Save. Wi-Fi will drop for a few seconds, devices will reconnect by themselves.'),
      __('In a day or two look at “Wi-Fi nearby” — neighbours change channels too.')],
  },
  width: {
    title: __('Set the channel width to 20 MHz'), router: true, steps: () => [ROUTER_STEP,
      __('Section “Wireless” → “Basic settings” or “Advanced” for 2.4 GHz.'),
      __('Channel width (Bandwidth) — “20 MHz” instead of “40 MHz” or “20/40 Auto”.'),
      __('Save. Do not touch the 5 GHz width.')],
  },
  band5: {
    title: __('Switch on 5 GHz Wi-Fi'), router: true, steps: () => [ROUTER_STEP,
      __('Find “Wireless 5GHz”. If there is no such section, the router is single-band and there is nothing to switch on.'),
      __('Switch the 5 GHz network on. You can keep the same name (devices pick the band themselves) or add “-5G” to choose by hand.'),
      __('Security — WPA2-PSK AES, password — the same as on the main network.'),
      __('Save and reconnect the laptop and phones.')],
  },
  ftp: {
    title: __('Switch FTP off on the router'), router: true, steps: () => [ROUTER_STEP,
      __('Section “USB applications” / “Sharing” / “File server” (USB, Storage sharing).'),
      __('Switch the FTP server off. If you use a USB drive in the router, keep access from the home network but switch off access from the internet.'),
      __('Save.')],
  },
  adb: {
    title: __('Switch off Android debugging over the network'), device: true, steps: () => [
      __('On the device open “Settings” → “Developer options” (sometimes inside “System” or “About”).'),
      __('Switch off “Network debugging” / “ADB over Wi-Fi” / “USB debugging”. You can switch off developer mode entirely.'),
      __('If there is no “Developer options” item and the remark remains, the box firmware is set up that way: an update or a factory reset will help.'),
      __('Press “Check everything” again — the remark should disappear.')],
  },
  dev_telnet: {
    title: __('Switch Telnet off on the device'), device: true, steps: () => [
      __('Open the settings of this device — in its app or on its web page (the address is on the “Devices” page).'),
      __('Find Telnet (usually under “System”, “Service” or “Developer options”) and switch it off.'),
      __('If it cannot be switched off, update the firmware and set a strong login password.')],
  },
  rdp: {
    title: __('Switch remote desktop off'), device: true, steps: () => [
      __('On that computer open “Settings” → “System” → “Remote Desktop”.'),
      __('Switch off “Enable Remote Desktop”.'),
      __('If you use it, leave it on but set a strong password on the user account.')],
  },
  dns_hijack: {
    title: __('Find who is tampering with DNS'), router: true, steps: () => [ROUTER_STEP,
      __('Section “Internet” / “WAN” / “DNS”: it should hold the provider addresses (“automatic”) or well-known ones — 77.88.8.8, 1.1.1.1, 8.8.8.8.'),
      __('If there are unfamiliar addresses that you did not set, the router may be hacked: reset it to factory settings, update the firmware and change the administrator password.'),
      __('If the router is clean, the provider is doing the tampering. Encrypted DNS helps: in the browser “Settings” → “Security” → “Secure DNS” (DNS over HTTPS).')],
  },
  twin: {
    title: a => __('Twin of the network “{ssid}”', {ssid: a.ssid || ''}), device: true, steps: () => [
      __('Do not connect to a network with this name if your phone or laptop shows it without a lock or asks for the password again.'),
      __('On phones and laptops delete saved open networks with the same name — otherwise they will connect to the twin by themselves.'),
      __('Rename your own network in the router settings to something unusual (not the provider name and not the router model) and set WPA2-PSK AES security.'),
      __('If the twin keeps appearing and you have no repeater nearby, it is a reason to tell your neighbours or the building management.')],
  },
  admin_http: {
    title: __('Protect access to the router settings'), router: true, steps: () => [ROUTER_STEP,
      __('Section “System” / “Administration” (Administration, Management).'),
      __('If there is “HTTPS” for the web interface, switch it on and open the router through https://.'),
      __('Change the administrator password to your own (not admin and not the sticker one).'),
      __('Switch “Management from the internet” (Remote management) off if you do not use it.')],
  },
  arp: {
    title: __('Check for router spoofing'), steps: () => [
      __('Open the “Devices” page and find every device you do not know. Especially ones from the same manufacturer as the router.'),
      __('If you have a repeater (a Wi-Fi extender) or a second router, the spoofing may be false: they sometimes answer for the main router.'),
      __('If there are no such devices, restart the router and change the Wi-Fi password and the router administrator password. Foreign devices will not connect after that.'),
      __('Press “Check everything” again.')],
  },
  upnp: {
    title: __('Close the forwarded ports'), router: true, steps: () => [
      __('The list of forwarded ports and the devices they are open for is on the “Devices” page, at the bottom (“Forwarded ports”).'),
      __('On a device from the list find the program that opened the port (the description of the mapping gives a hint) and switch remote access off in it.'),
      ROUTER_STEP,
      __('If you did not open ports yourself, switch UPnP off in the router (section “Advanced” / “NAT” / “UPnP”). Games and torrents will keep working, but sometimes worse.')],
  },
  double_nat: {
    title: __('Remove double NAT'), router: true, steps: () => [
      __('Usually there is a modem or a provider router in front of yours (an optical terminal, an ADSL modem). Its settings are at the address shown as the second hop in the trace.'),
      __('Put the provider modem into bridge mode — then your router will bring the internet up. If you do not know how, ask the provider by phone.'),
      __('Or the other way round: switch off routing in your own router (“Access Point” mode) and share Wi-Fi through it, and let the modem hand out the addresses.'),
      __('After switching press “Check everything”.')],
  },
  vnc: {
    title: __('Close VNC'), device: true, steps: () => [
      __('On this computer find the remote access program (TightVNC, RealVNC, UltraVNC and similar) — in the tray or in the program list.'),
      __('If you do not use it, uninstall it via “Settings” → “Apps”.'),
      __('If you need it, set a long password and allow connections only from the home network.')],
  },
  dev_ftp: {
    title: __('Switch FTP off on the device'), device: true, steps: () => [
      __('Open the device web page (the address is on the “Devices” page) or its app.'),
      __('Find “FTP” in the file sharing section and switch it off. For a home network shared folders (SMB) or DLNA are enough.')],
  },
  camera: {
    title: __('Protect the camera'), device: true, steps: () => [
      __('Open the camera app or web page and change the factory password to your own.'),
      __('Update the camera firmware.'),
      __('Make sure the camera is not forwarded to the internet: the “Devices” → “Forwarded ports” list must not contain its address if you watch it through the manufacturer cloud.')],
  },
};

function findActions(f) {
  const b = [];
  (f.fix || []).forEach((a, i) => {
    const d = FIXES[a];
    if (!d) return;
    b.push(`<button class="btn${i ? ' link' : ''}${d.danger ? ' danger' : ''}" data-act="${a}"${f.busy ? ' disabled' : ''}>${i ? 'or ' + d.btn : __('Fix it')}${d.admin ? SHIELD : ''}</button>`);
  });
  if (f.howto && HOWTO[f.howto]) b.push(`<button class="btn" data-act="howto">${__('How to fix')}</button>`);
  return b.length ? `<div class="acts">${b.join('')}</div>` : '';
}

function showHowto(f) {
  const h = HOWTO[f.howto], a = f.arg || {}, gw = lastReport?.facts?.gateway;
  $('#howto-title').textContent = typeof h.title === 'function' ? h.title(a) : h.title;
  $('#howto-where').textContent = h.device
    ? __('Done on the device itself{device} — the program cannot change this.', {device: a.device ? ` “${a.device}”` : ''})
    : __('Done in the router settings{gw} — the program does not log in there by itself. Section names differ a little between routers.', {gw: gw ? __(' (http://{gw}/)', {gw: gw}) : ''});
  $('#howto-steps').innerHTML = h.steps(a).map(s => `<li>${esc(s)}</li>`).join('');
  $('#howto-router').hidden = !h.router;
  const d = $('#howto-dialog');
  d.returnValue = '';
  d.showModal();
  d.addEventListener('close', () => { if (d.returnValue === 'router') openRouter(); }, { once: true });
}

function reverdict(r) {
  const order = { bad: 0, warn: 1, info: 2, ok: 3 };
  const w = Math.min(3, ...Object.values(r.chain || {}).map(c => order[c.status] ?? 3), ...r.findings.map(f => order[f.level] ?? 3));
  r.verdict = w === 0 ? 'bad' : w === 1 ? 'warn' : 'ok';
}

async function runFindingFix(f, action) {
  const d = FIXES[action];
  const rows = [];
  if (action === 'dns') {
    const cur = lastReport?.facts?.adapter?.dns || [];
    rows.push(`<dt>${__('Server')}</dt><dd><select id="fix-dns">${$('#dns-choice').innerHTML}</select></dd>`,
      `<dt>${__('Now')}</dt><dd class="num">${esc(cur.join(', ') || __('from the router'))}</dd>`);
  }
  rows.push(`<dt>${__('Rights')}</dt><dd>${d.admin ? __('{SHIELD} Administrator rights needed — Windows will ask for permission', {SHIELD: SHIELD}) : __('Not needed')}</dd>`,
    `<dt>${__('Undo')}</dt><dd>${esc(d.undo)}</dd>`);
  const extra = `<dl class="facts-list">${rows.join('')}</dl>`;
  const asked = confirmBox(d.what(), d.danger ? __('Reset') : __('Yes, do it'), { title: d.title, extra, danger: d.danger });
  const sel = $('#fix-dns');  // confirmBox уже вставил разметку окна
  if (sel) {  // сразу предлагаем сервер, который проверка нашла самым быстрым
    const opt = f.arg?.dns && [...sel.options].find(o => o.value.split(',')[0] === f.arg.dns);
    if (opt) sel.value = opt.value;
  }
  if (!await asked) return;

  const set = (cls, text) => { f.note = { cls, text }; renderReport(lastReport); };
  const body = { action };
  if (sel) body.servers = sel.value === 'auto' ? 'auto' : sel.value.split(',');
  f.busy = true;
  set('muted', d.admin ? __('Working… Confirm the Windows prompt if it appeared.') : __('Working…'));
  let r;
  try {
    r = await api('/api/fix', body);
  } catch (e) { r = { ok: false, message: e.message }; }
  if (!r.ok || !d.tries || !f.check) { f.busy = false; set(r.ok ? 'st-ok' : 'st-bad', r.message); return; }

  set('muted', __('{message} Checking again…', {message: r.message}));
  let rc = null;
  for (let i = 0; i < d.tries; i++) {
    await sleep((i ? 5 : d.wait) * 1000);
    try { rc = await api('/api/recheck', { check: f.check }); } catch (e) { rc = null; continue; }
    if (!rc.findings.some(x => x.check === f.check)) break;
  }
  f.busy = false;
  const idx = lastReport.findings.indexOf(f);
  if (!rc) { set('st-bad', __('{message} The re-check failed — press “Check everything”.', {message: r.message})); return; }
  lastReport.chain[rc.node] = rc.chain;
  const still = rc.findings.find(x => x.check === f.check);
  if (still) {
    still.note = { cls: 'st-bad', text: __('{message} But the check found the problem again — try another way.', {message: r.message}) };
    if (idx >= 0) lastReport.findings[idx] = still;
  } else if (idx >= 0) {
    lastReport.findings[idx] = { level: 'ok', title: __('Fixed: {title}', {title: f.title}), text: r.message, note: { cls: 'st-ok', text: __('Re-check: all good.') } };
  }
  reverdict(lastReport);
  renderReport(lastReport);
}

function renderReport(r) {
  lastReport = r;
  renderTrace(r.chain);
  renderHomeDash();
  const problems = r.findings.filter(f => f.level === 'bad' || f.level === 'warn').length;
  $('#verdict-box').innerHTML = `<p class="verdict st-${r.verdict}">${LEVEL_WORD[r.verdict]}</p>
    <p class="muted small" style="margin:0 0 10px">${__('Checked at {r}{problems}', {r: time(r.time), problems: problems ? __(', remarks: {problems}', {problems: problems}) : ''})}</p>`;
  $('#findings').innerHTML = r.findings.map((f, i) => `<div class="find" data-l="${f.level}" data-i="${i}"><i></i><div><b>${esc(f.title)}</b><p>${esc(f.text)}</p>
      ${findActions(f)}${f.note ? `<p class="res ${f.note.cls}" role="status">${esc(f.note.text)}</p>` : ''}</div></div>`).join('');
  $$('#findings [data-act]').forEach(b => b.addEventListener('click', () => {
    const f = lastReport.findings[+b.closest('.find').dataset.i];
    if (b.dataset.act === 'howto') showHowto(f); else runFindingFix(f, b.dataset.act);
  }));
  $('#dot-home').className = 'dot bg-' + r.verdict;
  const f = r.facts || {};
  const e = f.external;
  $('#facts-isp').innerHTML = e ? `<dt>${__('Provider')}</dt><dd>${esc(e.isp)}</dd><dt>${__('External IP')}</dt><dd class="num">${esc(e.ip)}</dd>
      <dt>${__('City')}</dt><dd>${esc([e.city, e.country].filter(Boolean).join(', '))}</dd>` : `<dt>${__('Address')}</dt><dd class="muted">${__('could not be found out')}</dd>`;
  const NAT = { public: [__('white — reachable from outside'), 'st-ok'], cgnat: [__('grey (shared by the provider, CGNAT)'), ''],
    gray: [__('grey (shared by the provider)'), ''], double: [__('double NAT — another router in front of yours'), 'st-warn'] };
  const nat = NAT[f.nat?.kind];
  if (nat) $('#facts-isp').insertAdjacentHTML('beforeend', `<dt>${__('Address type')}</dt><dd class="${nat[1]}">${f.nat.guess ? __('looks like ') : ''}${nat[0]}${f.nat.wan && f.nat.kind !== 'public' ? `<br><small class="muted">${__('the router has {wan}', {wan: esc(f.nat.wan)})}</small>` : ''}</dd>`);
  const rw = (f.router_wifi || []).map(n => __('{ssid}: {band} GHz, channel {channel}, {width} MHz, Wi-Fi {gen}, {security}{wps}', {ssid: esc(n.ssid || __('hidden')), band: n.band, channel: n.channel, width: n.width, gen: n.gen || '?', security: esc(secName(n.security)), wps: n.wps ? ', WPS' : ''})).join('<br>');
  const ports = (f.router_ports || []).map(p => p.port).join(', ');
  $('#facts-router').innerHTML = `<dt>${__('Address')}</dt><dd class="num">${esc(f.gateway || '—')}</dd><dt>MAC</dt><dd class="num">${esc(f.gateway_mac || '—')}</dd>
      ${f.ping_router?.avg != null ? `<dt>${__('Response')}</dt><dd class="num">${__('{avg} ms, jitter {jitter} ms', {avg: fmt(f.ping_router.avg), jitter: fmt(f.ping_router.jitter)})}</dd>` : ''}
      ${rw ? `<dt>Wi-Fi</dt><dd>${rw}</dd>` : ''}${ports ? `<dt>${__('Open ports')}</dt><dd class="num">${ports}</dd>` : ''}
      <dt></dt><dd><button class="btn link" id="router-open-2" style="padding-right:0">${__('Open router settings')}</button></dd>`;
  $('#router-open-2').addEventListener('click', openRouter);
  if (f.upnp) $('#facts-router').insertAdjacentHTML('beforeend', `<dt>UPnP</dt><dd>${f.upnp.found ? __('on, forwarded ports: {mappings}', {mappings: (f.upnp.mappings || []).length}) : __('off')}</dd>`);
  if (f.devices) $('#facts-router').insertAdjacentHTML('beforeend', `<dt>${__('Devices on the network')}</dt><dd class="num">${f.devices.length}</dd>`);
}

function renderOverview(o) {
  homeOv = o;
  renderHomeDash();
  const p = o.primary, w = o.wifi;
  if (!p) {
    $('#home-title').textContent = __('Not connected');
    $('#home-sub').textContent = w ? __('There is a Wi-Fi adapter, but it is not connected. Open “My networks”.') : __('The computer is not connected to a network.');
  } else {
    linkKind = p.wifi ? 'wifi' : 'cable';
    $('#home-title').textContent = p.wifi && w?.connected ? `Wi-Fi “${w.ssid}”` : `${p.wifi ? 'Wi-Fi' : __('Cable')}, ${p.name}`;
    $('#home-sub').textContent = p.wifi && w?.connected
      ? __('Signal {signal}% ({rssi}), {band} GHz, channel {channel}, link {tx} Mbit/s', {signal: w.signal, rssi: rssiWord(w.rssi), band: w.band, channel: w.channel, tx: fmt(Math.max(w.rx || 0, w.tx || 0), 0)})
      : __('Port speed {speed}. Press “Check everything” and I will walk the whole chain up to the sites.', {speed: p.speed});
  }
  const pc = $('#facts-pc');
  pc.innerHTML = p ? `<dt>${__('Adapter')}</dt><dd>${esc(p.desc)}</dd><dt>IP</dt><dd class="num">${esc(p.ip)}/${p.prefix}</dd>
     <dt>MAC</dt><dd class="num">${esc(p.mac)}</dd><dt>DNS</dt><dd class="num">${esc((p.dns || []).join(', ') || '—')}</dd>
     <dt>${__('Address from router')}</dt><dd>${p.dhcp === 'Enabled' ? __('automatic') : __('manual')}</dd><dt>IPv6</dt><dd>${p.ipv6 ? __('yes') : __('no')}</dd>` : '<dt></dt><dd>—</dd>';
  if (w && !(p && p.wifi)) pc.insertAdjacentHTML('beforeend', `<dt>Wi-Fi</dt><dd>${esc(w.description || '')}, ${w.connected ? __('connected to “') + esc(w.ssid) + '”' : __('not connected')}</dd>`);
  if (!lastReport) {
    renderTrace({ pc: p ? { status: 'ok', value: p.ip } : { status: 'bad', value: __('no network') } });
    $('#facts-router').innerHTML = p ? `<dt>${__('Address')}</dt><dd class="num">${esc(p.gateway)}</dd>` : '';
  }
}

async function runCheck() {
  $('#run-check').disabled = true;
  $('#check-progress').hidden = false;
  renderTrace(lastReport?.chain || {}, true);
  try {
    let s = await api('/api/diagnose', { devices: $('#check-devices').checked });
    while (s.running) {
      $('#check-step').textContent = s.step + '…';
      $('#check-bar').style.width = (s.progress || 0) + '%';
      await sleep(600);
      s = await api('/api/diagnose');
    }
    if (s.error) throw new Error(s.error);
    renderReport(s.report);
  } catch (e) {
    toast(e.message);
    renderTrace(lastReport?.chain || {});
  } finally {
    $('#run-check').disabled = false;
    $('#check-progress').hidden = true;
  }
}
$('#run-check').addEventListener('click', runCheck);

// ---------- link quality radar and KPI tiles ----------
const clamp = (x, a, b) => Math.max(a, Math.min(b, x));
const qState = v => v >= 75 ? 'ok' : v >= 50 ? 'warn' : 'bad';
let homeOv = null, homeSpeed = [];

// Five axes, each 0..100. An axis without data (v = null) stays at the centre and is left out of the index.
function radarAxes() {
  const w = homeOv?.wifi, p = homeOv?.primary, f = lastReport?.facts || {}, sp = homeSpeed, last = sp[sp.length - 1];
  const axes = [];
  if (p && p.wifi && w?.connected && w.rssi != null) axes.push({ k: __('Signal'), v: clamp((w.rssi + 90) / 40 * 100, 0, 100), t: w.rssi + __(' dBm'), c: 'var(--s1)' });
  else {
    const m = /([\d.,]+)\s*(\S+)/.exec(p?.speed || ''), n = m ? parseFloat(m[1].replace(',', '.')) : null;
    const mbit = n == null ? null : /Gbit/i.test(m[2]) ? n * 1000 : /Kbit/i.test(m[2]) ? n / 1000 : n;
    axes.push({ k: __('Line'), v: mbit == null ? null : clamp(Math.log10(mbit / 10) / 2 * 100, 0, 100), t: p?.speed || '—', c: 'var(--s1)' });
  }
  const best = Math.max(0, ...sp.map(s => s.down || 0));
  axes.push({ k: __('Speed'), v: last?.down && best ? clamp(last.down / best * 100, 0, 100) : null, t: last?.down ? fmt(last.down, 0) + __(' Mbit/s') : '—', c: 'var(--s2)' });
  const ping = (f.ping_internet || []).map(x => x.avg).filter(x => x != null);
  const ms = ping.length ? Math.min(...ping) : last?.ping;
  axes.push({ k: __('Latency'), v: ms == null ? null : clamp(100 - (ms - 15) / 1.2, 0, 100), t: ms == null ? '—' : fmt(ms, 0) + __(' ms'), c: 'var(--s3)' });
  const losses = (f.ping_internet || []).map(x => x.loss).filter(x => x != null);
  const loss = losses.length ? Math.min(...losses) : null;
  axes.push({ k: __('Loss'), v: loss == null ? null : clamp(100 - loss * 10, 0, 100), t: loss == null ? '—' : fmt(loss, 0) + '%', c: 'var(--s4)' });
  const jit = f.ping_router?.jitter, lp = last ? loadedPing(last) : null, d = last && lp != null && last.ping != null ? Math.max(0, lp - last.ping) : null;
  axes.push({ k: __('Stability'), v: d != null ? clamp(100 - d, 0, 100) : jit != null ? clamp(100 - jit * 10, 0, 100) : null,
    t: d != null ? '+' + fmt(d, 0) + __(' ms load') : jit != null ? '±' + fmt(jit) + __(' ms') : '—', c: 'var(--accent)' });
  return axes;
}
const qualityIndex = ax => { const k = ax.filter(a => a.v != null); return k.length ? Math.round(k.reduce((s, a) => s + a.v, 0) / k.length) : null; };

function radarSvg(ax) {
  const n = ax.length, S = 360, c = S / 2, R = 118, ang = i => -Math.PI / 2 + i * 2 * Math.PI / n;
  const P = (i, r) => [c + Math.cos(ang(i)) * r, c + Math.sin(ang(i)) * r];
  const pt = (i, r) => P(i, r).map(x => x.toFixed(1)).join(',');
  let s = `<svg class="rd" viewBox="0 0 ${S} ${S}" role="img" aria-label="${esc(__('Link quality radar'))}"><defs><radialGradient id="rgs" cx=".5" cy=".5" r=".5"><stop offset="0" stop-color="var(--accent)" stop-opacity="0"/><stop offset="1" stop-color="var(--accent)" stop-opacity=".5"/></radialGradient></defs>`;
  for (const k of [25, 50, 75, 100]) s += `<circle class="ring" cx="${c}" cy="${c}" r="${R * k / 100}"/>`;
  for (const k of [50, 100]) s += `<text class="tick" x="${c + 4}" y="${c - R * k / 100 - 3}">${k}</text>`;
  ax.forEach((_, i) => { const [x, y] = P(i, R); s += `<line class="spoke" x1="${c}" y1="${c}" x2="${x.toFixed(1)}" y2="${y.toFixed(1)}"/>`; });
  s += `<polygon class="poly" points="${ax.map((a, i) => pt(i, R * (a.v ?? 0) / 100)).join(' ')}"/>`;
  s += `<g class="sweep" style="transform-origin:${c}px ${c}px"><path d="M${c} ${c} L${c} ${c - R} A${R} ${R} 0 0 1 ${(c + R * Math.sin(.9)).toFixed(1)} ${(c - R * Math.cos(.9)).toFixed(1)} Z" fill="url(#rgs)" opacity=".9"/><line x1="${c}" y1="${c}" x2="${c}" y2="${c - R}" stroke="var(--accent)" stroke-width="1.6"/></g>`;
  ax.forEach((a, i) => {
    const [x, y] = P(i, R * (a.v ?? 0) / 100), [lx, ly] = P(i, R + 26), anc = Math.abs(lx - c) < 8 ? 'middle' : lx > c ? 'start' : 'end';
    s += a.v == null ? `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="4" fill="none" stroke="var(--faint)" stroke-width="1.5"/>`
      : `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="4.5" fill="var(--${qState(a.v)})" stroke="var(--panel)" stroke-width="2"/>`;
    s += `<text x="${lx.toFixed(1)}" y="${(ly - 2).toFixed(1)}" text-anchor="${anc}">${a.k}</text><text class="v" x="${lx.toFixed(1)}" y="${(ly + 13).toFixed(1)}" text-anchor="${anc}">${esc(a.t)}</text>`;
  });
  return s + '</svg>';
}

function sparkSvg(vals, color) {
  const v = vals.filter(x => x != null);
  if (v.length < 2) return '';
  const W = 160, H = 30, lo = Math.min(...v), hi = Math.max(...v), span = hi - lo || 1;
  const pts = v.map((x, i) => [i / (v.length - 1) * W, H - 4 - (x - lo) / span * (H - 10)]);
  return `<svg class="spark" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true"><polyline points="${pts.map(p => p.map(x => x.toFixed(1)).join(',')).join(' ')}" fill="none" stroke="${color}" stroke-width="2" stroke-linejoin="round" vector-effect="non-scaling-stroke"/></svg>`;
}

function renderHomeDash() {
  const ax = radarAxes(), q = qualityIndex(ax), sp = homeSpeed, last = sp[sp.length - 1], f = lastReport?.facts || {};
  draw($('#radar'), () => radarSvg(ax));
  const word = q == null ? __('No data yet') : q >= 85 ? __('Good') : q >= 70 ? __('Fair') : q >= 50 ? __('Weak') : __('Poor');
  $('#radar-legend').innerHTML = `<div class="score"><b class="num st-${q == null ? 'off' : qState(q)}">${q ?? '—'}</b><span class="st-${q == null ? 'off' : qState(q)}">${word}</span></div>` +
    ax.map(a => `<div class="ax"><b>${a.k}</b><em>${esc(a.t)}</em><div class="meter-bar"><i style="width:${(a.v ?? 0).toFixed(0)}%;background:var(--${a.v == null ? 'off' : qState(a.v)})"></i></div></div>`).join('') +
    `<div class="small muted">${__('Index 0–100: the average of the axes with data. Run a speed test and “Check everything” to fill in the rest.')}</div>`;
  const tile = (c, l, v, u, d, series) => `<div class="kt" style="--c:${c}"><div class="l"><i></i>${l}</div><div class="val num">${v}<small>${u}</small></div>${sparkSvg(series, c)}<div class="d">${d}</div></div>`;
  const bestOf = k => Math.max(0, ...sp.map(s => s[k] || 0));
  const ping = (f.ping_internet || []).map(x => x.avg).filter(x => x != null), losses = (f.ping_internet || []).map(x => x.loss).filter(x => x != null);
  $('#kpi').innerHTML =
    tile('var(--s1)', __('Download'), last?.down ? fmt(last.down, 0) : '—', __('Mbit/s'), last ? __('best: ') + fmt(bestOf('down'), 0) : __('no speed test yet'), sp.map(s => s.down)) +
    tile('var(--s2)', __('Upload'), last?.up ? fmt(last.up, 0) : '—', __('Mbit/s'), last ? __('best: ') + fmt(bestOf('up'), 0) : '', sp.map(s => s.up)) +
    tile('var(--s3)', __('Latency'), ping.length ? fmt(Math.min(...ping), 0) : last?.ping != null ? fmt(last.ping, 0) : '—', __('ms'), last && loadedPing(last) != null ? __('under load ') + fmt(loadedPing(last), 0) + __(' ms') : '', sp.map(s => s.ping)) +
    tile('var(--s4)', __('Loss'), losses.length ? fmt(Math.min(...losses), 0) : '—', '%', losses.length ? __('in the last check') : __('run “Check everything”'), []);
}

pages.home = async () => {
  try {
    const [o, h] = await Promise.all([api('/api/overview'), api('/api/history')]);
    homeSpeed = (h.speed || []).slice(-40);
    renderOverview(o);
  } catch (e) { $('#home-sub').textContent = e.message; }
};

// ---------- скорость ----------
function grade(idle, loaded) {
  if (idle == null || loaded == null) return '';
  const d = loaded - idle;
  const [g, st] = d < 30 ? ['A', 'ok'] : d < 60 ? ['B', 'ok'] : d < 200 ? ['C', 'warn'] : ['D', 'bad'];
  return `<span class="grade bg-${st}" style="color:#fff" title="${esc(__('How much latency grows when the channel is loaded'))}">${g}</span>`;
}
function setMeter(id, v, active, extra = '') {
  const m = $(id);
  m.querySelector('b').innerHTML = (v == null ? '—' : fmt(v, v >= 100 ? 0 : 1)) + extra;
  m.classList.toggle('active', !!active);
}
// задержка под нагрузкой — худшая из скачивания и отдачи
const loadedPing = s => s.ping_loaded_up != null && (s.ping_loaded == null || s.ping_loaded_up > s.ping_loaded) ? s.ping_loaded_up : s.ping_loaded;
let speedBusy = false;
async function runSpeed(start = true) {
  if (speedBusy) return;
  speedBusy = true;
  $('#run-speed').disabled = true;
  const pb = $('#speed-progress'); pb.hidden = false;
  try {
    let s = await api('/api/speed', start ? { server: $('#sp-server').value } : undefined);
    while (s.running || s.phase !== 'done') {
      setMeter('#m-ping', s.ping, s.phase === 'ping');
      setMeter('#m-down', s.phase === 'down' ? s.live : s.down, s.phase === 'down');
      setMeter('#m-up', s.phase === 'up' ? s.live : s.up, s.phase === 'up');
      setMeter('#m-loaded', loadedPing(s), false);
      const via = s.server_label ? ` (${__(s.server_label)})` : '';
      $('#speed-note').textContent = (s.auto ? __('Scheduled measurement. ') : '') +
        ({ ping: __('Measuring latency…'), pick: __('Picking a server…'), down: __('Downloading') + via + '…', up: __('Uploading') + via + '…' }[s.phase] || '');
      pb.firstElementChild.style.width = (s.progress || 0) + '%';
      await sleep(300);
      s = await api('/api/speed');
      if (!s.running && s.phase === 'done') break;
    }
    if (s.error) throw new Error(s.error);
    setMeter('#m-down', s.down); setMeter('#m-up', s.up); setMeter('#m-ping', s.ping);
    setMeter('#m-loaded', loadedPing(s), false, grade(s.ping, loadedPing(s)));
    $('#speed-note').textContent = __('Done. Server: {server_label}.', {server_label: __(s.server_label)}) + (s.note ? ' ' + s.note + '.' : '');
    loadSpeedHistory();
  } catch (e) {
    $('#speed-note').textContent = e.message;
  } finally {
    $('#run-speed').disabled = false; pb.hidden = true; speedBusy = false;
  }
}
$('#run-speed').addEventListener('click', () => runSpeed(true));

let speedCfg = null;
function renderSpeedCfg(c) {
  speedCfg = c;
  const sel = $('#sp-server');
  if (sel.options.length < 2) Object.entries(c.servers).forEach(([k, v]) => sel.add(new Option(__(v), k)));
  sel.value = c.server; $('#sp-every').value = String(c.every); $('#sp-notify').checked = c.notify;
  if (document.activeElement !== $('#sp-tariff')) $('#sp-tariff').value = c.tariff || '';
  $('#sp-notify').disabled = !c.tariff;
  $('#sp-next').textContent = c.every ? __('Next measurement — around {next}, if the program is open (it can be minimised).', {next: dateTime(c.next)}) +
    (c.tariff ? '' : __(' Enter the plan — measurements below 70% of it will be marked.')) : __('Scheduled measurement is off.');
}
async function saveSpeedCfg(body) {
  try { renderSpeedCfg(await api('/api/speed/settings', body)); loadSpeedHistory(true); } catch (e) { toast(e.message); }
}
$('#sp-server').addEventListener('change', e => saveSpeedCfg({ server: e.target.value }));
$('#sp-every').addEventListener('change', e => saveSpeedCfg({ every: +e.target.value }));
$('#sp-tariff').addEventListener('change', e => saveSpeedCfg({ tariff: +e.target.value || 0 }));
$('#sp-notify').addEventListener('change', e => saveSpeedCfg({ notify: e.target.checked }));

function lineChart(series, opts = {}) {
  // series: [{values:[{t,v}], color, label}]
  const W = Math.max(420, opts.w || 900), H = opts.h || 200, L = 44, R = 10, T = 10, B = 26;
  const all = series.flatMap(s => s.values.filter(p => p.v != null));
  if (!all.length) return `<p class="empty">${opts.empty || __('No data yet.')}</p>`;
  const t0 = opts.t0 ?? Math.min(...all.map(p => p.t)), t1 = opts.t1 ?? Math.max(...all.map(p => p.t));
  let lo = opts.min ?? Math.min(...all.map(p => p.v)), hi = opts.max ?? Math.max(...all.map(p => p.v));
  if (hi === lo) { hi += 1; lo -= 1; }
  const x = t => L + (t1 === t0 ? (W - L - R) / 2 : (t - t0) / (t1 - t0) * (W - L - R));
  const y = v => T + (1 - (v - lo) / (hi - lo)) * (H - T - B);
  let g = '';
  for (let k = 0; k <= 4; k++) {
    const v = lo + (hi - lo) * k / 4;
    g += `<line class="grid" x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}"/><text x="${L - 6}" y="${y(v) + 4}" text-anchor="end">${fmt(v, 0)}</text>`;
  }
  const lines = series.map(s => {
    const pts = s.values.filter(p => p.v != null);
    const d = pts.map((p, i) => `${i ? 'L' : 'M'}${x(p.t).toFixed(1)},${y(p.v).toFixed(1)}`).join('');
    const dots = pts.length < 40 ? pts.map(p => `<circle cx="${x(p.t)}" cy="${y(p.v)}" r="3" fill="${s.color}"/>`).join('') : '';
    return `<path d="${d}" fill="none" stroke="${s.color}" stroke-width="2" stroke-linejoin="round"/>${dots}`;
  }).join('');
  // opts.thr — пунктир порога (если попадает в шкалу), opts.marks — моменты потерь (риски у оси)
  if (opts.thr != null && opts.thr <= hi && opts.thr >= lo) g += `<line class="thr" x1="${L}" x2="${W - R}" y1="${y(opts.thr)}" y2="${y(opts.thr)}"/>`;
  const marks = (opts.marks || []).filter(t => t >= t0 && t <= t1).map(t => `<line class="mark" x1="${x(t).toFixed(1)}" x2="${x(t).toFixed(1)}" y1="${H - B}" y2="${H - B - 8}"/>`).join('');
  const legend = series.length > 1 ? series.map((s, i) => `<text x="${L + i * 130}" y="${H - 4}" style="fill:${s.color}">● ${esc(s.label)}</text>`).join('') :
    `<text x="${L}" y="${H - 4}">${esc(opts.xl || '')}</text>`;
  return `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(opts.title || 'chart')}">${g}${lines}${marks}${legend}</svg>`;
}

// средняя скорость скачивания по часам суток: видно вечерние просадки (перегрузка у провайдера в часы пик)
const PERIODS = [[__('night'), 0, 6], [__('morning'), 7, 11], [__('daytime'), 12, 17], [__('evening'), 18, 23]];
function speedByHour(sp) {
  const by = Array.from({ length: 24 }, () => []);
  for (const s of sp) if (s.down) by[new Date(s.time * 1000).getHours()].push(s.down);
  return by;
}
function hourChart(by, tariff, w) {
  const avg = by.map(a => a.length ? a.reduce((x, y) => x + y, 0) / a.length : null);
  const vals = avg.filter(v => v != null);
  if (vals.length < 3) return `<p class="empty-box">${__('Measurements in at least 3 different hours of the day are needed. The easiest is to switch on “Measure automatically” every hour or every 3 hours.')}</p>`;
  const W = Math.max(420, w || 900), H = 180, L = 44, R = 10, T = 10, B = 24, bw = (W - L - R) / 24;
  const hi = Math.max(...vals, tariff || 0) * 1.08;
  const y = v => T + (1 - v / hi) * (H - T - B);
  let g = '';
  for (let k = 0; k <= 4; k++) { const v = hi * k / 4; g += `<line class="grid" x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}"/><text x="${L - 6}" y="${y(v) + 4}" text-anchor="end">${fmt(v, 0)}</text>`; }
  for (let h = 0; h < 24; h += 3) g += `<text x="${L + h * bw + bw / 2}" y="${H - 6}" text-anchor="middle">${h}:00</text>`;
  const bars = avg.map((v, h) => v == null ? '' : `<rect x="${(L + h * bw + 2).toFixed(1)}" y="${y(v).toFixed(1)}" width="${(bw - 4).toFixed(1)}" height="${(H - B - y(v)).toFixed(1)}" rx="2" style="fill:var(${tariff && v < tariff * 0.7 ? '--bad' : '--s1'});opacity:.85"><title>${__('{h}:00–{h}:59 — average {v} Mbit/s (measurements: {h2})', {h: h, v: fmt(v), h2: by[h].length})}</title></rect>`).join('');
  const thr = tariff && tariff <= hi ? `<line class="thr" x1="${L}" x2="${W - R}" y1="${y(tariff)}" y2="${y(tariff)}"/>` : '';
  return `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(__('Average speed by hour of day'))}">${g}${bars}${thr}</svg>`;
}
function hoursVerdict(by) {
  const per = PERIODS.map(([word, a, b]) => {
    const v = by.slice(a, b + 1).flat();
    return { word, n: v.length, avg: v.length ? v.reduce((x, y) => x + y, 0) / v.length : null };
  }).filter(p => p.n >= 2);
  if (per.length < 2) return __('A bar is the average download speed in that hour. Hover a bar to see the number of measurements.');
  const best = per.reduce((a, b) => b.avg > a.avg ? b : a), worst = per.reduce((a, b) => b.avg < a.avg ? b : a);
  const drop = Math.round((1 - worst.avg / best.avg) * 100);
  return drop >= 20 ? __('{word} speed averages {avg} Mbit/s — {drop}% lower than in the {word2} ({avg2}). This is what an overloaded provider network at peak hours usually looks like — worth showing to the provider.', {word: worst.word[0].toUpperCase() + worst.word.slice(1), avg: fmt(worst.avg), drop: drop, word2: best.word, avg2: fmt(best.avg)}) :
    __('Speed hardly depends on the time of day: the difference between {word} and {word2} is {drop}%.', {word: best.word, word2: worst.word, drop: drop});
}

async function loadSpeedHistory(noCfg) {
  const [h, st] = await Promise.all([api('/api/history'), noCfg ? null : api('/api/speed/settings')]);
  if (st) renderSpeedCfg(st);
  const sp = h.speed || [], tariff = speedCfg?.tariff || null;
  const css = getComputedStyle(document.documentElement);
  draw($('#speed-chart'), () => sp.length < 2 ? `<p class="empty-box">${sp.length ? __('One measurement — a chart needs at least two. It is in the table below.') : __('No measurements yet.')}</p>` : lineChart([
    { values: sp.map(s => ({ t: s.time, v: s.down })), color: css.getPropertyValue('--s1'), label: __('Download') },
    { values: sp.map(s => ({ t: s.time, v: s.up })), color: css.getPropertyValue('--s2'), label: __('Upload') },
  ], { min: 0, max: tariff ? Math.max(tariff * 1.05, ...sp.map(s => s.down || 0)) : undefined, thr: tariff, w: $('#speed-chart').clientWidth, title: __('Speed history') }));
  const by = speedByHour(sp);
  draw($('#speed-hours'), () => hourChart(by, tariff, $('#speed-hours').clientWidth));
  $('#speed-hours-note').textContent = hoursVerdict(by);
  const SRV = { cloudflare: 'Cloudflare', selectel: 'Selectel' };
  $('#speed-table').innerHTML = sp.length ? `<tr><th>${__('When')}</th><th>${__('Download')}</th><th>${__('Upload')}</th><th>${__('Latency')}</th><th>${__('Under load')}</th><th>${__('Server')}</th></tr>` +
    sp.slice(-20).reverse().map(s => `<tr><td>${dateTime(s.time)}${s.auto ? ` <span class="chip" title="${esc(__('Scheduled measurement'))}">${__('auto')}</span>` : ''}</td>
      <td class="n${s.low ? ' st-bad' : ''}"${s.low ? __(' title="Below 70% of the plan"') : ''}>${__('{down} Mbit/s{low}', {down: fmt(s.down), low: s.low ? ' ▼' : ''})}</td><td class="n">${__('{up} Mbit/s', {up: fmt(s.up)})}</td>
      <td class="n">${fmt(s.ping)} ${__('ms')}</td><td class="n">${fmt(loadedPing(s))} ${__('ms')} ${grade(s.ping, loadedPing(s))}</td><td class="muted">${SRV[s.server] || 'Cloudflare'}</td></tr>`).join('') : '';
  const last = sp[sp.length - 1];
  if (last && $('#m-down b').textContent === '—') {
    setMeter('#m-down', last.down); setMeter('#m-up', last.up); setMeter('#m-ping', last.ping);
    setMeter('#m-loaded', loadedPing(last), false, grade(last.ping, loadedPing(last)));
    $('#speed-note').textContent = __('Last measurement: ') + dateTime(last.time);
  }
}
pages.speed = async () => {
  await loadSpeedHistory();
  const s = await api('/api/speed');
  if (s.running) runSpeed(false);  // идёт замер по расписанию — показываем его
};

// ---------- устройства ----------
const KIND_ICON = { router: '📶', pc: '💻', phone: '📱', iphone: '📱', tv: '📺', printer: '🖨', camera: '📷', iot: '💡', console: '🎮', speaker: '🔊', net: '🔌', unknown: '❔' };
const RISKY = { 23: 'bad', 5555: 'bad', 3389: 'warn', 21: 'warn' };

let devData = null, presDays = 1, devTimer = null;
// История присутствия: клетка — полчаса (сутки) или 3 часа (неделя). Зелёная — устройство было в сети,
// серая — искали, а его не было, пустая — поиска не было (программа закрыта или фоновый поиск выключен).
function presenceStrip(mac, s) {
  const p = s.presence || {}, iv = (p.devices || {})[mac] || [], sc = p.scans || [];
  const n = presDays === 1 ? 48 : 56, step = presDays * 86400 / n, from = s.now - presDays * 86400;
  const hit = (lst, a, b) => lst.some(x => x[0] < b && x[1] >= a);
  let on = 0, seen = 0;
  const cells = Array.from({ length: n }, (_, i) => {
    const a = from + i * step, b = a + step;
    const st = hit(iv, a, b) ? 'on' : hit(sc, a, b) ? 'off' : 'e';
    if (st !== 'e') seen++;
    if (st === 'on') on++;
    const label = presDays === 1 ? `${time(a)}–${time(b)}` : `${dateTime(a)} – ${time(b)}`;
    return `<i class="${st}" title="${label}: ${st === 'on' ? __('online') : st === 'off' ? __('not seen') : __('not scanned')}"></i>`;
  }).join('');
  return seen ? `<span class="pres" aria-label="${esc(__('Online {seen}% of the scanned time', {seen: Math.round(on * 100 / seen)}))}">${cells}</span>` : '<span class="muted">—</span>';
}
const hasPresence = s => (s.presence?.scans || []).some(x => x[1] >= s.now - presDays * 86400);
const presHead = () => `<th>${__('Online')}<br><button class="btn link${presDays === 1 ? ' on' : ''}" data-span="1">${__('24 h')}</button><button class="btn link${presDays === 7 ? ' on' : ''}" data-span="7">${__('week')}</button></th>`;

function deviceRow(d, s) {
  const web = d.ports.find(p => [80, 8080, 443].includes(p.port));
  const proto = web && web.port === 443 ? 'https' : 'http';
  const who = d.label || d.hostname || tl(d.kind_label) || __('Unknown device');
  const kept = (s.cfg?.keep || []).includes(d.mac);
  const sub = [tl(d.kind_label), d.name && d.label && d.label !== d.name ? d.label : '', d.model,
    d.hostname && d.hostname !== d.name && d.hostname !== who ? d.hostname : ''].filter(Boolean);
  return `<tr data-mac="${esc(d.mac)}" data-ip="${esc(d.ip)}"${d.new ? ' class="is-new"' : ''}>
    <td class="kind" style="font-size:20px;width:34px" title="${esc(tl(d.kind_label))}">${KIND_ICON[d.kind] || '❔'}</td>
    <td style="min-width:200px"><input class="name-input" value="${esc(d.name)}" placeholder="${esc(who)}" aria-label="${esc(__('Device name'))}">
      <div class="small muted">${esc([...new Set(sub)].join(', '))}
      ${d.new ? ` <span class="chip new">${__('new')}</span><button class="btn link" data-ack title="${esc(__('Remove the “new” mark'))}">${__('known')}</button>` : ''}${d.self ? ` <span class="chip">${__('you')}</span>` : ''}${kept ? ` <span class="chip">${__('watched')}</span>` : ''}</div></td>
    <td class="n">${esc(d.ip)}<div class="small muted">${esc(d.mac)}</div>${d.random_mac ? `<div class="small muted" title="${esc(__('Phones and laptops hide their real address'))}">${__('random address')}</div>` : ''}</td>
    <td>${esc(d.vendor || '')}</td>
    <td class="svc-cell">${d.ports.map(p => `<span class="chip ${RISKY[p.port] || ''}" title="${esc(tl(p.what))}">${p.port} ${esc(tl(p.what))}</span>`).join('')}${(d.services || []).map(x => `<span class="chip svc" title="${esc(__('Announces itself on the network (mDNS)'))}">${esc(tl(x))}</span>`).join('') || (d.ports.length ? '' : '<span class="muted">—</span>')}</td>
    <td class="n">${d.ping != null ? fmt(d.ping) + __(' ms') : '—'}</td>
    ${hasPresence(s) ? `<td>${presenceStrip(d.mac, s)}</td>` : ''}
    <td class="acts">${web ? `<button class="btn link" data-open="${proto}://${esc(d.ip)}${[80, 443].includes(web.port) ? '' : ':' + web.port}">${__('Open')}</button>` : ''}
      <button class="btn link" data-ports>${__('All ports')}</button>${d.self ? '' : `<button class="btn link" data-keep="${kept ? 0 : 1}" title="${esc(__('Check every 20 seconds and tell me if it disappears'))}">${kept ? __('Stop watching') : __('Watch')}</button>`}</td></tr>`;
}
async function runDevices() {
  $('#run-devices').disabled = true;
  const pb = $('#devices-progress'); pb.hidden = false;
  try {
    let s = await api('/api/devices', {});
    while (s.running) {
      $('#devices-note').textContent = (s.step || '') + '…';
      pb.firstElementChild.style.width = (s.progress || 0) + '%';
      await sleep(500);
      s = await api('/api/devices');
    }
    renderDevices(s);
  } catch (e) { $('#devices-note').textContent = e.message; } finally { $('#run-devices').disabled = false; pb.hidden = true; }
}
function setDevDot(alarm) { $('#dot-devices').className = alarm === 'bad' ? 'dot bg-bad' : alarm === 'warn' ? 'dot bg-warn' : 'dot'; }
function renderWatch(s) {
  const w = s.watch || [];
  $('#watch-box').hidden = !w.length;
  $('#watch-table').innerHTML = `<tr><th></th><th>${__('Device')}</th><th>${__('Now')}</th><th>${__('Dropped')}</th><th></th></tr>` + w.map(x => {
    const now = x.ok === true ? `<span class="st-ok">${__('online')}</span>${x.rtt != null ? ` · ${fmt(x.rtt)} ${__('ms')}` : ''}`
      : x.ok === false ? `<span class="st-bad">${__('offline')}</span> ${__('since {since}', {since: x.since ? dateTime(x.since) : '—'})}` : `<span class="muted">${__('checking…')}</span>`;
    const last = x.last ? __('last time {start}, {start2}', {start: dateTime(x.last.start), start2: x.last.end ? __('was away for ') + dur(x.last.end - x.last.start) : __('still away')}) : __('never dropped');
    return `<tr data-mac="${esc(x.mac)}"><td style="font-size:18px;width:30px">${KIND_ICON[x.kind] || '❔'}</td>
      <td>${esc(x.title)}<div class="small muted n">${esc(x.ip)}</div></td><td>${now}</td>
      <td>${x.drops_day ? __('{drops_day} times in 24 h', {drops_day: x.drops_day}) : ''}<div class="small muted">${last}</div></td>
      <td><button class="btn link" data-keep="0">${__('Stop watching')}</button></td></tr>`;
  }).join('');
}
function renderDevices(s) {
  devData = s;
  if (s.cfg) {
    $('#dev-every').value = String(s.cfg.every); $('#dev-notify').checked = s.cfg.notify;
  }
  renderWatch(s);
  setDevDot((s.watch || []).some(x => x.ok === false) ? 'bad' : s.new_count ? 'warn' : null);
  $('#new-bar').hidden = !s.new_count;
  $('#new-text').textContent = s.new_count ? __('New unfamiliar devices: {new_count}. Give them names or mark them as known.', {new_count: s.new_count}) : '';
  if (s.error) { $('#devices-note').textContent = s.error; return; }
  if (!s.devices) return;
  $('#devices-note').textContent = __('Found {devices} on the network {subnet}, {s}', {devices: s.devices.length, subnet: s.subnet, s: time(s.time)}) + (s.background ? __(' (background scan)') : '');
  $('#get-vendors').hidden = !!s.vendors;
  const focused = document.activeElement?.classList.contains('name-input') ? document.activeElement.closest('tr').dataset.mac : null;
  if (focused) return;  // не перерисовываем, пока человек вводит имя
  $('#devices-table').innerHTML = `<tr><th></th><th>${__('Device')}</th><th>${__('IP and MAC')}</th><th>${__('Manufacturer')}</th><th>${__('Services')}</th><th>${__('Response')}</th>${hasPresence(s) ? presHead() : ''}<th></th></tr>` +
    s.devices.map(d => deviceRow(d, s)).join('');
  const off = s.offline || [];
  const offOpen = $('#offline-wrap').open;
  $('#offline-wrap').hidden = !off.length;
  $('#offline-wrap').open = offOpen;
  $('#offline-table').innerHTML = `<tr><th>${__('Device')}</th><th>MAC</th><th>${__('Last IP')}</th><th>${__('Was online')}</th>${hasPresence(s) ? presHead() : ''}<th></th></tr>` + off.map(d => `<tr data-mac="${esc(d.mac)}">
    <td>${esc(d.name || d.label || d.hostname || tl(d.kind_label) || __('Unnamed'))}${d.model ? `<div class="small muted">${esc(d.model)}</div>` : ''}</td><td class="n">${esc(d.mac)}</td><td class="n">${esc(d.ip || '')}</td>
    <td>${d.last_seen ? dateTime(d.last_seen) : '—'}</td>
    ${hasPresence(s) ? `<td>${presenceStrip(d.mac, s)}</td>` : ''}
    <td style="white-space:nowrap"><button class="btn link" data-wake>${__('Wake up')}</button><button class="btn link" data-forget>${__('Forget')}</button></td></tr>`).join('');
}
$('#run-devices').addEventListener('click', runDevices);
$('#devices-table').addEventListener('change', async e => {
  if (!e.target.classList.contains('name-input')) return;
  const tr = e.target.closest('tr');
  await api('/api/devices/rename', { mac: tr.dataset.mac, name: e.target.value });
  toast(__('Name saved'));
  renderDevices(await api('/api/devices'));
});
async function setKeep(mac, on) {
  renderDevices(await api('/api/devices/keep', { mac, on }));
  toast(on ? __('The device is watched: checked every 20 seconds') : __('No longer watching the device'));
}
for (const t of ['#devices-table', '#offline-table']) $(t).addEventListener('click', e => {
  const b = e.target.closest('[data-span]');
  if (b && devData) { presDays = +b.dataset.span; renderDevices(devData); }
});
$('#watch-table').addEventListener('click', e => {
  if (e.target.dataset.keep) setKeep(e.target.closest('tr').dataset.mac, false).catch(err => toast(err.message));
});
$('#dev-every').addEventListener('change', async e => {
  renderDevices(await api('/api/devices/settings', { every: +e.target.value }));
  toast(+e.target.value ? __('Background scan is on — it works while the program is open') : __('Background scan is off'));
});
$('#dev-notify').addEventListener('change', async e => renderDevices(await api('/api/devices/settings', { notify: e.target.checked })));
$('#dev-notify-test').addEventListener('click', () => api('/api/devices/notify-test', {}).then(() => toast(__('Notification sent — it will appear in the corner of the screen'))).catch(e => toast(e.message)));
$('#ack-all').addEventListener('click', async () => { await api('/api/devices/ack', {}); renderDevices(await api('/api/devices')); });
$('#devices-table').addEventListener('click', async e => {
  const tr = e.target.closest('tr');
  if (e.target.hasAttribute('data-ack')) { await api('/api/devices/ack', { mac: tr.dataset.mac }); renderDevices(await api('/api/devices')); return; }
  if (e.target.dataset.keep) { setKeep(tr.dataset.mac, e.target.dataset.keep === '1').catch(err => toast(err.message)); return; }
  if (e.target.dataset.open) window.open(e.target.dataset.open, '_blank');
  if (e.target.hasAttribute('data-ports')) {
    e.target.textContent = __('Checking…'); e.target.disabled = true;
    try {
      const r = await api('/api/devices/ports', { ip: tr.dataset.ip });
      tr.querySelector('.svc-cell').innerHTML = r.ports.map(p => `<span class="chip ${RISKY[p.port] || ''}">${p.port} ${esc(tl(p.what))}</span>`).join('') || `<span class="muted">${__('everything closed')}</span>`;
      e.target.textContent = __('Done');
    } catch (err) { toast(err.message); e.target.textContent = __('All ports'); e.target.disabled = false; }
  }
});
$('#offline-table').addEventListener('click', async e => {
  const tr = e.target.closest('tr');
  if (!tr) return;
  if (e.target.hasAttribute('data-wake')) {
    await api('/api/devices/wake', { mac: tr.dataset.mac });
    toast(__('Wake-up signal sent. It works if Wake-on-LAN is switched on in the device.'));
  }
  if (e.target.hasAttribute('data-forget')) { await api('/api/devices/forget', { mac: tr.dataset.mac }); tr.remove(); }
});
$('#get-vendors').addEventListener('click', async () => {
  const b = $('#get-vendors');
  b.disabled = true; b.textContent = __('Downloading the list…');
  try {
    const r = await api('/api/vendors', {});
    toast(__('Vendor list loaded: {LOCALE} manufacturers', {LOCALE: r.count.toLocaleString(LOCALE)}));
    b.hidden = true; runDevices();
  } catch (e) { toast(e.message); b.textContent = __('Look up manufacturers'); } finally { b.disabled = false; }
});
// пока раздел открыт — раз в 15 с подтягиваем фоновый поиск и состояние устройств под присмотром
async function devTick() {
  try {
    if (!$('#run-devices').disabled) { const s = await api('/api/devices'); if (s.devices && !s.running) renderDevices(s); else if (!s.running) renderWatch(s); }
  } catch (e) { /* ничего */ }
  devTimer = $('#page-devices').hidden ? null : setTimeout(devTick, 15000);
}
pages.devices = async () => {
  const s = await api('/api/devices');
  renderDevices(s);
  if (!s.devices && !s.running) {
    const st = await api('/api/status');
    $('#get-vendors').hidden = st.vendors;
    $('#devices-table').innerHTML = `<tr><td class="empty">${__('Empty so far. Press “Find devices” — a list with names, addresses and open services will appear.')}</td></tr>`;
    $('#devices-note').textContent = __('A scan takes 10–20 seconds.');
  }
  if (s.running && !$('#run-devices').disabled) runDevices();
  if (!devTimer) devTimer = setTimeout(devTick, 15000);
};

// ---------- Wi-Fi вокруг ----------
let airData = null;
const GEN = g => g ? `Wi-Fi ${g}` : '—';

function channelChart(nets, band) {
  const list = nets.filter(n => n.band === band);
  const is24 = band === '2.4';
  if (!list.length) return `<p class="empty">${__('No networks can be heard in this band.')}</p>`;
  // 5 ГГц: показываем только тот кусок диапазона, где есть сети (иначе всё сжимается в левый край)
  const top = Math.max(...list.map(n => n.channel + n.width / 10));
  const low = Math.min(...list.map(n => n.channel));
  const chs = is24 ? [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13] :
    [36, 40, 44, 48, 52, 56, 60, 64, 100, 104, 108, 112, 116, 120, 124, 128, 132, 136, 140, 144, 149, 153, 157, 161, 165]
      .filter(c => c >= (low >= 100 ? 100 : 36) - 0 && c <= Math.max(64, top + 8));
  const W = Math.max(420, $('#chart-' + (is24 ? '24' : '5')).clientWidth || 900), H = 220, L = 40, R = 14, T = 12, B = 28;
  const placed = [];
  // по оси X — частота: так видно реальное перекрытие каналов
  const f = c => is24 ? 2407 + 5 * c : 5000 + 5 * c;
  const fMin = f(chs[0]) - (is24 ? 12 : 12), fMax = f(chs[chs.length - 1]) + 12;
  const x = fr => L + (fr - fMin) / (fMax - fMin) * (W - L - R);
  const y = r => T + (1 - (Math.max(-95, Math.min(-25, r)) + 95) / 70) * (H - T - B);
  const css = getComputedStyle(document.documentElement);
  const NEIGHBOUR_COLORS = ['--s2', '--s3', '--s4', '--faint'];
  let nb = 0;
  let g = '';
  for (const r of [-90, -80, -70, -60, -50, -40, -30]) g += `<line class="grid" x1="${L}" x2="${W - R}" y1="${y(r)}" y2="${y(r)}"/><text x="${L - 6}" y="${y(r) + 4}" text-anchor="end">${r}</text>`;
  for (const c of chs) g += `<text x="${x(f(c))}" y="${H - 8}" text-anchor="middle">${c}</text>`;
  const shapes = [...list].sort((a, b) => a.mine - b.mine).map(n => {
    let center = f(n.channel), w = n.width;
    if (!is24 && w > 20) {
      const grp = w / 20, base = n.channel < 149 ? 36 : 149;
      const first = base + Math.floor((n.channel - base) / (4 * grp)) * 4 * grp;
      center = f(first) + (w / 2 - 10);
    }
    if (is24 && w === 40) center += 10; // приблизительно: вторичный канал сверху
    const x0 = x(center - w / 2 - (is24 ? 1 : 0)), x1 = x(center + w / 2 + (is24 ? 1 : 0)), yt = y(n.rssi), yb = y(-95);
    const col = n.mine ? css.getPropertyValue('--s1') : css.getPropertyValue(NEIGHBOUR_COLORS[(nb++) % NEIGHBOUR_COLORS.length]);
    const name = n.ssid || __('hidden');
    const lx = (x0 + x1) / 2; let ly = yt + 14;
    while (placed.some(q => Math.abs(q.x - lx) < 100 && Math.abs(q.y - ly) < 14)) ly += 14;
    placed.push({ x: lx, y: ly });
    return `<path d="M${x0},${yb} C${x0 + (x1 - x0) * .18},${yt} ${x1 - (x1 - x0) * .18},${yt} ${x1},${yb}" fill="${col}" fill-opacity="${n.mine ? .3 : .13}" stroke="${col}" stroke-width="${n.mine ? 2.6 : 1.6}"/>
      <text class="lbl" x="${lx}" y="${ly}" text-anchor="middle" style="fill:${col};font-weight:${n.mine ? 600 : 400}">${esc(name.length > 18 ? name.slice(0, 17) + '…' : name)}</text>`;
  }).join('');
  return `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(__('Networks by channel, {band} GHz', {band: band}))}">${g}${shapes}</svg>`;
}

const chLabel = r => r.last && r.last !== r.channel ? `${r.channel}–${r.last}` : String(r.channel);
const chWord = r => r.last && r.last !== r.channel ? `${__('channels')} <b>${r.channel}–${r.last}</b> ${__('(set channel {channel})', {channel: r.channel})}` : `${__('channel')} <b>${r.channel}</b>`;
const busyWord = b => b < 0.15 ? [__('free'), 'ok'] : b < 0.6 ? [__('almost free'), 'ok'] : b < 1.5 ? [__('has neighbours'), 'warn'] : [__('busy'), 'bad'];
function renderRank(d) {
  const html = ['2.4', '5'].map(band => {
    const r = d.rank?.[band];
    if (!r || !d.networks.some(n => n.band === band)) return '';
    const own = d.channels.find(c => c.band === band);
    const cells = [...r.list].sort((a, b) => a.channel - b.channel).map(x => {
      const [word, st] = busyWord(x.busy);
      const pick = r.pick && x.channel === r.pick.channel, mine = own && own.channel >= x.channel && own.channel <= x.last;
      return `<div class="ch${pick ? ' pick' : ''}${mine ? ' own' : ''}" title="${esc(__('{nets} {nets2} nearby, busyness {busy}', {nets: x.nets, nets2: plural(x.nets, 'network', 'networks'), busy: fmt(x.busy, 2)}))}">
        <b>${chLabel(x)}</b>${bar(100 - Math.min(100, x.busy * 40), st)}<small class="st-${st}">${word}</small>
        <small>${pick ? `<span class="chip">${__('best')}</span>` : ''}${mine ? `<span class="chip">${__('yours')}</span>` : ''}${x.dfs ? `<span class="chip warn" title="${esc(__('DFS channel: the router leaves it when it hears a radar'))}">DFS</span>` : ''}</small></div>`;
    }).join('');
    const sub = band === '5' && r.width > 20 ? __(', blocks of {width} MHz — {own}', {width: r.width, own: r.own ? __('like your network') : __('the usual width for 5 GHz')}) : band === '2.4' ? __(' — only 1, 6 and 11 do not overlap each other') : '';
    return `<h3 class="small" style="margin:6px 0">${__('{band} GHz{sub}', {band: band, sub: sub})}</h3><div class="chrank">${cells}</div>`;
  }).join('');
  $('#air-rank').innerHTML = html || `<p class="empty">${__('No networks can be heard.')}</p>`;
}
const AIR_ICON = { new: '＋', gone: '−', channel: '⇄', width: '↔', security: '🔒', rename: '✎', drop: '↓' };
function renderAirLog(ev) {
  $('#air-log').innerHTML = ev.length ? '<table>' + [...ev].reverse().slice(0, 40).map(e =>
    `<tr><td class="nowrap muted">${dateTime(e.time)}</td><td class="n">${AIR_ICON[e.kind] || '•'}</td><td><b>${esc(e.ssid || __('hidden network'))}</b> <span class="muted small">${__('{band} GHz', {band: e.band})}</span>${e.mine ? ` <span class="chip">${__('your router')}</span>` : ''} — ${esc(e.text)}</td></tr>`).join('') + '</table>' :
    `<p class="empty">${__('No changes yet. The log builds up while this page or “Signal” is open (no more than once every 25 seconds); the first scan is the starting point.')}</p>`;
}
$('#air-log-clear').addEventListener('click', async () => { await api('/api/wifi/events/clear', {}); renderAirLog([]); });

function renderAir(d) {
  airData = d;
  const nets = d.networks;
  $('#air-note').textContent = __('Networks: {nets}, updated at {d}', {nets: nets.length, d: time(d.time)});
  draw($('#chart-24'), () => channelChart(nets, '2.4'));
  draw($('#chart-5'), () => channelChart(nets, '5'));
  const adv = [];
  for (const c of d.channels) {
    const best = c.best;
    const inBest = best && c.channel >= best.channel && c.channel <= best.last;
    if (best && !inBest && best.busy + 0.3 < c.busy)
      adv.push(`<div class="note">${__('Your router in {band} GHz is on channel {channel}, and {best} is freer. Change it in the router Wi-Fi settings.', {band: c.band, channel: c.channel, best: chWord(best)})}</div>`);
    else adv.push(`<div class="note ok">${__('{band} GHz: your channel {channel} is a good choice, few neighbours around.', {band: c.band, channel: c.channel})}</div>`);
    if (c.dfs) adv.push(`<div class="note">${__('Channel {channel} in 5 GHz is DFS. If 5 GHz Wi-Fi sometimes drops for a minute, a nearby radar may be the cause: pick channel 36–48 or 149–161.', {channel: c.channel})}</div>`);
  }
  if (!d.channels.length) adv.push(`<div class="note">${__('Your router network was not found on the air — perhaps the computer is wired to a router without Wi-Fi, or the router shares Wi-Fi from another device.')}</div>`);
  $('#air-advice').innerHTML = adv.join('<div style="height:8px"></div>');
  renderRank(d);
  renderAirLog(d.events || []);
  // сети одного роутера (2.4 / 5 ГГц / гостевая) — подряд, остальные с отступом под первой.
  // Их MAC отличаются первым байтом (локальный адрес) и ещё одним-двумя; у разных роутеров одного
  // производителя совпадают байты 0–2, а 3–5 разные
  const groups = [];
  const sameRouter = (a, b) => { const x = a.split(':'), y = b.split(':'); return x[1] === y[1] && x[2] === y[2] && [1, 2, 3, 4, 5].filter(i => x[i] !== y[i]).length <= 2; };
  for (const n of nets) { const g = groups.find(g => sameRouter(g[0].bssid, n.bssid)); if (g) g.push(n); else groups.push([n]); }
  const ordered = groups.sort((a, b) => b.some(n => n.mine) - a.some(n => n.mine) || Math.max(...b.map(n => n.rssi)) - Math.max(...a.map(n => n.rssi)))
    .flatMap(g => g.sort((a, b) => b.rssi - a.rssi).map((n, i) => ({ ...n, sub: i > 0, size: g.length })));
  const hasVendor = nets.some(n => n.vendor);
  $('#air-table').innerHTML = `<tr><th>${__('Network')}</th><th>${__('Signal')}</th><th>${__('Channel')}</th><th>${__('Standard')}</th><th>${__('Width')}</th><th>${__('Security')}</th><th>${__('Clients')}</th>` + (hasVendor ? `<th>${__('Manufacturer')}</th>` : '') + '</tr>' +
    ordered.map(n => {
      const st = rssiStatus(n.rssi);
      const grp = !n.sub && n.size > 1 ? ` <span class="chip" title="${esc(__('This access point has several networks: usually 2.4 and 5 GHz, or a guest one'))}">${__('{size} networks from one router', {size: n.size})}</span>` : '';
      return `<tr class="${n.mine ? 'mine' : ''}${n.sub ? ' sub' : ''}"><td>${n.sub ? '<span class="muted">↳ </span>' : ''}<b>${esc(n.ssid || __('hidden network'))}</b>${n.mine && !n.sub ? ` <span class="chip">${__('your router')}</span>` : ''}${grp}<div class="small muted num">${esc(n.bssid)}</div></td>
      <td class="n">${__('{st}{rssi} dBm', {st: bar((n.rssi + 95) / 0.6, st), rssi: n.rssi})}</td>
      <td class="n">${n.channel} <span class="muted">${__('({band} GHz)', {band: n.band})}</span></td><td>${GEN(n.gen)}</td><td class="n">${__('{width} MHz', {width: n.width})}</td>
      <td>${esc(secName(n.security))}${n.weak ? ` <span class="chip bad">${__('weak')}</span>` : ''}${n.wps ? ' <span class="chip warn">WPS</span>' : ''}</td>
      <td class="n">${n.clients != null ? n.clients + (n.load != null ? `<div class="small muted">${__('air busy {load}%', {load: n.load})}</div>` : '') : '—'}</td>${hasVendor ? `<td>${esc(n.vendor || '')}</td>` : ''}</tr>`;
    }).join('');
  const dr = d.driver;
  $('#adapter-line').textContent = dr ? __('Your adapter: {driver}. Supports: {radios}{wpa3}. Driver {version} dated {date}.', {driver: dr.driver, radios: dr.radios.join(', ') || '—', wpa3: dr.wpa3 ? ', WPA3' : '', version: dr.version, date: dr.date}) : '';
  const sel = $('#signal-target'), cur = sel.value;
  const opts = [`<option value="">${__('Current connection')}</option>`].concat(nets.map(n => `<option value="${esc(n.bssid)}">${__('{ssid} ({band} GHz, channel {channel})', {ssid: esc(n.ssid || __('hidden')), band: n.band, channel: n.channel})}</option>`));
  sel.innerHTML = opts.join(''); sel.value = cur;
  $('#ssid-list').innerHTML = [...new Set(nets.map(n => n.ssid).filter(Boolean))].map(s => `<option value="${esc(s)}">`).join('');
}
async function runAir(fresh = true) {
  $('#run-air').disabled = true; $('#air-note').textContent = __('Listening to the air…');
  try { renderAir(await api('/api/wifi/scan?fresh=' + (fresh ? 1 : 0))); } catch (e) { $('#air-note').textContent = e.message; } finally { $('#run-air').disabled = false; }
}
$('#run-air').addEventListener('click', () => runAir(true));
pages.air = () => { if (!airData || Date.now() / 1000 - airData.time > 60) runAir(true); };
// пока раздел открыт — обновляем раз в минуту: график свежий, и журнал изменений копится
setInterval(() => { if (!$('#page-air').hidden && !document.hidden && !$('#run-air').disabled) runAir(true); }, 60000);

// ---------- сигнал ----------
let sigTimer = null, sigData = [], spotNow = [];
const SPOTS_KEY = 'airsweep-spots';
const spots = () => JSON.parse(localStorage.getItem(SPOTS_KEY) || '[]');
function renderSpots() {
  const s = spots();
  $('#spot-table').innerHTML = s.length ? `<tr><th>${__('Spot')}</th><th>${__('Signal')}</th><th>${__('Rating')}</th><th>${__('When')}</th></tr>` + [...s].sort((a, b) => b.rssi - a.rssi).map(p =>
    `<tr><td>${esc(p.name)}</td><td class="n">${__('{rssi}{rssi2} dBm', {rssi: bar((p.rssi + 95) / 0.6, rssiStatus(p.rssi)), rssi2: p.rssi})}</td><td class="st-${rssiStatus(p.rssi)}">${rssiWord(p.rssi)}</td><td>${dateTime(p.t)}</td></tr>`).join('') :
    `<tr><td class="empty">${__('No spots yet.')}</td></tr>`;
}
async function sigTick() {
  const target = $('#signal-target').value;
  let rssi = null, rate = null;
  try {
    if (!target) {
      const r = await api('/api/wifi/live');
      if (r.wifi?.connected) { rssi = r.wifi.rssi; rate = Math.max(r.wifi.rx || 0, r.wifi.tx || 0); }
      else $('#signal-lead').textContent = __('The computer is not connected over Wi-Fi. Pick a network from the list — I will follow its signal over the air (refreshed every 5 seconds).');
    } else {
      const r = await api('/api/wifi/scan?fresh=1');
      const n = r.networks.find(x => x.bssid === target);
      if (n) rssi = n.rssi;
    }
  } catch (e) { /* пропускаем точку */ }
  const now = Date.now() / 1000;
  sigData.push({ t: now, v: rssi });
  sigData = sigData.filter(p => p.t > now - 180);
  if (rssi != null) spotNow.push(rssi);
  spotNow = spotNow.slice(-5);
  $('#s-now b').textContent = rssi ?? '—';
  $('#s-now b').className = 'st-' + rssiStatus(rssi);
  $('#s-word b').textContent = rssiWord(rssi);
  setMeter('#s-rate', rate || null);
  const css = getComputedStyle(document.documentElement);
  const pts = sigData;
  draw($('#signal-chart'), () => lineChart([{ values: pts, color: css.getPropertyValue('--s1'), label: __('Signal') }],
    { min: -95, max: -25, t0: now - 180, t1: now, w: $('#signal-chart').clientWidth, xl: __('last 3 minutes, dBm'), title: __('Wi-Fi signal') }));
  if (sigTimer) sigTimer = setTimeout(sigTick, target ? 800 : 1000);
}
$('#signal-toggle').addEventListener('click', () => {
  if (sigTimer) { clearTimeout(sigTimer); sigTimer = null; $('#signal-toggle').textContent = __('Start'); return; }
  sigData = []; spotNow = [];
  sigTimer = 1; $('#signal-toggle').textContent = __('Stop'); sigTick();
});
$('#signal-target').addEventListener('change', () => { sigData = []; spotNow = []; });
$('#spot-add').addEventListener('click', () => {
  const name = $('#spot-name').value.trim();
  if (!name) { $('#spot-name').focus(); return; }
  if (!spotNow.length) { toast(__('Press “Start” first and wait a couple of seconds')); return; }
  const avg = Math.round(spotNow.reduce((a, b) => a + b, 0) / spotNow.length);
  localStorage.setItem(SPOTS_KEY, JSON.stringify(spots().filter(s => s.name !== name).concat({ name, rssi: avg, t: Date.now() / 1000 })));
  $('#spot-name').value = ''; renderSpots();
});
$('#spot-clear').addEventListener('click', () => { localStorage.removeItem(SPOTS_KEY); renderSpots(); });
// ---------- карта покрытия ----------
// план (data:URL, уменьшен до 1200 px) и точки {x, y — доли 0..1, rssi, net — за какой сетью следили, dead}
// хранятся в data/heatmap.json; карта — взвешенное по расстоянию среднее (IDW) в пределах «размытия» от точек
let heat = null, heatImg = null, heatBusy = false;
const heatKey = () => $('#signal-target').value || 'live';
const heatPts = () => (heat?.points || []).filter(p => p.net === heatKey());
const HEAT_STOPS = [[-85, [214, 69, 69]], [-75, [224, 160, 48]], [-67, [230, 210, 60]], [-58, [72, 184, 90]], [-45, [44, 154, 75]]];
function heatColor(v) {
  if (v <= HEAT_STOPS[0][0]) return HEAT_STOPS[0][1];
  for (let i = 1; i < HEAT_STOPS.length; i++) {
    const [a, ca] = HEAT_STOPS[i - 1], [b, cb] = HEAT_STOPS[i];
    if (v <= b) { const k = (v - a) / (b - a); return ca.map((c, j) => Math.round(c + (cb[j] - c) * k)); }
  }
  return HEAT_STOPS[HEAT_STOPS.length - 1][1];
}
async function heatLoad() {
  if (heat) return heatDraw();
  try { heat = await api('/api/heatmap'); } catch { heat = { plan: '', points: [] }; }
  heat.points ||= [];
  if (heat.plan) { heatImg = new Image(); heatImg.onload = heatDraw; heatImg.src = heat.plan; }
  heatDraw();
}
function heatDraw() {
  const cv = $('#heat-canvas');
  const img = heatImg?.complete && heatImg.naturalWidth ? heatImg : null;
  const W = img ? img.naturalWidth : 1000, H = img ? img.naturalHeight : 600;
  cv.width = W; cv.height = H;
  const c = cv.getContext('2d'), css = getComputedStyle(document.documentElement);
  c.fillStyle = css.getPropertyValue('--panel'); c.fillRect(0, 0, W, H);
  if (img) c.drawImage(img, 0, 0, W, H);
  else {
    c.strokeStyle = css.getPropertyValue('--line'); c.lineWidth = 1;
    for (let x = 0; x <= W; x += 40) { c.beginPath(); c.moveTo(x + .5, 0); c.lineTo(x + .5, H); c.stroke(); }
    for (let y = 0; y <= H; y += 40) { c.beginPath(); c.moveTo(0, y + .5); c.lineTo(W, y + .5); c.stroke(); }
  }
  const pts = heatPts(), S = Math.max(W, H);
  if (pts.length) {
    const R = +$('#heat-radius').value / 100 * S, step = Math.max(4, Math.round(S / 220));
    const P = pts.map(p => [p.x * W, p.y * H, p.rssi]);
    for (let y = 0; y < H; y += step) for (let x = 0; x < W; x += step) {
      let num = 0, den = 0, near = Infinity;
      for (const [px, py, v] of P) {
        const d2 = (x - px) ** 2 + (y - py) ** 2 + 1;
        near = Math.min(near, d2);
        const w = 1 / (d2 * d2);  // степень 4 по расстоянию: ближняя точка решает, переходы мягкие
        num += w * v; den += w;
      }
      const dn = Math.sqrt(near);
      if (dn > R) continue;
      const [r, g, b] = heatColor(num / den);
      c.fillStyle = `rgba(${r},${g},${b},${(0.55 * Math.min(1, 1.6 * (1 - dn / R))).toFixed(3)})`;
      c.fillRect(x, y, step, step);
    }
  }
  const k = W / (cv.clientWidth || W), rad = 7 * k;  // размеры точек и подписей — в пикселях экрана
  c.font = `600 ${Math.round(13 * k)}px system-ui, sans-serif`; c.textAlign = 'center';
  for (const p of pts) {
    const x = p.x * W, y = p.y * H, [r, g, b] = heatColor(p.rssi);
    c.beginPath(); c.arc(x, y, rad, 0, 7); c.fillStyle = `rgb(${r},${g},${b})`; c.fill();
    c.lineWidth = 2 * k; c.strokeStyle = '#fff'; c.stroke();
    const label = p.dead ? __('no signal') : `${p.rssi}`;
    c.lineWidth = 4 * k; c.lineJoin = 'round'; c.strokeStyle = 'rgba(255,255,255,.9)'; c.strokeText(label, x, y - rad - 5 * k);
    c.fillStyle = '#18232c'; c.fillText(label, x, y - rad - 5 * k);
  }
  if (!img && !pts.length) {
    c.fillStyle = css.getPropertyValue('--faint'); c.font = `${Math.round(15 * k)}px system-ui, sans-serif`;
    c.fillText(__('Load a floor plan or just click on the grid'), W / 2, H / 2);
  }
  const bad = pts.filter(p => p.rssi < -75).length;
  $('#heat-note').textContent = pts.length ? __('Points: {pts}', {pts: pts.length}) + (bad ? __(', weak: {bad}', {bad: bad}) : '') : '';
}
async function measureHere() {
  const target = $('#signal-target').value;
  if (!target) {
    const vals = [];
    for (let i = 0; i < 3; i++) {
      const r = await api('/api/wifi/live');
      if (!r.wifi?.connected) { toast(__('The computer is not connected over Wi-Fi — choose a network in the “Watch network” list')); return null; }
      vals.push(r.wifi.rssi); await sleep(400);
    }
    return { rssi: Math.round(vals.reduce((a, b) => a + b, 0) / vals.length) };
  }
  const r = await api('/api/wifi/scan?fresh=1');
  const n = r.networks.find(x => x.bssid === target);
  return n ? { rssi: n.rssi } : { rssi: -95, dead: true };
}
$('#heat-canvas').addEventListener('click', async e => {
  if (heatBusy || !heat) return;
  const b = e.target.getBoundingClientRect();
  const x = (e.clientX - b.left) / b.width, y = (e.clientY - b.top) / b.height;
  heatBusy = true; $('#heat').style.cursor = 'progress'; $('#heat-note').textContent = __('Measuring the signal…');
  try {
    const m = await measureHere();
    if (!m) return;
    heat.points.push({ x: +x.toFixed(4), y: +y.toFixed(4), rssi: m.rssi, dead: !!m.dead, net: heatKey(), t: Math.round(Date.now() / 1000) });
    await api('/api/heatmap', { points: heat.points });
    if (m.dead) toast(__('The chosen network cannot be heard here — marked as a dead zone'));
  } catch (err) { toast(err.message); } finally { heatBusy = false; $('#heat').style.cursor = ''; heatDraw(); }
});
$('#heat-radius').addEventListener('input', () => heatDraw());
$('#signal-target').addEventListener('change', () => { if (heat) heatDraw(); });
$('#heat-undo').addEventListener('click', async () => {
  const i = heat?.points.map(p => p.net).lastIndexOf(heatKey());
  if (i == null || i < 0) return;
  heat.points.splice(i, 1); await api('/api/heatmap', { points: heat.points }); heatDraw();
});
$('#heat-clear').addEventListener('click', async () => {
  if (!heat || !heatPts().length && !heat.plan) return;
  if (!await confirmBox(__('Delete the points of this network from the map? The floor plan will stay.'), __('Delete'), { danger: true })) return;
  heat.points = heat.points.filter(p => p.net !== heatKey()); await api('/api/heatmap', { points: heat.points }); heatDraw();
});
$('#heat-file').addEventListener('change', async e => {
  const f = e.target.files[0]; e.target.value = '';
  if (!f || !heat) return;
  if (heat.points.length && !await confirmBox(__('With a new plan the old points will be in the wrong places. Delete them?'), __('Delete and load'), { danger: true })) return;
  const src = new Image();
  src.onload = async () => {
    const k = Math.min(1, 1200 / Math.max(src.naturalWidth, src.naturalHeight));
    const cv = document.createElement('canvas');
    cv.width = Math.round(src.naturalWidth * k); cv.height = Math.round(src.naturalHeight * k);
    const c = cv.getContext('2d'); c.fillStyle = '#fff'; c.fillRect(0, 0, cv.width, cv.height); c.drawImage(src, 0, 0, cv.width, cv.height);
    URL.revokeObjectURL(src.src);
    const plan = cv.toDataURL('image/jpeg', 0.85);
    try {
      await api('/api/heatmap', { plan, w: cv.width, h: cv.height, points: [] });
      heat.plan = plan; heat.points = [];
      heatImg = new Image(); heatImg.onload = heatDraw; heatImg.src = plan;
    } catch (err) { toast(err.message); }
  };
  src.onerror = () => toast(__('Could not open the image'));
  src.src = URL.createObjectURL(f);
});
$('#heat-save').addEventListener('click', () => {
  $('#heat-canvas').toBlob(b => {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(b); a.download = __('Wi-Fi map.png'); a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  }, 'image/png');
});

pages.signal = () => { renderSpots(); heatLoad(); if (!sigTimer && !$('#signal-chart').innerHTML) $('#signal-chart').innerHTML = `<p class="empty-box">${__('The chart appears after you press “Start”.')}</p>`; if (!airData) runAir(false).catch(() => {}); };

// ---------- мои сети ----------
async function loadSaved() {
  $('#load-saved').disabled = true; $('#saved-note').textContent = __('Reading…');
  try {
    const [p, live] = await Promise.all([api('/api/wifi/profiles'), api('/api/wifi/live')]);
    const cur = live.wifi?.connected ? live.wifi.profile || live.wifi.ssid : null;
    $('#wifi-off').hidden = !cur;
    $('#saved-note').textContent = p.profiles.length ? '' : __('The computer does not remember any Wi-Fi network.');
    $('#saved-list').innerHTML = p.profiles.map((n, i) => `<div class="net" data-i="${i}">
      <h3>${esc(n.ssid)}</h3>
      <div class="small muted">${esc(n.auth)}${n.auto ? __(', connects automatically') : ''}${n.hidden ? __(', hidden') : ''}${n.name === cur ? ` — <b class="st-ok">${__('connected')}</b>` : ''}</div>
      ${n.secured ? `<div class="pw"><code>••••••••</code><button class="btn link" data-show>${__('Show')}</button><button class="btn link" data-copy>${__('Copy')}</button></div>` :
        `<div class="small muted">${__('No password')}</div>`}
      <div class="row">${n.name !== cur ? `<button class="btn" data-connect>${__('Connect')}</button>` : ''}<button class="btn" data-qr>${__('QR for a phone')}</button><button class="btn link danger" data-del>${__('Forget')}</button></div></div>`).join('');
    $('#saved-list').profiles = p.profiles;
  } catch (e) { $('#saved-note').textContent = e.message; } finally { $('#load-saved').disabled = false; }
}
$('#load-saved').addEventListener('click', loadSaved);
$('#saved-list').addEventListener('click', async e => {
  const card = e.target.closest('.net');
  if (!card) return;
  const n = $('#saved-list').profiles[+card.dataset.i];
  const code = card.querySelector('code');
  // The password of ONE network is requested only when the user presses Show / Copy / QR; the list itself carries no passwords.
  const getPw = async () => {
    if (!n.secured) return '';
    const r = await api('/api/wifi/password', { name: n.name });
    if (r.password == null) { toast(__('The password is hidden: run the program as administrator to see it.')); return null; }
    return r.password;
  };
  if (e.target.hasAttribute('data-show')) {
    if (code.textContent.startsWith('•')) {
      const pw = await getPw();
      if (pw === null) return;
      code.textContent = pw; e.target.textContent = __('Hide');
    } else { code.textContent = '••••••••'; e.target.textContent = __('Show'); }
  }
  if (e.target.hasAttribute('data-copy')) {
    const pw = await getPw();
    if (pw === null) return;
    await navigator.clipboard.writeText(pw); toast(__('Password copied'));
  }
  if (e.target.hasAttribute('data-qr')) {
    const pw = await getPw();
    if (pw === null) return;
    $('#qr-title').textContent = n.ssid;
    $('#qr-box').innerHTML = QR.svg(QR.wifi(n.ssid, pw, n.auth), 4);
    $('#qr-dialog').showModal();
  }
  if (e.target.hasAttribute('data-connect')) {
    const r = await api('/api/wifi/connect', { name: n.name });
    toast(r.ok ? __('Connecting…') : r.message); setTimeout(loadSaved, 4000);
  }
  if (e.target.hasAttribute('data-del')) {
    if (!await confirmBox(__('Forget the network “{ssid}”? You will need the password to connect again.', {ssid: n.ssid}), __('Forget'))) return;
    const r = await api('/api/wifi/delete', { name: n.name });
    toast(r.ok ? __('Network forgotten') : r.message); loadSaved();
  }
});
$('#wifi-off').addEventListener('click', async () => { await api('/api/wifi/disconnect', {}); toast(__('Disconnected')); setTimeout(loadSaved, 1500); });
$('#new-connect').addEventListener('click', async () => {
  const ssid = $('#new-ssid').value.trim();
  if (!ssid) { $('#new-ssid').focus(); return; }
  $('#new-out').textContent = __('Connecting…');
  try {
    const r = await api('/api/wifi/add', { ssid, password: $('#new-pass').value, security: $('#new-sec').value });
    $('#new-out').textContent = r.ok ? __('Done. If the password is right, the connection will appear in a few seconds.') : r.message;
    if (r.ok) { $('#new-pass').value = ''; setTimeout(loadSaved, 5000); }
  } catch (e) { $('#new-out').textContent = e.message; }
});
pages.saved = () => { if (!$('#saved-list').children.length) loadSaved(); if (!airData) runAir(false).catch(() => {}); };

// ---------- трасса ----------
let mtrTimer = null, mtrSel = localStorage.getItem('airsweep-mtr') || 'router', mtrData = null;
const OWNER = { router: __('router'), home: __('home'), isp: __('provider'), beyond: __('beyond') };
const OWNER_SHORT = OWNER;
const OWNER_TITLE = { router: __('Your router'), home: __('Home network: a modem or a second router'), isp: __('First node of the provider'), beyond: __('Provider network or the internet') };
const ms = v => v == null ? '—' : fmt(v);
const pct = v => v == null ? '—' : fmt(v) + '%';
const winWord = s => s >= 3600 ? __('1 hour') : __('{min} min', {min: s / 60});
const ipName = (ip, name) => ip ? esc(ip) + (name && !name.includes(ip) && !name.includes(ip.replaceAll('.', '-')) ? `<small>${esc(name)}</small>` : '') : `<span class="muted">${__('no answer')}</span>`;

function renderMtr(m) {
  mtrData = m;
  $('#mtr-on').checked = m.on;
  const sel = m.targets.find(t => t.id === m.detail.id) || m.targets[0];
  $('#mtr-note').textContent = m.on ? __('Running since {since} · rounds: {rounds}', {since: dateTime(m.since), rounds: sel.rounds}) + (sel.error ? ` · ${sel.error}` : '') :
    sel.rounds ? __('Stopped · rounds: {rounds}', {rounds: sel.rounds}) : __('Switch on to check the path every 2 seconds.');
  $('#mtr-targets').innerHTML = m.targets.map(t => {
    const st = t.alarm ? 'bad' : !m.on || !t.rounds ? 'off' : t.reached ? 'ok' : 'warn';
    return `<button class="tab" role="tab" data-id="${esc(t.id)}" aria-selected="${t.id === sel.id}"><span class="dot bg-${st}"></span>${esc(t.label)}${t.ip && t.ip !== t.label ? ` <span class="muted small">${esc(t.ip)}</span>` : ''}${t.custom ? `<span class="x" data-remove="${esc(t.id)}" title="${esc(__('Remove target'))}" aria-label="${esc(__('Remove target'))}">×</span>` : ''}</button>`;
  }).join('');
  const alarms = m.targets.filter(t => t.alarm);
  $('#mtr-alarm').innerHTML = alarms.map(t => `<div class="note bad"><b>${__('Alarm: {label}', {label: esc(t.label)})}</b> ${__('— {alarm} over {window}', {alarm: esc(t.alarm), window: winWord(m.cfg.window)})}</div>`).join('');
  for (const [id, k] of [['#mtr-window', 'window'], ['#mtr-loss', 'loss'], ['#mtr-ms', 'ms']]) if (document.activeElement !== $(id)) $(id).value = m.cfg[k];
  $('#mtr-notify').checked = m.cfg.notify;

  // график и цифры за окно — только по самой цели
  const d = m.detail, css = getComputedStyle(document.documentElement);
  const series = [{ values: d.series.map(([t, v]) => ({ t, v })), color: css.getPropertyValue('--s3'), label: sel.label }];
  if (d.first.length) series.push({ values: d.first.map(([t, v]) => ({ t, v })), color: css.getPropertyValue('--s4'), label: __('Router') });
  draw($('#mtr-chart'), () => lineChart(series, {
    min: 0, w: $('#mtr-chart').clientWidth, t0: m.now - d.span, t1: m.now, thr: m.cfg.ms, title: __('Latency to the target'),
    marks: d.series.filter(p => p[1] == null).map(p => p[0]), xl: __('last {span}, ms; red ticks — loss', {span: winWord(d.span)}),
    empty: m.on ? (d.series.length ? __('The target does not answer.') : __('Collecting the first rounds…')) : __('Switch tracing on.'),
  }));
  const w = sel.window;
  const st = (v, lim) => v == null ? '' : v > lim ? 'st-bad' : '';
  $('#mtr-stats').innerHTML = `<div><span>${__('Now')}</span><b>${ms(d.series.at(-1)?.[1])}</b> ${__('ms')}</div>
    <div><span>${__('Average over {window}', {window: winWord(m.cfg.window)})}</span><b class="${st(w.avg, m.cfg.ms)}">${ms(w.avg)}</b> ${__('ms')}</div>
    <div><span>${__('Jitter')}</span><b>${ms(w.jitter)}</b> ${__('ms')}</div>
    <div><span>${__('Loss over {window}', {window: winWord(m.cfg.window)})}</span><b class="${st(w.loss, m.cfg.loss)}">${pct(w.loss)}</b></div>`;

  // таблица хопов: хвост молчащих узлов (после последнего ответившего) — одной строкой
  const hops = d.hops.filter(h => h.note !== 'gone'), gone = d.hops.length - hops.length;
  const row = h => {
    const cls = h.note === 'start' ? 'start' : h.note === 'silent' ? 'silent' : h.dest ? 'dest' : '';
    let loss = pct(h.loss), extra = '';
    if (h.note === 'silent') { loss = '—'; extra = `<small>${__('silent to ping — this is normal')}</small>`; }
    if (h.note === 'ratelimit') extra = `<small title="${esc(__('Packets get through further on: the node answers pings on a best-effort basis'))}">${__('not loss: passes further on')}</small>`;
    if (h.note === 'start') extra = `<small class="st-bad">${__('loss starts here')}</small>`;
    const lossCls = h.note === 'start' || (h.dest && h.loss > m.cfg.loss) ? 'st-bad' : '';
    const others = h.others.length ? `<small>${__('also: {others}', {others: h.others.map(esc).join(', ')})}</small>` : '';
    return `<tr class="${cls}"><td class="n">${h.ttl}</td><td>${ipName(h.ip, h.name)}${others}</td>
      <td title="${esc(OWNER_TITLE[h.owner])}">${h.dest ? `<span class="chip">${__('target')}</span>` : `<span class="long">${OWNER[h.owner]}</span><span class="short">${OWNER_SHORT[h.owner]}</span>`}</td>
      <td class="n ${lossCls}">${loss}${extra}</td><td class="n w2">${ms(h.last)}</td><td class="n">${ms(h.avg)}</td>
      <td class="n w1">${ms(h.best)}</td><td class="n w1">${ms(h.worst)}</td><td class="n w2">${ms(h.jitter)}</td><td class="n muted w1">${h.sent}</td></tr>`;
  };
  $('#mtr-table').innerHTML = hops.length ? `<tr><th>#</th><th>${__('Node')}</th><th>${__('Owner')}</th><th>${__('Loss')}</th><th class="w2">${__('Now')}</th><th>${__('Average')}</th><th class="w1">${__('Best')}</th><th class="w1">${__('Worst')}</th><th class="w2">${__('Jitter')}</th><th class="w1" title="${esc(__('Requests sent'))}">${__('Sent')}</th></tr>` +
    hops.map(row).join('') + (gone ? `<tr class="silent"><td></td><td colspan="9">${__('Further {gone} — the target was not reached', {gone: gone > 1 ? __('{gone} nodes do not answer', {gone: gone}) : __('a node does not answer')})}</td></tr>` : '')
    : `<tr><td class="empty">${m.on ? __('Collecting the first round…') : __('Tracing is off.')}</td></tr>`;

  const ev = [...m.events].reverse();
  $('#mtr-events').innerHTML = ev.length ? `<tr><th>${__('When')}</th><th>${__('Target')}</th><th>${__('What')}</th></tr>` + ev.map(e =>
    `<tr><td class="n">${dateTime(e.time)}</td><td>${esc(e.target)}</td><td class="${e.kind === 'alarm' ? 'st-bad' : e.kind === 'ok' ? 'st-ok' : ''}">${esc(e.text)}</td></tr>`).join('')
    : `<tr><td class="empty">${__('Nothing yet: the route has not changed and there were no alarms.')}</td></tr>`;
  setTraceDot(m.on, m.alarm);
}
function setTraceDot(on, alarm) { $('#dot-trace').className = alarm ? 'dot bg-bad' : on ? 'dot bg-ok' : 'dot'; }
async function mtrTick() {
  clearTimeout(mtrTimer);
  try { renderMtr(await api('/api/mtr?target=' + encodeURIComponent(mtrSel))); } catch (e) { /* ничего */ }
  mtrTimer = !$('#page-trace').hidden ? setTimeout(mtrTick, 2000) : null;
}
$('#mtr-on').addEventListener('change', async e => renderMtr(await api('/api/mtr?target=' + encodeURIComponent(mtrSel), { on: e.target.checked })));
$('#mtr-targets').addEventListener('click', async e => {
  const rm = e.target.closest('[data-remove]');
  if (rm) {
    e.stopPropagation();
    await api('/api/mtr/target', { remove: rm.dataset.remove });
    if (mtrSel === rm.dataset.remove) mtrSel = 'router';
  } else {
    const b = e.target.closest('.tab');
    if (!b) return;
    mtrSel = b.dataset.id;
  }
  localStorage.setItem('airsweep-mtr', mtrSel);
  mtrTick();
});
async function mtrAdd() {
  const host = $('#mtr-host').value.trim();
  if (!host) return;
  try {
    await api('/api/mtr/target', { add: host });
    mtrSel = host.toLowerCase(); localStorage.setItem('airsweep-mtr', mtrSel);
    $('#mtr-host').value = '';
    mtrTick();
  } catch (e) { toast(e.message); }
}
$('#mtr-add').addEventListener('click', mtrAdd);
$('#mtr-host').addEventListener('keydown', e => { if (e.key === 'Enter') mtrAdd(); });
for (const id of ['#mtr-window', '#mtr-loss', '#mtr-ms', '#mtr-notify']) $(id).addEventListener('change', async () => {
  try {
    await api('/api/mtr/settings', { window: +$('#mtr-window').value, loss: +$('#mtr-loss').value, ms: +$('#mtr-ms').value, notify: $('#mtr-notify').checked });
    mtrTick();
  } catch (e) { toast(e.message); }
});
$('#mtr-notify-test').addEventListener('click', () => api('/api/mtr/notify-test', {}).then(() => toast(__('Notification sent — it will appear in the corner of the screen'))).catch(e => toast(e.message)));
$('#mon-report').addEventListener('click', async () => {
  $('#mon-report').disabled = true;
  try { const r = await api('/api/mtr/report', {}); toast(__('Report saved: ') + r.path); } catch (e) { toast(e.message); } finally { $('#mon-report').disabled = false; }
});
$('#mtr-report').addEventListener('click', async () => {
  $('#mtr-report').disabled = true;
  try { const r = await api('/api/mtr/report', {}); toast(__('Report saved: ') + r.path); } catch (e) { toast(e.message); } finally { $('#mtr-report').disabled = false; }
});
$('#mtr-reset').addEventListener('click', async () => { await api('/api/mtr/reset', {}); mtrTick(); });
$('#mtr-clear').addEventListener('click', async () => {
  if (!await confirmBox(__('Clear the list of trace events?'), __('Clear'))) return;
  await api('/api/mtr/clear', {}); mtrTick();
});
$('#mtr-copy').addEventListener('click', async () => {
  if (!mtrData) return;
  const sel = mtrData.targets.find(t => t.id === mtrData.detail.id);
  const n = v => v == null ? '—' : String(v);
  const lines = mtrData.detail.hops.filter(h => h.note !== 'gone').map(h =>
    `${String(h.ttl).padStart(2)}. ${(h.ip || '???').padEnd(15)} ${__('loss')} ${h.note === 'silent' ? '—' : n(h.loss) + '%'}  ${__('avg')} ${n(h.avg)} ${__('ms')}  ${__('best')} ${n(h.best)}  ${__('worst')} ${n(h.worst)}  ${__('jitter')} ${n(h.jitter)}${h.name ? '  ' + h.name : ''}${h.note === 'start' ? __('  <- loss starts here') : ''}`);
  const ev = mtrData.events.slice(-20).map(e => `${new Date(e.time * 1000).toLocaleString(LOCALE)} ${e.target}: ${e.text}`);
  await navigator.clipboard.writeText(__('Trace to {label} ({ip}), rounds: {rounds}\n{lines}', {label: sel.label, ip: sel.ip || '', rounds: sel.rounds, lines: lines.join('\n')}) + (ev.length ? __('\n\nEvents:\n{ev}', {ev: ev.join('\n')}) : ''));
  toast(__('Trace copied'));
});
pages.trace = () => { if (!mtrTimer) mtrTick(); };

// ---------- обрывы ----------
function traceCell(e) {
  const tr = e.trace;
  if (!tr) return e.end ? '<span class="muted">—</span>' : `<span class="muted">${__('taking the trace…')}</span>`;
  const s = tr.stop || {};
  const word = s.owner ? `<b class="${s.owner === 'router' || s.owner === 'home' ? 'st-bad' : 'st-warn'}">${OWNER_TITLE[s.owner]}</b>` : `<b class="st-ok">${__('the trace got through')}</b>`;
  const hops = tr.hops.map(h => `<li class="${h.ok ? '' : 'st-bad'}">${h.ttl}. ${h.ip ? esc(h.ip) : h.ttl === s.ttl && s.ip ? `* * * <span class="muted">${__('(usually {ip})', {ip: esc(s.ip)})}</span>` : '* * *'}${h.name ? ` <span class="muted">${esc(h.name)}</span>` : ''} — ${h.ok ? fmt(h.avg) + __(' ms') : __('no answer')}</li>`).join('');
  return `<details data-k="${e.start}"><summary>${word}</summary><p class="small" style="margin:6px 0 0">${esc(s.text || '')}</p><ol class="hops">${hops}</ol>
    <p class="small muted" style="margin:4px 0 0">${__('Trace to {target} at {tr}', {target: esc(tr.target), tr: time(tr.time)})}</p></details>`;
}

let monTimer = null;
function renderMonitor(m) {
  $('#mon-on').checked = m.on;
  $('#mon-up').textContent = m.uptime != null ? fmt(m.uptime, 2) + '%' : '—';
  $('#mon-r').textContent = m.avg_router != null ? fmt(m.avg_router) + __(' ms') : '—';
  $('#mon-i').textContent = m.avg_internet != null ? fmt(m.avg_internet) + __(' ms') : '—';
  $('#mon-since').textContent = m.since ? dateTime(m.since) : '—';
  const now = Date.now() / 1000, bins = 180, span = 1800, per = span / bins;
  const cells = Array.from({ length: bins }, () => null);
  for (const [t, r, i] of m.samples) {
    const k = Math.floor((t - (now - span)) / per);
    if (k < 0 || k >= bins) continue;
    const v = r == null ? 'r' : i == null ? 'i' : 'g';
    if (cells[k] !== 'r' && !(cells[k] === 'i' && v === 'g')) cells[k] = v;
  }
  $('#mon-strip').innerHTML = cells.map(c => `<i class="${c === null ? 'e' : c === 'g' ? '' : c}"></i>`).join('');
  const ev = [...m.events].reverse();
  const opened = new Set($$('#mon-table details[open]').map(d => d.dataset.k));  // таблица перерисовывается раз в 2 с
  $('#mon-table').innerHTML = ev.length ? `<tr><th>${__('Start')}</th><th>${__('Lasted')}</th><th>${__('Where')}</th><th>${__('Where the answer vanished')}</th></tr>` + ev.map(e => {
    const dur = (e.end || now) - e.start;
    const d = dur < 60 ? __('{s} s', {s: Math.round(dur)}) : dur < 3600 ? __('{dur} min {dur2} s', {dur: Math.floor(dur / 60), dur2: Math.round(dur % 60)}) : __('{dur} h {dur2} min', {dur: Math.floor(dur / 3600), dur2: Math.round(dur % 3600 / 60)});
    return `<tr><td>${dateTime(e.start)}</td><td class="n">${d}${e.end ? '' : ` <span class="chip bad">${__('now')}</span>`}</td>
      <td class="${e.kind === 'router' ? 'st-bad' : 'st-warn'}">${e.kind === 'router' ? __('no link to the router (at home)') : __('no internet (at the provider)')}</td><td>${traceCell(e)}</td></tr>`;
  }).join('') : `<tr><td class="empty">${__('There were no outages.')}</td></tr>`;
  $$('#mon-table details').forEach(d => { if (opened.has(d.dataset.k)) d.open = true; });
  $('#mon-table').events = ev;
  const open = m.events.some(e => !e.end);
  $('#dot-drops').className = open ? 'dot bg-bad' : m.on ? 'dot bg-ok' : 'dot';
  $('#mon-notify').checked = m.notify;
  $('#mon-tcp').textContent = m.on && m.tcp ? __('Ping to the internet does not get through — checking over TCP') : '';
}

const MONTHS = [__('Jan'), __('Feb'), __('Mar'), __('Apr'), __('May'), __('Jun'), __('Jul'), __('Aug'), __('Sep'), __('Oct'), __('Nov'), __('Dec')];
function renderCalendar(days) {
  const st = u => u == null ? 'e' : u >= 99.9 ? 'ok' : u >= 99 ? 'warn' : 'bad';
  // недели с понедельника: пустые клетки до первого дня
  const first = new Date(days[0].day + 'T12:00'), pad = (first.getDay() + 6) % 7;
  $('#mon-cal').innerHTML = [__('Mon'), __('Tue'), __('Wed'), __('Thu'), __('Fri'), __('Sat'), __('Sun')].map(d => `<b>${d}</b>`).join('') +
    '<i class="pad"></i>'.repeat(pad) + days.map(d => {
      const dt = new Date(d.day + 'T12:00'), label = `${dt.getDate()} ${MONTHS[dt.getMonth()]}`;
      const tip = d.uptime == null ? __('{label}: not watched', {label: label}) : __('{label}: connection {uptime}% of {watched} watched', {label: label, uptime: fmt(d.uptime, 2), watched: dur(d.watched)}) +
        (d.down_r ? __(', no router for {down_r}', {down_r: dur(d.down_r)}) : '') + (d.down_i ? __(', no internet for {down_i}', {down_i: dur(d.down_i)}) : '') + (d.drops ? __(', outages: {drops}', {drops: d.drops}) : '');
      return `<i class="d-${st(d.uptime)}" title="${esc(tip)}"><span>${dt.getDate()}</span>${d.uptime == null ? '' : `<small>${d.uptime >= 99.995 ? '100' : fmt(d.uptime, d.uptime >= 99 ? 2 : 1)}%</small>`}</i>`;
    }).join('');
  const week = days.slice(-7).filter(d => d.uptime != null);
  const w = week.reduce((a, d) => a + d.watched, 0), down = week.reduce((a, d) => a + d.down_r + d.down_i, 0);
  $('#cal-week').textContent = w ? __('Last 7 days: connection {w}%, outages {drops}, down {down}', {w: fmt(100 - down * 100 / w, 2), drops: days.slice(-7).reduce((a, d) => a + d.drops, 0), down: dur(down)}) : '';
}
let calTime = 0;
async function monTick() {
  try {
    renderMonitor(await api('/api/monitor'));
    if (Date.now() - calTime > 60000) { calTime = Date.now(); renderCalendar((await api('/api/uptime')).days); }
  } catch (e) { /* ничего */ }
  if (!$('#page-drops').hidden) monTimer = setTimeout(monTick, 2000); else monTimer = null;
}
$('#mon-on').addEventListener('change', async e => renderMonitor(await api('/api/monitor', { on: e.target.checked })));
$('#mon-notify').addEventListener('change', async e => renderMonitor(await api('/api/monitor', { notify: e.target.checked })));
$('#mon-clear').addEventListener('click', async () => {
  if (!await confirmBox(__('Clear the outage log?'), __('Clear'))) return;
  await api('/api/monitor/clear', {}); monTick();
});
$('#mon-copy').addEventListener('click', async () => {
  const ev = $('#mon-table').events || [];
  if (!ev.length) { toast(__('The log is empty')); return; }
  const lines = ev.map(e => `${new Date(e.start * 1000).toLocaleString(LOCALE)} — ${e.end ? new Date(e.end * 1000).toLocaleTimeString(LOCALE) : __('ongoing')}: ${e.kind === 'router' ? __('no link to the router') : __('no internet while the router works')}` +
    (e.trace?.stop?.owner ? __('. Trace to {target}: {text}', {target: e.trace.target, text: e.trace.stop.text}) : ''));
  await navigator.clipboard.writeText(__('Connection outage log\n') + lines.join('\n'));
  toast(__('Log copied — you can paste it into the provider chat'));
});
pages.drops = () => { calTime = 0; if (!monTimer) monTick(); };

// ---------- починка ----------
async function openRouter() {
  try {
    const o = await api('/api/overview');
    if (!o.primary?.gateway) { toast(__('Router not found')); return; }
    await api('/api/open', { url: `http://${o.primary.gateway}/` });
  } catch (e) { toast(e.message); }
}
$('#open-router').addEventListener('click', openRouter);
$$('[data-fix]').forEach(b => b.addEventListener('click', async () => {
  const action = b.dataset.fix, out = b.closest('.fix').querySelector('.out');
  if (action === 'reset' && !await confirmBox(__('Reset the Windows network settings? A restart is needed afterwards, and VPN and manual settings will have to be set up again.'), __('Reset'))) return;
  const body = { action };
  if (action === 'dns') { const v = $('#dns-choice').value; body.servers = v === 'auto' ? 'auto' : v.split(','); }
  b.disabled = true; out.textContent = __('Working…'); out.className = 'out muted';
  try {
    const r = await api('/api/fix', body);
    out.textContent = r.message; out.className = 'out ' + (r.ok ? 'st-ok' : 'st-bad');
  } catch (e) { out.textContent = e.message; out.className = 'out st-bad'; } finally { b.disabled = false; }
}));

// ---------- почему не открывается сайт ----------
const LAYER_ST = { ok: 'ok', bad: 'bad', off: 'off' };
async function runLayers() {
  const site = $('#layers-site').value.trim(), out = $('#layers-out'), b = $('#layers-run');
  if (!site) { $('#layers-site').focus(); return; }
  b.disabled = true; out.className = 'out muted'; out.textContent = __('Checking step by step… (up to 20 seconds)');
  try {
    const r = await api('/api/layers', { site });
    const cls = r.verdict.kind === 'ok' ? 'st-ok' : r.verdict.kind === 'nxdomain' ? 'st-warn' : 'st-bad';
    out.className = 'out';
    out.innerHTML = `<div class="${cls}" style="margin:4px 0 0;font-weight:600">${esc(r.verdict.text)}</div>
      <dl class="layers">${r.steps.map(s => `<dt class="${LAYER_ST[s.status]}">${esc(s.layer)}</dt><dd>${esc(s.text)}</dd>`).join('')}</dl>`;
  } catch (e) { out.className = 'out st-bad'; out.textContent = e.message; } finally { b.disabled = false; }
}
$('#layers-run').addEventListener('click', runLayers);
$('#layers-site').addEventListener('keydown', e => { if (e.key === 'Enter') runLayers(); });

// ---------- UPnP ----------
$('#upnp-run').addEventListener('click', async () => {
  const b = $('#upnp-run'), out = $('#upnp-out');
  b.disabled = true; out.innerHTML = `<p class="small muted">${__('Asking the router…')}</p>`;
  try {
    const [u, d] = await Promise.all([api('/api/upnp', {}), api('/api/devices')]);
    const names = Object.fromEntries((d.devices || []).map(x => [x.ip, x.name || x.hostname || x.vendor || '']));
    if (!u.found) { out.innerHTML = `<p class="small">${__('UPnP is off on the router or it does not answer — programs cannot open ports on their own. That is safer; if games complain about a “strict NAT”, switch UPnP on in the router settings.')}</p>`; return; }
    const head = `<p class="small" style="margin:10px 0 6px">${esc([u.maker, u.model].filter(Boolean).join(' ') || u.name || __('Router'))}${u.wan_ip ? `${__(', router address on the provider network:')} <span class="num">${esc(u.wan_ip)}</span>` : ''}</p>`;
    const risky = { 21: 1, 22: 1, 23: 1, 445: 1, 3389: 1, 5900: 1, 554: 1, 5555: 1 };
    out.innerHTML = head + (u.mappings.length ? `<div class="table-wrap"><table><tr><th>${__('From outside')}</th><th>${__('To')}</th><th>${__('Device')}</th><th>${__('Opened by')}</th><th>${__('Lease')}</th></tr>` +
      u.mappings.map(m => `<tr><td class="n">${m.ext} ${esc(m.proto)}</td><td class="n${risky[m.port] ? ' st-bad' : ''}">${esc(m.client)}:${m.port}</td>
        <td>${esc(names[m.client] || '—')}</td><td>${esc(m.desc || '—')}${m.enabled ? '' : ` <span class="chip">${__('off')}</span>`}</td>
        <td class="muted">${m.lease ? dur(m.lease) : __('permanent')}</td></tr>`).join('') + '</table></div>'
      : `<p class="small muted">${__('No forwarded ports — nobody from the internet can reach your devices.')}</p>`) + (u.error ? `<p class="small st-warn">${esc(u.error)}</p>` : '');
  } catch (e) { out.innerHTML = `<p class="small st-bad">${esc(e.message)}</p>`; } finally { b.disabled = false; }
});
const dur = s => s < 60 ? __('{s} s', {s}) : s < 3600 ? __('{min} min', {min: Math.round(s / 60)}) : __('{h} h', {h: fmt(s / 3600)});

pages.about = () => {};

// ---------- самообновление ----------
// The server compares VERSION with the latest GitHub release in the background (updater.py). A banner appears when
// there is a newer one; "Update" downloads it, replaces the files and restarts the program, and this page reloads itself.
async function checkUpdate(tries = 0) {
  try {
    const u = await api('/api/update');
    if (u.available) return showUpdate(u);
    if (u.checking && tries < 10) setTimeout(() => checkUpdate(tries + 1), 3000);   // GitHub has not answered yet
  } catch (e) { /* offline: not a problem */ }
}
function showUpdate(u) {
  try { if (localStorage.getItem('airsweep-updskip') === u.latest) return; } catch (e) { /* storage may be blocked */ }
  const bar = $('#upd'), txt = $('#upd-text'), news = $('#upd-news'), go = $('#upd-go'), later = $('#upd-later');
  txt.innerHTML = __('Version {latest} is available (you have {current}). Update?', { latest: `<b>${esc(u.latest)}</b>`, current: esc(u.current) });
  const list = (u.news || []).map(esc).join(' · ');
  news.innerHTML = list ? __("What's new: {list}", { list }) : '';
  news.hidden = !list;
  bar.hidden = false;
  later.onclick = () => { try { localStorage.setItem('airsweep-updskip', u.latest); } catch (e) { /* ignore */ } bar.hidden = true; };
  go.onclick = async () => {
    go.disabled = later.disabled = true;
    news.hidden = true;
    txt.textContent = __('Downloading version {v} and replacing the files…', { v: u.latest });
    try {
      await api('/api/update/apply', {});
    } catch (e) {
      txt.innerHTML = `<span class="st-bad">${esc(e.message)}</span>`;
      go.disabled = later.disabled = false;
      return;
    }
    txt.textContent = __('Updated, restarting the program…');
    go.hidden = later.hidden = true;
    let down = false;   // wait until the old server stops and the new one answers
    for (let i = 0; i < 90; i++) {
      await new Promise(res => setTimeout(res, 1000));
      try { await fetch('/api/ping', { cache: 'no-store' }); if (down) return location.reload(); } catch (e) { down = true; }
    }
    txt.innerHTML = `<span class="st-bad">${esc(__('The program did not answer after the restart. Start it with the Airsweep shortcut.'))}</span>`;
  };
}
setTimeout(checkUpdate, 1500);

// ---------- старт ----------
(async () => {
  try {
    const st = await api('/api/status');
    $('#ver').textContent = __('Version ') + st.version;
    $('#about-ver').textContent = st.version;
    if (st.monitor) $('#dot-drops').className = 'dot bg-ok';
    setTraceDot(st.mtr, st.mtr_alarm);
    setDevDot(st.devices_alarm);
  } catch (e) { /* сервер ещё поднимается */ }
  const start = (location.hash || '#home').slice(1);
  go(pages[start] ? start : 'home');
  // связь с сервером (иначе он решит, что окно закрыто) и заодно точка тревоги трассы в меню
  setInterval(() => api('/api/status?hidden=' + (document.hidden ? 1 : 0)).then(st => { setTraceDot(st.mtr, st.mtr_alarm); setDevDot(st.devices_alarm); }).catch(() => {}), 10000);
  document.addEventListener('visibilitychange', () => api('/api/visible', { hidden: document.hidden }).catch(() => {}));
})();
