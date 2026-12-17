#!/usr/bin/env python3
"""Timing of the mg_scaling.pbs runs: loop phases, task lists, MG V-cycles, weak scaling.

loop_time.txt has one row per ncycle_out_timing (10) cycles; each timer is the sum over ranks
of seconds per cycle (<T>) and the slowest rank over the mean (<T>_imb). task_time.txt holds
the time of each task list and its tasks per window (summed over ranks and cycles).
Per run, the windows used are all but the first (partial: start-up, MG first solve) and those
ending at a multiple of 50 cycles (rho/phi dumps run inside the "All" timer; no other timer
holds output work). Every number is in seconds per cycle per rank (one meshblock per rank):
mean over the windows of <T>/nranks, and the slowest rank, <T>*<T>_imb/nranks.

    analyze_timing.py RUNBASE JOBID [JOBID ...] [--out timing.json]
"""

import argparse
import glob
import json
import os
import re
import statistics

import numpy as np
from pathlib import Path
from tigris_tools.timing_analysis import load_loop_time, load_task_time

MG_LINE = re.compile(r"\[Multigrid\] ncycle=(\d+) V-cycles=(\d+) rms defect: "
                     r"(?:start=([-+.\deE]+) )?end=([-+.\deE]+)")
# per-stage timers of the x3-face solve (root_fft_gravity.cpp, printed at exit):
# "RootFFT_timer <stage> <mean ms> <max ms>" per solve, over ranks, first solve excluded
FACE_LINE = re.compile(r"^RootFFT_timer (\w+) ([-+.\deE]+) ([-+.\deE]+)")


def run_timing(rundir):
    name = os.path.basename(rundir)
    m = re.match(r"(.+)-(fft|afft|mg|mgconv|mgnoex|mgdir|mgper|mgplain)-(\d+)\.r(\d+)$", name)
    if not m:
        return None
    res, solver, job, rep = m.groups()
    loop_path = os.path.join(rundir, "TIGRESS.loop_time.txt")
    if not os.path.exists(loop_path):
        return {"name": name, "res": res, "solver": solver, "job": job, "rep": int(rep),
                "ok": False}
    loop = load_loop_time(Path(loop_path))
    nr = int(loop["Nblocks"][0])
    ncyc = loop["ncycle"]
    use = np.ones(ncyc.size, bool)
    use[0] = False
    use &= (ncyc % 50) != 0
    if use.sum() == 0:
        use[1:] = True
    phases = {}
    for key in loop:
        if key in ("ncycle", "time", "Nblocks") or key.endswith("_imb"):
            continue
        v = loop[key][use] / nr
        imb = loop.get(key + "_imb", np.ones_like(loop[key]))[use]
        phases[key] = {"mean": float(v.mean()), "slowest": float((v * imb).mean()),
                       "std": float(v.std()), "imb": float(imb.mean())}
    grav_windows = (loop["SelfGravity"][1:] / nr).tolist() if "SelfGravity" in loop else []

    tasks = {}
    task_path = os.path.join(rundir, "TIGRESS.task_time.txt")
    if os.path.exists(task_path):
        tl = load_task_time(Path(task_path))
        for tname, t in tl.items():
            cyc = np.unique(t.ncycle)
            per = float(np.median(np.diff(cyc))) if cyc.size > 1 else 10.0
            u = np.ones(t.ncycle.size, bool)
            u[0] = False
            if u.sum() == 0:
                continue
            tasks[tname] = {
                "total": float((t.total[u] / per / nr).mean()),
                "tasks": {k: float((v[u] / per / nr).mean()) for k, v in t.tasks.items()
                          if np.isfinite(v[u]).any()},
            }

    run = {"name": name, "res": res, "solver": solver, "job": job, "rep": int(rep), "ok": True,
           "nranks": nr, "windows": int(use.sum()), "phases": phases, "tasks": tasks,
           "grav_windows": grav_windows}
    txt = os.path.join(rundir, "run.txt")
    if os.path.exists(txt):
        s = open(txt).read()
        mm = re.search(r"on (\d+) nodes", s)
        run["nodes"] = int(mm.group(1)) if mm else None
    summ = os.path.join(rundir, "summary.txt")
    if os.path.exists(summ):
        kv = dict(t.split("=", 1) for t in open(summ).read().split() if "=" in t)
        run["rc"] = int(kv.get("rc", -1))
        run["job_wall"] = float(kv.get("job_wall", "nan"))
    # MG V-cycles per solve (show_defect)
    out = os.path.join(rundir, "out.txt")
    if os.path.exists(out):
        vc, dend, first = [], [], None
        faces = {}
        for line in open(out, errors="replace"):
            fm = FACE_LINE.match(line)
            if fm:
                faces[fm.group(1)] = {"mean_ms": float(fm.group(2)),
                                      "max_ms": float(fm.group(3))}
                continue
            mm = MG_LINE.search(line)
            if mm:
                if first is None:
                    first = {"vcycles": int(mm.group(2)), "end": float(mm.group(4))}
                    continue
                vc.append(int(mm.group(2)))
                dend.append(float(mm.group(4)))
        if vc:
            run["mg"] = {"first_solve": first, "solves": len(vc),
                         "vcycles_mean": statistics.mean(vc), "vcycles_max": max(vc),
                         "defect_end_median": statistics.median(dend),
                         "defect_end_max": max(dend)}
        if faces:
            run["faces"] = faces
    return run


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("runbase")
    ap.add_argument("jobids", nargs="+")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    runs = []
    for job in args.jobids:
        for d in sorted(glob.glob(os.path.join(args.runbase, f"*-{job}.r*"))):
            r = run_timing(d)
            if r:
                runs.append(r)
    order = {"16pc": 0, "8pc": 1, "4pc": 2, "2pc": 3}
    runs.sort(key=lambda r: (r["res"].split("-", 1)[1:], order.get(r["res"].split("-")[0], 9),
                             r["solver"], r["job"], r["rep"]))
    print(f"{'run':28s} {'ranks':>6s} {'win':>4s} {'All':>8s} {'Grav':>8s} {'Grav max':>8s} "
          f"{'TInt':>8s} {'OpSplit':>8s} {'MG Vcyc':>8s}")
    for r in runs:
        if not r["ok"]:
            print(f"{r['name']:28s} no timing")
            continue
        p = r["phases"]
        g = lambda k, f="mean": p.get(k, {}).get(f, float("nan"))
        print(f"{r['name']:28s} {r['nranks']:6d} {r['windows']:4d} {g('All'):8.4f} "
              f"{g('SelfGravity'):8.4f} {g('SelfGravity', 'slowest'):8.4f} "
              f"{g('TimeIntegratorTaskList'):8.4f} {g('OpSplit'):8.4f} "
              f"{r.get('mg', {}).get('vcycles_mean', float('nan')):8.2f}")
    fr = [r for r in runs if r.get("faces")]
    if fr:
        stages = list(fr[0]["faces"])
        print("\nx3-face solve, ms per solve: mean over ranks / slowest rank")
        print(f"{'run':28s} " + " ".join(f"{s:>13s}" for s in stages))
        for r in fr:
            f = r["faces"]
            print(f"{r['name']:28s} " + " ".join(
                f"{f[s]['mean_ms']:6.2f}/{f[s]['max_ms']:6.2f}" if s in f else f"{'':13s}"
                for s in stages))
    out = args.out or os.path.join(args.runbase, f"timing-{'_'.join(args.jobids)}.json")
    with open(out, "w") as fh:
        json.dump(runs, fh)
    print("wrote", out)


if __name__ == "__main__":
    main()
