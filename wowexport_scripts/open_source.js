// Load the WoW data: A.source = 'cdn' (retail build on Blizzard's CDN) or 'local:<install folder>'.
const core = require('./js/core');
if (core.view.casc) return 'already open';
core.view.config.allowCacheCollection = false;
let c = document.querySelector('#source-select')?.__vueParentComponent;
while (c && !(c.proxy?.open_local_install && c.proxy?.click_source_remote)) c = c.parent;
if (!c) return 'no source-select component (is wow.export on its start screen?)';
if (A.source.startsWith('local:')) {
	c.proxy.open_local_install(A.source.slice(6), A.product ?? 'wow');
	return 'opening local install';
}
await c.proxy.click_source_remote();
const builds = core.view.availableRemoteBuilds;
if (!builds) return 'no CDN builds listed';
const pick = builds.find(b => /^Retail/i.test(b.label)) ?? builds[0];
c.proxy.click_source_build(pick.buildIndex);
return 'opening CDN build ' + pick.label;
