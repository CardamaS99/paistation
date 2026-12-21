'use strict';
/* PAIStation console UI: boot, library, game page and settings, fed by server.py. */

const app = document.getElementById('app');
const DEFAULT_ACCENT = '#3D6BFF';
const BAR = 48;

// ── Helpers ──────────────────────────────────────────────────────

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const nf1 = new Intl.NumberFormat(LOCALE, { maximumFractionDigits: 1 });
const pad2 = (n) => String(n).padStart(2, '0');

function bytes(n) {
  if (n == null) return '—';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0;
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
  return `${nf1.format(n)} ${units[i]}`;
}

function duration(sec) {
  if (!sec) return null;
  const m = Math.round(sec / 60);
  if (m < 1) return t('under 1 min');
  if (m < 60) return `${m} min`;
  const h = Math.floor(m / 60);
  return m % 60 ? `${h} h ${m % 60} min` : `${h} h`;
}

function when(ts) {
  if (!ts) return null;
  const d = new Date(ts * 1000);
  const day = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate());
  const diff = Math.round((day(new Date()) - day(d)) / 864e5);
  const hm = d.toLocaleTimeString(LOCALE, { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
  if (diff <= 0) return t('Today · {time}', { time: hm });
  if (diff === 1) return t('Yesterday · {time}', { time: hm });
  if (diff < 7) return t('{n} days ago', { n: diff });
  return d.toLocaleDateString(LOCALE, { day: 'numeric', month: 'short' });
}

function uptime(sec) {
  const d = Math.floor(sec / 86400), h = Math.floor(sec % 86400 / 3600), m = Math.floor(sec % 3600 / 60);
  return d ? `${d} d ${h} h` : h ? `${h} h ${m} min` : `${m} min`;
}

// Text colour that reads on a given background (WCAG relative luminance)
function ink(hex) {
  const c = hex.replace('#', '').match(/../g).map((x) => parseInt(x, 16) / 255)
    .map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
  return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2] > 0.3 ? '#0A0A0B' : '#F4F4F1';
}

const api = {
  async get(path) {
    const r = await fetch(path, { cache: 'no-store' });
    if (!r.ok) throw new Error(`${path}: ${r.status}`);
    return r.json();
  },
  async post(path, body) {
    const r = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.error || `Error ${r.status}`);
    return data;
  },
};

// ── State ────────────────────────────────────────────────────────

const S = {
  view: 'boot', lib: null, status: null, sys: null,
  tab: 'all', sel: 0, game: null, section: 'library',
  colors: {}, accent: DEFAULT_ACCENT, focus: -1, confirm: null, ctab: 'ps2', ctlEdit: null,
  boot: 0, bootReady: false, toast: null,
  pausePanel: null,  // a settings section opened from the pause menu (controls, Bluetooth)
};

const sysOf = (id) => S.lib?.systems.find((s) => s.id === id);
const gameOf = (id) => S.lib?.games.find((g) => g.id === id);
const running = () => S.status?.running || null;
const paused = () => !!S.status?.running?.paused;

// Regions come from the server in English, maybe with the video standard: "Europe · PAL"
const region = (text) => text.split(' · ').map((part) => t(part)).join(' · ');

function tabs() {
  const list = [{ id: 'all', label: t('All') }];
  for (const s of S.lib?.systems || []) {
    if (s.emulator.installed || s.count) list.push({ id: s.id, label: s.short, color: s.color });
  }
  list.push({ id: 'fav', label: t('Favorites') });
  return list;
}

function shelf() {
  let games = (S.lib?.games || []).filter((g) => !g.hidden);
  if (S.tab === 'fav') games = games.filter((g) => g.favorite);
  else if (S.tab !== 'all') games = games.filter((g) => g.system === S.tab);
  return games.sort((a, b) => (b.last || 0) - (a.last || 0) || a.title.localeCompare(b.title, LANG));
}

function current() {
  if (S.view === 'game') return gameOf(S.game);
  const games = shelf();
  S.sel = Math.max(0, Math.min(S.sel, games.length - 1));
  return games[S.sel];
}

// ── Colour from cover art ────────────────────────────────────────

function vivid(r, g, b) {
  r /= 255; g /= 255; b /= 255;
  const max = Math.max(r, g, b), min = Math.min(r, g, b);
  let h = 0, s = 0;
  const l = (max + min) / 2;
  if (max !== min) {
    const d = max - min;
    s = l > 0.5 ? d / (2 - max - min) : d / (max + min);
    h = max === r ? (g - b) / d + (g < b ? 6 : 0) : max === g ? (b - r) / d + 2 : (r - g) / d + 4;
    h /= 6;
  }
  s = Math.min(0.95, Math.max(0.6, s));
  const L = Math.min(0.62, Math.max(0.52, l));
  const q = L < 0.5 ? L * (1 + s) : L + s - L * s, p = 2 * L - q;
  const hue = (t) => {
    t = (t + 1) % 1;
    const v = t < 1 / 6 ? p + (q - p) * 6 * t : t < 1 / 2 ? q : t < 2 / 3 ? p + (q - p) * (2 / 3 - t) * 6 : p;
    return pad2(Math.round(v * 255).toString(16));
  };
  return `#${hue(h + 1 / 3)}${hue(h)}${hue(h - 1 / 3)}`.toUpperCase();
}

// Most prominent saturated hue of an image (hue histogram weighted by saturation and brightness)
function coverColor(src) {
  return new Promise((resolve) => {
    const img = new Image();
    img.onload = () => {
      const c = document.createElement('canvas');
      c.width = c.height = 48;
      const ctx = c.getContext('2d', { willReadFrequently: true });
      ctx.drawImage(img, 0, 0, 48, 48);
      const px = ctx.getImageData(0, 0, 48, 48).data;
      const bins = Array.from({ length: 18 }, () => ({ w: 0, r: 0, g: 0, b: 0 }));
      for (let i = 0; i < px.length; i += 4) {
        const r = px[i], g = px[i + 1], b = px[i + 2];
        const max = Math.max(r, g, b), min = Math.min(r, g, b);
        const sat = max ? (max - min) / max : 0;
        if (sat < 0.35 || max < 70) continue;
        let h = max === min ? 0 : max === r ? (g - b) / (max - min) : max === g ? 2 + (b - r) / (max - min) : 4 + (r - g) / (max - min);
        h = ((h * 60) + 360) % 360;
        const bin = bins[Math.floor(h / 20)], w = sat * max;
        bin.w += w; bin.r += r * w; bin.g += g * w; bin.b += b * w;
      }
      const top = bins.reduce((a, b) => (b.w > a.w ? b : a));
      resolve(top.w ? vivid(top.r / top.w, top.g / top.w, top.b / top.w) : null);
    };
    img.onerror = () => resolve(null);
    img.src = src;
  });
}

function setAccent(color) {
  S.accent = color || DEFAULT_ACCENT;
  app.style.setProperty('--accent', S.accent);
  app.style.setProperty('--accent-ink', ink(S.accent));
}

async function accentFor(game) {
  if (!game) return setAccent(DEFAULT_ACCENT);
  const fallback = sysOf(game.system)?.color || DEFAULT_ACCENT;
  if (!(game.id in S.colors)) {
    setAccent(fallback);
    S.colors[game.id] = game.art.boxart ? await coverColor(game.art.boxart) : null;
  }
  if (current()?.id === game.id) setAccent(S.colors[game.id] || fallback);
}

// ── Icons ────────────────────────────────────────────────────────

const I = {
  wifi: '<svg width="20" height="16" viewBox="0 0 20 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"><path d="M1.5 5.5C6.5 1 13.5 1 18.5 5.5"/><path d="M4.5 8.6C8 5.8 12 5.8 15.5 8.6"/><path d="M7.5 11.6C9 10.5 11 10.5 12.5 11.6"/><circle cx="10" cy="14.2" r=".9" fill="currentColor" stroke="none"/></svg>',
  wifiOff: '<svg width="20" height="16" viewBox="0 0 20 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"><path d="M1.5 5.5C6.5 1 13.5 1 18.5 5.5"/><path d="M4.5 8.6C8 5.8 12 5.8 15.5 8.6"/><circle cx="10" cy="14.2" r=".9" fill="currentColor" stroke="none"/><path d="M3 1l14 14"/></svg>',
  eth: '<svg width="20" height="16" viewBox="0 0 20 16" fill="none" stroke="currentColor" stroke-width="1.6"><rect x="3" y="1.5" width="14" height="9"/><path d="M6.5 10.5v4M10 10.5v4M13.5 10.5v4M7 5.5h6"/></svg>',
  sliders: '<svg width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"><path d="M2 5H18M2 10H18M2 15H18"/><circle cx="6" cy="5" r="2" fill="#0A0A0B"/><circle cx="13" cy="10" r="2" fill="#0A0A0B"/><circle cx="8" cy="15" r="2" fill="#0A0A0B"/></svg>',
  phone: '<svg width="12" height="16" viewBox="0 0 12 16" fill="none" stroke="currentColor" stroke-width="1.5"><rect x="1" y=".75" width="10" height="14.5" rx="2"/><path d="M4.5 12.6h3" stroke-linecap="round"/></svg>',
  headphones: '<svg width="18" height="16" viewBox="0 0 18 16" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M2 11V8.5a7 7 0 0 1 14 0V11"/><rect x="1.5" y="9.5" width="3.5" height="5.5" rx="1" fill="currentColor"/><rect x="13" y="9.5" width="3.5" height="5.5" rx="1" fill="currentColor"/></svg>',
  speaker: '<svg width="18" height="16" viewBox="0 0 18 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"><path d="M1.5 5.5h3l4-3.5v12l-4-3.5h-3z"/><path d="M11.5 5a4 4 0 0 1 0 6M13.8 2.8a7 7 0 0 1 0 10.4" stroke-linecap="round"/></svg>',
  temp: '<svg width="10" height="16" viewBox="0 0 10 16" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M3 9.6V2.5a2 2 0 0 1 4 0v7.1a3.5 3.5 0 1 1-4 0z"/><path d="M5 11.6V6.5" stroke-width="2"/></svg>',
  star: (on, size = 20) => `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="${on ? 'currentColor' : 'none'}" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"><path d="M12 2.8l2.8 6 6.5.7-4.9 4.4 1.4 6.4L12 17l-5.8 3.3 1.4-6.4-4.9-4.4 6.5-.7z"/></svg>`,
};

function batteryIcon(b) {
  const fill = Math.max(1, Math.round(17.5 * b.percent / 100));
  const color = b.percent <= 15 ? 'var(--bad)' : b.percent <= 35 ? 'var(--warn)' : 'currentColor';
  const bolt = b.external ? '<path d="M12.8 1.2L8.4 7.6h3.1l-1.3 5.2 4.6-6.6h-3.1z" fill="var(--warn)" stroke="#0A0A0B" stroke-width=".9"/>' : '';
  return `<svg width="26" height="14" viewBox="0 0 26 14"><rect x=".75" y=".75" width="21.5" height="12.5" rx="2" fill="none" stroke="currentColor" stroke-width="1.5"/><rect x="2.5" y="2.5" width="${fill}" height="9" fill="${color}"/><rect x="23.4" y="4.5" width="2" height="5" rx="1" fill="currentColor"/>${bolt}</svg>`;
}

const levelColor = (p) => (p <= 15 ? 'var(--bad)' : p <= 35 ? 'var(--warn)' : 'var(--ok)');

// ── Shared chrome ────────────────────────────────────────────────

const clock = () => new Date().toLocaleTimeString(LOCALE, { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });

function statusHTML() {
  const st = S.status;
  let out = '';
  if (st) {
    const n = st.network;
    const icon = n.wifi?.connected ? I.wifi : n.ethernet ? I.eth : I.wifiOff;
    out += `<span class="net${n.online ? '' : ' off'}">${icon}</span>`;
    if (st.sound?.headphones) out += `<span class="phones" title="${esc(st.sound.output || '')}">${I.headphones}</span>`;
    if (st.phones) out += `<span class="phones">${I.phone}<span>${st.phones}</span></span>`;
    if (st.temp != null) out += `<span class="temp${st.temp >= 75 ? ' bad' : st.temp >= 65 ? ' warn' : ''}">${I.temp}<span>${st.temp} °C</span></span>`;
    if (st.battery) out += `<span class="batt">${batteryIcon(st.battery)}<span>${st.battery.percent} %</span></span>`;
  }
  return `${out}<span id="clock">${clock()}</span>`;
}

const topBar = (middle, right = '') => `<header class="top"><div class="logo" data-hold="reload"><b>PAIStation</b><span>01</span></div>${middle}<div class="spacer"></div><div class="status" id="status">${statusHTML()}</div>${right}</header>`;

function hint([key, text, act]) {
  const k = key.length === 1 ? `<span class="key round${key === 'A' ? ' solid' : ''}">${key}</span>` : `<span class="key">${key}</span>`;
  return `<button class="hint"${act ? ` data-act="${act}"` : ''}>${k}${esc(text)}</button>`;
}
const hints = (left, right = []) => `<footer class="hints">${left.map(hint).join('')}<div class="spacer"></div>${right.map(hint).join('')}</footer>`;

const sysStyle = (s) => `--c:${s.color};--ink:${ink(s.color)}`;

function generated(g, initialsOnly = false) {
  const s = sysOf(g.system);
  const kinds = ['rings', 'stripes', 'dots', 'diag'];
  const kind = kinds[[...g.id].reduce((a, c) => a + c.charCodeAt(0), 0) % kinds.length];
  const letters = g.title.replace(/^(the|el|la|los|las)\s+/i, '').replace(/[^\p{L}\p{N} ]/gu, '').split(/\s+/).map((w) => w[0]).join('').slice(0, 2).toUpperCase();
  return `<div class="pattern ${kind}" style="${sysStyle(s)}"></div>${initialsOnly ? '' : `<div class="initials">${esc(letters)}</div>`}`;
}

// ── Views ────────────────────────────────────────────────────────

function viewBoot() {
  const systems = (S.lib?.systems || []).filter((s) => s.emulator.installed);
  const found = (S.lib?.games || []).filter((g) => !g.hidden).length;
  const model = (S.sys?.model || 'Raspberry Pi').replace(/\s+Model.*$/, '').toUpperCase();
  const board = S.status?.battery ? ` · ${S.status.battery.board.toUpperCase()}` : '';
  const colors = systems.length ? systems.map((s) => s.color) : ['#F4F4F1'];
  const label = S.lib
    ? t('Looking for games · {found} in {systems}', { found: tn(found, '{n} game found', '{n} games found'), systems: tn(systems.length, '{n} system', '{n} systems') })
    : t('Looking for games…');
  const segs = Array.from({ length: BAR }, (_, i) => `<i class="${i < S.boot ? 'on c' : ''}" style="--c:${colors[Math.floor(i / BAR * colors.length)]}"></i>`).join('');
  const orbit = systems.map((s, i) => {
    const a = (-30 + i * 52) * Math.PI / 180, r = [150, 230, 310][i % 3];  // one planet per system, on the rings
    return `<circle cx="${280 + r * Math.cos(a)}" cy="${280 + r * Math.sin(a)}" r="${i ? 14 : 22}" fill="${s.color}"/>`;
  }).join('');
  return `<div class="screen boot">
    <svg class="rings" viewBox="0 0 560 560" fill="none" stroke="#2A2A2C">${[60, 150, 230, 310].map((r) => `<circle cx="280" cy="280" r="${r}"/>`).join('')}<circle cx="280" cy="280" r="32" fill="#F4F4F1" stroke="none"/>${orbit}</svg>
    <div class="hw">${esc(model + board)}<br>${esc(systems.map((s) => s.short).join(' · ') || '—')}</div>
    <div class="brand"><b>PAIStation</b><span>01</span></div>
    <p class="tag">${t('Handheld emulation console')}</p>
    <div class="bar" id="bootbar">${segs}</div>
    <div class="foot"><span class="mono">${esc(label)}</span><button class="enter${S.bootReady ? ' show' : ''}" data-act="enter"><span class="key">A</span>${t('ENTER')}</button></div>
  </div>`;
}

function heroArt(g, total) {
  const s = sysOf(g.system);
  const counter = `<span class="counter">${pad2(S.sel + 1)} / ${pad2(total)}</span>`;
  if (!g.art.boxart) return `<div class="hero-art">${generated(g)}${counter}</div>`;
  return `<div class="hero-art"><div class="blur" style="background-image:url('${g.art.boxart}')"></div><div class="shade"></div>
    <img class="cover" src="${g.art.boxart}" alt=""><span class="sysbadge" style="${sysStyle(s)}">${esc(s.short)}</span>${counter}<i class="stripe"></i></div>`;
}

function emulatorChips(g) {
  const emu = sysOf(g.system).emulator;
  const chips = [`<span class="chip">${t('Emulator')} <b>${esc(emu.name)}${emu.version ? ' ' + esc(emu.version) : ''}</b></span>`];
  if (!emu.installed) chips.push(`<span class="chip warn">${t('Emulator')} <b>${t('not installed')}</b></span>`);
  else if (emu.bios.required && !emu.bios.ok) chips.push(`<span class="chip warn">BIOS <b>${t('missing')}</b></span>`);
  else chips.push(`<span class="chip">${t('Runs on')} <b>${t('this console')}</b></span>`);
  return chips.join('');
}

function hero(g, total) {
  const s = sysOf(g.system);
  const facts = [
    g.played ? t('{time} played', { time: `<b>${duration(g.played)}</b>` }) : t('Not played yet'),
    when(g.last),
    g.states.length ? tn(g.states.length, '{n} saved state', '{n} saved states') : null,
  ].filter(Boolean).map((f) => `<span>${f}</span>`).join('');
  return `<section class="hero">
    <div class="hero-info">
      <div class="eyebrow"><span class="c">${esc(s.name)}</span>${g.region ? ' · ' + esc(region(g.region)) : ''}</div>
      <h1 class="hero-title fit" data-max="64" data-min="34" data-lines="2">${esc(g.title)}</h1>
      <div class="facts">${facts}</div>
      <div class="chips">${emulatorChips(g)}</div>
      <div class="actions">
        <button class="btn primary" data-act="play" data-id="${g.id}"><span class="key">A</span>${t('Play')}</button>
        <button class="btn" data-act="open" data-id="${g.id}"><span class="key">Y</span>${t('Game details')}</button>
        <button class="btn square${g.favorite ? ' on' : ''}" data-act="fav" data-id="${g.id}" aria-label="${t('Favorite')}">${I.star(g.favorite)}</button>
      </div>
    </div>
    ${heroArt(g, total)}
  </section>`;
}

function emptyMessage() {
  if (S.tab === 'fav') return `<b>${t('No favorites yet')}</b>${t('Mark a game with the star or with the X button.')}`;
  const s = sysOf(S.tab);
  if (s) {
    if (!s.emulator.installed) return `<b>${t('{emulator} is not installed', { emulator: esc(s.emulator.name) })}</b>${t('Install it with {command} to play {system}.', { command: '<code>paistation emulators</code>', system: esc(s.name) })}`;
    return `<b>${t('No {system} games', { system: esc(s.name) })}</b><span>${t('Upload them from your phone or PC in Settings › Upload games ({formats}).', { formats: esc(s.extensions.join(' ')) })}</span>`;
  }
  return `<b>${t('No games')}</b><span>${t('Upload them from your phone or PC in Settings › Upload games.')}</span>`;
}

function viewLibrary() {
  const games = shelf();
  const g = current();
  const tabList = tabs();
  const tab = tabList.find((t) => t.id === S.tab) || tabList[0];
  const nav = `<nav class="tabs"><button class="shoulder" data-act="tabPrev">L1</button><div class="tab-strip" id="tabstrip">${tabList.map((t) =>
    `<button class="tab${t.id === S.tab ? ' on' : ''}" data-act="tab" data-id="${t.id}"${t.color ? ` style="--c:${t.color};--ink:${ink(t.color)}"` : ''}>${t.color ? '<i class="dot"></i>' : ''}${esc(t.label.toUpperCase())}</button>`).join('')}</div><button class="shoulder" data-act="tabNext">R1</button></nav>`;
  const tiles = games.map((x, i) => {
    const s = sysOf(x.system);
    const art = x.art.boxart ? `<img src="${x.art.boxart}" alt="">` : `<div class="gen">${generated(x)}</div>`;
    return `<button class="tile${i === S.sel ? ' sel' : ''}" data-act="pick" data-i="${i}" style="${sysStyle(s)}">${art}<span class="sys">${esc(s.short)}</span>${x.favorite ? `<span class="fav">${I.star(true, 16)}</span>` : ''}</button>`;
  }).join('');
  const heroHTML = g ? hero(g, games.length)
    : `<section class="hero"><div class="hero-info"><div class="empty">${emptyMessage()}</div></div><div class="hero-art">${generated({ id: S.tab, title: 'PS', system: sysOf(S.tab) ? S.tab : (S.lib?.systems[0]?.id || 'ps2') }, true)}</div></section>`;
  return `<div class="screen">
    ${topBar(nav, `<button class="icon-btn" data-act="settings" aria-label="${t('Settings')}">${I.sliders}</button>`)}
    ${heroHTML}
    <section class="shelf">
      <div class="shelf-head"><span>${tn(games.length, '{n} game', '{n} games')} · ${esc(tab.label)}</span><span>${t('Order · last played')}</span></div>
      ${games.length ? `<div class="tiles" id="tiles">${tiles}</div>` : ''}
    </section>
    ${hints([['A', t('Play'), 'play'], ['Y', t('Details'), 'open'], ['X', t('Favorite'), 'fav']], [['L1 R1', t('System'), 'tabNext'], ['START', t('Settings'), 'settings']])}
  </div>`;
}

function viewGame() {
  const g = gameOf(S.game);
  if (!g) { S.view = 'library'; return viewLibrary(); }
  const s = sysOf(g.system);
  const emu = s.emulator;
  const cover = g.art.boxart ? `<img src="${g.art.boxart}" alt="">` : generated(g);
  const rows = [
    [t('Emulator'), `${emu.name}${emu.version ? ' ' + emu.version : ''}`, emu.installed ? '' : 'bad'],
    [t('Serial number'), g.serial || '—'],
    [t('Region'), g.region ? region(g.region) : '—'],
    g.system === 'ps2' ? [t('Compatibility'), g.compat ? t('{compat} · PCSX2 database', { compat: t(g.compat) }) : t('No data'), g.compat === 'Perfect' || g.compat === 'Playable' ? 'ok' : ''] : null,
  ].filter(Boolean).map(([k, v, cls]) => `<div class="row"><span>${esc(k)}</span><span class="val ${cls || ''}">${esc(v)}</span></div>`).join('');
  const toggles = `<button class="row act" data-act="fav" data-id="${g.id}"><span>${t('Favorite')}</span><i class="toggle${g.favorite ? ' on' : ''}"></i></button>
    <button class="row act" data-act="hide" data-id="${g.id}"><span>${t('Show in the library')}</span><i class="toggle${g.hidden ? '' : ' on'}"></i></button>`;
  const shots = [g.art.snap, g.art.title].filter(Boolean).map((src) => `<img src="${src}" alt="">`).join('') || `<span class="none">${t('No screenshots. They are downloaded with the covers.')}</span>`;
  return `<div class="screen">
    ${topBar(`<div class="crumb">${t('Library')} / <b>${esc(g.title)}</b></div>`)}
    <div class="detail">
      <div class="detail-left">
        <div class="cover">${cover}</div>
        <dl class="stats">
          <dt>${t('Played')}</dt><dd>${esc(duration(g.played) || t('Never'))}</dd>
          <dt>${t('Last time')}</dt><dd>${esc(when(g.last) || '—')}</dd>
          <dt>${t('Size')}</dt><dd>${esc(bytes(g.size))}</dd>
          <dt>${t('File')}</dt><dd>${esc(g.file.split('/').pop())}</dd>
        </dl>
      </div>
      <div class="detail-right">
        <div class="detail-head">
          <div><div class="eyebrow"><span class="c">${esc(s.name)}</span>${g.region ? ' · ' + esc(region(g.region)) : ''}</div>
          <h1 class="detail-title fit" data-max="52" data-min="30" data-lines="2">${esc(g.title)}</h1></div>
          <button class="btn primary" data-act="play" data-id="${g.id}"><span class="key" style="width:auto;padding:0 6px;border-radius:9px;font-size:9px">START</span>${t('Play')}</button>
        </div>
        <div class="section-head"><span class="label">${t('Game information')}</span><span class="note">${t('Read from the file itself')}</span></div>
        <div class="rows">${rows}${toggles}</div>
        <div class="section-head"><span class="label">${t('Screenshots')}</span></div>
        <div class="shots">${shots}</div>
      </div>
    </div>
    ${hints([['B', t('Back'), 'back'], ['X', t('Favorite'), 'fav']], [['START', t('Play'), 'play']])}
  </div>`;
}

// [id, name]: the names go through t() when drawn
const SECTIONS = [['library', 'Library'], ['upload', 'Upload games'], ['emulators', 'Emulators'], ['controls', 'Controls'],
  ['remote', 'Remote gamepad'], ['display', 'Display and sound'], ['language', 'Language'], ['power', 'Power'], ['wifi', 'Wi-Fi'],
  ['bluetooth', 'Bluetooth'], ['ssh', 'SSH access'], ['system', 'System']];

function sectionLibrary() {
  const games = S.lib.games;
  const hidden = games.filter((g) => g.hidden).length;
  const online = S.status?.network.online;
  const cv = S.status?.covers || S.lib.covers;
  let coverNote = online ? t('Covers are looked up by name on thumbnails.libretro.com.') : t('Downloading covers needs an internet connection.');
  if (cv.running) coverNote = t('Downloading covers… {done} of {total}', { done: cv.done, total: cv.total });
  else if (cv.error) coverNote = cv.error;
  else if (cv.total) coverNote = t('Last download: {found} of {total} covers found.', { found: cv.found, total: cv.total });
  const rows = games.map((g) => {
    const s = sysOf(g.system);
    return `<tr class="${g.hidden ? 'hidden' : ''}"><td><button data-act="hide" data-id="${g.id}" aria-label="${t('Visible')}"><i class="toggle${g.hidden ? '' : ' on'}"></i></button></td>
      <td>${esc(g.title)}</td><td><span class="syschip" style="${sysStyle(s)}">${esc(s.short)}</span></td>
      <td class="mono">${esc(s.emulator.name)}</td><td class="mono" style="text-align:right">${esc(bytes(g.size))}</td></tr>`;
  }).join('');
  return `<div class="panel-head"><div><h1>${t('Library')}</h1><p>${t('{games} in ~/Games · {hidden}', { games: tn(games.length, '{n} game', '{n} games'), hidden: tn(hidden, '{n} hidden game', '{n} hidden games') })}</p></div>
    <div class="btns"><button class="btn small light" data-act="section" data-id="upload">${t('Upload over the network')}</button><button class="btn small" data-act="scan">${t('Look for new games')}</button><button class="btn small" data-act="covers"${online && !cv.running ? '' : ' disabled'}>${t('Download covers')}</button></div></div>
    <table class="table"><thead><tr><th style="width:70px">${t('Visible')}</th><th>${t('Game')}</th><th style="width:90px">${t('System')}</th><th style="width:130px">${t('Emulator')}</th><th style="width:100px;text-align:right">${t('Size')}</th></tr></thead><tbody>${rows}</tbody></table>
    <p class="note-line">${esc(coverNote)}<br>${S.lib.systems.map((s) => `${esc(s.short)}: ${esc(s.folder)} (${esc(s.extensions.join(' '))})`).join(' · ')}</p>`;
}

// Approximate picture of melonDS's screen layout on the 16:9 panel
function dsPreview(items) {
  const v = Object.fromEntries(items.map((i) => [i.id, i.value]));
  const rot = +v.rotation % 2 === 1;
  const W = rot ? 3 : 4, H = rot ? 4 : 3;
  const order = v.swap === 'true' ? ['touch', 'top'] : ['top', 'touch'];
  const only = { 4: 'top', 5: 'touch' }[v.sizing];
  const big = { 1: 'top', 2: 'touch' }[v.sizing];
  let boxes;
  if (only) {
    boxes = [{ id: only, x: 0, y: 0, s: 1 }];
  } else if (v.layout === '3') {
    boxes = [{ id: big || 'top', x: 0, y: 0, s: 2 }, { id: order[0], x: 2 * W, y: 0, s: 1 }, { id: order[1], x: 2 * W, y: H, s: 1 }];
  } else {
    const side = v.layout === '2';
    let pos = 0;
    boxes = order.map((id) => {
      const s = big ? (id === big ? 1.5 : 0.75) : 1;
      const b = side ? { id, x: pos, y: 0, s } : { id, x: 0, y: pos, s };
      pos += (side ? W : H) * s;
      return b;
    });
    const cross = Math.max(...boxes.map((b) => (side ? H : W) * b.s));
    boxes.forEach((b) => { if (side) b.y = (cross - H * b.s) / 2; else b.x = (cross - W * b.s) / 2; });
  }
  const bw = Math.max(...boxes.map((b) => b.x + W * b.s)), bh = Math.max(...boxes.map((b) => b.y + H * b.s));
  const FW = 320, FH = 180, k = Math.min(FW / bw, FH / bh), ox = (FW - bw * k) / 2, oy = (FH - bh * k) / 2;
  const rects = boxes.map((b) => {
    const x = ox + b.x * k, y = oy + b.y * k, w = W * b.s * k, h = H * b.s * k, touch = b.id === 'touch';
    return `<rect x="${x + 1.5}" y="${y + 1.5}" width="${w - 3}" height="${h - 3}" fill="${touch ? 'var(--c)' : '#2A2A2C'}" fill-opacity="${touch ? 0.35 : 1}" stroke="${touch ? 'var(--c)' : '#6E6E6A'}" stroke-width="1.5"/>`
      + `<text x="${x + w / 2}" y="${y + h / 2 + 4}" text-anchor="middle" fill="#F4F4F1" font-size="${Math.max(8, Math.min(12, w / 7)).toFixed(1)}" font-family="Plex Mono, monospace" font-weight="600">${touch ? t('TOUCH') : t('TOP')}</text>`;
  }).join('');
  return `<svg class="dsprev" viewBox="0 0 ${FW} ${FH}"><rect x=".5" y=".5" width="${FW - 1}" height="${FH - 1}" fill="#000" stroke="#3A3A3D"/>${rects}</svg>`;
}

function sectionEmulators() {
  // One card per emulator: mGBA plays three systems with the same settings
  const groups = [];
  for (const s of S.lib.systems) {
    const group = groups.find((g) => g[0].emulator.id === s.emulator.id);
    if (group) group.push(s); else groups.push([s]);
  }
  const cards = groups.map((group) => {
    const s = group[0], e = s.emulator, count = group.reduce((n, x) => n + x.count, 0);
    const bios = !e.bios.required ? [t('Free, built in'), '']
      : !e.bios.ok ? [t('Missing · copy it to {folder}', { folder: e.bios.dir }), 'bad']
      : [e.bios.auto ? t('Automatic, per region') : e.bios.selected.replace(/\.bin$/i, ''), 'ok'];
    const rows = [[t('Version'), e.version || '—'], ['BIOS', ...bios]]
      .map(([k, v, cls]) => `<div class="row"><span>${esc(k)}</span><span class="val ${cls || ''}">${esc(v)}</span></div>`).join('');
    const settings = e.settings ? e.settings.items.map((it) => {
      const opt = it.options.find((o) => o.value === it.value);
      return `<button class="row act" data-act="emuset" data-sys="${s.id}" data-id="${it.id}"><span>${esc(t(it.label))}</span><span class="val"><span class="arr">‹</span> ${esc(opt ? t(opt.label) : it.value)} <span class="arr">›</span></span></button>`;
    }).join('') : '';
    const preview = e.settings?.preview === 'ds' ? dsPreview(e.settings.items) : '';
    return `<div class="card c" style="${sysStyle(s)}"><div class="top-line"><span class="eyebrow">${esc(group.map((x) => x.short).join(' · '))} · ${tn(count, '{n} game', '{n} games')}</span>
      <span class="badge ${e.installed ? 'ok' : 'bad'}">${e.installed ? t('INSTALLED') : t('NOT INSTALLED')}</span></div>
      <div class="card-head"><div><h2>${esc(e.name)}</h2><p>${esc(e.about ? t(e.about) : '')}</p></div>${preview}</div><div class="rows">${rows}</div>
      ${settings ? `<div class="section-head"><span class="label">${t('Settings')}</span><span class="note">${t('Tap to change')}</span></div><div class="rows">${settings}</div>` : ''}</div>`;
  }).join('');
  const combos = S.lib.systems.map((s) => [s.short, comboFor(s.id, 'quit')]).filter(([, c]) => c);
  const quits = new Set(combos.map(([, c]) => c)).size === 1 ? combos[0][1]
    : combos.map(([short, c]) => `${short}: ${c}`).join(' · ');
  const leave = (quits ? t('To leave a game and come back here: {combo}.', { combo: esc(quits) }) + ' ' : '')
    + t('In a game, ★ alone or three fingers held on the screen open the pause menu.');
  return `<div class="panel-head"><div><h1>${t('Emulators')}</h1><p>${t('Which program opens each system. Settings apply when the next game opens.')}</p></div></div>
    <div class="cards">${cards}</div>
    <p class="note-line">${leave} ${t("Each emulator's buttons are changed in Controls.")}</p>`;
}

// ── Controls: the console drawn from its technical drawing (millimetres) ──

// id: [label printed on the console, legend side, anchor x and y in mm, description (through t())]
const CONTROLS = {
  l2: ['L2', 'l', 32, -9.5, 'Left trigger'],
  l1: ['L1', 'l', 32, -2.5, 'Left shoulder button'],
  l3: ['L3', 'l', 28, 30, 'Left stick click'],
  select: ['SELECT', 'l', 28, 51, 'Select button'],
  up: ['↑', 'l', 28, 65.5, 'D-pad up'],
  left: ['←', 'l', 19.5, 74, 'D-pad left'],
  right: ['→', 'l', 36.5, 74, 'D-pad right'],
  down: ['↓', 'l', 28, 82.5, 'D-pad down'],
  r2: ['R2', 'r', 218, -9.5, 'Right trigger'],
  r1: ['R1', 'r', 218, -2.5, 'Right shoulder button'],
  north: ['X', 'r', 222, 20, 'Top button'],
  west: ['Y', 'r', 212, 30, 'Left button'],
  east: ['A', 'r', 232, 30, 'Right button'],
  south: ['B', 'r', 222, 40, 'Bottom button'],
  start: ['START', 'r', 222, 51, 'Start button'],
  r3: ['R3', 'r', 222, 74, 'Right stick click'],
  home: ['★', 'r', 222, 96, 'Special button'],
};
const DIAGRAM = { w: 920, h: 300, k: 1.9, ox: 222.5, oy: 50 };
const mmX = (x) => DIAGRAM.ox + x * DIAGRAM.k;
const mmY = (y) => DIAGRAM.oy + y * DIAGRAM.k;

const controlSystem = () => S.controls?.systems.find((s) => s.id === S.ctab) || S.controls?.systems[0];
const actionLabel = (sys, id) => {
  const label = id ? (sys.buttons.find((b) => b.id === id) || sys.specials.find((b) => b.id === id))?.label : null;
  return label ? t(label) : id || null;
};

function comboFor(systemId, action) {
  const sys = S.controls?.systems.find((s) => s.id === systemId);
  const id = sys && Object.keys(CONTROLS).find((c) => sys.map.combos[c] === action);
  return id ? `★ + ${CONTROLS[id][0]}` : null;
}

function deviceSVG() {
  const hit = (id, shape) => `<g class="ctl svg-hit${S.ctlEdit === id ? ' sel' : ''}" data-act="ctl" data-id="${id}">${shape}</g>`;
  const face = (id, cx, cy) => hit(id, `<circle class="dev-btn" cx="${cx}" cy="${cy}" r="4.5"/><text x="${cx}" y="${cy + 1.2}">${CONTROLS[id][0]}</text>`);
  const stick = (id, cx, cy) => hit(id, `<circle class="dev-well" cx="${cx}" cy="${cy}" r="13"/><circle class="dev-btn" id="cap-${id}" cx="${cx}" cy="${cy}" r="9"/>`);
  const pill = (id, x, label) => hit(id, `<rect class="dev-btn" x="${x}" y="49.5" width="10" height="3" rx="1.5"/><text class="small" x="${x + 5}" y="56.4">${label}</text>`);
  const arm = (id, x, y, w, h, tx, ty) => hit(id, `<rect class="dev-btn" x="${x}" y="${y}" width="${w}" height="${h}"/><text class="small" x="${tx}" y="${ty}">${CONTROLS[id][0]}</text>`);
  const shoulder = (id, x, y, w, h) => hit(id, `<rect class="dev-btn" x="${x}" y="${y}" width="${w}" height="${h}" rx="2.5"/><text class="small" x="${x + w / 2}" y="${y + h / 2 + 1}">${CONTROLS[id][0]}</text>`);
  const grille = (x0) => Array.from({ length: 15 }, (_, i) => `<circle cx="${x0 + (i % 5) * 3}" cy="${109 + Math.floor(i / 5) * 3}" r=".8"/>`).join('');
  return `<g transform="translate(${DIAGRAM.ox} ${DIAGRAM.oy}) scale(${DIAGRAM.k})">
    ${shoulder('l2', 16, -13, 32, 7)}${shoulder('r2', 202, -13, 32, 7)}${shoulder('l1', 14, -6, 36, 6.5)}${shoulder('r1', 200, -6, 36, 6.5)}
    <path class="dev-body" d="M12,0 H238 A12,12 0 0 1 250,12 V100 A24,24 0 0 1 226,124 H210 A16,16 0 0 1 194,108 V104 H56 V108 A16,16 0 0 1 40,124 H24 A24,24 0 0 1 0,100 V12 A12,12 0 0 1 12,0 Z"/>
    <rect class="dev-screen" x="68.8" y="19.95" width="112.4" height="64.1" rx="2"/><text class="screen-text" x="125" y="53">PAIStation</text>
    <g class="dev-grille">${grille(22)}${grille(216)}</g>
    ${stick('l3', 28, 30)}${stick('r3', 222, 74)}
    <rect class="dev-hub" x="24" y="70" width="8" height="8"/>
    ${arm('up', 24, 61, 8, 9, 28, 67)}${arm('down', 24, 78, 8, 9, 28, 84.6)}${arm('left', 15, 70, 9, 8, 19.5, 75.2)}${arm('right', 32, 70, 9, 8, 36.5, 75.2)}
    ${pill('select', 23, 'SELECT')}${pill('start', 217, 'START')}
    ${face('north', 222, 20)}${face('west', 212, 30)}${face('east', 232, 30)}${face('south', 222, 40)}
    ${hit('home', '<circle class="dev-btn home" cx="222" cy="96" r="3.6"/><text x="222" y="97.3">★</text>')}
  </g>`;
}

function controlLegend(sys) {
  const sides = { l: [], r: [] };
  Object.entries(CONTROLS).forEach(([id, c]) => sides[c[1]].push(id));
  let lines = '', labels = '';
  for (const side of ['l', 'r']) {
    const ids = sides[side], step = (DIAGRAM.h - 36) / (ids.length - 1);
    ids.forEach((id, i) => {
      const [label, , ax, ay] = CONTROLS[id];
      const y = 18 + i * step;
      const [lx, ex] = side === 'l' ? [204, 214] : [716, 706];
      lines += `<polyline class="lead" data-lead="${id}" points="${lx},${y} ${ex},${y} ${mmX(ax)},${mmY(ay)}"/>`;
      const actionId = sys.map.buttons[id];
      const action = id === 'home' ? t('Special') : actionLabel(sys, actionId);
      const cls = id === 'home' || sys.specials.some((s) => s.id === actionId) ? 'sp' : action ? '' : 'none';
      labels += `<button class="ctl-label ${side}${S.ctlEdit === id ? ' sel' : ''}" data-act="ctl" data-id="${id}" style="top:${y - 14}px">
        <span class="k">${esc(label)}</span><b class="${cls}">${esc(action || '—')}</b></button>`;
    });
  }
  return { lines, labels };
}

function padNameText(pad) {
  return pad ? t('{gamepad} · its buttons light up here', { gamepad: pad.id.replace(/\s*\(.*$/, '') }) : t('No gamepad: connect one and its buttons light up here');
}

function sectionControls() {
  const tabs = [...(S.controls?.systems || []).map((s) => [s.id, s.short, s.color]), ['touch', t('Touch')]]
    .map(([id, label, color]) => `<button class="tab${S.ctab === id ? ' on' : ''}" data-act="ctab" data-id="${id}"${color ? ` style="--c:${color};--ink:${ink(color)}"` : ''}>${color ? '<i class="dot"></i>' : ''}${esc(label.toUpperCase())}</button>`).join('');
  if (S.ctab === 'touch') {
    return `<div class="panel-head"><div><h1>${t('Controls')}</h1><p>${t('Touch screen test.')}</p></div><div class="btns tabs">${tabs}</div></div>
      <div class="section-head"><span class="label">${t('Touch screen · test')}</span><span class="note" id="tcount">${t('Touch with one or more fingers')}</span></div>
      <div class="touchpad tall" id="touchpad"><div class="hint-text">${t('TOUCH HERE')}</div></div>`;
  }
  const sys = controlSystem();
  if (!sys) return loading;
  const { lines, labels } = controlLegend(sys);
  const combos = Object.keys(CONTROLS).filter((id) => sys.map.combos[id]).map((id) =>
    `<button class="combo" data-act="ctl" data-id="${id}"><span class="kbd">★ + ${esc(CONTROLS[id][0])}</span><span>${esc(actionLabel(sys, sys.map.combos[id]))}</span></button>`).join('');
  const reset = S.confirm === 'reset' ? t('Restore defaults?') : t('Restore defaults');
  return `<div class="panel-head"><div><h1>${t('Controls')}</h1><p id="padname">${esc(padNameText(null))}</p></div>
    <div class="btns"><div class="tabs">${tabs}</div><button class="btn small" data-act="ctlReset">${reset}</button></div></div>
    <div class="ctl-wrap" style="--c:${sys.color}"><svg class="dev" viewBox="0 0 ${DIAGRAM.w} ${DIAGRAM.h}">${lines}${deviceSVG()}</svg>${labels}</div>
    <div class="padraw" id="padraw"></div>
    ${S.pausePanel ? `<div class="banner">${sys.input === 'keyboard' ? t('Changes apply when you continue the game.')
      : t('★ combinations apply when you continue; button changes, the next time the game opens.')}</div>` : ''}
    <div class="section-head"><span class="label">${t('With the special button ★')}</span><span class="note">${t('Hold ★ and press the other button · tap one to change it')}</span></div>
    <div class="combo-grid" style="--c:${sys.color}">${combos || `<span class="note-line">${t('No combinations.')}</span>`}</div>`;
}

function controlSheet() {
  const id = S.ctlEdit;
  if (!id || S.view !== 'settings' || S.section !== 'controls' || !S.controls) return '';
  const sys = controlSystem();
  const [label, , , , desc] = CONTROLS[id];
  const head = `<div class="sheet-head"><div><span class="eyebrow"><span class="c">${esc(sys.short)}</span> · ${esc(sys.emulator)}</span>
    <h2>${esc(label)} · ${esc(t(desc))}</h2></div><button class="text-btn" data-act="ctlClose">${t('CLOSE')}</button></div>`;
  let body;
  if (id === 'home') {
    body = `<p class="sheet-note">${t('★ is the special button: hold it and press another button for each emulator\'s special actions (closing the DS lid, saving…). That is why it cannot be reassigned.')}</p>`;
  } else {
    const opt = (slot, value, text, sp) => `<button class="opt${(sys.map[slot][id] || '') === value ? ' on' : ''}${sp ? ' sp' : ''}" data-act="ctlSet" data-slot="${slot}" data-value="${value}">${esc(text)}</button>`;
    body = `<div class="label">${t('When pressed')}</div>
      <div class="opts">${opt('buttons', '', t('Nothing'))}${sys.buttons.map((b) => opt('buttons', b.id, t(b.label))).join('')}${sys.specials.map((s) => opt('buttons', s.id, `★ ${t(s.label)}`, true)).join('')}</div>
      <div class="label">${t('With ★ + {button}', { button: esc(label) })}</div>
      <div class="opts">${opt('combos', '', t('Nothing'))}${sys.specials.map((s) => opt('combos', s.id, t(s.label), true)).join('')}</div>
      ${sys.input !== 'keyboard' ? `<p class="sheet-note">${t('{emulator} reads the gamepad directly: when you use a combination, this button also reaches the game.', { emulator: esc(sys.emulator) })}</p>` : ''}`;
  }
  return `<div class="sheet" style="--c:${sys.color}"><div class="sheet-panel">${head}${body}</div></div>`;
}

function renderSheet() {
  const root = document.getElementById('sheetroot');
  if (root) root.innerHTML = controlSheet();
}

function sectionDisplay() {
  const handheld = /^Raspberry Pi/.test(S.sys?.model || '');  // the handheld itself; anything else is a PC
  const bright = brightnessCard() || `<p class="note-line">${t('This screen has no brightness control.')}</p>`;
  return `<div class="panel-head"><div><h1>${t('Display and sound')}</h1><p>${t('Changes apply right away.')}</p></div></div>
    ${bright}
    <div class="section-head"><span class="label">${t('Screen')}</span></div>
    <div class="rows">
      ${handheld ? '' : `<button class="row act big" data-act="fullscreenToggle"><span>${t('Full screen')}</span><i class="toggle${S.sys?.fullscreen === false ? '' : ' on'}"></i></button>`}
      <div class="row"><span>${t('Resolution')}</span><span class="val">${screen.width} × ${screen.height}</span></div>
      ${handheld ? `<div class="row"><span>${t('Orientation')}</span><span class="val">${t('Landscape · rotated 90°')}</span></div>
      <div class="row"><span>${t('Touch')}</span><span class="val">${t('Native, multi-touch')}</span></div>` : ''}
    </div>
    ${handheld ? '' : `<p class="note-line">${t('Without full screen the console opens in a window. Changing it reopens the console.')}</p>`}
    <div class="section-head"><span class="label">${t('Sound')}</span></div>
    ${volumeCard()}
    <div class="rows"><div class="row"><span>${t('Output')}</span><span class="val ${S.sys?.audio ? '' : 'warn'}">${esc(S.sys?.audio || t('None'))}</span></div></div>
    ${S.sys?.audio || !handheld ? '' : `<p class="note-line">${t('The Pi 5 has no analog audio output: sound goes out through HDMI, USB or Bluetooth.')}</p>`}`;
}

// Volume of the sound output, in Settings and in the pause menu
function volumeCard() {
  const snd = S.status?.sound;
  if (!snd) return `<p class="note-line">${t('No volume control: PipeWire is not running.')}</p>`;
  const v = snd.volume;
  return `<div class="card slider"><div class="row" style="border:0;padding:0"><span class="icon-label">${snd.headphones ? I.headphones : I.speaker}${t('Volume')}${snd.headphones ? ` · ${esc(snd.output)}` : ''}</span><span class="val" id="volval">${v} %</span></div>
    <input class="range" id="vol" data-act="slider" type="range" min="0" max="100" step="5" value="${v}" style="--p:${v}%"></div>`;
}

function brightnessCard() {
  const b = S.sys?.brightness;
  if (!b) return '';
  const p = Math.round(b.value / b.max * 100);
  return `<div class="card slider"><div class="row" style="border:0;padding:0"><span>${t('Brightness')}</span><span class="val" id="brval">${p} %</span></div>
    <input class="range" id="bright" data-act="slider" type="range" min="1" max="${b.max}" step="${Math.max(1, Math.round(b.max / 20))}" value="${b.value}" style="--p:${p}%"></div>`;
}

function sectionPower() {
  const b = S.status?.battery;
  const th = S.sys?.throttled;
  const temp = S.status?.temp;
  let card;
  if (b) {
    const lvl = levelColor(b.percent);
    const on = Math.round(b.percent / 100 * 24);
    const state = { charging: [t('Charging'), true], full: [t('Charged'), true], discharging: [t('On battery'), false] }[b.state];
    const [leftLabel, left] = b.state === 'full' ? [t('Battery'), t('Full')]
      : b.state === 'discharging' ? [t('About left'), b.minutes == null ? t('Calculating…') : duration(b.minutes * 60)]
      : b.minutes == null ? [t('Charger'), t('Plugged in')] : [t('Full charge in'), duration(b.minutes * 60)];
    card = `<div class="battery-card" style="--lvl:${lvl}">
      <div style="display:flex;justify-content:space-between"><span class="eyebrow">${t('Power · battery')}</span><span class="pill${state[1] ? ' on' : ''}" style="color:${state[1] ? 'var(--warn)' : 'var(--fg)'}"><i class="d"></i>${state[0].toUpperCase()}</span></div>
      <div style="display:flex;margin-top:18px"><div class="big"><b>${b.percent}</b><sup>%</sup></div>
      <div class="side-info"><div class="k">${leftLabel}</div><div class="v">${esc(left)}</div><div class="k">${nf1.format(b.rate)} %/h · ${nf1.format(b.voltage)} V</div></div></div>
      <div class="segs">${Array.from({ length: 24 }, (_, i) => `<i class="${i < on ? 'on' : ''}"></i>`).join('')}</div></div>`;
  } else {
    card = `<div class="battery-card"><span class="eyebrow">${t('Power · battery')}</span><div class="empty" style="height:180px"><b>${t('No battery detected')}</b>${t('The X1203 fuel gauge does not answer on the I2C bus (address 0x36).')}</div></div>`;
  }
  const warn = th ? (th.undervoltage ? [t('Undervoltage now'), 'bad'] : th.undervoltage_since_boot ? [t('There was undervoltage'), 'warn'] : [t('No warnings'), 'ok']) : ['—', ''];
  const rows = [
    [t('Board'), b?.board || '—'],
    [t('Charger'), b ? (b.external ? t('Connected') : t('Disconnected')) : '—', b?.external ? 'ok' : ''],
    [t('CPU temperature'), temp != null ? `${temp} °C` : '—', temp >= 75 ? 'bad' : temp >= 65 ? 'warn' : ''],
    [t('Power supply'), ...warn],
  ].map(([k, v, cls]) => `<div class="row"><span>${esc(k)}</span><span class="val ${cls || ''}">${esc(v)}</span></div>`).join('');
  const confirm = (a) => S.confirm === a;
  return `<div class="grid2">${card}<div class="card" style="padding:8px 20px"><div class="rows" style="border:0">${rows}</div></div></div>
    <div class="section-head"><span class="label">${t('Shutdown')}</span><span class="note">${S.confirm ? t('Press again to confirm') : ''}</span></div>
    <div style="display:flex;gap:12px"><button class="btn${confirm('poweroff') ? ' primary' : ''}" data-act="power" data-id="poweroff">${confirm('poweroff') ? t('Power off?') : t('Power off the console')}</button>
    <button class="btn${confirm('reboot') ? ' primary' : ''}" data-act="power" data-id="reboot">${confirm('reboot') ? t('Restart?') : t('Restart')}</button></div>`;
}

function sectionSystem() {
  const y = S.sys;
  if (!y) return loading;
  const n = y.network;
  const addr = Object.entries(n.addresses).map(([k, v]) => `${k} ${v}`).join(' · ') || t('No address');
  const rows = [
    [t('Model'), y.model],
    [t('System'), y.os],
    [t('Kernel'), y.kernel],
    [t('Up for'), uptime(y.uptime)],
    [t('Storage'), t('{free} free of {total}', { free: bytes(y.disk.free), total: bytes(y.disk.total) })],
    [t('Memory'), t('{free} free of {total}', { free: bytes(y.memory.available), total: bytes(y.memory.total) })],
    [t('Network'), addr, 'plain'],
    ['Internet', n.online ? t('Online') : t('Offline'), n.online ? 'ok' : 'warn'],
    [t('Time'), y.clock_synced ? t('Synchronized') : t('Not synchronized'), y.clock_synced ? 'ok' : 'warn'],
    [t('Interface'), t('PAIStation {version} · prototype', { version: y.version })],
  ].map(([k, v, cls]) => `<div class="row"><span>${esc(k)}</span><span class="val ${cls || ''}">${esc(v)}</span></div>`).join('');
  return `<div class="panel-head"><div><h1>${t('System')}</h1><p>${esc(y.hostname)}</p></div>
    <div class="btns"><button class="btn small" data-act="reload">${t('Reload interface')}</button><button class="btn small" data-act="power" data-id="desktop">${S.confirm === 'desktop' ? t('Exit to desktop?') : t('Exit to desktop')}</button></div></div>
    <div class="rows">${rows}</div>`;
}

function sectionLanguage() {
  const rows = Object.entries(LANGS).map(([id, name]) => `<button class="row act big" data-act="language" data-id="${id}"><span>${esc(name)}</span><i class="toggle${id === LANG ? ' on' : ''}"></i></button>`).join('');
  return `<div class="panel-head"><div><h1>${t('Language')}</h1><p>${t('For the console, the upload page and the phone gamepad.')}</p></div></div>
    <div class="rows">${rows}</div>`;
}

// ── Network sections ─────────────────────────────────────────────

function signalBars(signal) {
  const n = signal >= 75 ? 4 : signal >= 50 ? 3 : signal >= 25 ? 2 : 1;
  return `<svg class="bars" width="22" height="16" viewBox="0 0 22 16">${[0, 1, 2, 3].map((i) =>
    `<rect x="${i * 6}" y="${12 - i * 4}" width="4" height="${4 + i * 4}" fill="${i < n ? 'currentColor' : '#3A3A3D'}"/>`).join('')}</svg>`;
}

function securityLabel(sec) {
  if (!sec) return t('Open');
  if (/802\.1X/.test(sec)) return t('User and password');
  if (/WEP/.test(sec)) return 'WEP';
  return t('Password');
}

const loading = `<p class="note-line">${t('Loading…')}</p>`;

function sectionWifi() {
  const w = S.wifi;
  if (!w) return loading;
  const conn = { full: [t('Internet access'), 'ok'], portal: [t('Asks you to sign in on a web page'), 'warn'], limited: [t('No internet'), 'warn'], none: [t('No network'), 'warn'] }[w.connectivity];
  const sub = !w.enabled ? t('Wi-Fi is off.') : w.current ? t('Connected to {network}', { network: w.current.ssid }) + (w.address ? ` · ${w.address}` : '') : t('Not connected to any network.');
  let banner = '';
  if (w.job?.running) banner = `<div class="banner">${t('Connecting to «{network}»…', { network: esc(w.job.ssid) })}</div>`;
  else if (w.job && !w.job.ok) banner = `<div class="banner bad">${esc(w.job.error)}</div>`;
  const current = w.current ? `<div class="card wifi-now"><div><span class="eyebrow">${t('Current network')}</span><h2>${esc(w.current.ssid)}</h2>
      <span class="val ${conn?.[1] || ''}">${esc(conn?.[0] || '')}</span></div>
      <div class="btns"><button class="btn small" data-act="wifiDisconnect">${t('Disconnect')}</button><button class="btn small" data-act="wifiForget" data-ssid="${esc(w.current.ssid)}">${S.confirm === 'forget' ? t('Forget?') : t('Forget network')}</button></div></div>` : '';
  const nets = w.networks.filter((n) => !n.active).map((n) => `<button class="row act net" data-act="wifiNet" data-ssid="${esc(n.ssid)}">
      <span class="net-name">${signalBars(n.signal)}${esc(n.ssid)}${n.known ? `<span class="badge">${t('SAVED')}</span>` : ''}</span>
      <span class="val">${esc(securityLabel(n.security))}</span></button>`).join('');
  const list = w.enabled ? `<div class="section-head"><span class="label">${t('Available networks')}</span><span class="note">${w.scanning ? t('Searching…') : t('Tap a network to connect')}</span></div>
    <div class="rows">${nets}<button class="row act" data-act="wifiOther"><span>${t('Other network…')}</span><span class="val">${t('Hidden network')}</span></button></div>` : '';
  return `<div class="panel-head"><div><h1>Wi-Fi</h1><p>${esc(sub)}</p></div>
    <div class="btns">${w.enabled ? `<button class="btn small" data-act="wifiScan">${t('Look for networks')}</button>` : ''}<button class="btn small${w.enabled ? '' : ' light'}" data-act="wifiRadio">${w.enabled ? t('Turn Wi-Fi off') : t('Turn Wi-Fi on')}</button></div></div>
    ${banner}${current}${list}`;
}

function sectionBluetooth() {
  const b = S.bluetooth;
  if (!b) return loading;
  const head = (sub, btns = '') => `<div class="panel-head"><div><h1>Bluetooth</h1><p>${esc(sub)}</p></div><div class="btns">${btns}</div></div>`;
  if (!b.available) return head(t('This console has no Bluetooth.')) + `<p class="note-line">${t('Gamepads and headphones connected by cable work without doing anything.')}</p>`;
  const btns = (b.powered ? `<button class="btn small" data-act="btScan">${t('Look for devices')}</button>` : '')
    + `<button class="btn small${b.powered ? '' : ' light'}" data-act="btPower">${b.powered ? t('Turn Bluetooth off') : t('Turn Bluetooth on')}</button>`;
  if (!b.powered) return head(t('Bluetooth is off.'), btns);
  const job = b.job;
  let banner = '';
  if (job?.running && ['pair', 'connect'].includes(job.action)) banner = `<div class="banner">${job.action === 'pair' ? t('Pairing «{device}»…', { device: esc(job.name) }) : t('Connecting to «{network}»…', { network: esc(job.name) })}</div>`;
  else if (job && !job.ok) banner = `<div class="banner bad">${esc(job.error)}</div>`;
  const busy = job?.running;
  const kind = (d) => ({ gamepad: t('Gamepad'), audio: t('Headphones') }[d.kind] || t('Other'));
  const paired = b.devices.filter((d) => d.paired).map((d) => {
    const status = d.connected ? t('Connected') + (d.battery != null ? ` · ${d.battery} %` : '') : t('Not connected');
    const forget = S.confirm === 'bt-' + d.mac ? t('Forget?') : t('Forget');
    return `<div class="row bt"><span class="net-name">${esc(d.name)}<span class="badge">${kind(d)}</span></span><span class="val ${d.connected ? 'ok' : ''}">${esc(status)}</span>
      <span class="btns">${busy ? '' : `<button class="btn small" data-act="btDevice" data-do="${d.connected ? 'disconnect' : 'connect'}" data-mac="${d.mac}">${d.connected ? t('Disconnect') : t('Connect')}</button>
      <button class="btn small" data-act="btDevice" data-do="forget" data-mac="${d.mac}">${forget}</button>`}</span></div>`;
  }).join('');
  const found = b.devices.filter((d) => !d.paired).map((d) => `<button class="row act net" data-act="btDevice" data-do="pair" data-mac="${d.mac}"${busy ? ' disabled' : ''}>
      <span class="net-name">${esc(d.name)}<span class="badge">${kind(d)}</span></span><span class="val">${t('Pair')}</span></button>`).join('');
  const nconn = b.devices.filter((d) => d.connected).length;
  const sub = nconn ? tn(nconn, '{n} device connected', '{n} devices connected') : t('Nothing connected.');
  return head(sub, btns) + banner
    + (paired ? `<div class="section-head"><span class="label">${t('My devices')}</span><span class="note">${t('They connect by themselves when you turn them on')}</span></div><div class="rows">${paired}</div>` : '')
    + `<div class="section-head"><span class="label">${t('Nearby gamepads and headphones')}</span><span class="note">${b.scanning ? t('Searching…') : t('Tap one to pair it')}</span></div>
    <div class="rows">${found || `<p class="note-line">${b.scanning ? t('Put the gamepad or headphones in pairing mode. A gamepad: hold its central button and another one (Share, Sync, Y…) until its light blinks fast. Headphones: hold the power button until the light blinks, or press the button on the case.') : t('Press «Look for devices» with the gamepad or headphones in pairing mode.')}</p>`}</div>`;
}

function sectionSsh() {
  const x = S.ssh;
  if (!x) return loading;
  const on = x.enabled && x.active;
  const where = [...Object.entries(x.addresses).map(([iface, ip]) => [/^wl/.test(iface) ? 'Wi-Fi' : /^(eth|en)/.test(iface) ? t('Cable') : iface, ip]), [t('By name'), `${x.hostname}.local`]];
  const how = on ? `<div class="section-head"><span class="label">${t('How to connect')}</span><span class="note">${t('From a PC on the same network')}</span></div>
    <div class="card cmds">${where.map(([k, host]) => `<div class="cmd"><span class="k">${esc(k)}</span><code>ssh ${esc(x.user)}@${esc(host)}</code></div>`).join('')}</div>
    <p class="note-line">${t("User: {user}. The password is the console user's: change it with «passwd» if you connect the console to shared networks.", { user: esc(x.user) })}</p>`
    : `<p class="note-line">${t('SSH is off: nobody can get into the console over the network. Turn it on to install emulators or check the console without opening the case.')}</p>`;
  return `<div class="panel-head"><div><h1>${t('SSH access')}</h1><p>${t('Remote maintenance: install emulators, copy files, read logs.')}</p></div></div>
    <div class="rows"><button class="row act big" data-act="sshToggle"><span>${t('Allow SSH connections')}${S.confirm === 'ssh-off' ? ` · <b class="warn-text">${t('tap again to turn it off')}</b>` : ''}</span><i class="toggle${on ? ' on' : ''}"></i></button></div>
    ${how}`;
}

const offline = () => `<div class="banner bad">${t('The console is not connected to any network.')} <button class="link" data-act="section" data-id="wifi">${t('Connect to a Wi-Fi network')}</button></div>`;

function sectionUpload() {
  const u = S.upload;
  if (!u) return loading;
  const formats = S.lib.systems.map((s) => `${s.short} ${s.extensions.join(' ')}`).join(' · ') + ' · ' + t('also {formats}', { formats: u.archives.join(' ') });
  const networked = u.urls.length > 1;
  const states = { receiving: t('Receiving'), extracting: t('Extracting'), done: t('Added'), error: t('Error') };
  const jobs = u.jobs.map((j) => {
    const p = j.size ? Math.round(j.received / j.size * 100) : 0;
    const s = sysOf(j.system);
    const text = j.state === 'receiving' ? t('{percent} % · {received} of {size}', { percent: p, received: bytes(j.received), size: bytes(j.size) }) : j.state === 'error' ? j.error : j.state === 'done' ? (j.added || []).join(', ') : states[j.state];
    return `<div class="job ${j.state}"><div class="job-top"><span>${s ? `<span class="syschip" style="${sysStyle(s)}">${esc(s.short)}</span>` : ''}${esc(j.name)}</span><span class="val">${esc(states[j.state])}</span></div>
      <div class="job-bar"><i style="width:${j.state === 'receiving' ? p : 100}%"></i></div><div class="job-text">${esc(text)}</div></div>`;
  }).join('');
  const toggle = `<div class="rows"><button class="row act big" data-act="uploadToggle"><span>${t('Receive games over the network')}</span><i class="toggle${u.enabled ? ' on' : ''}"></i></button></div>`;
  if (!u.enabled) {
    return `<div class="panel-head"><div><h1>${t('Upload games')}</h1><p>${t('From a phone or a PC on the same network as the console.')}</p></div></div>${toggle}
      <p class="note-line">${t('When it is on, the console shows a web address and a PIN. Open it on the phone or the PC, choose the games and they will appear in the library by themselves.')}<br>${esc(formats)}</p>${jobs ? `<div class="section-head"><span class="label">${t('Latest uploads')}</span></div>${jobs}` : ''}`;
  }
  return `<div class="panel-head"><div><h1>${t('Upload games')}</h1><p>${t('{free} free on the console.', { free: bytes(u.free) })}</p></div></div>${toggle}
    ${networked ? '' : offline()}
    <div class="upload-grid">
      <div><span class="label">${t('Open in the browser')}</span><div class="url">${esc(u.urls[0].replace('http://', ''))}</div>
        <div class="url-alt">${u.urls.slice(1).map((x) => esc(x.replace('http://', ''))).join('<br>')}</div>
        <span class="label">PIN</span><div class="pin">${esc(u.pin)}</div></div>
      ${u.qr ? `<div class="qr">${u.qr}<span>${t('Scan it with your phone')}</span></div>` : ''}
    </div>
    <p class="note-line">${esc(formats)}</p>
    ${jobs ? `<div class="section-head"><span class="label">${t('Uploads')}</span></div>${jobs}` : ''}`;
}

function sectionRemote() {
  const r = S.remote;
  if (!r) return loading;
  const head = `<div class="panel-head"><div><h1>${t('Remote gamepad')}</h1><p>${t('Your phone as a gamepad, over Wi-Fi. Up to 4 at once.')}</p></div></div>
    <div class="rows"><button class="row act big" data-act="remoteToggle"><span>${t('Use your phone as a gamepad')}</span><i class="toggle${r.enabled ? ' on' : ''}"></i></button></div>`;
  if (!r.enabled) {
    return `${head}<p class="note-line">${t('When it is on, the console shows a QR code. Scan it with a phone on the same Wi-Fi, turn it sideways and you get a full touch gamepad: D-pad, sticks, A B X Y, triggers, SELECT, START and ★.')}<br>${t('The first time it asks for the PIN; after that the phone connects by itself. It stays on when the console restarts.')}</p>`;
  }
  const networked = r.urls.length > 1;
  const phones = r.phones.map((p) => `<div class="row"><span class="phone-row"><span class="syschip" style="--c:var(--accent);--ink:var(--accent-ink)">${t('GAMEPAD {n}', { n: p.slot })}</span>${esc(p.name)}</span>
    <span class="val ${p.rtt == null ? '' : p.rtt < 30 ? 'ok' : p.rtt < 80 ? 'warn' : 'bad'}">${p.rtt == null ? t('Connected') : `${p.rtt} ms`}</span></div>`).join('');
  const forget = S.confirm === 'forget' ? t('Forget all?') : t('Forget phones');
  return `${head}
    ${networked ? '' : offline()}
    <div class="upload-grid">
      <div><span class="label">${t('Open on your phone')}</span><div class="url">${esc(r.urls[0].replace('http://', ''))}</div>
        <div class="url-alt">${r.urls.slice(1).map((x) => esc(x.replace('http://', ''))).join('<br>')}</div>
        <span class="label">PIN</span><div class="pin">${esc(r.pin)}</div></div>
      ${r.qr ? `<div class="qr">${r.qr}<span>${t('Scan it with your phone')}</span></div>` : ''}
    </div>
    <div class="section-head"><span class="label">${t('Connected now')}</span><span class="note">${tn(r.paired, '{n} phone paired', '{n} phones paired')}</span></div>
    <div class="rows">${phones || `<div class="row"><span class="dim-text">${t('No phone connected')}</span></div>`}</div>
    <div class="btns" style="margin-top:16px"><button class="btn small" data-act="remoteForget"${r.paired ? '' : ' disabled'}>${forget}</button></div>
    <p class="note-line">${t('Each phone is one more gamepad: it moves around the console and plays, with the same ★ combinations as the console\'s own gamepad. On PS2 the second gamepad is player 2. «Forget phones» disconnects them all and changes the PIN.')}</p>`;
}

// ── On-screen keyboard (touch, gamepad and physical keyboard) ─────

const KB_ROWS = {
  abc: ['1234567890', 'qwertyuiop', 'asdfghjklñ', ['⇧', ...'zxcvbnm', '-', '⌫'], ['?123', '@', ' ', '.', 'OK']],
  sym: ['1234567890', '@#$%&*-+()', '!"\':;/?_=\\', [...'~`|^<>[]{}', '⌫'], ['ABC', ',', ' ', '.', 'OK']],
};
const KB = { open: false };

function openKeyboard({ title, hint = '', value = '', masked = false, ok = t('Accept') }) {
  return new Promise((resolve) => {
    Object.assign(KB, { open: true, title, hint, value, masked, ok, reveal: false, layout: 'abc', shift: false, caps: false, r: 1, c: 0, resolve });
    renderKeyboard();
  });
}

function closeKeyboard(result) {
  const done = KB.resolve;
  KB.open = false;
  renderKeyboard();
  if (done) done(result);
}

const kbRow = (row) => (Array.isArray(row) ? row : [...row]);

function keyboardHTML() {
  if (!KB.open) return '';
  const label = (k) => (k === ' ' ? t('space') : k === 'OK' ? KB.ok : KB.shift && k.length === 1 ? k.toUpperCase() : k);
  const rows = KB_ROWS[KB.layout].map((row, r) => `<div class="kb-row">${kbRow(row).map((k, c) => {
    const cls = ['kb-key', k.length > 1 || k === '⇧' || k === '⌫' ? 'fn' : '', k === '⇧' || k === '⌫' ? 'glyph' : '', k === ' ' ? 'space' : '', k === 'OK' ? 'ok' : '',
      k === '⇧' && KB.shift ? (KB.caps ? 'caps' : 'on') : '', r === KB.r && c === KB.c ? 'focus' : ''].filter(Boolean).join(' ');
    return `<button class="${cls}" data-act="kb" data-k="${esc(k)}" data-r="${r}" data-c="${c}">${esc(label(k))}</button>`;
  }).join('')}</div>`).join('');
  const shown = KB.masked && !KB.reveal ? '•'.repeat(KB.value.length) : esc(KB.value);
  return `<div class="kb"><div class="kb-panel">
    <div class="kb-head"><div><span class="label">${esc(KB.title)}</span>${KB.hint ? `<span class="note">${esc(KB.hint)}</span>` : ''}</div>
      <div class="btns">${KB.masked ? `<button class="text-btn" data-act="kbReveal">${KB.reveal ? t('HIDE') : t('SHOW')}</button>` : ''}<button class="text-btn" data-act="kbCancel">${t('CANCEL')}</button></div></div>
    <div class="kb-field">${shown}<i class="caret"></i></div>
    <div class="kb-rows">${rows}</div>
    <div class="kb-help mono">${t('A type · B delete · X capitals · Y space · START {ok} · SELECT cancel', { ok: esc(KB.ok) })}</div>
  </div></div>`;
}

function renderKeyboard() {
  const root = document.getElementById('kbroot');
  if (root) root.innerHTML = keyboardHTML();
}

// Shift works like on a phone: one tap = next letter in capitals, second tap = caps lock, third = off
function kbType(k) {
  if (k === '⌫') KB.value = KB.value.slice(0, -1);
  else if (k === '⇧') KB.caps = KB.caps ? false : KB.shift;
  else if (k === '?123' || k === 'ABC') { KB.layout = k === 'ABC' ? 'abc' : 'sym'; KB.r = Math.min(KB.r, 4); KB.c = Math.min(KB.c, kbRow(KB_ROWS[KB.layout][KB.r]).length - 1); }
  else if (k === 'OK') return closeKeyboard(KB.value);
  else if (KB.value.length < 128) KB.value += KB.shift ? k.toUpperCase() : k;
  if (k === '⇧') KB.shift = KB.caps || !KB.shift;
  else if (k.length === 1 && k !== '⌫' && !KB.caps) KB.shift = false;
  renderKeyboard();
}

function kbMove(dr, dc) {
  const rows = KB_ROWS[KB.layout];
  if (dc) {
    const n = kbRow(rows[KB.r]).length;
    KB.c = (KB.c + dc + n) % n;
  } else {
    const from = document.querySelector(`.kb-key[data-r="${KB.r}"][data-c="${KB.c}"]`)?.getBoundingClientRect();
    KB.r = (KB.r + dr + rows.length) % rows.length;
    const keys = [...document.querySelectorAll(`.kb-key[data-r="${KB.r}"]`)];
    if (from && keys.length) {
      const x = from.left + from.width / 2;
      KB.c = keys.reduce((best, el, i) => {
        const b = el.getBoundingClientRect();
        return Math.abs(b.left + b.width / 2 - x) < best[1] ? [i, Math.abs(b.left + b.width / 2 - x)] : best;
      }, [0, Infinity])[0];
    } else {
      KB.c = Math.min(KB.c, kbRow(rows[KB.r]).length - 1);
    }
  }
  renderKeyboard();
}

function kbButton(b) {
  if (b === 'LEFT' || b === 'RIGHT') kbMove(0, b === 'LEFT' ? -1 : 1);
  else if (b === 'UP' || b === 'DOWN') kbMove(b === 'UP' ? -1 : 1, 0);
  else if (b === 'A') kbType(kbRow(KB_ROWS[KB.layout][KB.r])[KB.c]);
  else if (b === 'B') kbType('⌫');
  else if (b === 'X') kbType('⇧');
  else if (b === 'Y') kbType(' ');
  else if (b === 'L1' || b === 'R1') kbType(KB.layout === 'abc' ? '?123' : 'ABC');
  else if (b === 'START') kbType('OK');
  else if (b === 'SELECT') closeKeyboard(null);
}

async function wifiConnect(ssid, security, known) {
  const body = { ssid };
  if (!known && security) {
    if (/802\.1X/.test(security)) {
      body.identity = await openKeyboard({ title: t('User for «{network}»', { network: ssid }), hint: t('On eduroam it is usually your university email'), ok: t('Next') });
      if (body.identity == null) return;
    }
    body.password = await openKeyboard({ title: t('Password for «{network}»', { network: ssid }), masked: true, ok: t('Connect') });
    if (body.password == null) return;
  }
  try {
    S.wifi = await api.post('/api/wifi/connect', body);
    updatePanel();
  } catch (e) { toast(e.message, true); }
}

function sectionBody() {
  return { library: sectionLibrary, upload: sectionUpload, emulators: sectionEmulators, controls: sectionControls, remote: sectionRemote, display: sectionDisplay,
    language: sectionLanguage, power: sectionPower, wifi: sectionWifi, bluetooth: sectionBluetooth, ssh: sectionSsh, system: sectionSystem }[S.section]();
}

function viewSettings() {
  const body = sectionBody();
  const side = SECTIONS.map(([id, name], i) => `<button class="${id === S.section ? 'on' : ''}" data-act="section" data-id="${id}"><span class="n">${pad2(i + 1)}</span>${esc(t(name))}</button>`).join('');
  return `<div class="screen">
    ${topBar(`<div class="crumb"><b>${t('Settings')}</b></div>`, `<button class="text-btn" data-act="back">${t('CLOSE')}</button>`)}
    <div class="settings"><nav class="side">${side}</nav><div class="panel" id="panel">${body}</div></div>
    ${S.section === 'controls' && S.ctab !== 'touch'
      ? hints([['B', t('Back'), 'back']], [['SELECT + START', t('Hold to leave the test')]])
      : hints([['A', t('Choose')], ['B', t('Back'), 'back']], [['L1 R1', t('Section'), 'sectionNext']])}
  </div>`;
}

function overlayPause(r, g, s) {
  const specials = new Set((S.controls?.systems.find((x) => x.id === g?.system)?.specials || []).map((a) => a.id));
  const played = Math.max(0, Math.round((Date.now() / 1000 - r.since) / 60));
  const btn = (act, label, extra = '') => `<button class="row act big" data-act="${act}"${extra}><span>${label}</span><span class="arr">›</span></button>`;
  const actions = [
    btn('resume', t('Continue')),
    specials.has('save') ? btn('resume', t('Save state'), ' data-then="save"') : '',
    specials.has('load') ? btn('resume', t('Load state'), ' data-then="load"') : '',
    btn('pausePanel', t('Controls'), ' data-id="controls"'),
    btn('pausePanel', 'Bluetooth', ' data-id="bluetooth"'),
    specials.has('reset') ? btn('resume', t('Restart game'), ' data-then="reset"') : '',
    `<button class="row act big danger" data-act="quit"><span>${S.confirm === 'quit' ? t('Close the game? Press again') : t('Close game')}</span><span class="arr">›</span></button>`,
  ].join('');
  return `<div class="pause">
    <div class="pause-info">
      <div class="eyebrow">${t('Pause')} · ${esc(s ? `${s.name} · ${s.emulator.name}` : '')}</div>
      <h2 class="fit" data-max="46" data-min="26" data-lines="3">${esc(r.title)}</h2>
      <p class="mono">${played ? t('Playing for {time}', { time: duration(played * 60) }) : t('Just started')}</p>
      ${volumeCard()}${brightnessCard()}
    </div>
    <div class="pause-actions rows">${actions}</div>
    <footer class="hints">${hint(['★ / B', t('Continue'), 'resume'])}${hint(['A', t('Choose')])}<div class="spacer"></div></footer>
  </div>`;
}

function overlayPlaying() {
  const r = running();
  if (!r) return '';
  if (r.paused && S.pausePanel) return '';  // a settings section on top, opened from the pause menu
  const g0 = gameOf(r.id);
  if (r.paused) return overlayPause(r, g0, g0 ? sysOf(g0.system) : null);
  const g = gameOf(r.id);
  const s = g ? sysOf(g.system) : null;
  const quit = g && comboFor(g.system, 'quit');
  return `<div class="playing">
    <div class="eyebrow">${esc(s ? `${s.name} · ${s.emulator.name}` : t('Playing'))}</div>
    <h2 class="fit" data-max="54" data-min="30" data-lines="2">${esc(r.title)}</h2>
    <p>${t('The game opens full screen. For the pause menu, press {star} or hold {fingers} on the screen.', { star: '<b>★</b>', fingers: `<b>${t('three fingers')}</b>` })}${quit
      ? `<br>${t('To close it, {combo}.', { combo: `<b>${esc(quit)}</b>` })}` : ''}</p>
    <div class="three"><i></i><i></i><i></i></div>
    <button class="btn" data-act="quit">${t('Close game')}</button>
  </div>`;
}

// ── Rendering ────────────────────────────────────────────────────

function fitText(el) {
  const max = +el.dataset.max, min = +el.dataset.min, lines = +el.dataset.lines;
  let size = max;
  el.style.fontSize = `${size}px`;
  while (size > min && (el.scrollWidth > el.clientWidth + 1 || el.scrollHeight > size * 0.95 * lines + 6)) {
    size -= 2;
    el.style.fontSize = `${size}px`;
  }
}

function focusables() {
  if (S.ctlEdit && S.view === 'settings' && S.section === 'controls') return [...app.querySelectorAll('.sheet [data-act]')];
  if (paused() && !S.pausePanel) return [...app.querySelectorAll('.pause [data-act]:not(.hint)')];
  return [...app.querySelectorAll('.screen [data-act]:not(.hint):not([disabled]):not(.svg-hit), .playing [data-act]')];
}

function render() {
  const view = { boot: viewBoot, library: viewLibrary, game: viewGame, settings: viewSettings }[S.view]();
  const toast = S.toast ? `<div class="toast${S.toast.bad ? ' bad' : ''}">${esc(S.toast.text)}</div>` : '';
  const stripAt = app.querySelector('#tabstrip')?.scrollLeft;
  app.innerHTML = `${view}${overlayPlaying()}${toast}<div id="sheetroot">${controlSheet()}</div><div id="kbroot">${keyboardHTML()}</div>`;
  app.querySelectorAll('.fit').forEach(fitText);
  const strip = app.querySelector('#tabstrip');
  if (strip) followTab(strip, stripAt);
  const sel = app.querySelector('.tile.sel');
  if (sel) sel.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  if (S.focus >= 0) focusables()[Math.min(S.focus, focusables().length - 1)]?.classList.add('focus');
  if (S.view === 'library' || S.view === 'game') accentFor(current());
  setupPanel();
  setupSliders();
}

function closePausePanel() {
  const back = S.pausePanel;
  S.pausePanel = null;
  if (!back) return;
  S.section = back.prev;
  go(back.view);
  focusResume();
}

// The pause menu opens with «Continue» chosen
function focusResume() {
  const i = focusables().findIndex((el) => el.dataset.act === 'resume');
  document.body.classList.add('pad');  // opened from a controller: show where the cursor is
  if (i >= 0) { S.focus = i; render(); }
}

// The system tabs live in a strip of fixed width: it slides from where it was to keep the chosen
// tab in view (L1/R1), and fades the edge that has more tabs behind it
function followTab(strip, from) {
  const edge = 28;
  strip.scrollLeft = from || 0;
  const fades = () => {
    strip.classList.toggle('more-left', strip.scrollLeft > 1);
    strip.classList.toggle('more-right', strip.scrollLeft + strip.clientWidth < strip.scrollWidth - 1);
  };
  strip.addEventListener('scroll', fades, { passive: true });
  const on = strip.querySelector('.tab.on');
  if (on) {
    const left = on.offsetLeft - edge, right = on.offsetLeft + on.offsetWidth + edge - strip.clientWidth;
    const to = Math.max(0, Math.min(strip.scrollWidth - strip.clientWidth,
      left < strip.scrollLeft ? left : right > strip.scrollLeft ? right : strip.scrollLeft));
    strip.scrollTo({ left: to, behavior: from === undefined ? 'auto' : 'smooth' });
    // Smooth scrolling is skipped when the page is not painting: never leave the tab out of view
    setTimeout(() => {
      if (Math.abs(strip.scrollLeft - to) > 2) strip.scrollLeft = to;
      fades();
    }, 400);
  }
  fades();
}

// Interactive controls inside a settings panel need their listeners again every time it is redrawn
function setupPanel() {
  if (S.view !== 'settings') return;
  if (S.section === 'controls') {
    if (S.ctab === 'touch') setupTouchpad();
    else if (controlSystem()) setAccent(controlSystem().color);
    liveKey = '';  // redraw pressed buttons on the fresh diagram
  }
}

function updatePanel() {
  const panel = document.getElementById('panel');
  if (!panel || S.view !== 'settings') return;
  panel.innerHTML = sectionBody();
  if (S.focus >= 0) focusables()[Math.min(S.focus, focusables().length - 1)]?.classList.add('focus');
  setupPanel();
  setupSliders();
}

function updateStatus() {
  const el = document.getElementById('status');
  if (el) el.innerHTML = statusHTML();
  if (S.view === 'settings' && S.section === 'power') updatePanel();
}

let toastTimer;
function toast(text, bad = false) {
  S.toast = { text, bad };
  render();
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { S.toast = null; render(); }, 3500);
}

function go(view) {
  S.view = view;
  S.focus = -1;
  S.confirm = null;
  render();
}

// ── Actions ──────────────────────────────────────────────────────

async function loadLibrary(path = '/api/library', body) {
  S.lib = body === undefined ? await api.get(path) : await api.post(path, body);
}

function cycleTab(dir) {
  const list = tabs();
  const i = list.findIndex((t) => t.id === S.tab);
  S.tab = list[(i + dir + list.length) % list.length].id;
  S.sel = 0;
  render();
}

function cycleSection(dir) {
  const i = SECTIONS.findIndex(([id]) => id === S.section);
  S.section = SECTIONS[(i + dir + SECTIONS.length) % SECTIONS.length][0];
  S.focus = -1;
  S.confirm = null;
  S.ctlEdit = null;
  refreshSection();
}

// Data each settings section needs: [endpoint, state key]
const SECTION_DATA = {
  display: ['/api/system', 'sys'], power: ['/api/system', 'sys'], system: ['/api/system', 'sys'],
  wifi: ['/api/wifi', 'wifi'], ssh: ['/api/ssh', 'ssh'], upload: ['/api/upload', 'upload'], controls: ['/api/controls', 'controls'],
  remote: ['/api/remote', 'remote'], bluetooth: ['/api/bluetooth', 'bluetooth'],
};

async function loadSection(rescan = false) {
  const spec = SECTION_DATA[S.section];
  if (!spec) return;
  const section = S.section;
  const data = await api.get(spec[0] + (rescan && section === 'wifi' ? '?rescan=1' : '')).catch(() => null);
  if (!data || S.section !== section) return;
  if (section === 'wifi' && S.wifi?.job?.running && data.job && !data.job.running) {
    toast(data.job.ok ? t('Connected to «{network}»', { network: data.job.ssid }) : data.job.error, !data.job.ok);
  }
  if (section === 'bluetooth' && S.bluetooth?.job?.running && data.job && !data.job.running && data.job.ok) {
    const done = { pair: t('«{device}» is paired', { device: data.job.name }), connect: t('«{device}» is connected', { device: data.job.name }) }[data.job.action];
    if (done) toast(done);
  }
  S[spec[1]] = data;
  if (S.view === 'settings') updatePanel();
}

async function refreshSection() {
  render();
  await loadSection(true);
}

// Live sections (Wi-Fi scan and connection, uploads in progress) refresh themselves while open
setInterval(() => {
  if (S.view === 'settings' && ['wifi', 'bluetooth', 'upload', 'ssh', 'remote'].includes(S.section) && !document.hidden) loadSection();
}, 2000);

const idOf = (el) => el?.dataset.id || current()?.id;

const ACTIONS = {
  enter: () => go('library'),

  ctab: (el) => { S.ctab = el.dataset.id; S.ctlEdit = null; S.confirm = null; updatePanel(); renderSheet(); },
  ctl: (el) => { S.ctlEdit = el.dataset.id; S.focus = -1; updatePanel(); renderSheet(); },
  ctlClose: () => { S.ctlEdit = null; S.focus = -1; updatePanel(); renderSheet(); },
  async ctlSet(el) {
    try {
      S.controls = await api.post('/api/controls', { system: controlSystem().id, slot: el.dataset.slot, control: S.ctlEdit, action: el.dataset.value });
      updatePanel();
      renderSheet();
    } catch (e) { toast(e.message, true); }
  },
  async ctlReset() {
    if (S.confirm !== 'reset') {
      S.confirm = 'reset';
      updatePanel();
      setTimeout(() => { if (S.confirm === 'reset') { S.confirm = null; updatePanel(); } }, 4000);
      return;
    }
    S.confirm = null;
    try { S.controls = await api.post('/api/controls/reset', { system: controlSystem().id }); updatePanel(); } catch (e) { toast(e.message, true); }
  },

  kb: (el) => kbType(el.dataset.k),
  kbCancel: () => closeKeyboard(null),
  kbReveal: () => { KB.reveal = !KB.reveal; renderKeyboard(); },

  wifiNet: (el) => {
    const n = S.wifi?.networks.find((x) => x.ssid === el.dataset.ssid);
    if (n) wifiConnect(n.ssid, n.security, n.known);
  },
  async wifiOther() {
    const ssid = await openKeyboard({ title: t('Network name (hidden)'), ok: t('Next') });
    if (!ssid) return;
    const password = await openKeyboard({ title: t('Password for «{network}»', { network: ssid }), hint: t('Leave it empty if the network is open'), masked: true, ok: t('Connect') });
    if (password == null) return;
    try { S.wifi = await api.post('/api/wifi/connect', { ssid, password: password || null }); updatePanel(); } catch (e) { toast(e.message, true); }
  },
  wifiScan: () => loadSection(true),
  async wifiRadio() {
    try { S.wifi = await api.post('/api/wifi/radio', { enabled: !S.wifi?.enabled }); updatePanel(); } catch (e) { toast(e.message, true); }
  },
  async wifiDisconnect() {
    try { S.wifi = await api.post('/api/wifi/disconnect'); updatePanel(); } catch (e) { toast(e.message, true); }
  },
  async wifiForget(el) {
    if (S.confirm !== 'forget') { S.confirm = 'forget'; updatePanel(); return; }
    S.confirm = null;
    try { S.wifi = await api.post('/api/wifi/forget', { ssid: el.dataset.ssid }); updatePanel(); } catch (e) { toast(e.message, true); }
  },
  async btScan() {
    try { S.bluetooth = await api.post('/api/bluetooth/scan'); updatePanel(); } catch (e) { toast(e.message, true); }
  },
  async btPower() {
    try { S.bluetooth = await api.post('/api/bluetooth/power', { enabled: !S.bluetooth?.powered }); updatePanel(); } catch (e) { toast(e.message, true); }
  },
  async btDevice(el) {
    const { do: action, mac } = el.dataset;
    if (action === 'forget' && S.confirm !== 'bt-' + mac) {
      S.confirm = 'bt-' + mac;
      updatePanel();
      setTimeout(() => { if (S.confirm === 'bt-' + mac) { S.confirm = null; updatePanel(); } }, 4000);
      return;
    }
    S.confirm = null;
    try { S.bluetooth = await api.post('/api/bluetooth/device', { mac, action }); updatePanel(); } catch (e) { toast(e.message, true); }
  },
  async sshToggle() {
    const on = S.ssh?.enabled && S.ssh?.active;
    if (on && S.confirm !== 'ssh-off') {
      S.confirm = 'ssh-off';
      updatePanel();
      setTimeout(() => { if (S.confirm === 'ssh-off') { S.confirm = null; updatePanel(); } }, 4000);
      return;
    }
    S.confirm = null;
    try { S.ssh = await api.post('/api/ssh', { enabled: !on }); updatePanel(); } catch (e) { toast(e.message, true); }
  },
  async fullscreenToggle() {
    try {
      await api.post('/api/fullscreen', { enabled: S.sys?.fullscreen === false });
      toast(t('Reopening the console…'));
    } catch (e) { toast(e.message, true); }
  },
  async uploadToggle() {
    try { S.upload = await api.post('/api/upload', { enabled: !S.upload?.enabled }); updatePanel(); } catch (e) { toast(e.message, true); }
  },
  async remoteToggle() {
    try { S.remote = await api.post('/api/remote', { enabled: !S.remote?.enabled }); updatePanel(); } catch (e) { toast(e.message, true); }
  },
  async remoteForget() {
    if (S.confirm !== 'forget') {
      S.confirm = 'forget';
      updatePanel();
      setTimeout(() => { if (S.confirm === 'forget') { S.confirm = null; updatePanel(); } }, 4000);
      return;
    }
    S.confirm = null;
    try { S.remote = await api.post('/api/remote/forget'); updatePanel(); } catch (e) { toast(e.message, true); }
  },
  tab: (el) => { S.tab = el.dataset.id; S.sel = 0; render(); },
  tabPrev: () => cycleTab(-1),
  tabNext: () => cycleTab(1),
  pick: (el) => {
    const i = +el.dataset.i;
    if (i === S.sel) return ACTIONS.open();
    S.sel = i;
    render();
  },
  open: (el) => { const id = idOf(el); if (id) { S.game = id; go('game'); } },
  settings: () => { go('settings'); refreshSection(); },
  section: (el) => { S.section = el.dataset.id; S.focus = -1; S.confirm = null; S.ctlEdit = null; refreshSection(); },
  sectionNext: () => cycleSection(1),
  back: () => {
    if (S.pausePanel) return closePausePanel();
    go(S.view === 'game' || S.view === 'settings' ? 'library' : S.view);
  },
  async resume(el) {
    S.pausePanel = null;
    S.confirm = null;
    await api.post('/api/resume', { then: el?.dataset?.then || null }).catch((e) => toast(e.message, true));
    if (S.status?.running) S.status.running.paused = false;
    render();
  },
  pausePanel(el) {
    S.pausePanel = { section: el.dataset.id, view: S.view, prev: S.section };
    const g = gameOf(running()?.id);
    if (el.dataset.id === 'controls' && g) S.ctab = S.controls?.systems.some((x) => x.id === g.system) ? g.system : S.ctab;
    S.section = el.dataset.id;
    go('settings');
    refreshSection();
  },
  slider: () => {},
  reload: () => location.reload(),
  async language(el) {
    if (el.dataset.id === LANG) return;
    try {
      await api.post('/api/language', { language: el.dataset.id });
      location.hash = 'settings=language';  // the page comes back in the new language, on this screen
      location.reload();
    } catch (e) { toast(e.message, true); }
  },

  async play(el) {
    const g = gameOf(idOf(el));
    if (!g) return;
    try {
      await api.post('/api/launch', { id: g.id });
      S.status = { ...S.status, running: { id: g.id, title: g.title, since: Date.now() / 1000 } };
      render();
    } catch (e) { toast(e.message, true); }
  },
  async quit() {
    if (paused() && S.confirm !== 'quit') {
      S.confirm = 'quit';
      render();
      setTimeout(() => { if (S.confirm === 'quit') { S.confirm = null; render(); } }, 4000);
      return;
    }
    S.confirm = null;
    S.pausePanel = null;
    await api.post('/api/quit').catch((e) => toast(e.message, true));
  },
  async fav(el) {
    const g = gameOf(idOf(el));
    if (!g) return;
    await loadLibrary('/api/game', { id: g.id, favorite: !g.favorite }).catch((e) => toast(e.message, true));
    render();
  },
  async hide(el) {
    const g = gameOf(idOf(el));
    if (!g) return;
    await loadLibrary('/api/game', { id: g.id, hidden: !g.hidden }).catch((e) => toast(e.message, true));
    render();
  },
  async emuset(el) {
    const s = sysOf(el.dataset.sys);
    const it = s?.emulator.settings?.items.find((i) => i.id === el.dataset.id);
    if (!it) return;
    const next = it.options[(it.options.findIndex((o) => o.value === it.value) + 1) % it.options.length];
    try {
      await loadLibrary('/api/emulator-setting', { system: s.id, id: it.id, value: next.value });
      render();
    } catch (e) { toast(e.message, true); }
  },
  async scan() {
    toast(t('Looking for games…'));
    await loadLibrary('/api/scan', {}).catch((e) => toast(e.message, true));
    toast(t('{games} in the library', { games: tn(S.lib.games.length, '{n} game', '{n} games') }));
  },
  async covers() {
    await api.post('/api/covers').catch((e) => toast(e.message, true));
    S.status = await api.get('/api/status').catch(() => S.status);
    render();
  },
  async power(el) {
    const action = el.dataset.id;
    if (S.confirm !== action) {
      S.confirm = action;
      render();
      setTimeout(() => { if (S.confirm === action) { S.confirm = null; if (S.view === 'settings') render(); } }, 4000);
      return;
    }
    S.confirm = null;
    await api.post('/api/power', { action }).catch((e) => toast(e.message, true));
  },
};

app.addEventListener('click', (e) => {
  const el = e.target.closest('[data-act]');
  if (!el || el.disabled) return;
  const fn = ACTIONS[el.dataset.act];
  if (fn) fn(el);
});

// The mouse pointer shows while the mouse is in use (on a PC); never for the touch screen or a gamepad
document.addEventListener('pointermove', (e) => { if (e.pointerType === 'mouse') document.body.classList.add('mouse'); });

// Holding the logo for 3 s reloads the interface (handy while developing on the device)
let holdTimer;
app.addEventListener('pointerdown', (e) => {
  document.body.classList.remove('pad');
  if (e.pointerType !== 'mouse') document.body.classList.remove('mouse');
  if (e.target.closest('[data-hold="reload"]')) holdTimer = setTimeout(() => location.reload(), 3000);
});
['pointerup', 'pointercancel', 'pointerleave'].forEach((t) => app.addEventListener(t, () => clearTimeout(holdTimer)));

// ── Gamepad and keyboard ─────────────────────────────────────────

function moveFocus(dir) {
  const items = focusables();
  if (!items.length) return;
  S.focus = S.focus < 0 ? 0 : (S.focus + dir + items.length) % items.length;
  items.forEach((x) => x.classList.remove('focus'));
  items[S.focus].classList.add('focus');
  items[S.focus].scrollIntoView({ block: 'nearest' });
}

function press(b) {
  document.body.classList.add('pad');
  document.body.classList.remove('mouse');
  if (running() && !paused()) return;
  if (KB.open) return kbButton(b);
  if (nudgeSlider(b)) return;
  if (paused() && !S.pausePanel) {
    if (b === 'B' || b === 'START') return ACTIONS.resume();
    if (b === 'UP' || b === 'LEFT') moveFocus(-1);
    else if (b === 'DOWN' || b === 'RIGHT') moveFocus(1);
    else if (b === 'A') focusables()[S.focus]?.click();
    return;
  }
  if (S.ctlEdit && b === 'B') return ACTIONS.ctlClose();
  if (S.view === 'boot') { if (b === 'A' || b === 'START') go('library'); return; }
  if (S.view === 'library') {
    const n = shelf().length;
    if (b === 'LEFT' || b === 'RIGHT') { if (n) { S.sel = (S.sel + (b === 'LEFT' ? -1 : 1) + n) % n; render(); } }
    else if (b === 'A') ACTIONS.play();
    else if (b === 'Y') ACTIONS.open();
    else if (b === 'X') ACTIONS.fav();
    else if (b === 'L1' || b === 'R1') cycleTab(b === 'L1' ? -1 : 1);
    else if (b === 'START') ACTIONS.settings();
    return;
  }
  if (b === 'B') return ACTIONS.back();
  if (S.view === 'game' && b === 'START') return ACTIONS.play();
  if (S.view === 'game' && b === 'X') return ACTIONS.fav();
  if (S.view === 'settings' && (b === 'L1' || b === 'R1')) return cycleSection(b === 'L1' ? -1 : 1);
  if (b === 'UP' || b === 'LEFT') moveFocus(-1);
  else if (b === 'DOWN' || b === 'RIGHT') moveFocus(1);
  else if (b === 'A') focusables()[S.focus]?.click();
}

const KEYS = { ArrowLeft: 'LEFT', ArrowRight: 'RIGHT', ArrowUp: 'UP', ArrowDown: 'DOWN', Enter: 'A', Escape: 'B', Backspace: 'B',
  x: 'X', y: 'Y', q: 'L1', e: 'R1', s: 'START' };
addEventListener('keydown', (e) => {
  if (KB.open) {
    // A physical keyboard types straight into the on-screen one
    e.preventDefault();
    if (e.key.length === 1) { if (KB.value.length < 128) KB.value += e.key; renderKeyboard(); }
    else if (e.key === 'Backspace') kbType('⌫');
    else if (e.key === 'Enter') kbType('OK');
    else if (e.key === 'Escape') closeKeyboard(null);
    else if (e.key.startsWith('Arrow')) kbButton(e.key.slice(5).toUpperCase());
    return;
  }
  const b = KEYS[e.key];
  if (b) { e.preventDefault(); press(b); }
});

// Gamepad API button index → console control. Chrome reports 'standard' for pads it knows; the
// console's own controller (and the virtual test pad) appear raw, in Linux button-code order,
// with the D-pad on axes 6/7 and the analog triggers on axes 2/5.
const PAD_STANDARD = ['south', 'east', 'west', 'north', 'l1', 'r1', 'l2', 'r2', 'select', 'start', 'l3', 'r3', 'up', 'down', 'left', 'right', 'home'];
const PAD_RAW = ['south', 'east', 'north', 'west', 'l1', 'r1', 'l2', 'r2', 'select', 'start', 'home', 'l3', 'r3'];
// Console control → interface button. The console prints Nintendo-style labels: A on the right, B at the bottom.
const UI_BUTTON = { east: 'A', south: 'B', north: 'X', west: 'Y', l1: 'L1', r1: 'R1', select: 'SELECT', start: 'START',
  up: 'UP', down: 'DOWN', left: 'LEFT', right: 'RIGHT' };

function padState(p) {
  const on = new Set();
  const std = p.mapping === 'standard';
  (std ? PAD_STANDARD : PAD_RAW).forEach((id, i) => { if (p.buttons[i]?.pressed) on.add(id); });
  const a = p.axes;
  if (!std) {
    if (a[6] < -0.5) on.add('left');
    if (a[6] > 0.5) on.add('right');
    if (a[7] < -0.5) on.add('up');
    if (a[7] > 0.5) on.add('down');
    if ((a[2] ?? -1) > 0) on.add('l2');
    if ((a[5] ?? -1) > 0) on.add('r2');
  }
  return { on, lx: a[0] || 0, ly: a[1] || 0, rx: a[std ? 2 : 3] || 0, ry: a[std ? 3 : 4] || 0 };
}

const padPrev = {}, padSig = {};
let stickDir = null, stickAt = 0, exitHold = 0, liveKey = '', livePad = null;

function pollPads(t) {
  const pads = navigator.getGamepads ? [...navigator.getGamepads()].filter(Boolean) : [];
  // On the controls screen the controller only lights up the diagram; SELECT + START held leaves
  const testing = S.view === 'settings' && S.section === 'controls' && S.ctab !== 'touch' && !S.ctlEdit && !KB.open;
  let live = null, liveFrom = null;
  for (const p of pads) {
    const st = padState(p);
    // With several controllers (the console's own, phones) the diagram follows the last one used
    const sig = [...st.on].sort().join() + p.axes.map((v) => v.toFixed(1)).join();
    if (padSig[p.index] !== undefined && sig !== padSig[p.index]) livePad = p.index;
    padSig[p.index] = sig;
    if (!live || p.index === livePad) { live = st; liveFrom = p; }
    const prev = padPrev[p.index] || new Set();
    if (!testing) {
      for (const id of st.on) if (!prev.has(id) && UI_BUTTON[id]) press(UI_BUTTON[id]);
      const dir = Math.abs(st.lx) > 0.6 ? (st.lx < 0 ? 'LEFT' : 'RIGHT') : Math.abs(st.ly) > 0.6 ? (st.ly < 0 ? 'UP' : 'DOWN') : null;
      if (dir && (dir !== stickDir || t - stickAt > (stickDir === dir ? 140 : 0))) {
        press(dir);
        stickAt = t + (dir !== stickDir ? 260 : 0);
      }
      stickDir = dir;
    }
    padPrev[p.index] = st.on;
  }
  if (testing) {
    drawLive(live, liveFrom);
    if (live?.on.has('select') && live.on.has('start')) {
      exitHold = exitHold || t;
      if (t - exitHold > 1000) { exitHold = 0; ACTIONS.back(); }
    } else {
      exitHold = 0;
    }
  }
  requestAnimationFrame(pollPads);
}

function drawLive(st, pad) {
  if (!document.querySelector('.ctl-wrap')) return;
  const on = st ? st.on : new Set();
  const key = [...on].sort().join() + (pad ? pad.axes.map((v) => v.toFixed(2)).join() + pad.id : '');
  if (key === liveKey) return;
  liveKey = key;
  document.querySelectorAll('.ctl-wrap [data-id]').forEach((el) => el.classList.toggle('on', on.has(el.dataset.id)));
  document.querySelectorAll('.ctl-wrap [data-lead]').forEach((el) => el.classList.toggle('on', on.has(el.dataset.lead)));
  document.querySelectorAll('.combo[data-id]').forEach((el) => el.classList.toggle('on', on.has('home') && on.has(el.dataset.id)));
  for (const [id, x, y] of [['l3', st?.lx, st?.ly], ['r3', st?.rx, st?.ry]]) {
    document.getElementById(`cap-${id}`)?.setAttribute('transform', `translate(${(x || 0) * 4} ${(y || 0) * 4})`);
  }
  const name = document.getElementById('padname');
  if (name) name.textContent = padNameText(pad);
  // Raw data as the browser sees it: handy while bringing up the controller firmware
  const raw = document.getElementById('padraw');
  if (raw) {
    raw.textContent = pad ? `${pad.mapping || t('no standard mapping')} · ${t('buttons pressed')}: ${pad.buttons.map((b, i) => (b.pressed ? i : null)).filter((i) => i !== null).join(' ') || '—'}`
      + ` · ${t('axes')}: ${pad.axes.map((v, i) => `${i}:${v.toFixed(2)}`).join(' ')}` : '';
  }
}

// ── Touch test and brightness ────────────────────────────────────

function setupTouchpad() {
  const padEl = document.getElementById('touchpad');
  const count = document.getElementById('tcount');
  if (!padEl) return;
  const colors = ['var(--accent)', '#FF4D3D', '#3DDC84', '#FFB020', '#B36BFF', '#22D3EE', '#F472B6', '#F4F4F1', '#A3E635', '#FB923C'];
  let most = 0;
  const draw = (e) => {
    e.preventDefault();
    const box = padEl.getBoundingClientRect();
    const scale = box.width / padEl.offsetWidth;
    const stage = app.getBoundingClientRect();
    most = Math.max(most, e.touches.length);
    padEl.innerHTML = [...e.touches].map((t, i) => {
      const x = (t.clientX - box.left) / scale, y = (t.clientY - box.top) / scale;
      const sx = Math.round((t.clientX - stage.left) / scale), sy = Math.round((t.clientY - stage.top) / scale);
      return `<div class="pt" style="left:${x}px;top:${y}px;--c:${colors[i % colors.length]}">${i + 1}<span>${sx}, ${sy}</span></div>`;
    }).join('') || `<div class="hint-text">${t('TOUCH HERE')}</div>`;
    count.textContent = t('{fingers} · most at once: {most}', { fingers: tn(e.touches.length, '{n} finger', '{n} fingers'), most });
  };
  ['touchstart', 'touchmove', 'touchend', 'touchcancel'].forEach((t) => padEl.addEventListener(t, draw, { passive: false }));
}

// Brightness and volume sliders, wherever they are drawn (settings, pause menu): called after every redraw
function setupSliders() {
  const wire = (id, label, send) => {
    const input = document.getElementById(id);
    if (!input || input.dataset.wired) return;
    input.dataset.wired = 1;
    let timer;
    input.addEventListener('input', () => {
      const p = Math.round((input.value - input.min) / (input.max - input.min) * 100);
      input.style.setProperty('--p', `${p}%`);
      document.getElementById(label).textContent = `${p} %`;
      clearTimeout(timer);
      timer = setTimeout(() => send(+input.value).catch((e) => toast(e.message, true)), 80);
    });
  };
  wire('bright', 'brval', (value) => api.post('/api/brightness', { value })
    .then((r) => { if (S.sys?.brightness) S.sys.brightness.value = r.value; }));  // a later redraw keeps the new value
  wire('vol', 'volval', (value) => api.post('/api/volume', { value })
    .then((snd) => { if (S.status) S.status.sound = snd; }));
}

// A focused slider moves with LEFT / RIGHT
function nudgeSlider(b) {
  const el = focusables()[S.focus];
  if (!el || el.type !== 'range' || (b !== 'LEFT' && b !== 'RIGHT')) return false;
  const step = +el.step || 1;
  el.value = Math.max(+el.min, Math.min(+el.max, +el.value + (b === 'LEFT' ? -step : step)));
  el.dispatchEvent(new Event('input'));
  return true;
}

// ── Polling and start-up ─────────────────────────────────────────

async function poll() {
  try {
    const st = await api.get('/api/status');
    const was = S.status?.running?.id, now = st.running?.id;
    const pauseWas = paused(), pauseNow = !!st.running?.paused;
    const coversWere = S.status?.covers?.running;
    const phonesWere = S.status?.phones ?? st.phones;
    S.status = st;
    if (st.phones !== phonesWere) {
      toast(st.phones > phonesWere ? t('Phone connected as a gamepad') : t('A phone is no longer a gamepad'));
      if (S.view === 'settings' && S.section === 'remote') loadSection();
    }
    if (pauseWas !== pauseNow) {
      // Opened by ★ or three fingers, or closed from the game: the interface follows
      if (!pauseNow && S.pausePanel) { S.section = S.pausePanel.prev; S.view = S.pausePanel.view; S.pausePanel = null; }
      S.confirm = null;
      S.focus = -1;
      render();
      if (pauseNow) focusResume();
    }
    if (was !== now || (S.lib && st.scanned !== S.lib.scanned) || (coversWere && !st.covers.running)) {
      if (!now) { await loadLibrary(); S.pausePanel = null; }
      if (S.view !== 'boot') render();
    } else if (S.view === 'settings' && S.section === 'library' && st.covers.running) {
      render();
    } else {
      updateStatus();
    }
  } catch { /* server restarting: keep the last state */ }
  clearTimeout(pollTimer);
  pollTimer = setTimeout(poll, running() ? 1500 : 3000);  // a game is open: notice the pause menu soon (focus is quicker)
}
let pollTimer;
// The pause menu brings this window to the front: ask right away
addEventListener('focus', () => { clearTimeout(pollTimer); poll(); });

function fitStage() {
  app.style.setProperty('--s', Math.min(innerWidth / 1280, innerHeight / 720));
}

async function boot() {
  fitStage();
  addEventListener('resize', fitStage);
  await document.fonts.ready;
  setAccent(DEFAULT_ACCENT);
  render();
  const fill = setInterval(() => {
    S.boot = Math.min(S.lib ? BAR : BAR * 0.7, S.boot + 2);
    const bar = document.getElementById('bootbar');
    if (bar && S.view === 'boot') bar.outerHTML = viewBoot().match(/<div class="bar"[\s\S]*?<\/div>/)[0];
    if (S.boot >= BAR) {
      clearInterval(fill);
      S.bootReady = true;
      if (S.view === 'boot') render();
      setTimeout(() => { if (S.view === 'boot') go('library'); }, 2500);
    }
  }, 30);
  for (;;) {
    try {
      [S.status, S.sys, S.controls] = await Promise.all([api.get('/api/status'), api.get('/api/system'), api.get('/api/controls')]);
      const lib = await api.get('/api/library');
      if (lib.scanned) { S.lib = lib; break; }
    } catch { /* server still starting */ }
    await new Promise((r) => setTimeout(r, 500));
  }
  // Deep links for development: #library, #game=<id>, #settings=<section>[,<controls tab>[,<control>]], #keyboard
  const [link, arg = ''] = decodeURIComponent(location.hash.slice(1)).split('=');
  const [section, tab, control] = arg.split(',');
  if (link === 'game' && gameOf(arg)) { S.game = arg; go('game'); }
  else if (link === 'settings') {
    S.section = SECTIONS.some(([id]) => id === section) ? section : 'library';
    if (tab) S.ctab = tab;
    if (control) S.ctlEdit = control;
    ACTIONS.settings();
  }
  else if (link === 'keyboard') { S.section = 'wifi'; ACTIONS.settings(); openKeyboard({ title: t('Password for «{network}»', { network: 'Test' }), value: 'Key-2026', masked: true, ok: t('Connect') }); }
  else if (link === 'library') go('library');
  else if (S.view === 'boot') render();
  setTimeout(poll, 3000);
  requestAnimationFrame(pollPads);
  setInterval(() => { const c = document.getElementById('clock'); if (c) c.textContent = clock(); }, 10000);
}

boot();
