"""Summarize the C2P production timing runs (c2p_timing.slurm).

Per run: wall seconds per cycle of the main loop (loop_time "All") and of the time
integrator task list, the Primitives task time (summed over ranks) per cycle, and
zone-cycles/cpu_second from out.txt. Timing is written every NOUT = 10 cycles; the first
NSKIP windows (100 cycles, warm-up) are dropped.
"""
import glob
import os
import re
from statistics import mean, stdev

P = '/scratch/gpfs/EOST/changgoo/tmp/c2p-simd/perf'
NOUT = 10     # time/ncycle_out_timing
NSKIP = 10    # warm-up windows dropped


def loop_time(d):
    rows = []
    for line in open(os.path.join(d, 'TIGRESS.loop_time.txt')):
        kv = dict(x.split('=', 1) for x in line.strip().split(','))
        rows.append((int(kv['ncycle']), float(kv['All']),
                     float(kv['TimeIntegratorTaskList'])))
    return rows[NSKIP:]


def primitives(d):
    """Primitives time per window of the TimeIntegrator task list (sum over ranks)."""
    out, cur = [], None
    for line in open(os.path.join(d, 'TIGRESS.task_time.txt')):
        m = re.match(r'# ncycle=(\d+), TaskList=(\w+), time=(\S+)', line)
        if m:
            cur = m.group(2)
            if cur == 'TimeIntegrator':
                out.append([float(m.group(3)), 0.0])
        elif cur == 'TimeIntegrator' and line.strip().startswith('Primitives,'):
            out[-1][1] = float(re.search(r'time=(\S+),', line).group(1))
    return out[NSKIP:]


def zcps(d):
    m = re.findall(r'zone-cycles/cpu_second = (\S+)', open(os.path.join(d, 'out.txt')).read())
    return float(m[-1]) if m else float('nan')


def ms(x):
    return (mean(x), stdev(x) if len(x) > 1 else 0.0)


res = {}
print(f"{'run':16s} {'win':>3s} {'All s/cyc':>10s} {'TI s/cyc':>9s} "
      f"{'Prim cpu-s/cyc':>14s} {'Prim/TI':>7s} {'zone-cyc/cpu-s':>14s}")
for d in sorted(glob.glob(os.path.join(P, 'runs', '*'))):
    name = os.path.basename(d)
    try:
        lt, pr, z = loop_time(d), primitives(d), zcps(d)
    except (OSError, KeyError, ValueError) as e:
        print(f'{name:16s} incomplete ({e})')
        continue
    n = float(NOUT)
    a = [r[1] / n for r in lt]
    ti = [r[2] / n for r in lt]
    pc = [p[1] / n for p in pr]
    frac = [p[1] / p[0] for p in pr]
    print(f'{name:16s} {len(a):3d} {mean(a):10.4f} {mean(ti):9.4f} {mean(pc):14.2f} '
          f'{mean(frac):7.4f} {z:14.4e}')
    phys, build, _ = name.split('-')
    res.setdefault((phys, build), []).append((mean(a), mean(pc), z))

print()
for phys in ('crmhd', 'mhd'):
    if (phys, 'base') not in res or (phys, 'c2p') not in res:
        continue
    b, c = res[(phys, 'base')], res[(phys, 'c2p')]
    for i, lab in enumerate(('All s/cycle', 'Primitives cpu-s/cycle', 'zone-cycles/cpu-s')):
        mb, sb = ms([r[i] for r in b])
        mc, sc = ms([r[i] for r in c])
        print(f'{phys:6s} {lab:24s} base {mb:.5g} (+-{sb:.2g})  c2p {mc:.5g} (+-{sc:.2g})  '
              f'change {100 * (mc / mb - 1):+.2f}%')
