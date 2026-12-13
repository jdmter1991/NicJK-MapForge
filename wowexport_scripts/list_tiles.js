// The tiles of a map (A.dir) that have terrain: indices into the 64 x 64 WDT grid (index = y * 64 + x, as the
// batch list and wow.export's map selection use), plus whether the map is a single WMO (no terrain tiles).
const core = require('./js/core');
const WDTLoader = require('./js/3D/loaders/WDTLoader');
const d = A.dir.toLowerCase();
const wdt = new WDTLoader(await core.view.casc.getFileByName('world/maps/' + d + '/' + d + '.wdt'));
wdt.load();
const tiles = [];
wdt.entries?.forEach((e, i) => { if (e && e.rootADT > 0) tiles.push(i); });
return JSON.stringify({ tiles, wmo: !!wdt.worldModel });
