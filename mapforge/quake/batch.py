"""Batch over the inventory: python -m mapforge.quake.batch [--steps convert] [--profile classic] [--campaign X] [--retry-failed]
Results per map go to work/quake/reports/batch_<steps>_<profile>.json; maps already done are skipped unless --all."""
import argparse, json, os, time, traceback
from . import gametest, inventory as inv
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
    res = {}
    if os.path.exists(out):
        with open(out, encoding='utf-8') as report:
            res = json.load(report)
    db = inv.load()
    keys = [k for k, m in sorted(db['maps'].items()) if not m.get('superseded_by') and m['type'] not in ('bmodel', 'test')
            and 'error' not in m and (not a.campaign or m['campaign'] == a.campaign)
            and (not a.types or m['type'] in a.types.split(','))]
    keys.sort(key=lambda k: (db['maps'][k]['campaign'] != 'custom', k))     # custom maps (ninpib) first
    steps = a.steps.split(',')
    heavy = any(st in ('compile', 'lightmaps') for st in steps)
    for i, k in enumerate(keys, 1):
        if not a.all and res.get(k, {}).get('ok'):
            continue
        t = time.time()
        log('[%d/%d] %s' % (i, len(keys), k))
        mine = None
        try:
            if heavy:
                # CPU-heavy: hold bench.lock per map, so other sessions' benchmarks and tests can slot in between maps
                mine = gametest.take_bench('quake batch %s %s (CPU-heavy compile)' % (a.profile, k))
            b = Build(k, a.profile)
            for st in steps:
                getattr(b, 'step_' + st)()
            rep = b.report()
            res[k] = {'ok': True, 'seconds': round(time.time() - t), 'stats': rep.get('stats'), 'bsp_version': rep.get('bsp_version'),
                      'compiled': rep.get('compiled'), 'materials': len(rep.get('materials', [])),
                      'unmatched_hd': [m['texture'] for m in rep.get('materials', []) if 'no nQuake' in str(m.get('source'))],
                      'dropped': sorted({e['class'] for e in rep.get('entities', []) if e['result'] in ('dropped', 'sp-only')})}
        except Exception as e:
            res[k] = {'ok': False, 'error': '%s: %s' % (type(e).__name__, e), 'trace': traceback.format_exc()[-1500:]}
            log('  FAILED', res[k]['error'])
        finally:
            if mine:
                gametest.lock_remove(mine)
        with open(out, 'w', encoding='utf-8') as report:
            json.dump(res, report, indent=1)
    ok = sum(1 for r in res.values() if r.get('ok'))
    log('done: %d ok, %d failed of %d' % (ok, len(res) - ok, len(res)))


if __name__ == '__main__':
    main()
