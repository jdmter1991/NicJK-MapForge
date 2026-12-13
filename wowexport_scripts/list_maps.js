// Every map wow.export lists (its Maps tab): [{ id, name, dir, expansion }]
const core = require('./js/core');
if (!core.view.casc) return JSON.stringify({ error: 'no WoW data loaded' });
if (!(core.view.mapViewerMaps?.length > 0)) {
	const prev = core.view.screen;
	require('./js/modules').tab_maps.setActive();
	for (let i = 0; i < 240 && !(core.view.mapViewerMaps?.length > 0); i++) await new Promise(r => setTimeout(r, 500));
}
const out = [];
for (const e of core.view.mapViewerMaps ?? []) {
	const m = e.match(/^(\d+)\x19\[(\d+)\]\x19([^\x19]+)\x19\(([^)]+)\)/);
	if (m) out.push({ expansion: +m[1], id: +m[2], name: m[3], dir: m[4] });
}
return JSON.stringify(out);
