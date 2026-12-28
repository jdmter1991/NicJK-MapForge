// SWTOR maps: the areas of the user's own Star Wars: The Old Republic, chosen by room, box and layer, built by mapforge/swtor.
let SW = null, swAreas = [], swArea = null, swRooms = [], swPoints = [], swProjects = [], swBox = null, swStarts = [], swExcluded = [], swView = null, swMarks = [];
const swSel = new Set(), swOpen = new Set();
const SW_COLOUR = { p: '#8d93a5', t: '#5c7a4f', f: '#4a9bea', l: '#e0c24a', s: '#4cb87a', w: '#3f7f9f' };
const swTargets = () => $$('#swTargets input').filter((i) => i.checked).map((i) => i.value);

async function loadSwtor() {
	try { SW = await api('/api/swtor/status'); } catch (e) { $('#swInfo').textContent = e.message; return; }
	$('#swInfo').innerHTML = SW.problems.length ? `<b>Settings:</b> ${SW.problems.map(esc).join('<br>')}`
		: `${SW.archives} archives in <code>${esc(SW.assets)}</code>, Studio ${esc(SW.commit || 'without a commit')}. Output: <code>${esc(SW.out)}</code>${SW.install ? `, tested maps can be installed to <code>${esc(SW.install)}</code>` : ''}`;
	$('#swTargets').innerHTML = Object.entries(SW.targets).map(([k, v]) => `<label class="check"><input type="checkbox" value="${k}"${k === 'nicjk' ? ' checked' : ''}> ${esc(v)}</label>`).join('');
	$('#swRecipe').innerHTML = '<option value="">Custom selection</option>' + Object.keys(SW.recipes).map(k =>
		'<option value="' + esc(k) + '">' + esc(swRecipeName(k)) + '</option>').join('');
	$('#swPreset').innerHTML = Object.entries(SW.presets).map(([k, v]) => `<option value="${k}"${k === 'optimised' ? ' selected' : ''}>${esc(v)}</option>`).join('');
	$('#swLayers').innerHTML = Object.entries(SW.layers).filter(([k]) => !['encounter', 'cinematic', 'helpers', 'diagnostic'].includes(k))
		.map(([k, v]) => `<label class="check" title="${esc(v.text)}"><input type="checkbox" value="${k}"${v.on ? ' checked' : ''}> ${esc(v.label)}</label>`).join('');
	swDrawTune({}); swDrawCollections([]);
	await swLoadProjects();
	if (!SW.assets || !SW.studio) return;
	$('#swAreas').innerHTML = '<div class="hint">reading the game\'s areas (the first time after a game update this takes some minutes)...</div>';
	try { swAreas = (await api('/api/swtor/areas')).areas; swDrawAreas(); } catch (e) { $('#swAreas').innerHTML = `<div class="hint">${esc(e.message)}</div>`; }
}
async function swLoadProjects(sel) {
	swProjects = (await api('/api/swtor/projects')).projects;
	$('#swProject').innerHTML = '<option value="">(new project)</option>' + swProjects.map((p) => `<option value="${esc(p.id)}"${p.id === sel ? ' selected' : ''}>${esc(p.id)}${p.error ? ' - damaged' : ' - ' + esc(p.title)}</option>`).join('');
}
function swDrawAreas() {
	const q = $('#swFilter').value.trim().toLowerCase();
	const list = swAreas.filter((a) => !q || [a.name, a.art, a.hint, a.id, ...a.places].join(' ').toLowerCase().includes(q)).slice(0, 400);
	$('#swAreas').innerHTML = list.map((a) => `<div class="m${swArea?.id === a.id ? ' sel' : ''}" data-id="${a.id}"><span>${esc(a.name)}${a.hint ? ` <span class="muted">${esc(a.hint)}</span>` : ''}</span><span class="id">${a.rooms} rooms &middot; ${a.id}</span></div>`).join('') || '<div class="hint">no match</div>';
}
$('#swFilter').oninput = swDrawAreas;
$('#swAreas').onclick = (e) => { const d = e.target.closest('.m'); if (d) swPick(d.dataset.id); };

let swRequest = 0;
function swRecipeName(key) {
	return key === 'tython' ? 'Tython (Temple and Gnarls)' : key.replaceAll('_', ' ').replace(/\b\w/g, c => c.toUpperCase());
}
$('#swRecipe').onchange = async (e) => {
	const key = e.target.value;
	if (key) await swPick(SW.recipes[key].area, null, key);
};
async function swPick(id, project, key = '') {
	$('#swRecipe').value = key;
	const request = ++swRequest;

	swArea = swAreas.find((a) => a.id === id) || { id, name: project?.area.name || id };
	swSel.clear(); swOpen.clear(); swBox = null; swStarts = []; swExcluded = []; swRooms = []; swPoints = []; swMark([]);
	$('#swSquareList').classList.add('hidden'); $('#swFx').classList.add('hidden');
	if (!project) { swDrawTune({}); swDrawCollections([]); }
	swDrawAreas();
	$('#swRooms').innerHTML = '<div class="hint">reading the area...</div>';
	if (!project) { $('#swProject').value = ''; $('#swTitle').value = swArea.name; $('#swId').value = ''; }
	try {
		const result = await api('/api/swtor/area?id=' + id);
		if (request !== swRequest) return;
		swRooms = result.rooms;
	} catch (e) { if (request !== swRequest) return; swArea = null; $('#swRooms').innerHTML = `<div class="hint">${esc(e.message)}</div>`; return; }
	if (key) {
		const {area, rooms_out, section, starts, preset, ...options} = SW.recipes[key];
		const skip = new Set(rooms_out.map(r => r.toLowerCase()));
		swRooms.filter(r => r.records && !skip.has(r.room.toLowerCase())).forEach(r => swSel.add(r.room));
		if (!swSel.size) {
			swArea = null;
			$('#swRooms').textContent = 'No matching rooms in these archives. Select another area.';
			return;
		}
		swBox = [...section];
		$('#swId').value = key;
		$('#swTitle').value = swRecipeName(key);
		$('#swPreset').value = preset;
		$('#swDoors').value = 'auto';
		$('#swLegacy').checked = true;
		$('#swBots').value = 4;
		$$('#swTargets input').forEach(i => i.checked = i.value === 'nicjk');
		$$('#swLayers input').forEach(i => i.checked = SW.layers[i.value].on);
		swDrawTune({nicjk: options});
	}
	if (project) {
		if (project.region.rooms[0] !== '*') project.region.rooms.forEach((r) => swSel.add(r));
		swBox = project.region.box; swStarts = project.spawns; swExcluded = project.excluded;
	}
	$('#swExcluded').value = swExcluded.join(' ');
	swDrawRooms(); await swLoadPoints();
}
// what the presets give for each target, and one field for an own value
function swDrawTune(own) {
	const names = Object.keys(SW.presets), show = (v) => v === true ? 'yes' : v === false ? 'no' : v ?? '-';
	$('#swTune').innerHTML = Object.entries(SW.overrides).map(([t, rows]) => `<table><tr><th align="left">${esc(SW.targets[t])}</th>${names.map((n) => `<th align="left">${esc(SW.presets[n])}</th>`).join('')}<th align="left">own value</th></tr>` + rows.map((r) => {
		const v = own[t]?.[r.key], id = `data-t="${t}" data-k="${r.key}"`, same = new Set(names.map((n) => String(r.now[n]))).size === 1;
		return `<tr class="${same ? 'muted' : ''}"><td title="${esc(r.key)}">${esc(r.text)}</td>${names.map((n) => `<td>${esc(show(r.now[n]))}</td>`).join('')}<td>${r.of
			? `<select ${id}><option value="">as the preset</option>${r.of.map((o) => `<option value="${esc(JSON.stringify(o))}"${o === v ? ' selected' : ''}>${esc(show(o))}</option>`).join('')}</select>`
			: `<input type="number" step="any" min="${r.min}" max="${r.max}" ${id} value="${v ?? ''}" placeholder="${r.min} to ${r.max}">`}</td></tr>`;
	}).join('') + '</table>').join('') + '<div class="muted">- : the Studio\'s own value</div>';
}
function swOwn(old) {                              // (what the page does not show stays: { target: { name: value } })
	const out = JSON.parse(JSON.stringify(old || {}));
	$$('#swTune [data-k]').forEach((i) => { const t = out[i.dataset.t] ??= {}; if (i.value === '') delete t[i.dataset.k]; else t[i.dataset.k] = JSON.parse(i.value); });
	return Object.fromEntries(Object.entries(out).filter(([, v]) => Object.keys(v).length));
}
function swDrawCollections(chosen) {
	const have = SW.collections.map((c) => c.id), all = [...SW.collections, ...chosen.filter((x) => !have.includes(x)).map((id) => ({ id, error: 'not in the library' }))];
	$('#swCollections').innerHTML = !SW.library && !chosen.length ? '<div class="hint">No effect library is set. With one, whole collections of effects can go into the package (NicJK).</div>'
		: all.map((c) => `<label class="check"><input type="checkbox" value="${esc(c.id)}"${chosen.includes(c.id) ? ' checked' : ''}${c.error && !chosen.includes(c.id) ? ' disabled' : ''}> ${esc(c.title || c.id)} <span class="muted">${esc(c.error || c.effects.length + ' effects' + (c.told ? ' (' + c.told + ')' : ''))}</span></label>`).join('') || '<div class="hint">The library has no collections.</div>';
}
function swDrawRooms() {
	const groups = {};
	swRooms.filter((r) => r.records).forEach((r) => (groups[r.kind === 'outdoor' ? 'Outdoors' : r.group || 'Other rooms'] ??= []).push(r));
	$('#swRooms').innerHTML = Object.entries(groups).map(([g, list]) => {
		const open = swOpen.has(g) || list.length < 8 || list.some((r) => swSel.has(r.room));
		return `<div class="m" data-g="${esc(g)}"><b>${open ? '&#9662;' : '&#9656;'} ${esc(g)}</b><span class="id">${list.length} rooms</span></div>` + (open ? list.map((r) =>
			`<label class="pb" title="${esc(Object.entries(r.layers).map(([k, v]) => v + ' ' + k).join(', '))}"><input type="checkbox" data-r="${esc(r.room)}"${swSel.has(r.room) ? ' checked' : ''}><span class="p">${esc(r.name)} <span class="muted">${esc(r.room)}</span></span><span class="st">${r.layers.props || 0} models, ${r.layers.fx || 0} effects</span></label>`).join('') : '');
	}).join('') || '<div class="hint">no rooms</div>';
	$('#swCount').textContent = swSel.size ? `${swSel.size} room${swSel.size > 1 ? 's' : ''} chosen` : 'every room of the area';
}
$('#swRooms').onclick = (e) => { const g = e.target.closest('[data-g]'); if (!g) return; const k = g.dataset.g; swOpen.has(k) ? swOpen.delete(k) : swOpen.add(k); swDrawRooms(); };
$('#swRooms').onchange = (e) => { const c = e.target.closest('input[data-r]'); if (!c) return; c.checked ? swSel.add(c.dataset.r) : swSel.delete(c.dataset.r); swDrawRooms(); swLoadPoints(); };
$('#swAll').onclick = () => { swSel.clear(); swDrawRooms(); swLoadPoints(); };

// the plan: x to the right, z down, as in the game's files; one SWTOR unit is 310 units of the map
async function swLoadPoints() {
	if (!swArea) return;
	const key = swArea.id + [...swSel].join(',');
	swLoadPoints.key = key;
	try { const r = await api(`/api/swtor/points?id=${swArea.id}&rooms=${encodeURIComponent([...swSel].join(',') || '*')}`); if (swLoadPoints.key === key) swPoints = r.points; } catch (e) { toast(e.message); }
	swFit(); swDraw();
}
function swMark(points, text) { swMarks = points; $('#swMarks').textContent = points.length ? text : ''; swDraw(); }
function swFit() {
	const c = $('#swPlan');
	if (!swPoints.length) { swView = null; return; }
	const xs = swPoints.map((p) => p[0]).sort((a, b) => a - b), zs = swPoints.map((p) => p[1]).sort((a, b) => a - b), n = xs.length - 1;
	const x0 = xs[Math.floor(n * .01)], x1 = xs[Math.ceil(n * .99)], z0 = zs[Math.floor(n * .01)], z1 = zs[Math.ceil(n * .99)];
	const s = Math.min(c.width / (x1 - x0 + 4), c.height / (z1 - z0 + 4));
	swView = { s, x: (x0 + x1) / 2 - c.width / 2 / s, z: (z0 + z1) / 2 - c.height / 2 / s };
}
function swDraw() {
	const c = $('#swPlan'), g = c.getContext('2d');
	g.fillStyle = '#0e0f12'; g.fillRect(0, 0, c.width, c.height);
	if (!swView) return;
	const X = (x) => (x - swView.x) * swView.s, Z = (z) => (z - swView.z) * swView.s;
	swPoints.forEach((p) => { g.fillStyle = SW_COLOUR[p[3]] || '#666'; g.fillRect(X(p[0]) - 1, Z(p[1]) - 1, 2, 2); });
	if (swBox) { g.strokeStyle = '#e0a73a'; g.strokeRect(X(swBox[0]), Z(swBox[1]), (swBox[2] - swBox[0]) * swView.s, (swBox[3] - swBox[1]) * swView.s); }
	g.strokeStyle = '#ff5c5c'; swMarks.forEach((p) => g.strokeRect(X(p[0]) - 4, Z(p[2]) - 4, 8, 8));
	swStarts.forEach((p) => { g.fillStyle = '#4cb87a'; g.beginPath(); g.arc(X(p[0]), Z(p[2]), 4, 0, 7); g.fill(); });
	$('#swBoxText').value = swBox ? swBox.join(', ') : '';
	swTell();
	$('#swStarts').textContent = swStarts.length ? `${swStarts.length} player start${swStarts.length > 1 ? 's' : ''} set` : 'player starts: those of the game';
}
let swTold = 0;
function swTell() {                                // what the chosen rooms hold inside the box: from the index, so before any export
	clearTimeout(swTold);
	swTold = setTimeout(async () => {
		if (!swArea || !swRooms.length) return $('#swIn').textContent = '';
		const key = [swArea.id, [...swSel].join(','), swBox?.join(',') || ''].join('|');
		if (swTell.key === key) return;
		swTell.key = key;
		try {
			const r = await api(`/api/swtor/region?id=${swArea.id}&rooms=${encodeURIComponent([...swSel].join(',') || '*')}&box=${swBox?.join(',') || ''}`);
			if (swTell.key !== key) return;
			const n = Object.entries(r.counts).map(([k, v]) => `${v.toLocaleString()} ${k}`).join(', ');
			$('#swIn').textContent = n ? `in the ${swBox ? 'box' : 'chosen rooms'}: ${n}; ${r.map_units[0].toLocaleString()} x ${r.map_units[1].toLocaleString()} units of the map` : 'nothing stands there';
		} catch (e) { $('#swIn').textContent = e.message; }
	}, 250);
}
$('#swSquares').onclick = async () => {
	if (!swArea) return toast('pick an area first');
	try {
		const r = await api(`/api/swtor/squares?id=${swArea.id}&rooms=${encodeURIComponent([...swSel].join(',') || '*')}&side=${$('#swSide').value}`), box = $('#swSquareList');
		box.classList.remove('hidden');
		box.innerHTML = r.squares.map((s) => `<div class="m" data-box="${s.box.join(',')}"><span>x ${s.box[0]} to ${s.box[2]}, z ${s.box[1]} to ${s.box[3]}</span><span class="id">${Object.entries(s.counts).map(([k, v]) => v + ' ' + k).join(', ')}</span></div>`).join('') || '<div class="hint">nothing stands there</div>';
	} catch (e) { toast(e.message); }
};
$('#swSquareList').onclick = (e) => { const d = e.target.closest('[data-box]'); if (d) { swBox = d.dataset.box.split(',').map(Number); swDraw(); } };
$('#swExcluded').onchange = (e) => {
	const v = e.target.value.toLowerCase().split(/[ ,;]+/).filter(Boolean);
	if (v.some((x) => !/^[0-9a-f]{16}$/.test(x))) return toast('a record id is 16 hex digits');
	swExcluded = v;
};
$('#swFxList').onclick = async () => {
	if (!$('#swProject').value) return toast('pick a project');
	try {
		const r = await api('/api/swtor/effects?id=' + $('#swProject').value), box = $('#swFx');
		box.classList.remove('hidden'); swFxList.rows = r.effects;
		box.innerHTML = r.effects.map((x, i) => `<div class="m" data-i="${i}" title="click: its places on the plan"><span>${esc(x.path.split('/').pop())}${x.in_archives ? '' : ' <span class="st-stopped">not in the archives</span>'}</span><span class="id">${x.uses} place${x.uses > 1 ? 's' : ''}${x.open ? ` &middot; <a href="${esc(x.open)}" target="_blank" rel="noopener">workspace</a>` : ''}</span></div>`).join('') || '<div class="hint">no effects</div>';
	} catch (e) { toast(e.message); }
};
const swFxList = {};
$('#swFx').onclick = (e) => { const d = e.target.closest('[data-i]'); if (!d || e.target.closest('a')) return; const x = swFxList.rows[d.dataset.i]; swMark(x.at, `marked: ${x.path.split('/').pop()}`); };
$('#swRepeat').onclick = async () => {
	try {
		const r = await api('/api/swtor/repeat', { file: $('#swManifest').value });
		$('#swRepeated').innerHTML = `Project <b>${esc(r.project.id)}</b>. ` + (r.different.length ? 'Different on this PC, so other files can come out: ' + r.different.map(esc).join('; ') : 'The archives, the Studio, the compiler and MapForge are the same as then.');
		await swLoadProjects(r.project.id); $('#swProject').onchange({ target: $('#swProject') });
	} catch (e) { toast(e.message, 8000); }
};
const swAt = (e) => { const r = $('#swPlan').getBoundingClientRect(); return [swView.x + (e.clientX - r.left) / swView.s, swView.z + (e.clientY - r.top) / swView.s]; };
let swDrag = null;
$('#swPlan').onmousedown = (e) => {
	if (!swView) return;
	const [x, z] = swAt(e);
	if (e.shiftKey) {                              // a player start: as high as the nearest thing; the exporter stands it on the floor
		const near = swPoints.reduce((b, p) => { const d = (p[0] - x) ** 2 + (p[1] - z) ** 2; return !b || d < b[0] ? [d, p] : b; }, null);
		swStarts = [...swStarts, [+x.toFixed(2), +(near[1][2] + .3).toFixed(2), +z.toFixed(2), 0]]; swDraw(); return;
	}
	if (e.button === 0) swDrag = { x, z };
};
$('#swPlan').onmousemove = (e) => {
	if (!swView) return;
	const [x, z] = swAt(e);
	$('#swPos').textContent = `x ${x.toFixed(1)}, z ${z.toFixed(1)}`;
	if (!swDrag) return;
	const b = [Math.min(x, swDrag.x), Math.min(z, swDrag.z), Math.max(x, swDrag.x), Math.max(z, swDrag.z)].map((v) => +v.toFixed(2));
	if (b[2] - b[0] > .5 && b[3] - b[1] > .5) { swBox = b; swDraw(); }
};
window.addEventListener('mouseup', () => { swDrag = null; });
$('#swPlan').onwheel = (e) => { if (!swView) return; e.preventDefault(); const [x, z] = swAt(e), k = e.deltaY < 0 ? 1.25 : .8; swView = { s: swView.s * k, x: x - (x - swView.x) / k, z: z - (z - swView.z) / k }; swDraw(); };
$('#swFit').onclick = () => { swFit(); swDraw(); };
$('#swNoBox').onclick = () => { swBox = null; swDraw(); };
$('#swNoStarts').onclick = () => { swStarts = []; swDraw(); };
$('#swBoxText').onchange = (e) => {
	const v = e.target.value.split(/[ ,;]+/).filter(Boolean).map(Number);
	if (v.length && (![4, 6].includes(v.length) || v.some(isNaN))) return toast('a box is x0, z0, x1, z1 and optionally y0, y1');
	swBox = v.length ? v : null; swDraw();
};

$('#swProject').onchange = async (e) => {
	if (!e.target.value) return;
	try {
		const p = await api('/api/swtor/project?id=' + e.target.value);
		$('#swId').value = p.id; $('#swTitle').value = p.title; $('#swPreset').value = p.preset; $('#swDoors').value = p.doors.default || 'auto'; $('#swBots').value = p.bots; $('#swLegacy').checked = p.legacy_effects;
		$$('#swTargets input').forEach((i) => i.checked = p.targets.includes(i.value)); $$('#swLayers input').forEach((i) => i.checked = p.layers[i.value]);
		swDrawTune(p.overrides); swDrawCollections(p.effect_collections);
		await swPick(p.area.id, p); swReport();
	} catch (x) { toast(x.message); }
};
// The opened project is written over under its own id only. With another name it is copied, with what the page does not show (overrides, notes, single doors).
async function swSave() {
	if (!swArea) throw new Error('pick an area first');
	const open = $('#swProject').value, old = open ? await api('/api/swtor/project?id=' + open) : {};
	const p = await api('/api/swtor/project', { open, project: {
		...old, id: $('#swId').value.trim(), title: $('#swTitle').value.trim(), area: { id: swArea.id, name: swArea.name },
		region: { rooms: swSel.size ? [...swSel] : ['*'], box: swBox }, layers: Object.fromEntries($$('#swLayers input').map((i) => [i.value, i.checked])),
		targets: swTargets(), preset: $('#swPreset').value, doors: { ...(old.doors || {}), default: $('#swDoors').value }, spawns: swStarts, excluded: swExcluded,
		bots: +$('#swBots').value, legacy_effects: $('#swLegacy').checked, overrides: swOwn(old.overrides), effect_collections: $$('#swCollections input').filter((i) => i.checked).map((i) => i.value) } });
	$('#swId').value = p.id; await swLoadProjects(p.id);
	return p;
}
const swDo = (fn) => async () => { try { await fn(); } catch (e) { toast(e.message, 8000); } };
$('#swSaveBtn').onclick = swDo(async () => { const p = await swSave(); toast('saved: ' + p.id); });
$('#swEstimate').onclick = swDo(async () => {
	const p = await swSave(); toast('estimating...', 60000);
	const out = [];
	for (const t of p.targets) { const e = await api('/api/swtor/estimate', { id: p.id, target: t }); out.push(`${SW.targets[t]}: ${e.objects ?? '-'} objects, ${(e.brushes ?? 0).toLocaleString()} brushes, about ${((e.bytes ?? 0) / 1e9).toFixed(1)} GB of memory to compile${e.ram && e.bytes > .85 * e.ram ? ' - more than this PC has' : ''}`); }
	toast(out.join('; '), 15000);
});
$('#swSuggest').onclick = swDo(async () => { const p = await swSave(); toast('looking for floor...', 60000); const r = await api('/api/swtor/spawns', { id: p.id }); swStarts = r.spawns; swDraw(); toast(`${r.spawns.length} player starts, saved in the project`); });
$('#swGo').onclick = swDo(async () => {
	const p = await swSave();
	const r = await api('/api/swtor/build', { id: p.id, targets: p.targets, options: { sw_compile: $('#swCompile').checked, sw_test: $('#swTest').checked, sw_install: $('#swInstall').checked } });
	toast(`${r.added} job${r.added > 1 ? 's' : ''} in the queue`); refresh();
});
$('#swCompile').onchange = $('#swTest').onchange = () => { if (!$('#swCompile').checked) $('#swTest').checked = false; if (!$('#swTest').checked) $('#swInstall').checked = false; $('#swTest').disabled = !$('#swCompile').checked; $('#swInstall').disabled = !$('#swTest').checked; };
$('#swOpen').onclick = swDo(async () => { if (!$('#swProject').value) return toast('pick a project'); await api('/api/swtor/open', { id: $('#swProject').value, target: swTargets()[0] }); });

// what the last run of the project found: every number that is over a limit or lost on the way first
async function swReport() {
	const id = $('#swProject').value, box = $('#swReport');
	if (!id) { box.innerHTML = ''; return; }
	const p = swProjects.find((x) => x.id === id), out = [];
	for (const t of Object.keys(p?.targets || {})) {
		const r = await api(`/api/swtor/report?id=${id}&target=${t}`);
		const row = (a, b) => `<tr><td>${a}</td><td>${b}</td></tr>`;
		let h = `<h3>${esc(SW.targets[t])}: ${esc(r.map)}</h3><table>` + Object.entries(r.steps).filter(([, s]) => s.state !== 'to do').map(([k, s]) => row(k, `<span class="st-${s.state === 'done' ? 'done' : s.state === 'failed' ? 'failed' : 'stopped'}">${esc(s.state)}</span> ${esc(s.state === 'changed' ? s.why : s.message || s.why)}`)).join('') + '</table>';
		if (r.earlier) h += `<div class="st-stopped">stays with the export of an earlier version of the game (archives ${esc(r.earlier)}). The game as it is now is read again by the first step: run a job of this project in the list from "${esc(S.labels.s_scan)}"</div>`;
		// (what a step found before the project changed is still worth reading, but it is not about the map that a build would make now)
		const old = ['convert', 'effects', 'compile'].filter((k) => r[k]?.earlier);
		if (old.length) h += `<div class="st-stopped">What is told below is of an earlier run: ${old.map((k) => `${k} (${esc(r[k].earlier)})`).join(', ')}</div>`;
		const gone = r.convert?.losses || [];
		if (gone.length) h += `<details open><summary>${gone.length} kinds of things not in the map</summary>${gone.map((x) => `<div class="st-stopped">${x.count ? x.count + ' ' : ''}${esc(x.what)}: ${esc(x.why)}${x.records.length ? ` <code>${x.records.slice(0, 20).map(esc).join('</code> <code>')}</code>` : ''}</div>`).join('')}</details>`;
		if (Object.values(r.steps).some((s) => s.state === 'changed')) h += `<div class="row tight"><button class="small" data-do="adopt" data-t="${t}" title="Take the finished export and compile as they are, when they were asked for in the same words, from the same archives, by the same Studio">Take the files that are there</button>${r.patched ? `<button class="small" data-do="stay" data-t="${t}" title="The game was patched since this map was exported. Take the export as it is and package it with the archives that it was made from; a new export starts with the step scan">Stay with the export of the earlier game</button>` : ''}</div>`;
		if (r.compile?.routes?.error) h += `<div class="st-stopped">no bot routes: ${esc(r.compile.routes.error)}</div>`;
		const walk = r.compile?.walk;
		if (walk?.text) h += `<details open><summary class="st-stopped">${esc(walk.text)}</summary>${Object.entries(walk.places || {}).map(([k, v]) => `<div>${esc(k.replaceAll('_', ' '))}: ${v.slice(0, 12).map((x) => `<code>${x.at.map((p) => p.join(' ')).join(' &rarr; ')}</code>${x.raise_by ? ` (free ${x.raise_by} higher)` : ''}`).join(' ')}</div>`).join('')}</details>`;
		const lim = [...(r.convert?.limits || []), ...(r.effects?.limits || []), ...(r.compile?.limits || [])].filter((l) => l.level !== 'ok');
		if (lim.length) h += `<details open><summary>${lim.length} limits to look at</summary>${lim.map((l) => `<div class="${l.level === 'error' ? 'st-failed' : 'st-stopped'}">${esc(l.text)}${l.stage ? ` <span class="muted">(${esc(SW.stages[l.stage] || l.stage)}; from ${esc(l.source)})</span>` : ''}</div>`).join('')}</details>`;
		const lost = Object.entries(r.convert?.compare?.lost_records || {});
		if (lost.length) h += `<details><summary>${lost.reduce((n, [, v]) => n + v.length, 0)} records not in the map</summary>${lost.map(([w, v]) => `<div>${esc(w)}: <code>${v.map(esc).join('</code> <code>')}</code></div>`).join('')}</details>`;
		const fx = (e, what) => { if (e?.left_out?.length) h += `<details><summary>${e.left_out_all} ${what}</summary>${e.left_out.map((x) => `<div><code>${esc(x.record)}</code> ${esc(x.effect)}: ${esc(x.why)}</div>`).join('')}</details>`; };
		const e = r.effects?.effects;
		fx(e, 'effects left out'); fx(e?.legacy, 'effects that old clients do not see');
		if (e?.bent?.length) h += `<details><summary>${e.bent.length} effects turned as near as a rotation can</summary>${e.bent.map((x) => `<div><code>${esc(x.record)}</code> ${esc(x.effect)}: ${x.degrees}&deg; off</div>`).join('')}</details>`;
		const notes = [...(r.convert?.notes || []), ...(r.compile?.notes || [])];
		if (notes.length) h += `<details><summary>${notes.length} notes of the exporter</summary>${notes.map((x) => `<div>${esc(x)}</div>`).join('')}</details>`;
		h += `<div class="row tight"><button class="small" data-do="missing" data-t="${t}">What is not in the map</button><button class="small" data-do="doubles" data-t="${t}">What stands twice</button><button class="small" data-do="log" data-t="${t}">Compiler log</button></div><div data-more="${t}"></div>`;
		out.push(`<div class="card">${h}</div>`);
	}
	box.innerHTML = out.join('');
}
$('#swReportBtn').onclick = swDo(swReport);
// the longer lists of the report are read when they are asked for; their places are marked on the plan
$('#swReport').onclick = async (ev) => {
	const b = ev.target.closest('[data-do]'), row = ev.target.closest('[data-at]');
	if (row) return swMark([JSON.parse(row.dataset.at)], 'marked: one record');
	if (!b) return;
	const id = $('#swProject').value, t = b.dataset.t, box = $(`#swReport [data-more="${t}"]`), line = (x, text) => `<div${x.at ? ` data-at="${esc(JSON.stringify(x.at))}" style="cursor:pointer" title="show on the plan"` : ''}>${text}</div>`;
	try {
		if (b.dataset.do === 'adopt' || b.dataset.do === 'stay') {
			const r = await api('/api/swtor/adopt', { id, target: t, earlier: b.dataset.do === 'stay' }), not = r.steps.filter((s) => s.why);
			toast(not.length ? not.map((s) => `${s.step}: ${s.why}`).join('; ') : 'taken as they are', 8000); await swReport();
		} else if (b.dataset.do === 'exclude') {
			swExcluded = [...new Set([...swExcluded, ...swReport.drop])]; $('#swExcluded').value = swExcluded.join(' '); toast(`${swReport.drop.length} records left out; Save keeps it`);
		} else if (b.dataset.do === 'missing') {
			const r = await api(`/api/swtor/missing?id=${id}&target=${t}`), at = r.rows.filter((x) => x.at).map((x) => x.at);
			swMark(at, `marked: ${at.length} records that are not in the map`);
			box.innerHTML = r.basis.map((x) => `<div class="st-stopped">${esc(x)}</div>`).join('') + '<table>' + r.summary.map((s) => `<tr><td>${s.count.toLocaleString()} ${esc(SW.layers[s.layer]?.label || s.layer)}</td><td>${esc(s.text)}: ${esc(s.why)}</td></tr>`).join('') + `</table><details><summary>${r.rows.length} records</summary>`
				+ r.rows.slice(0, 600).map((x) => line(x, `<code>${esc(x.record)}</code> ${esc(x.asset.split('/').pop())}: ${esc(x.why)}`)).join('') + '</details>';
		} else if (b.dataset.do === 'doubles') {
			const r = await api(`/api/swtor/doubles?id=${id}`);
			swReport.drop = r.doubles.flatMap((d) => d.drop);
			box.innerHTML = r.count ? `<div>${r.count} records stand where another one does.</div>` + r.rooms.map((x) => `<div class="${x.states ? 'st-stopped' : ''}">${x.rooms.map(esc).join(' and ')}: ${x.doubles} twice, ${Math.round(100 * x.share)}% of the smaller room${x.states ? ' - looks like two states of one place, choose one of the rooms' : ''}</div>`).join('')
				+ `<div class="row tight"><button class="small" data-do="exclude">Leave the second ones out</button></div>` : 'Nothing stands in the same place twice.';
		} else {
			const r = await api(`/api/swtor/log?id=${id}&target=${t}`);
			box.innerHTML = (r.stopped ? `<div class="st-failed">stopped at ${esc(r.stopped)}</div>` : r.warned ? `<div class="st-stopped">it came to its end, with a warning: ${esc(r.warned)}</div>` : '') + `<pre>${esc(r.log || 'no compile yet')}</pre>`; box.lastChild.scrollTop = 1e9;
		}
	} catch (e) { toast(e.message, 8000); }
};
