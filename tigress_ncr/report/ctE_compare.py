#!/usr/bin/env python
"""Compare the ct_energy_flux test run (crmhd-ncr-8pc-v3-ctE, run B of
tst/ct_energy/TIGRESS_AB_TEST.md on face-energy-shear) with the v3 control (A0) over the
same code-time window, starting at the shared t = 250 checkpoint. Writes JSON for the
progress page.

Usage: ctE_compare.py OUT.json [OUT.html [LBDIR]]
  OUT.html: the progress page, from the template ctE_progress.html next to this script.
  LBDIR:    output directory of ctE_lowbeta.py runs (LBDIR/dense, LBDIR/vlow); the newest
            lowbeta_NNNNN.json of each is embedded and its PNGs are referenced as lb/<sel>_*.png
"""
import glob
import json
import os
import re
import subprocess
import sys
import datetime

import numpy as np

import crmhd_compare as C

BASE = "/scratch/gpfs/changgoo/tigress_ncr"
RUNS = {"v3": f"{BASE}/crmhd-ncr-8pc-v3", "ctE": f"{BASE}/crmhd-ncr-8pc-v3-ctE"}
T0 = 250.0
JOBID = "3000828"
EVENTS_PY = os.path.expanduser(
    "~/tigris/.worktrees/face-energy-shear/tst/ct_energy/ct_energy_events.py")

COUNTERS = ["nbad_p", "nbad_d", "nfofc", "nbad_ec", "nfofc_ec"]
ADDED = ["de_floor", "dm_floor", "de_ceil", "dec0_floor", "e_floor_eos", "mass_added"]
STATE = ["tot-E", "1-KE", "2-KE", "3-KE", "1-ME", "2-ME", "3-ME", "0-Ec", "mstar",
         "msink", "temp_max", "vA_max", "cs_max"]


def loop_time(path, c0, c1):
    """Mean of All over the loop_time records in [c0, c1) (records are every 100 cycles;
    the first record after a restart includes start-up and is skipped)."""
    rows = []
    with open(path) as f:
        for line in f:
            m = re.match(r"ncycle=(\d+),time=([\d.eE+-]+),.*?All=([\d.eE+-]+),"
                         r".*?TimeIntegratorTaskList=([\d.eE+-]+),", line)
            if m:
                rows.append(tuple(float(g) for g in m.groups()))
    a = np.array(rows)
    a = a[C.later_wins(a[:, 0])]
    m = (a[:, 0] > c0 + 100) & (a[:, 0] < c1)
    return a[m]


def main(out, html=None, lbdir=None):
    ref = C.header_names(f"{BASE}/crmhd-ncr-8pc/TIGRESS_NCR.hst")
    H = {k: C.load_hst(f"{d}/TIGRESS_NCR.hst", ref) for k, d in RUNS.items()}
    t1 = float(H["ctE"]["time"][-1])
    res = dict(t0=T0, t1=t1, t_myr=C.T_MYR, generated=datetime.datetime.now()
               .strftime("%Y-%m-%d %H:%M"), runs={}, series={})
    for k, h in H.items():
        t = h["time"]
        m = (t > T0) & (t <= t1 + 1e-9)
        T = (t[m][-1] - T0) * C.T_MYR
        r = dict(rows=int(m.sum()), T_myr=T)
        for c in COUNTERS + ADDED + ["e_cool", "e_heat"]:
            if c in h:
                r[c] = float(np.nansum(h[c][m]))
        for c in STATE:
            if c in h:
                r[c + "_start"] = float(h[c][m][0])
                r[c + "_end"] = float(h[c][m][-1])
                r[c + "_mean"] = float(np.mean(h[c][m]))
        res["runs"][k] = r
        # binned series
        dt = 0.1
        edges = np.arange(T0, t1 + 1e-9, dt)   # full bins only
        idx = np.digitize(t[m], edges) - 1
        s = dict(x=[round(float(e + dt / 2), 3) for e in edges[:-1]])
        for c in ["nbad_p", "nfofc", "nbad_ec", "de_floor", "dm_floor", "e_floor_eos"]:
            v = np.bincount(idx, weights=h[c][m], minlength=len(edges) - 1)[:len(edges) - 1]
            s[c] = [float("%.4g" % x) for x in v / (dt * C.T_MYR)]   # per Myr
        for c in ["tot-E", "1-ME", "mstar", "temp_max", "vA_max"]:
            v = np.bincount(idx, weights=h[c][m], minlength=len(edges) - 1)[:len(edges) - 1]
            n = np.bincount(idx, minlength=len(edges) - 1)[:len(edges) - 1]
            s[c] = [float("%.5g" % x) if nn else None for x, nn in zip(v / np.maximum(n, 1), n)]
        res["series"][k] = s

    # cost: loop timers over the same cycles
    c0 = 2083330
    cE = loop_time(f"{RUNS['ctE']}/TIGRESS_NCR.loop_time.txt", c0, 10**9)
    c1 = int(cE[-1, 0]) if len(cE) else c0
    cV = loop_time(f"{RUNS['v3']}/TIGRESS_NCR.loop_time.txt", c0, c1 + 1)
    res["cost"] = dict(cycles=[c0, c1], ctE_All=float(cE[:, 2].mean()),
                       v3_All=float(cV[:, 2].mean()), ctE_TI=float(cE[:, 3].mean()),
                       v3_TI=float(cV[:, 3].mean()), n=int(len(cE)))

    # stdout progress
    with open(f"{RUNS['ctE']}/out.r0.txt") as f:
        cyc = [l for l in f if l.startswith("cycle=")]
    res["progress"] = dict(first=cyc[0].strip(), last=cyc[-1].strip(), ncycle_lines=len(cyc))
    try:
        sq = subprocess.run(["squeue", "-j", JOBID, "-h", "-o", "%T %M %L %N"],
                            capture_output=True, text=True).stdout.strip()
    except Exception:
        sq = ""
    res["job"] = dict(id=JOBID, squeue=sq)

    # event logs
    ev = subprocess.run([sys.executable, EVENTS_PY, RUNS["ctE"], "--by-stage"],
                        capture_output=True, text=True)
    res["events_txt"] = ev.stdout
    files = glob.glob(f"{RUNS['ctE']}/ct_energy_events.*.bin")
    res["events_files"] = len(files)
    if files:
        a = np.concatenate([np.fromfile(f, np.float64).reshape(-1, 20) for f in files])
        cols = "t stage gid k j i count e0 de hyd_E dK_h lor qh dh mis res K0 Mc0 H0 src".split()
        d = {c: a[:, n] for n, c in enumerate(cols)}
        d["hyd"] = d["hyd_E"] - d["dK_h"]
        res["events"] = dict(
            n=int(len(a)),
            t=[round(float(x), 3) for x in d["t"]],
            stage=[int(x) for x in d["stage"]],
            e0=[float("%.3g" % x) for x in d["e0"]],
            Mc0_over_e0=[float("%.3g" % x) for x in d["Mc0"] / d["e0"]],
            terms={c: [float("%.3g" % x) for x in d[c]] for c in
                   ["de", "hyd", "lor", "dh", "mis", "src"]})
    if lbdir:
        res["lowbeta"] = {}
        for sel in ["dense", "vlow"]:
            js = sorted(glob.glob(f"{lbdir}/{sel}/lowbeta_*.json"))
            if js:
                res["lowbeta"][sel] = json.load(open(js[-1]))
    with open(out, "w") as f:
        json.dump(res, f)
    if html:
        tpl = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "ctE_progress.html")).read()
        with open(html, "w") as f:
            f.write(tpl.replace("__DATA__", json.dumps(res).replace("</", "<\\/")))
    print(json.dumps({k: v for k, v in res.items() if k not in ("series", "events")},
                     indent=1)[:4000])


if __name__ == "__main__":
    main(*sys.argv[1:4])
