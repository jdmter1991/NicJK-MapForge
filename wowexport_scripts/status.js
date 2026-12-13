// State of the wow.export instance: data source loaded, busy, loading screen, toast.
const core = require('./js/core');
const v = core.view;
return JSON.stringify({ casc: !!v.casc, build: v.casc?.build?.VersionsName ?? null, busy: v.isBusy,
	loading: v.isLoading ? (v.loadingTitle || 'loading') : '', loadingProgress: v.loadingProgress || '', toast: v.toast ? { type: v.toast.type, message: v.toast.message } : null,
	maps: v.mapViewerMaps?.length ?? 0, exportDirectory: v.config?.exportDirectory ?? null, mf: globalThis.__mapforge ?? null });
