"""Batch over the inventory: python -m mapforge.quake.batch [--steps convert] [--profile classic] [--campaign X] [--retry-failed]
Results per map go to work/quake/reports/batch_<steps>_<profile>.json; maps already done are skipped unless --all."""
import argparse, json, os, time, traceback
from . import inventory as inv
from .build import Build, ROOT, log


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--steps', default='convert')
    ap.add_argument('--profile', default='classic')
    ap.add_argument('--campaign')
    ap.add_argument('--all', action='store_true')
    ap.add_argument('--types', help='comma list of map types, e.g. dm,mp,ctf')
    a = ap.parse_args()
    out = os.path.join(ROOT, 'work', 'quake', 'reports', 'batch_%s_%s.json' % (a.steps.replace(',', '+'), a.profile))
    res = json.load(open(out)) if os.path.exists(out) else {}
    db = inv.load()
    keys = [k for k, m in sorted(db['maps'].items()) if not m.get('superseded_by') and m['type'] not in ('bmodel', 'test')
            and 'error' not in m and (not a.campaign or m['campaign'] == a.campaign)
            and (not a.types or m['type'] in a.types.split(','))]
    keys.sort(key=lambda k: (db['maps'][k]['campaign'] != 'custom', k))     # custom maps (ninpib) first
    for i, k in enumerate(keys, 1):
        if not a.all and res.get(k, {}).get('ok'):
            continue
        t = time.time()
        log('[%d/%d] %s' % (i, len(keys), k))
        try:
            b = Build(k, a.profile)
            for st in a.steps.split(','):
                getattr(b, 'step_' + st)()
            rep = b.report()
            res[k] = {'ok': True, 'seconds': round(time.time() - t), 'stats': rep.get('stats'), 'bsp_version': rep.get('bsp_version'),
                      'compiled': rep.get('compiled'), 'materials': len(rep.get('materials', [])),
                      'unmatched_hd': [m['texture'] for m in rep.get('materials', []) if 'no nQuake' in str(m.get('source'))],
                      'dropped': sorted({e['class'] for e in rep.get('entities', []) if e['result'] in ('dropped', 'sp-only')})}
        except Exception as e:
            res[k] = {'ok': False, 'error': '%s: %s' % (type(e).__name__, e), 'trace': traceback.format_exc()[-1500:]}
            log('  FAILED', res[k]['error'])
        json.dump(res, open(out, 'w'), indent=1)
    ok = sum(1 for r in res.values() if r.get('ok'))
    log('done: %d ok, %d failed of %d' % (ok, len(res) - ok, len(res)))


if __name__ == '__main__':
    main()
