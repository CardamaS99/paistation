'use strict';
/* PAIStation Vault: the library, a game with its versions and saves, adding games, and the settings.
 * Views are chosen by the address (#/, #/game/<id>, #/memcards/<system>, #/new, #/settings); every change
 * goes to vault.py with the X-Vault header, and files go up in chunks first (see upload()). */

const S = { me: null, lib: null, game: null, system: 'all', query: '' };
const $ = (sel, root = document) => root.querySelector(sel);
const main = $('#main');
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

const api = {
  async call(method, url, body) {
    const r = await fetch(url, { method, headers: { 'X-Vault': '1', 'Content-Type': 'application/json' }, body: body ? JSON.stringify(body) : undefined });
    const data = await r.json().catch(() => ({}));
    if (r.status === 401 && url !== '/api/login' && url !== '/api/password') { S.me = { ...S.me, signed_in: false }; route(); }
    if (!r.ok) throw new Error(data.error || r.statusText);
    return data;
  },
  get: (url) => api.call('GET', url),
  post: (url, body) => api.call('POST', url, body || {}),
  del: (url) => api.call('DELETE', url),
};

function bytes(n) {
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0;
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
  return `${n >= 100 || i === 0 ? Math.round(n) : n.toFixed(1)} ${units[i]}`.replace('.', LANG === 'en' ? '.' : ',');
}

const when = (s) => (s ? new Date(s * 1000).toLocaleString(LOCALE, { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' }) : '');
const system = (id) => S.lib?.systems.find((s) => s.id === id) || { id, name: id, short: id, color: '#3D6BFF' };

let toastTimer;
function toast(text, bad) {
  const el = $('#toast');
  el.textContent = text;
  el.className = 'show' + (bad ? ' bad' : '');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.className = ''; }, 3500);
}

// Colors come from the data: set as custom properties after drawing (the page's CSP allows no style attributes)
function paint(root = document) {
  root.querySelectorAll('[data-color]').forEach((el) => el.style.setProperty('--c', el.dataset.color));
  root.querySelectorAll('[data-progress]').forEach((el) => el.style.setProperty('--p', el.dataset.progress + '%'));
}

// ── Uploads ──────────────────────────────────────────────────────

const PIECE = 8 * 1024 * 1024;

// Sends a file in pieces and returns its SHA-256; a dropped piece is tried again from what arrived
async function upload(file, progress) {
  const { id } = await api.post('/api/uploads', { size: file.size });
  let offset = 0;
  let tries = 0;
  for (;;) {
    const piece = file.slice(offset, offset + PIECE);
    try {
      const r = await fetch(`/api/uploads/${id}?offset=${offset}`, { method: 'PUT', headers: { 'X-Vault': '1' }, body: piece });
      const data = await r.json();
      if (!r.ok) throw new Error(data.error || r.statusText);
      offset = data.received;
      tries = 0;
      progress?.(file.size ? offset / file.size : 1);
      if (data.sha256) return data.sha256;
    } catch (e) {
      if (++tries > 5) throw e;
      await new Promise((ok) => setTimeout(ok, 1000 * tries));
      offset = (await api.get(`/api/uploads/${id}`)).received;
    }
  }
}

// A drop zone for files, with a row per file and its progress; returns an object to read them back
function dropZone(el, { multiple = true, accept = '' } = {}) {
  const files = [];
  el.innerHTML = `<label class="drop"><input type="file" ${multiple ? 'multiple' : ''} accept="${esc(accept)}" hidden>
    <b>${t(multiple ? 'Drop the files here' : 'Drop the file here')}</b><small>${t('or click to choose')}</small></label><div class="list"></div>`;
  const input = $('input', el);
  const list = $('.list', el);
  const draw = () => {
    list.innerHTML = files.map((f, i) => `<div class="item"><div class="top"><span class="name">${esc(f.file.name)}</span>
      <span class="state">${f.sha ? t('Uploaded') : f.error ? `<b class="bad-text">${esc(f.error)}</b>` : f.p ? Math.round(f.p * 100) + ' %' : bytes(f.file.size)}</span>
      ${f.p ? '' : `<button type="button" class="link" data-remove="${i}">${t('Remove')}</button>`}</div>
      <div class="bar"><i data-progress="${Math.round((f.p || 0) * 100)}"></i></div></div>`).join('');
    paint(list);
  };
  const add = (list) => {
    for (const file of list) {
      if (!multiple) files.length = 0;
      files.push({ file, p: 0 });
    }
    draw();
  };
  input.addEventListener('change', () => { add(input.files); input.value = ''; });
  const drop = $('.drop', el);
  drop.addEventListener('dragover', (e) => { e.preventDefault(); drop.classList.add('over'); });
  drop.addEventListener('dragleave', () => drop.classList.remove('over'));
  drop.addEventListener('drop', (e) => { e.preventDefault(); drop.classList.remove('over'); add(e.dataTransfer.files); });
  list.addEventListener('click', (e) => {
    const i = e.target.dataset.remove;
    if (i !== undefined) { files.splice(+i, 1); draw(); }
  });
  return {
    files,
    async send() {
      const out = [];
      for (const f of files) {
        if (!f.sha) {
          f.error = null;
          try {
            f.sha = await upload(f.file, (p) => { f.p = p; draw(); });
          } catch (e) { f.error = e.message; f.p = 0; draw(); throw e; }
        }
        out.push({ name: f.file.name, sha256: f.sha, file: f.file });
      }
      draw();
      return out;
    },
  };
}

// ── Header and sign-in ───────────────────────────────────────────

function header() {
  const on = S.me?.signed_in;
  const here = location.hash || '#/';
  const link = (href, text) => `<a href="${href}" class="${here === href || (href !== '#/' && here.startsWith(href)) ? 'on' : ''}">${text}</a>`;
  $('#top').innerHTML = `<a class="brand" href="#/"><b>PAIStation</b><span>${t('Vault')}</span></a>
    ${on ? `<nav>${link('#/', t('Library'))}${link('#/new', t('Add a game'))}${link('#/settings', t('Settings'))}
      <button class="link" id="logout">${t('Sign out')}</button></nav>` : ''}`;
  $('#logout')?.addEventListener('click', async () => {
    await api.post('/api/logout');
    S.me.signed_in = false;
    location.hash = '#/';
    route();
  });
}

function viewLogin() {
  main.innerHTML = `<section class="login"><h1>${t('Your games, safe')}</h1>
    <p>${S.me?.password_set ? t('This vault is private. Enter its password.') : t('There is no password yet: set it on the server with «vault.py password».')}</p>
    ${S.me?.password_set ? `<form id="login"><input type="password" id="pw" autocomplete="current-password" placeholder="${t('Password')}" required autofocus>
      <button class="btn">${t('Sign in')}</button></form><p class="err" id="err"></p>` : ''}</section>`;
  $('#login')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const btn = $('#login .btn');
    btn.disabled = true;
    try {
      await api.post('/api/login', { password: $('#pw').value });
      S.me.signed_in = true;
      route();
    } catch (err) {
      $('#err').textContent = err.message;
      $('#pw').select();
    } finally { btn.disabled = false; }
  });
}

// ── Library ──────────────────────────────────────────────────────

function cover(g, cls = 'cover') {
  const s = system(g.system);
  return `<div class="${cls}" data-color="${s.color}">${g.cover ? `<img src="/cover/${g.id}?v=${g.updated}" alt="" loading="lazy">` : `<span>${esc(s.short)}</span>`}</div>`;
}

function viewLibrary() {
  const lib = S.lib;
  const counts = {};
  lib.games.forEach((g) => { counts[g.system] = (counts[g.system] || 0) + 1; });
  const q = S.query.trim().toLowerCase();
  const games = lib.games.filter((g) => (S.system === 'all' || g.system === S.system) &&
    (!q || `${g.title} ${g.serial || ''} ${g.region || ''}`.toLowerCase().includes(q)));
  const chips = [['all', t('All'), lib.games.length, '#F4F4F1'], ...lib.systems.filter((s) => counts[s.id]).map((s) => [s.id, s.short, counts[s.id], s.color])];
  const total = lib.games.reduce((a, g) => a + g.size, 0);
  const cards = Object.entries(lib.memcards || {}).filter(([id]) => S.system === 'all' || id === S.system);
  main.innerHTML = `<div class="head"><div><h1>${t('Library')}</h1>
      <p>${t('{n} games · {size} · {free} free on the server', { n: lib.games.length, size: bytes(total), free: bytes(lib.storage.free) })}</p></div>
      <div class="tools"><input type="search" id="q" placeholder="${t('Search')}" value="${esc(S.query)}">
      ${lib.games.length ? `<a class="btn small" href="/api/download${S.system === 'all' ? '' : `?system=${S.system}`}" title="${t('The newest version of each game, in the folders of the console’s Games folder')}">${S.system === 'all' ? t('Download all') : t('Download all of {system}', { system: esc(system(S.system).short) })}</a>` : ''}</div></div>
    <div class="chips">${chips.map(([id, name, n, color]) => `<button class="chip${S.system === id ? ' on' : ''}" data-sys="${id}" data-color="${color}">${esc(name)} <small>${n}</small></button>`).join('')}</div>
    ${cards.length ? `<div class="rows">${cards.map(([id, n]) => `<a class="row" href="#/memcards/${id}"><span>${t('{system} memory cards', { system: esc(system(id).name) })}</span><span class="val">${n}</span></a>`).join('')}</div>` : ''}
    <div class="grid">${games.map((g) => `<a class="card" href="#/game/${g.id}">${cover(g)}
      <div class="info"><b>${esc(g.title)}</b><small><i data-color="${system(g.system).color}">${esc(system(g.system).short)}</i>${esc(g.region || '')}</small>
      <small>${t(g.versions === 1 ? '1 version' : '{n} versions', { n: g.versions })} · ${t(g.saves === 1 ? '1 save' : '{n} saves', { n: g.saves })} · ${bytes(g.size)}</small></div></a>`).join('')}</div>
    ${games.length ? '' : `<p class="empty">${lib.games.length ? t('No game matches.') : t('No games yet: add one, or push the console’s library with push.py.')}</p>`}`;
  paint(main);
  const q2 = $('#q');
  q2.addEventListener('input', () => {
    S.query = q2.value;
    const pos = q2.selectionStart;
    viewLibrary();
    const again = $('#q');
    again.focus();
    again.setSelectionRange(pos, pos);
  });
  main.querySelectorAll('[data-sys]').forEach((b) => b.addEventListener('click', () => { S.system = b.dataset.sys; viewLibrary(); }));
}

// ── A game ───────────────────────────────────────────────────────

const KIND = { original: () => t('Original'), patch: () => t('Patch'), full: () => t('Modified copy') };
const SAVE_KIND = { save: () => t('Save'), state: () => t('Save state'), memcard: () => t('Memory card') };

function savesList(saves) {
  // One group per file: the newest copy, and the earlier ones behind it
  const groups = new Map();
  saves.forEach((s) => {
    const key = s.kind + '/' + s.name;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(s);
  });
  if (!groups.size) return `<p class="empty">${t('No saves yet.')}</p>`;
  return [...groups.values()].map(([last, ...older]) => `<div class="entry">
    <div class="entry-head"><div><b>${esc(last.name)}</b><small><i class="tag">${SAVE_KIND[last.kind]()}</i>${bytes(last.size)} · ${when(last.mtime)}${last.device ? ' · ' + esc(last.device) : ''}</small>
      ${last.note ? `<p class="note">${esc(last.note)}</p>` : ''}</div>
      <div class="btns"><a class="btn small" href="/dl/${last.sha256}/${encodeURIComponent(last.name)}">${t('Download')}</a>
      <button class="link" data-note="${last.id}">${t('Note')}</button><button class="link danger" data-del-save="${last.id}">${t('Delete')}</button></div></div>
    ${older.length ? `<details><summary>${t(older.length === 1 ? '1 earlier copy' : '{n} earlier copies', { n: older.length })}</summary>
      ${older.map((s) => `<div class="older"><span>${when(s.mtime)}${s.device ? ' · ' + esc(s.device) : ''} · ${bytes(s.size)}${s.note ? ' · ' + esc(s.note) : ''}</span>
        <span class="btns"><a class="link" href="/dl/${s.sha256}/${encodeURIComponent(s.name)}">${t('Download')}</a>
        <button class="link danger" data-del-save="${s.id}">${t('Delete')}</button></span></div>`).join('')}</details>` : ''}</div>`).join('');
}

function viewGame() {
  const g = S.game;
  const s = system(g.system);
  const byId = Object.fromEntries(g.versions.map((v) => [v.id, v]));
  main.innerHTML = `<a class="back" href="#/">← ${t('Library')}</a>
    <div class="game" data-color="${s.color}">
      <div class="side">${cover(g, 'cover big')}<button class="link" id="setcover">${t(g.cover ? 'Change the cover' : 'Add a cover')}</button></div>
      <div class="body">
        <span class="label">${esc(s.name)}</span>
        <h1>${esc(g.title)}</h1>
        <div class="facts">${g.serial ? `<span>${esc(g.serial)}</span>` : ''}${g.region ? `<span>${esc(g.region)}</span>` : ''}<span>${t('Added {date}', { date: when(g.added) })}</span></div>
        ${g.notes ? `<p class="note">${esc(g.notes)}</p>` : ''}
        <button class="link" id="edit">${t('Edit the details')}</button>

        <div class="section-head"><span class="label">${t('Versions')}</span><button class="btn small" id="addversion">${t('New version')}</button></div>
        ${g.versions.map((v) => `<div class="entry">
          <div class="entry-head"><div><b>${esc(v.name)}</b><small><i class="tag ${v.kind}">${KIND[v.kind]()}</i>${v.kind === 'patch' ? t('over «{base}»', { base: esc(byId[v.base]?.name || t('a deleted version')) }) + ' · ' : ''}${when(v.created)}</small>
            ${v.notes ? `<p class="note">${esc(v.notes)}</p>` : ''}</div>
            <div class="btns"><a class="btn small" href="/api/versions/${v.id}/download">${v.kind === 'patch' ? t('Download patched') : t('Download')}</a>
            <button class="link" data-edit-version="${v.id}">${t('Edit')}</button><button class="link danger" data-del-version="${v.id}">${t('Delete')}</button></div></div>
          <div class="files">${v.files.map((f) => `<a href="/dl/${f.sha256}/${encodeURIComponent(f.name)}"><span>${esc(f.name)}</span><small>${bytes(f.size)}</small></a>`).join('')}</div></div>`).join('')}

        <div class="section-head"><span class="label">${t('Saves')}</span><button class="btn small" id="addsave">${t('Upload a save')}</button></div>
        ${savesList(g.saves)}

        <div class="section-head"><span class="label">${t('Delete')}</span></div>
        <button class="link danger" id="delgame">${t('Delete this game, its versions and its saves')}</button>
      </div></div>`;
  paint(main);
  $('#setcover').addEventListener('click', coverDialog);
  $('#edit').addEventListener('click', editGameDialog);
  $('#addversion').addEventListener('click', versionDialog);
  $('#addsave').addEventListener('click', () => saveDialog(g.id));
  $('#delgame').addEventListener('click', async () => {
    if (!await confirmDialog(t('Delete «{title}»?', { title: g.title }), t('Its versions and saves go too, and cannot be recovered.'))) return;
    try { await api.del(`/api/games/${g.id}`); toast(t('Game deleted')); location.hash = '#/'; } catch (e) { toast(e.message, true); }
  });
  bindSaves(() => loadGame(g.id));
  main.querySelectorAll('[data-del-version]').forEach((b) => b.addEventListener('click', async () => {
    const v = byId[b.dataset.delVersion];
    if (!await confirmDialog(t('Delete the version «{name}»?', { name: v.name }), t('Its files are deleted unless another version uses them.'))) return;
    try { await api.del(`/api/versions/${v.id}`); loadGame(g.id); } catch (e) { toast(e.message, true); }
  }));
  main.querySelectorAll('[data-edit-version]').forEach((b) => b.addEventListener('click', () => {
    const v = byId[b.dataset.editVersion];
    formDialog(t('Edit the version'), [['name', t('Name'), v.name], ['notes', t('Notes'), v.notes, 'area']], async (data) => {
      await api.post(`/api/versions/${v.id}`, data);
      loadGame(g.id);
    });
  }));
}

function bindSaves(reload) {
  main.querySelectorAll('[data-del-save]').forEach((b) => b.addEventListener('click', async () => {
    if (!await confirmDialog(t('Delete this save?'), t('It cannot be recovered.'))) return;
    try { await api.del(`/api/saves/${b.dataset.delSave}`); reload(); } catch (e) { toast(e.message, true); }
  }));
  main.querySelectorAll('[data-note]').forEach((b) => b.addEventListener('click', () => {
    formDialog(t('Note for this save'), [['note', t('Note'), '', 'area']], async (data) => {
      await api.post(`/api/saves/${b.dataset.note}`, data);
      reload();
    });
  }));
}

async function loadGame(id) {
  try {
    S.game = await api.get(`/api/games/${id}`);
    viewGame();
  } catch (e) { main.innerHTML = `<p class="empty">${esc(e.message)}</p>`; }
}

async function viewMemcards(id) {
  const s = system(id);
  const { saves } = await api.get(`/api/memcards/${id}`);
  main.innerHTML = `<a class="back" href="#/">← ${t('Library')}</a>
    <div class="head"><div><span class="label">${esc(s.name)}</span><h1>${t('Memory cards')}</h1>
    <p>${t('Shared by every game of the system: each card holds the saves of several games.')}</p></div>
    <button class="btn small" id="addcard">${t('Upload a card')}</button></div>${savesList(saves)}`;
  bindSaves(() => viewMemcards(id));
  $('#addcard').addEventListener('click', () => saveDialog(null, id));
}

// ── Dialogs ──────────────────────────────────────────────────────

const dialog = $('#dialog');

function openDialog(html) {
  dialog.innerHTML = `<form method="dialog" class="dlg">${html}</form>`;
  dialog.showModal();
  return $('form', dialog);
}

function confirmDialog(title, text) {
  return new Promise((ok) => {
    const form = openDialog(`<h2>${esc(title)}</h2><p>${esc(text)}</p>
      <div class="actions"><button class="btn ghost" value="no">${t('Cancel')}</button><button class="btn danger" value="yes">${t('Delete')}</button></div>`);
    dialog.addEventListener('close', () => ok(dialog.returnValue === 'yes'), { once: true });
    form.querySelector('[value=no]').focus();
  });
}

// fields: [name, label, value, 'area' | 'select' (with options [[value, text]]) | undefined]
function formDialog(title, fields, save, extra = '') {
  const form = openDialog(`<h2>${esc(title)}</h2>${fields.map(([name, label, value, type, options]) => `<label class="field"><span>${esc(label)}</span>
    ${type === 'area' ? `<textarea name="${name}" rows="3">${esc(value)}</textarea>`
      : type === 'select' ? `<select name="${name}">${options.map(([v, text]) => `<option value="${esc(v)}"${String(v) === String(value) ? ' selected' : ''}>${esc(text)}</option>`).join('')}</select>`
        : `<input name="${name}" value="${esc(value)}">`}</label>`).join('')}${extra}
    <p class="err"></p><div class="actions"><button class="btn ghost" value="cancel" formnovalidate>${t('Cancel')}</button><button class="btn" value="save">${t('Save')}</button></div>`);
  form.addEventListener('submit', async (e) => {
    if (e.submitter?.value !== 'save') return;
    e.preventDefault();
    const data = Object.fromEntries(new FormData(form));
    const btn = e.submitter;
    btn.disabled = true;
    try {
      await save(data, form);
      dialog.close();
    } catch (err) { $('.err', form).textContent = err.message; } finally { btn.disabled = false; }
  });
  return form;
}

function editGameDialog() {
  const g = S.game;
  formDialog(t('Edit the details'), [['title', t('Title'), g.title], ['serial', t('Serial'), g.serial || ''], ['region', t('Region'), g.region || ''],
    ['notes', t('Notes'), g.notes, 'area']], async (data) => {
    S.game = await api.post(`/api/games/${g.id}`, data);
    viewGame();
  });
}

function coverDialog() {
  const g = S.game;
  const form = formDialog(t('Cover'), [], async () => {
    const [f] = await zone.send();
    if (!f) throw new Error(t('Choose an image'));
    S.game = await api.post(`/api/games/${g.id}`, { cover: f.sha256 });
    viewGame();
  }, '<div class="zone"></div>');
  const zone = dropZone($('.zone', form), { multiple: false, accept: 'image/png,image/jpeg,image/webp' });
}

function versionDialog() {
  const g = S.game;
  const bases = g.versions.filter((v) => v.kind !== 'patch').map((v) => [v.id, v.name]);
  const form = formDialog(t('New version'), [
    ['name', t('Name'), '', undefined],
    ['kind', t('What it is'), 'patch', 'select', [['patch', t('A patch (.ips, .ups, .bps, .xdelta) over another version')], ['full', t('A complete modified copy')], ['original', t('Another original dump')]]],
    ['base', t('Applied over'), bases[0]?.[0], 'select', bases],
    ['notes', t('Notes'), '', 'area'],
  ], async (data) => {
    if (!data.name.trim()) throw new Error(t('The version needs a name'));
    const files = await zone.send();
    S.game = await api.post(`/api/games/${g.id}/versions`, { ...data, base: +data.base, files: files.map(({ name, sha256 }) => ({ name, sha256 })) });
    toast(t('Version added'));
    viewGame();
  }, `<p class="hint">${t('For example a translation, a remaster or a hack. A patch keeps only what changes, and is applied when you download it.')}</p><div class="zone"></div>`);
  const zone = dropZone($('.zone', form));
  const kind = $('[name=kind]', form);
  const baseField = $('[name=base]', form).closest('.field');
  const sync = () => { baseField.hidden = kind.value !== 'patch'; };
  kind.addEventListener('change', sync);
  sync();
  $('[name=name]', form).placeholder = t('Spanish translation, Remaster 1.2…');
}

function saveDialog(gid, sys) {
  const form = formDialog(t(sys ? 'Upload a card' : 'Upload a save'), sys ? [['note', t('Note'), '', 'area']] : [
    ['kind', t('Kind'), 'save', 'select', [['save', t('Save (the game’s own)')], ['state', t('Save state (of the emulator)')]]],
    ['note', t('Note'), '', 'area'],
  ], async (data) => {
    const [f] = await zone.send();
    if (!f) throw new Error(t('Choose a file'));
    const body = { ...data, name: f.name, sha256: f.sha256, mtime: Math.round(f.file.lastModified / 1000) };
    if (sys) {
      await api.post('/api/saves', { ...body, system: sys });
      viewMemcards(sys);
    } else {
      S.game = await api.post(`/api/games/${gid}/saves`, body);
      viewGame();
    }
    toast(t('Save uploaded'));
  }, `<p class="hint">${t('A file with the same name as one already here becomes its newest copy: the earlier ones are kept.')}</p><div class="zone"></div>`);
  const zone = dropZone($('.zone', form), { multiple: false });
}

// ── Adding a game ────────────────────────────────────────────────

function guessTitle(name) {
  return name.replace(/\.[^.]+$/, '').replace(/[_]+/g, ' ').replace(/\s*[[(][^\])]*[\])]/g, '').replace(/^\d{3,4}\s*-\s*/, '').trim();
}

function viewNew() {
  const systems = S.lib.systems;
  main.innerHTML = `<div class="head"><div><h1>${t('Add a game')}</h1><p>${t('Its files become its original version. Add patches and saves afterwards, from the game.')}</p></div></div>
    <form id="newgame" class="form">
      <div class="zone"></div>
      <label class="field"><span>${t('System')}</span><select name="system">${systems.map((s) => `<option value="${s.id}">${esc(s.name)}</option>`).join('')}</select></label>
      <label class="field"><span>${t('Title')}</span><input name="title" required></label>
      <div class="two"><label class="field"><span>${t('Serial')}</span><input name="serial" placeholder="SLES-51897"></label>
      <label class="field"><span>${t('Region')}</span><input name="region" placeholder="${t('Europe')}"></label></div>
      <label class="field"><span>${t('Notes')}</span><textarea name="notes" rows="3"></textarea></label>
      <p class="err" id="err"></p>
      <button class="btn">${t('Upload and add')}</button>
    </form>`;
  const form = $('#newgame');
  const zone = dropZone($('.zone', form));
  // The first file names the game and, by its extension, the system (a guess to correct if needed)
  $('input[type=file]', form).addEventListener('change', () => setTimeout(guess));
  $('.drop', form).addEventListener('drop', () => setTimeout(guess));
  function guess() {
    const f = zone.files[0]?.file;
    if (!f) return;
    if (!form.elements.title.value) form.elements.title.value = guessTitle(f.name);
    const ext = f.name.toLowerCase().match(/\.[^.]+$/)?.[0];
    const found = { '.nds': 'ds', '.gba': 'gba', '.gbc': 'gbc', '.gb': 'gb', '.n64': 'n64', '.z64': 'n64', '.v64': 'n64', '.cue': 'ps1', '.rvz': 'gc', '.gcm': 'gc' }[ext];
    if (found) form.elements.system.value = found;
  }
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const btn = $('.btn', form);
    btn.disabled = true;
    $('#err').textContent = '';
    try {
      if (!zone.files.length) throw new Error(t('Choose the game’s files'));
      const files = await zone.send();
      const data = Object.fromEntries(new FormData(form));
      const g = await api.post('/api/games', { ...data, files: files.map(({ name, sha256 }) => ({ name, sha256 })) });
      S.lib = null;
      toast(t('Game added'));
      location.hash = `#/game/${g.id}`;
    } catch (err) { $('#err').textContent = err.message; } finally { btn.disabled = false; }
  });
}

// ── Settings ─────────────────────────────────────────────────────

async function viewSettings() {
  const { tokens } = await api.get('/api/tokens');
  main.innerHTML = `<div class="head"><div><h1>${t('Settings')}</h1></div></div>
    <div class="section-head"><span class="label">${t('Language')}</span></div>
    <div class="chips">${Object.entries(LANGS).map(([id, name]) => `<button class="chip${id === LANG ? ' on' : ''}" data-lang="${id}">${esc(name)}</button>`).join('')}</div>

    <div class="section-head"><span class="label">${t('Devices')}</span><button class="btn small" id="newtoken">${t('New key')}</button></div>
    <p class="hint">${t('A console signs in with a key instead of the password: push.py uses it to upload its games and saves.')}</p>
    <div class="rows">${tokens.map((k) => `<div class="row"><span>${esc(k.name)}<small>${t('Created {date}', { date: when(k.created) })} · ${k.used ? t('used {date}', { date: when(k.used) }) : t('never used')}</small></span>
      <button class="link danger" data-del-token="${k.id}">${t('Revoke')}</button></div>`).join('') || `<p class="empty">${t('No devices yet.')}</p>`}</div>

    <div class="section-head"><span class="label">${t('Password')}</span></div>
    <form id="pwform" class="form narrow">
      <label class="field"><span>${t('Current password')}</span><input type="password" name="current" autocomplete="current-password" required></label>
      <label class="field"><span>${t('New password')}</span><input type="password" name="new" autocomplete="new-password" minlength="10" required></label>
      <p class="err" id="pwerr"></p><button class="btn">${t('Change the password')}</button>
      <p class="hint">${t('Changing it signs out every other browser.')}</p>
    </form>`;
  main.querySelectorAll('[data-lang]').forEach((b) => b.addEventListener('click', async () => {
    await api.post('/api/language', { language: b.dataset.lang });
    location.reload();
  }));
  main.querySelectorAll('[data-del-token]').forEach((b) => b.addEventListener('click', async () => {
    if (!await confirmDialog(t('Revoke this key?'), t('The device will not be able to upload any more until it gets a new one.'))) return;
    await api.del(`/api/tokens/${b.dataset.delToken}`);
    viewSettings();
  }));
  $('#newtoken').addEventListener('click', () => {
    formDialog(t('New key'), [['name', t('Device'), 'PAIStation']], async (data) => {
      const { token } = await api.post('/api/tokens', data);
      setTimeout(() => {
        openDialog(`<h2>${t('The device’s key')}</h2><p>${t('Copy it now: it is not shown again.')}</p><code class="key">${esc(token)}</code>
          <p class="hint">${t('On the console: {command}', { command: `<code>python3 ~/paistation/vault/push.py --server ${esc(location.origin)} --key ${esc(token)}</code>` })}</p>
          <div class="actions"><button class="btn" value="ok">${t('Done')}</button></div>`);
        dialog.addEventListener('close', viewSettings, { once: true });
      });
    });
  });
  $('#pwform').addEventListener('submit', async (e) => {
    e.preventDefault();
    const form = e.target;
    try {
      await api.post('/api/password', Object.fromEntries(new FormData(form)));
      form.reset();
      toast(t('Password changed'));
    } catch (err) { $('#pwerr').textContent = err.message; }
  });
}

// ── Routing ──────────────────────────────────────────────────────

async function route() {
  if (!S.me) S.me = await api.get('/api/me');
  header();
  if (!S.me.signed_in) return viewLogin();
  const [, view, arg] = (location.hash || '#/').slice(1).split('/');
  try {
    if (!S.lib || view === '' || view === undefined) S.lib = await api.get('/api/library');
    if (view === 'game') return loadGame(+arg);
    if (view === 'memcards') return viewMemcards(arg);
    if (view === 'new') return viewNew();
    if (view === 'settings') return viewSettings();
    viewLibrary();
  } catch (e) { main.innerHTML = `<p class="empty">${esc(e.message)}</p>`; }
}

window.addEventListener('hashchange', () => { window.scrollTo(0, 0); route(); });
route();
