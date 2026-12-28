// NicJK MapForge interface: polls /api/state, drives the job queue.
const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];
const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const api = async (path, body) => {
	const r = await fetch(path, body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
	const j = await r.json();
	if (!r.ok || j?.error) throw new Error(j?.error || r.statusText);
	return j;
};
const toast = (msg, ms = 3500) => { const t = $('#toast'); t.textContent = msg; t.classList.remove('hidden'); clearTimeout(toast.t); toast.t = setTimeout(() => t.classList.add('hidden'), ms); };
const fmtTime = (s) => s < 90 ? Math.round(s) + ' s' : s < 5400 ? Math.round(s / 60) + ' min' : (s / 3600).toFixed(1) + ' h';

let S = null; // last state
let selJob = null, selStep = null, logOffset = 0, logKey = '';

// ---------------------------------------------------------------- new job form
$$('#newTabs button').forEach((b) => b.onclick = () => {
	$$('#newTabs button').forEach((x) => x.classList.toggle('on', x === b));
	$$('[data-panel]').forEach((p) => p.classList.toggle('hidden', p.dataset.panel !== b.dataset.tab));
	const own = b.dataset.tab === 'prebake' || b.dataset.tab === 'blend' || b.dataset.tab === 'quake' || b.dataset.tab === 'swtor';
	$('#opts').classList.toggle('hidden', own); $('#addBtn').parentElement.classList.toggle('hidden', own);
	if (b.dataset.tab === 'prebake' && !PB) loadPrebake();
	if (b.dataset.tab === 'blend' && !RC) loadRecipes();
	if (b.dataset.tab === 'quake' && !QK) loadQuake();
	if (b.dataset.tab === 'swtor' && !SW) loadSwtor();
});
const tab = () => $('#newTabs button.on').dataset.tab;

let MAPS = [], mapsLoading = false;
const slug = (s) => s.toLowerCase().replace(/[^a-z0-9]+/g, '');
function drawMaps() {
	const q = $('#mapSearch').value.trim().toLowerCase();
	const list = MAPS.filter((m) => !q || m.name.toLowerCase().includes(q) || m.dir.toLowerCase().includes(q) || String(m.id) === q).slice(0, 400);
	$('#mapList').innerHTML = list.length ? list.map((m) => `<div class="m${+$('#fId').value === m.id && $('#fDir').value === m.dir ? ' sel' : ''}" data-id="${m.id}"><span>${esc(m.name)}</span><span class="id">${m.id} &middot; ${esc(m.dir)}</span></div>`).join('')
		: `<div class="hint">${mapsLoading ? 'loading the map list from wow.export...' : MAPS.length ? 'no match' : 'Start wow.export and load the WoW data, then <i>Load list</i>.'}</div>`;
}
$('#mapSearch').oninput = drawMaps;
$('#mapsLoad').onclick = async () => {
	mapsLoading = true; drawMaps();
	try { const r = await api('/api/wow/maps?refresh=1'); if (r.error) throw new Error(r.error); MAPS = r; mapsLoading = false; drawMaps(); }
	catch (e) { mapsLoading = false; $('#mapList').innerHTML = `<div class="hint">${esc(e.message)}</div>`; }
};
$('#mapList').onclick = (e) => {
	const d = e.target.closest('.m'); if (!d) return;
	const m = MAPS.find((x) => x.id === +d.dataset.id);
	$('#fId').value = m.id; $('#fDir').value = m.dir; $('#fTitle').value = m.name; $('#fName').value = 'wow_' + slug(m.name);
	TILES = { avail: [], sel: new Set() }; $('#tilePicker').classList.add('hidden'); tileCount(); drawMaps();
};

// tiles: 64 x 64 WDT grid, index = y * 64 + x
let TILES = { avail: [], sel: new Set() };
const tileCount = () => $('#tileCount').textContent = TILES.sel.size ? TILES.sel.size + ' tiles selected' : 'all tiles with terrain';
let view = { x0: 0, y0: 0, n: 64 };
function drawTiles() {
	const c = $('#tileCanvas'), g = c.getContext('2d');
	const cell = c.width / view.n;
	g.fillStyle = '#0e0f12'; g.fillRect(0, 0, c.width, c.height);
	const av = new Set(TILES.avail);
	for (let y = 0; y < view.n; y++) for (let x = 0; x < view.n; x++) {
		const i = (view.y0 + y) * 64 + view.x0 + x;
		if (!av.has(i)) continue;
		g.fillStyle = TILES.sel.has(i) ? '#e0a73a' : '#3b4152';
		g.fillRect(x * cell + 1, y * cell + 1, cell - 2, cell - 2);
		if (cell > 26) { g.fillStyle = TILES.sel.has(i) ? '#1a1406' : '#8d93a5'; g.font = '9px Consolas'; g.fillText(i, x * cell + 3, y * cell + 11); }
	}
	tileCount();
}
$('#tilesLoad').onclick = async () => {
	const dir = $('#fDir').value.trim(); if (!dir) return toast('pick a map first');
	try {
		const r = await api('/api/wow/tiles?dir=' + encodeURIComponent(dir));
		if (r.error) throw new Error(r.error);
		TILES.avail = r.tiles;
		if (!r.tiles.length) { toast(r.wmo ? 'a single-building map (no terrain tiles): everything is exported' : 'no tiles'); return; }
		const xs = r.tiles.map((i) => i % 64), ys = r.tiles.map((i) => Math.floor(i / 64));
		const n = Math.max(4, Math.max(...xs) - Math.min(...xs) + 1, Math.max(...ys) - Math.min(...ys) + 1) + 2;
		view = { x0: Math.max(0, Math.min(64 - n, Math.min(...xs) - 1)), y0: Math.max(0, Math.min(64 - n, Math.min(...ys) - 1)), n: Math.min(64, n) };
		$('#tilePicker').classList.remove('hidden'); drawTiles();
	} catch (e) { toast(e.message); }
};
$('#tilesAll').onclick = () => { TILES.sel = new Set(TILES.avail); drawTiles(); };
$('#tilesNone').onclick = () => { TILES.sel.clear(); drawTiles(); };
{
	let painting = null;
	const at = (e) => { const c = $('#tileCanvas'), r = c.getBoundingClientRect(), cell = r.width / view.n; return (view.y0 + Math.floor((e.clientY - r.top) / cell)) * 64 + view.x0 + Math.floor((e.clientX - r.left) / cell); };
	const paint = (i) => { if (!TILES.avail.includes(i)) return; painting ? TILES.sel.add(i) : TILES.sel.delete(i); drawTiles(); };
	$('#tileCanvas').onmousedown = (e) => { const i = at(e); painting = !TILES.sel.has(i); paint(i); };
	$('#tileCanvas').onmousemove = (e) => { if (painting !== null && e.buttons) paint(at(e)); };
	window.addEventListener('mouseup', () => painting = null);
}

const options = () => ({ lighting: $('#oLight').value, rays: +$('#oRays').value, shadow_size: +$('#oShadow').value, rebuild: $('#oRebuild').checked,
	test: $('#oTest').checked, package: $('#oPackage').checked, test_cmds: $('#oCmds').value, bsp_preset: $('#bPreset').value, bsp_live: $('#bLive').checked, ship_bsp: $('#bShip').checked });
$('#addBtn').onclick = async () => {
	try {
		const t = tab();
		if (t === 'wow') {
			if (!$('#fId').value || !$('#fDir').value) return toast('map id and folder are needed');
			await api('/api/jobs', { kind: 'wow', options: options(), map: { id: +$('#fId').value, dir: $('#fDir').value.trim(), name: $('#fName').value.trim(), title: $('#fTitle').value.trim(), quality: +$('#fQuality').value, tiles: TILES.sel.size ? [...TILES.sel].sort((a, b) => a - b) : null } });
			toast('added ' + ($('#fTitle').value || $('#fDir').value));
		} else if (t === 'list') {
			const r = await api('/api/jobs', { kind: 'list', text: $('#listText').value, options: options() });
			toast(r.added + ' maps added');
		} else {
			await api('/api/jobs', { kind: 'bsp', options: options(), map: { bsp: $('#bPath').value, ingame: $('#bIngame').value.trim(), name: $('#bName').value.trim() } });
			toast('added');
		}
		refresh();
	} catch (e) { toast(e.message, 6000); }
};

// ---------------------------------------------------------------- header
$('#wowLaunch').onclick = async () => { try { toast((await api('/api/wow/launch', {})).msg); } catch (e) { toast(e.message); } };
$('#wowOpen').onclick = async () => { try { toast((await api('/api/wow/open', {})).msg); } catch (e) { toast(e.message); } };
$('#queueToggle').onclick = async () => { await api('/api/queue', { running: !S.queueRunning }); refresh(); };

// ---------------------------------------------------------------- queue
const act = async (id, a, body = {}) => { try { const r = await api(`/api/jobs/${id}/${a}`, body); if (r.msg) toast(r.msg); if (a === 'remove' && selJob === id) selJob = null; refresh(); } catch (e) { toast(e.message, 6000); } };
function jobButtons(j) {
	const b = [];
	const running = S.active === j.id;
	if (running && j.state === 'running') b.push(['pause', 'Pause']);
	if (j.state === 'paused' || j.state === 'held') b.push(['resume', 'Resume']);
	if (j.state === 'queued') b.push(['pause', 'Hold']);
	if (running || j.state === 'queued' || j.state === 'held') b.push(['stop', 'Stop', 'danger']);
	if (['failed', 'stopped', 'interrupted'].includes(j.state)) b.push(['retry', 'Retry']);
	if (j.state === 'done') b.push(['retry', 'Run again']);
	if (!running) b.push(['up', '&uarr;'], ['down', '&darr;'], ['remove', '&times;', 'danger']);
	return b.map(([a, l, c]) => `<button class="small ${c || ''}" data-act="${a}" data-id="${j.id}">${l}</button>`).join('');
}
function drawQueue() {
	const q = $('#queue');
	if (!S.jobs.length) { q.innerHTML = '<div class="hint">No maps queued. Add one on the left.</div>'; return; }
	const html = S.jobs.map((j) => {
		const steps = S.steps[j.kind].map((k) => {
			const s = j.steps[k];
			const w = s.status === 'running' || s.status === 'paused' ? (s.progress != null ? s.progress * 100 : 8) : 0;
			const dur = s.started ? fmtTime(((s.ended ?? Date.now() / 1000) - s.started)) : '';
			return `<div class="step s-${s.status}" title="${esc(S.labels[k])}: ${s.status}${dur ? ' (' + dur + ')' : ''}${s.msg ? '\n' + esc(s.msg) : ''}"><span class="l">${esc(S.labels[k])}</span><span class="l muted">${s.status}${dur ? ' &middot; ' + dur : ''}</span><div class="bar" style="width:${w}%"></div></div>`;
		}).join('');
		const cur = S.steps[j.kind].map((k) => j.steps[k]).find((s) => ['running', 'paused', 'failed', 'interrupted', 'stopped'].includes(s.status));
		const err = cur && ['failed', 'interrupted'].includes(cur.status);
		return `<div class="job${selJob === j.id ? ' sel' : ''}" data-id="${j.id}">
			<div class="top"><div><span class="t">${esc(j.map.title || j.map.name)}</span><span class="n">${esc(j.map.name)}${j.kind === 'wow' ? ' &middot; map ' + j.map.id + ' &middot; ' + (j.map.tiles ? j.map.tiles.length + ' tiles' : 'all tiles') + ' &middot; ' + j.map.quality : j.kind === 'prebake' ? ' &middot; DevoGI prebake, ' + j.options.spec + ' spec' : j.kind === 'blend' ? ' &middot; Blender map, recipe ' + j.map.recipe + ', GI ' + j.options.gi_mode : j.kind === 'swtor' ? ' &middot; SWTOR, ' + j.map.target : ' &middot; BSP'}</span></div>
			<div class="btns"><span class="badge st-${j.state}">${j.state}</span>${jobButtons(j)}</div></div>
			<div class="steps">${steps}</div>
			${cur?.msg ? `<div class="msg${err ? ' err' : ''}">${esc(cur.msg)}</div>` : ''}</div>`;
	}).join('');
	if (q.dataset.h !== html) { q.innerHTML = html; q.dataset.h = html; }
	const done = S.jobs.filter((j) => j.state === 'done').length, failed = S.jobs.filter((j) => ['failed', 'interrupted'].includes(j.state)).length;
	$('#qsum').textContent = `${S.jobs.length} maps, ${done} done${failed ? ', ' + failed + ' failed' : ''}`;
}
$('#queue').onclick = (e) => {
	const b = e.target.closest('button[data-act]');
	if (b) { e.stopPropagation(); if (b.dataset.act === 'remove' && !confirm('Remove this job and its logs? (the map files stay)')) return; return act(b.dataset.id, b.dataset.act); }
	const d = e.target.closest('.job'); if (!d) return;
	if (selJob !== d.dataset.id) { selJob = d.dataset.id; selStep = null; }
	drawQueue(); drawDetail();
};

// ---------------------------------------------------------------- details
function resultCards(j) {
	const r = j.result || {}, c = [], u = (f) => `/job/${j.id}/${f}`;
	if (r.export) {
		const e = r.export;
		c.push(`<div class="card"><h3>Export</h3><table>
			<tr><td>meshes</td><td>${e.meshes ?? '-'}</td></tr><tr><td>placements</td><td>${e.instances ?? '-'}</td></tr>
			<tr><td>materials</td><td>${e.materials ?? '-'}</td></tr><tr><td>collision tris</td><td>${e.collision?.triangles ?? '-'}</td></tr>
			<tr><td>playable area</td><td>${esc(e.playable ?? '-')}</td></tr>
			<tr><td>time</td><td>${e.seconds ? fmtTime(e.seconds) : '-'}</td></tr></table>
			${e.issues?.length ? `<details><summary>${e.issues.length} issues</summary><div class="muted">${e.issues.map(esc).join('<br>')}</div></details>` : ''}</div>`);
	}
	if (r.collision) c.push(`<div class="card"><h3>Collision + starts</h3>${r.collision.starts} starts, BSP ${(r.collision.bytes / 1e6).toFixed(1)} MB<img src="${u('spawns.png')}?${j.steps.collision?.ended}" onerror="this.remove()"></div>`);
	if (r.lighting) c.push(`<div class="card"><h3>Lighting: ${esc(r.lighting.mode)}</h3>${r.lighting.files.map(esc).join('<br>')}</div>`);
	if (r.bsplight) c.push(`<div class="card"><h3>DevoGI bake</h3>${r.bsplight.files.map(esc).join('<br>')}</div>`);
	if (r.test) c.push(`<div class="card"><h3>Game test: ${r.test.shots.length} screenshots</h3>${r.test.sheet ? `<img src="${u(r.test.sheet)}?${j.steps.test?.ended}">` : ''}
		${r.test.warnings?.length ? `<details><summary>${r.test.warnings.length} console warnings</summary><div class="muted">${r.test.warnings.map(esc).join('<br>')}</div></details>` : ''}</div>`);
	if (r.swtor) c.push(`<div class="card"><h3>SWTOR map</h3>${Object.entries(r.swtor).map(([k, s]) => `${esc(k)}: ${esc(s.message)}${s.broken.length ? '<br>' + s.broken.map((b) => `<span class="st-failed">${esc(b)}</span>`).join('<br>') : ''}${s.losses?.length ? `<details><summary>${s.losses.length} kinds of things not in the map</summary>${s.losses.map((x) => `<div class="st-stopped">${esc(x)}</div>`).join('')}</details>` : ''}`).join('<br>')}${r.swtor.package?.pk3 ? `<br><button class="small" data-open="${esc(r.swtor.package.pk3)}">Show in Explorer</button>` : ''}</div>`);
	if (r.package) c.push(`<div class="card"><h3>pk3</h3>${esc(r.package.pk3)}<br>${r.package.files} files, ${(r.package.bytes / 1e6).toFixed(1)} MB<br><button class="small" data-open="${esc(r.package.pk3)}">Show in Explorer</button></div>`);
	return c.join('');
}
function drawDetail() {
	const j = S.jobs.find((x) => x.id === selJob);
	$('#detail').classList.toggle('hidden', !j);
	if (!j) return;
	$('#dTitle').textContent = (j.map.title || j.map.name) + ' (' + j.map.name + ')';
	const acts = `<button class="small" data-act="open" data-id="${j.id}">Job folder</button>` +
		(['failed', 'stopped', 'interrupted', 'done'].includes(j.state) ? ` <select id="fromStep" class="small" style="width:auto">${S.steps[j.kind].map((k) => `<option value="${k}">${esc(S.labels[k])}</option>`).join('')}</select> <button class="small" id="rerunFrom">Run from this step</button>` : '');
	if ($('#dActions').dataset.h !== acts) { $('#dActions').innerHTML = acts; $('#dActions').dataset.h = acts; }
	const html = resultCards(j);
	if ($('#dResults').dataset.h !== html) { $('#dResults').innerHTML = html; $('#dResults').dataset.h = html; }
	const steps = S.steps[j.kind];
	if (!selStep) selStep = steps.find((k) => ['running', 'paused', 'failed', 'interrupted', 'stopped'].includes(j.steps[k].status)) || steps.filter((k) => j.steps[k].status !== 'pending').pop() || steps[0];
	const tabs = steps.map((k) => `<button data-step="${k}" class="${k === selStep ? 'on' : ''}">${esc(S.labels[k])}</button>`).join('');
	if ($('#logTabs').dataset.h !== tabs) { $('#logTabs').innerHTML = tabs; $('#logTabs').dataset.h = tabs; }
}
$('#logTabs').onclick = (e) => { const b = e.target.closest('button'); if (!b) return; selStep = b.dataset.step; drawDetail(); pollLog(true); };
$('#dActions').onclick = (e) => {
	const b = e.target.closest('button'); if (!b) return;
	if (b.dataset.act) return act(b.dataset.id, b.dataset.act);
	if (b.id === 'rerunFrom') act(selJob, 'retry', { from: $('#fromStep').value });
};
$('#dResults').onclick = (e) => {
	const o = e.target.closest('[data-open]'); if (o) return api('/api/open', { path: o.dataset.open });
	if (e.target.tagName === 'IMG') { const l = document.createElement('div'); l.className = 'lightbox'; l.innerHTML = `<img src="${e.target.src}">`; l.onclick = () => l.remove(); document.body.appendChild(l); }
};
async function pollLog(reset) {
	if (!selJob || !selStep) return;
	const key = selJob + '/' + selStep;
	if (reset || key !== logKey) { logKey = key; logOffset = 0; $('#log').textContent = ''; }
	try {
		const r = await api(`/api/log?job=${selJob}&step=${selStep}&offset=${logOffset}`);
		if (logKey !== key) return;
		if (r.text) {
			const el = $('#log'), atEnd = el.scrollTop + el.clientHeight >= el.scrollHeight - 30;
			el.textContent += r.text; logOffset = r.offset;
			if (el.textContent.length > 600000) el.textContent = el.textContent.slice(-400000);
			if (atEnd) el.scrollTop = el.scrollHeight;
		}
	} catch (e) { /* the job may be gone */ }
}

// ---------------------------------------------------------------- settings
async function openSettings() {
	const c = await api('/api/config');
	$('#setFields').innerHTML = Object.entries(c.fields).map(([k, [label, help]]) => {
		const ch = c.checks[k];
		return `<div class="setrow"><span class="k">${esc(label)}</span><input data-k="${k}" value="${esc(c.values[k])}"><span class="chk ${ch ? ch.replace(' ', '') : ''}">${ch ?? ''}</span><span class="h">${esc(help)}</span></div>`;
	}).join('');
	$('#settings').classList.remove('hidden');
}
$('#settingsBtn').onclick = openSettings;
$('#setCancel').onclick = () => $('#settings').classList.add('hidden');
$('#setSave').onclick = async () => {
	const v = {}; $$('#setFields input').forEach((i) => v[i.dataset.k] = i.value);
	try { await api('/api/config', v); toast('saved'); openSettings(); } catch (e) { toast(e.message); }
};

// ---------------------------------------------------------------- state loop
function drawHeader() {
	const w = S.wow || {}, p = $('#wowPill');
	$('#wowLaunch').classList.toggle('hidden', !w.error);
	$('#wowOpen').classList.toggle('hidden', !!w.error || w.casc || !!w.loading);
	if (w.error) { p.className = 'pill bad'; p.textContent = 'wow.export: not running'; p.title = w.error; }
	else if (!w.casc) { p.className = 'pill warn'; p.textContent = 'wow.export: ' + (w.loading ? w.loading + ' ' + (w.loadingProgress || '') : 'no WoW data loaded'); }
	else { p.className = 'pill ok'; p.textContent = 'wow.export: ' + (w.build || 'ready') + (w.busy ? ' (busy)' : ''); p.title = w.toast?.message || ''; }
	const g = $('#gamePill'); g.classList.toggle('hidden', !S.games.length); g.className = 'pill warn' + (S.games.length ? '' : ' hidden'); g.textContent = 'game running: ' + S.games.join(', ');
	const l = $('#lockPill'); l.className = 'pill warn' + (S.lock.length ? '' : ' hidden'); l.textContent = 'bench.lock: ' + S.lock.length; l.title = S.lock.join('\n');
	const qt = $('#queueToggle'); qt.textContent = S.queueRunning ? 'Queue: running (hold)' : 'Queue: held (run)'; qt.className = 'small ' + (S.queueRunning ? '' : 'primary');
	const bad = Object.entries(S.checks).filter(([, v]) => v === 'missing').length;
	$('#settingsBtn').textContent = bad ? `Settings (${bad} missing)` : 'Settings';
}
async function refresh() {
	try { S = await api('/api/state'); } catch (e) { $('#wowPill').textContent = 'tool server not answering'; return; }
	drawHeader(); drawQueue(); drawDetail(); pollLog(); drawSleep();
}
$('#oCmds').value = 'togglemenu; team free; wait 300; cg_thirdperson 1; cg_thirdpersonangle 0; wait 120; screenshot; wait 100; cg_thirdpersonangle 180; wait 60; screenshot; wait 100; cg_thirdperson 0; noclip; wait 30; +moveup; wait 120; -moveup; +lookdown; wait 25; -lookdown; wait 60; screenshot; wait 100; +left; wait 90; -left; wait 60; screenshot; wait 100';
refresh(); setInterval(refresh, 1200);

// ---------------------------------------------------------------- DevoGI prebake
let PB = null;
const pbSel = new Set();
const fmtMB = (b) => b > 1e9 ? (b / 1e9).toFixed(1) + ' GB' : Math.round(b / 1e6) + ' MB';
async function loadPrebake() {
	$('#pbList').innerHTML = '<div class="hint">scanning the game folders...</div>';
	try { PB = await api('/api/prebake/maps'); } catch (e) { $('#pbList').innerHTML = `<div class="hint">${esc(e.message)}</div>`; return; }
	const src = PB.fromConfig.length ? `${PB.fromConfig.length} settings from <code>${esc(PB.config)}</code>` : `the game's defaults (none in <code>${esc(PB.config)}</code>${PB.configExists ? '' : ', file not found'})`;
	$('#pbInfo').innerHTML = `Settings: ${src}; scale ${esc(PB.settings.r_devoGI_scale)}, rays ${esc(PB.settings.r_devoGI_rays)}, bounces ${esc(PB.settings.r_devoGI_bounces)}.<br>Output: <code>${esc(PB.out)}</code>`;
	drawPrebake();
}
const pbCount = () => { $('#pbCount').textContent = `${pbSel.size} of ${PB.maps.length} ticked`; };
function drawPrebake() {
	if (!PB) return;
	const q = $('#pbFilter').value.trim().toLowerCase();
	const list = PB.maps.filter((m) => !q || m.path.toLowerCase().includes(q) || m.source.toLowerCase().includes(q));
	$('#pbList').innerHTML = list.map((m) => {
		const st = [m.low && 'low ' + fmtMB(m.low.bytes), m.high && 'high ' + fmtMB(m.high.bytes)].filter(Boolean).join(', ');
		const label = m.rend2 ? 'Rend2 map, *.HDR / *.RAW: not recommended' : st ? 'baked: ' + st : esc(m.source.split('/').pop());
		return `<label class="pb${m.rend2 ? ' rend2' : ''}" title="${esc(m.source)}"><input type="checkbox" data-p="${esc(m.path)}"${pbSel.has(m.path) ? ' checked' : ''}><span class="p">${esc(m.path)}</span><span class="st${st ? ' ok' : ''}">${label}</span></label>`;
	}).join('') || '<div class="hint">no maps</div>';
	pbCount();
}
$('#pbFilter').oninput = drawPrebake;
$('#pbReload').onclick = loadPrebake;
$('#pbList').onchange = (e) => {
	const c = e.target.closest('input[data-p]');
	if (!c) return;
	if (c.checked) pbSel.add(c.dataset.p); else pbSel.delete(c.dataset.p);
	pbCount();
};
$('#pbAll').onclick = () => { PB.maps.forEach((m) => { if (!m.rend2) pbSel.add(m.path); }); drawPrebake(); };
$('#pbNone').onclick = () => { pbSel.clear(); drawPrebake(); };
$('#pbMissing').onclick = () => {
	pbSel.clear();
	const sp = $('#pbSpec').value;
	PB.maps.forEach((m) => { if (!m.rend2 && ((sp !== 'high' && !m.low) || (sp !== 'low' && !m.high))) pbSel.add(m.path); });
	drawPrebake();
};
$('#pbGo').onclick = async () => {
	if (!pbSel.size) return toast('tick the maps to bake');
	const maps = PB.maps.filter((m) => pbSel.has(m.path));
	const files = Object.fromEntries(maps.filter((m) => m.file).map((m) => [m.path, m.file]));
	try {
		const r = await api('/api/prebake', { maps: maps.map((m) => m.path), files, spec: $('#pbSpec').value, guess: $('#pbGuess').checked, sleep: $('#pbSleep').checked });
		toast(r.added + ' maps queued for prebake');
		refresh();
	} catch (e) { toast(e.message, 6000); }
};
$('#pbStop').onclick = async () => { try { toast((await api('/api/prebake/stop', {})).msg); refresh(); } catch (e) { toast(e.message); } };
$('#sleepCancel').onclick = () => api('/api/sleep', { action: 'cancel' }).then(refresh);
$('#sleepNow').onclick = () => api('/api/sleep', { action: 'now' });
document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && !$('#sleepBox').classList.contains('hidden')) $('#sleepCancel').click(); });
function drawSleep() {
	const on = !!S.sleepAt;
	$('#sleepBox').classList.toggle('hidden', !on);
	if (on) $('#sleepN').textContent = Math.max(0, Math.round(S.sleepAt - S.now));
}

// ---------------------------------------------------------------- Blender maps (recipes)
let RC = null;
async function loadRecipes() {
	try { RC = await api('/api/recipes'); } catch (e) { $('#rcInfo').textContent = e.message; return; }
	$('#rcName').innerHTML = RC.map((r) => `<option value="${esc(r.name)}">${esc(r.title || r.name)}</option>`).join('');
	showRecipe();
}
function showRecipe() {
	const r = RC.find((x) => x.name === $('#rcName').value);
	if (!r) return;
	$('#rcProject').value = r.project || '';
	$('#rcInfo').innerHTML = `map <code>${esc(r.map)}</code>; stages: ${Object.entries(r.stages).map(([k, n]) => esc(k) + ' (' + n + ')').join(', ')}`;
}
$('#rcName').onchange = showRecipe;
$('#rcGo').onclick = async () => {
	const stages = [['rcExport', 'blend_export'], ['rcCook', 'cook'], ['rcCol', 'blend_collision'], ['rcLight', 'source_light']].filter(([id]) => $('#' + id).checked).map(([, k]) => k);
	try {
		await api('/api/jobs', { kind: 'blend', map: { recipe: $('#rcName').value, project: $('#rcProject').value.trim(), ref: $('#rcRef').value.trim() },
			options: { blend_stages: stages, gi_mode: $('#rcGi').value, tag: $('#rcTag').value.trim() || 'mapforge', test: $('#rcTest').checked, package: $('#rcPk3').checked, test_cmds: $('#oCmds').value } });
		toast('added ' + $('#rcName').selectedOptions[0].textContent);
		refresh();
	} catch (e) { toast(e.message, 6000); }
};


// ---------------------------------------------------------------- Quake 1 library
let QK = null; const QSEL = new Set(); const QOPEN = new Set();
const QORDER = ['custom', 'base', 'hipnotic', 'rogue', 'dotp', 'dotm', 'dawn', 'ctf', 'qw', 'arena', 'fortress', 'prox'];
async function loadQuake() {
	$('#qList').innerHTML = '<div class="hint">loading the inventory...</div>';
	try { QK = await api('/api/quake/inventory'); } catch (e) { $('#qList').innerHTML = `<div class="hint">${esc(e.message)}</div>`; return; }
	const n = Object.keys(QK.maps).length;
	$('#qInfo').textContent = n ? `${n} maps in ${QK.quake_root} (scanned ${QK.scanned})` : 'No inventory yet: Scan Quake.';
	drawQuake();
}
function qStatus(m) {
	const st = m.status || {}; const c = st.compiled || {};
	const prof = ['classic', 'nquake'].filter((p) => c[p]).map((p) => p === 'classic' ? 'C' : 'HD');
	const pk = Object.keys(st.packaged || {}).length;
	return prof.length ? `${prof.join('+')} built${pk ? ', pk3' : ''}` : (st.converted && Object.keys(st.converted).length ? 'converted' : '');
}
function qVisible() {
	const q = $('#qFilter').value.trim().toLowerCase(), orig = $('#qOrig').checked, all = $('#qModels').checked;
	return Object.entries(QK.maps).filter(([k, m]) => (orig || !m.superseded_by) && (all || !['bmodel', 'test'].includes(m.type))
		&& (!q || k.toLowerCase().includes(q) || (m.message || '').toLowerCase().includes(q) || m.type === q || m.ja_name.includes(q)));
}
function drawQuake() {
	if (!QK) return;
	const groups = {};
	for (const [k, m] of qVisible()) (groups[m.campaign] ||= { name: m.campaign_name, maps: [] }).maps.push([k, m]);
	const keys = Object.keys(groups).sort((a, b) => (QORDER.indexOf(a) + 99 * (QORDER.indexOf(a) < 0)) - (QORDER.indexOf(b) + 99 * (QORDER.indexOf(b) < 0)));
	$('#qList').innerHTML = keys.map((g) => {
		const ms = groups[g].maps; const nsel = ms.filter(([k]) => QSEL.has(k)).length; const open = QOPEN.has(g) || $('#qFilter').value.trim();
		const types = {}; ms.forEach(([, m]) => types[m.type] = (types[m.type] || 0) + 1);
		return `<label class="pb" data-group="${g}"><input type="checkbox" ${nsel === ms.length ? 'checked' : ''} data-gsel="${g}"><span class="p"><b>${esc(groups[g].name)}</b> <span class="muted">${ms.length} maps: ${Object.entries(types).map(([t, n]) => n + ' ' + t).join(', ')}</span></span><span class="st" data-gopen="${g}" style="cursor:pointer">${open ? '&#9662;' : '&#9656;'} ${nsel ? nsel + ' ticked' : ''}</span></label>`
			+ (open ? ms.map(([k, m]) => `<label class="pb" style="padding-left:28px"><input type="checkbox" data-k="${esc(k)}" ${QSEL.has(k) ? 'checked' : ''}><span class="p">${esc(m.ja_name)} <span class="muted">${esc(m.map)} &middot; ${esc(m.type)} &middot; ${esc(m.variant)}${m.message ? ' &middot; ' + esc(m.message.slice(0, 40)) : ''}</span></span><span class="st ${qStatus(m) ? 'ok' : ''}">${esc(qStatus(m))}</span></label>`).join('') : '');
	}).join('') || '<div class="hint">no maps</div>';
	$('#qCount').textContent = QSEL.size ? QSEL.size + ' maps ticked' : '';
}
$('#qList').onclick = (e) => { const o = e.target.closest('[data-gopen]'); if (o) { e.preventDefault(); const g = o.dataset.gopen; QOPEN.has(g) ? QOPEN.delete(g) : QOPEN.add(g); drawQuake(); } };
$('#qList').onchange = (e) => {
	const t = e.target;
	if (t.dataset.gsel) { const ms = qVisible().filter(([, m]) => m.campaign === t.dataset.gsel); ms.forEach(([k]) => t.checked ? QSEL.add(k) : QSEL.delete(k)); }
	else if (t.dataset.k) t.checked ? QSEL.add(t.dataset.k) : QSEL.delete(t.dataset.k);
	drawQuake();
};
['#qFilter', '#qOrig', '#qModels'].forEach((s) => $(s).addEventListener(s === '#qFilter' ? 'input' : 'change', drawQuake));
$('#qNone').onclick = () => { QSEL.clear(); drawQuake(); };
$('#qScan').onclick = async () => { toast('scanning the Quake install (about a minute)...', 60000); try { const r = await api('/api/quake/scan', {}); toast(`${r.maps} maps found in ${r.seconds} s`); await loadQuake(); } catch (e) { toast(e.message); } };
$('#qAddBtn').onclick = async () => { const p = prompt('A Quake 1 .bsp, .pak, .pk3 or a folder with maps:'); if (!p) return; try { const r = await api('/api/quake/add', { path: p }); toast(`${r.maps} maps in the inventory`); await loadQuake(); } catch (e) { toast(e.message); } };
$('#qOpenPk3').onclick = () => api('/api/quake/open', { what: 'pk3' }).catch((e) => toast(e.message));
$('#qReport').onclick = () => api('/api/quake/open', { what: 'reports' }).catch((e) => toast(e.message));
$('#qGo').onclick = async () => {
	if (!QSEL.size) return toast('tick maps or a campaign first');
	const order = Object.keys(QK.maps).filter((k) => QSEL.has(k));
	try {
		const r = await api('/api/quake/build', { items: order, profile: $('#qProfile').value, options: { test: $('#qTest').checked, q_light: $('#qLight').value, q_bots: +$('#qBots').value } });
		toast(`${r.added} jobs added to the queue`); refresh();
	} catch (e) { toast(e.message); }
};
