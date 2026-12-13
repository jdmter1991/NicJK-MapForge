// Progress of the export started by export_start.js.
const core = require('./js/core');
const v = core.view;
return JSON.stringify({ mf: globalThis.__mapforge ?? null, busy: v.isBusy, toast: v.toast ? { type: v.toast.type, message: v.toast.message } : null,
	loading: v.isLoading ? (v.loadingTitle || 'loading') : '', loadingProgress: v.isLoading ? (v.loadingProgress || '') : '' });
