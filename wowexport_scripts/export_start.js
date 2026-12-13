// Start a Jedi Academy (tworld) export of a WoW map in wow.export, the way tools/ja_map_export.js does it, but
// without waiting: the result lands in globalThis.__mapforge (read by export_poll.js).
// A = { job, id, dir, name, title, quality, tiles (indices or null = every tile with terrain), game, tools, python,
//       staging (optional export folder), buildOnly (rebuild the tworld + BSP from an existing staging export) }
const core = require('./js/core');
const path = require('path');
if (globalThis.__mapforge?.state === 'running') return JSON.stringify({ error: 'an export is already running (job ' + globalThis.__mapforge.job + ')' });
if (core.view.isBusy && !A.buildOnly) return JSON.stringify({ error: 'wow.export is busy with something else' });
for (const k of Object.keys(require.cache)) if (/JATWorldBuilder|JAMapBuilder/.test(k)) delete require.cache[k];
const cfg = core.view.config;
if (A.staging) cfg.exportDirectory = A.staging;
const ExportHelper = require('./js/casc/export-helper');
const staging = ExportHelper.getExportPath(path.join('maps', A.dir.toLowerCase()));
const mf = globalThis.__mapforge = { job: A.job, state: 'running', started: Date.now(), staging, tiles: null, result: null, error: null };
const run = async () => {
	if (A.buildOnly) {
		const JATWorldBuilder = require('./js/3D/exporters/JATWorldBuilder');
		const b = new JATWorldBuilder(staging, A.name, { game: A.game, tools: A.tools, python: A.python, title: A.title, map_id: A.id, log: () => {} });
		const r = await b.build();
		r.bsp = await b.compile();
		return r;
	}
	require('./js/modules').tab_maps.setActive();
	await new Promise(r => setTimeout(r, 2500));
	let vc = null;
	for (const el of document.querySelectorAll('*')) {
		let c = el.__vueParentComponent;
		while (c && !c.proxy?.export_selected_map_as_ja_tworld) c = c.parent;
		if (c) { vc = c; break; }
	}
	if (!vc) throw new Error('the Maps tab of this wow.export build has no Jedi Academy tworld export (is it our fork?)');
	await vc.proxy.load_map(A.id, A.dir, A.title);
	await new Promise(r => setTimeout(r, 1500));
	let tiles = A.tiles;
	if (!tiles) {
		const WDTLoader = require('./js/3D/loaders/WDTLoader');
		const d = A.dir.toLowerCase();
		const wdt = new WDTLoader(await core.view.casc.getFileByName('world/maps/' + d + '/' + d + '.wdt'));
		wdt.load();
		tiles = [];
		wdt.entries.forEach((e, i) => { if (e && e.rootADT > 0) tiles.push(i); });
	}
	mf.tiles = tiles.length;
	cfg.exportMapQuality = A.quality ?? 1024;
	cfg.exportMapFormat = 'JA_TWORLD';
	cfg.overwriteFiles = true;
	cfg.mapsIncludeLiquid = true;
	cfg.modelsExportCollision = true;
	cfg.jaMapGame = A.game;
	cfg.jaMapTools = A.tools;
	cfg.jaMapPython = A.python ?? 'python';
	core.view.mapViewerSelection.splice(0, core.view.mapViewerSelection.length, ...tiles);
	core.view.jaExportLast = null;
	await vc.proxy.export_selected_map_as_ja_tworld(A.name, A.title);
	for (let i = 0; i < 7200 && core.view.isBusy; i++) await new Promise(r => setTimeout(r, 500));
	const r = core.view.jaExportLast;
	if (!r) throw new Error(core.view.toast?.message || 'the export ended without a map report');
	return r;
};
run().then(r => {
	mf.result = { map: r.map, title: r.title, stats: r.stats, meshes: r.meshes, instances: r.instances, materials: r.materials, collision: r.collision,
		spawns: r.spawns, playBox: r.playBox ?? null, playable: r.playable ?? null, centre: r.centreYards, bsp: r.bsp ?? null, issues: (r.issues ?? []).slice(0, 40) };
	mf.state = 'done';
}).catch(e => { mf.error = String(e?.stack ?? e); mf.state = 'failed'; }).finally(() => { mf.ended = Date.now(); });
return JSON.stringify({ started: true, staging });
