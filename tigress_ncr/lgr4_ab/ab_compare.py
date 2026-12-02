#!/usr/bin/env python
"""A/B comparison of the LGR4 8 pc stress test of <field>/ct_energy_flux (lgr4_ab.slurm).

  A: ct_energy_flux = false,  B: ct_energy_flux = true; both ct_energy_diag = true,
  fresh start with the same perturbation seed.

Writes OUTDIR/ab.json (data of the page) and, for every output common to both runs,
  OUTDIR/img/mid_NNNNN.png  midplane (x-y) slices of nH, beta, P/k, T for A, B and log10(B/A)
  OUTDIR/img/yz_NNNNN.png   y-z slices of the inner (x = x1min + dx/2) shear-boundary column,
                            the central column (x = +dx/2) and the outer (x = x1max - dx/2)
                            column: beta, P/k, T for A and B
and, with --html, OUTDIR/index.html from ab_page.html next to this script.

Usage: ab_compare.py [--runbase DIR] [--html] [--jobid ID] [--eyebrow HTML] [--intro HTML]
                     [--shear-note HTML] OUTDIR
"""
import argparse
import datetime
import glob
import json
import os
import re
import subprocess
import sys

import h5py
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import LogNorm, TwoSlopeNorm

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "report"))
import ctE_lowbeta as LB          # noqa: E402  (load(): nH, pok, T, beta from an athdf)

PID = "LGR4"
RUNS = ["A", "B"]
T_MYR = 3.0856776e18 / 1e5 / 3.15576e13
NGHOST = 4
EVENTS_PY = os.path.expanduser(
    "~/tigris/.worktrees/face-energy-shear/tst/ct_energy/ct_energy_events.py")
COUNTERS = ["nbad_p", "nbad_d", "nfofc", "nbad_ec", "nfofc_ec"]
ADDED = ["de_floor", "dm_floor", "de_ceil", "dec0_floor", "e_floor_eos", "mass_added",
         "e_cool", "e_heat"]
STATE = ["tot-E", "1-KE", "2-KE", "3-KE", "1-ME", "2-ME", "3-ME", "0-Ec", "mstar", "msink"]
SERIES = ["nbad_p", "nfofc", "nbad_ec", "de_floor"]


def hst(path):
    names = None
    with open(path) as f:
        for line in f:
            if line.startswith("#") and "[1]=" in line:
                names = re.findall(r"\[\d+\]=(\S+)", line)
    d = np.loadtxt(path)
    t = d[:, 0]
    keep = np.ones(len(t), bool)
    keep[:-1] = t[:-1] < np.minimum.accumulate(t[::-1])[::-1][1:]
    return {n: d[keep, i] for i, n in enumerate(names)}


def loop_time(path, nrank):
    rows = []
    with open(path) as f:
        for line in f:
            m = re.match(r"ncycle=(\d+),time=([\d.eE+-]+),.*?All=([\d.eE+-]+),"
                         r".*?TimeIntegratorTaskList=([\d.eE+-]+),", line)
            if m:
                rows.append([float(g) for g in m.groups()])
    a = np.array(rows)
    return a[1:] if len(a) > 1 else a   # the first record includes start-up


def events(rundir, loc, nbx, nx):
    files = sorted(glob.glob(f"{rundir}/ct_energy_events.*.bin"))
    if not files:
        return None
    e = np.concatenate([np.fromfile(x, np.float64).reshape(-1, 20) for x in files])
    cols = "t stage gid k j i count e0 de hyd_E dK_h lor qh dh mis res K0 Mc0 H0 src".split()
    d = {c: e[:, n] for n, c in enumerate(cols)}
    d["hyd"] = d["hyd_E"] - d["dK_h"]
    gid = d["gid"].astype(int)
    gi = loc[gid, 0] * nbx + (d["i"].astype(int) - NGHOST)
    nev = float(sum(d["count"][gid == g].max() for g in np.unique(gid)))
    terms = ["hyd", "lor", "dh", "mis", "src"]
    neg = np.stack([np.minimum(d[t], 0.0) for t in terms])
    share = neg.sum(axis=1) / neg.sum()
    worst = np.argmin(neg, axis=0)
    scale = sum(np.abs(d[t]) for t in ["de"] + terms)
    out = dict(n=int(len(e)), est=nev,
               share={t: float(share[n]) for n, t in enumerate(terms)},
               worst={t: float(np.mean(worst == n)) for n, t in enumerate(terms)},
               res=float(np.max(np.abs(d["res"]) / scale)),
               cols=dict(inner=int((gi == 0).sum()), outer=int((gi == nx - 1).sum()),
                         interior=int(((gi > 0) & (gi < nx - 1)).sum())))
    # events in time (logged records per bin of 0.5)
    tb = np.arange(0, np.ceil(d["t"].max() * 2) / 2 + 0.5, 0.5)
    for c, m in [("inner", gi == 0), ("outer", gi == nx - 1),
                 ("interior", (gi > 0) & (gi < nx - 1))]:
        out.setdefault("t_series", {})[c] = np.histogram(d["t"][m], bins=tb)[0].tolist()
    out["t_series"]["x"] = (0.5 * (tb[1:] + tb[:-1])).tolist()
    return out


def snapshot(rb, num, imgdir, nmin=1.0, bmax_dense=0.1):
    D = {r: LB.load(f"{rb}/{r}/{PID}.out2.{num:05d}.athdf") for r in RUNS}
    t = D["A"]["t"]
    nx = D["A"]["nH"].shape[2]
    s = dict(num=num, t=t, runs={})
    for r, d in D.items():
        b = d["beta"]
        e = dict()
        for lab, m in [("b1em2", b < 1e-2), ("b1em3", b < 1e-3),
                       ("dense", (d["nH"] > nmin) & (b < bmax_dense))]:
            i = np.nonzero(m)[2]
            e[lab] = dict(inner=int((i == 0).sum()), outer=int((i == nx - 1).sum()),
                          interior=int(((i > 0) & (i < nx - 1)).sum()))
        m = b < 1e-2
        e["b1em2_med"] = dict(nH=float(np.median(d["nH"][m])) if m.any() else None,
                              pok=float(np.median(d["pok"][m])) if m.any() else None,
                              T=float(np.median(d["T"][m])) if m.any() else None)
        e["Tmin"] = float(d["T"].min())
        e["pokmin"] = float(d["pok"].min())
        s["runs"][r] = e
    dp = np.abs(np.log10(D["B"]["pok"] / D["A"]["pok"]))
    s["dlogP_gt_0p3"] = dict(faces=float((dp[:, :, [0, nx - 1]] > 0.3).mean()),
                             interior=float((dp[:, :, 4:nx - 4] > 0.3).mean()))

    spec = {"nH": (r"$n_{\rm H}$ [cm$^{-3}$]", LogNorm(1e-4, 1e3), "Spectral_r"),
            "beta": (r"$\beta$", LogNorm(1e-4, 1e2), "RdBu"),
            "pok": (r"$P/k_B$ [K cm$^{-3}$]", LogNorm(1e-1, 1e6), "magma"),
            "T": (r"$T$ [K]", LogNorm(1e1, 1e8), "RdYlBu_r")}
    x, y, z = D["A"]["x"], D["A"]["y"], D["A"]["z"]
    dx = x[1] - x[0]
    # midplane
    kz = int(np.argmin(np.abs(z)))
    ext = [x[0] - dx / 2, x[-1] + dx / 2, y[0] - dx / 2, y[-1] + dx / 2]
    fig, ax = plt.subplots(3, 4, figsize=(15, 11.6), constrained_layout=True)
    for c, q in enumerate(["nH", "beta", "pok", "T"]):
        lab, norm, cmap = spec[q]
        for r, run in enumerate(RUNS):
            im = ax[r, c].imshow(D[run][q][kz], origin="lower", extent=ext, norm=norm, cmap=cmap)
            ax[r, c].set_title(f"{run}: {lab}", fontsize=11)
        fig.colorbar(im, ax=ax[:2, c], location="bottom", shrink=0.7)
        dl = np.log10(D["B"][q][kz] / D["A"][q][kz])
        im2 = ax[2, c].imshow(dl, origin="lower", extent=ext, cmap="PuOr_r",
                              norm=TwoSlopeNorm(0, -1, 1))
        ax[2, c].set_title(fr"$\log_{{10}}$(B / A): {lab.split(' [')[0]}", fontsize=11)
    fig.colorbar(im2, ax=ax[2, :], location="bottom", shrink=0.35)
    for a in ax.flat:
        a.set(xlabel="x [pc]", ylabel="y [pc]")
    fig.suptitle(f"t = {t:.2f}: midplane slice (z = {z[kz]:.0f} pc). A: flux off, B: flux on",
                 fontsize=12)
    fig.savefig(f"{imgdir}/mid_{num:05d}.png", dpi=72)
    plt.close(fig)
    # inner / central / outer y-z columns
    ext = [y[0] - dx / 2, y[-1] + dx / 2, z[0] - dx / 2, z[-1] + dx / 2]
    ic0 = nx // 2
    fig, ax = plt.subplots(1, 18, figsize=(26, 10.5), constrained_layout=True, sharey=True)
    n = 0
    for q in ["beta", "pok", "T"]:
        lab, norm, cmap = spec[q]
        for ic, side in [(0, "inner"), (ic0, f"x={x[ic0]:.0f}"), (nx - 1, "outer")]:
            for run in RUNS:
                im = ax[n].imshow(D[run][q][:, :, ic], origin="lower", extent=ext, norm=norm,
                                  cmap=cmap, aspect="auto")
                ax[n].set_title(f"{run} {side}\n{lab.split(' [')[0]}", fontsize=10)
                ax[n].set_xlabel("y [pc]")
                n += 1
        fig.colorbar(im, ax=ax[n - 6:n], location="bottom", shrink=0.8, label=lab)
    ax[0].set_ylabel("z [pc]")
    fig.suptitle(f"t = {t:.2f}: y-z slices at the inner shear-periodic boundary column (x = {x[0]:.0f} pc), "
                 f"the box centre (x = {x[ic0]:.0f} pc) and the outer boundary column "
                 f"(x = {x[-1]:.0f} pc). A: flux off, B: flux on", fontsize=12)
    fig.savefig(f"{imgdir}/yz_{num:05d}.png", dpi=72)
    plt.close(fig)
    return s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir")
    ap.add_argument("--runbase", default="/scratch/gpfs/changgoo/tigress_ncr/lgr4-8pc-ab")
    ap.add_argument("--html", action="store_true")
    ap.add_argument("--jobid", default="")
    ap.add_argument("--eyebrow", default="")
    ap.add_argument("--intro", default="")
    ap.add_argument("--shear-note", default="")
    a = ap.parse_args()
    rb = a.runbase
    img = os.path.join(a.outdir, "img")
    os.makedirs(img, exist_ok=True)
    old = {}
    if os.path.exists(f"{a.outdir}/ab.json"):
        old = {s["num"]: s for s in json.load(open(f"{a.outdir}/ab.json")).get("snaps", [])}

    H = {r: hst(f"{rb}/{r}/{PID}.hst") for r in RUNS}
    t1 = float(min(H[r]["time"][-1] for r in RUNS))
    res = dict(generated=datetime.datetime.now().strftime("%Y-%m-%d %H:%M"), t1=t1,
               t_myr=T_MYR, runs={}, series={},
               meta=dict(eyebrow=a.eyebrow, intro=a.intro, shear_note=a.shear_note))
    for r, h in H.items():
        m = h["time"] <= t1 + 1e-9
        e = dict(t_last=float(h["time"][-1]))
        for c in COUNTERS + ADDED:
            if c in h:
                e[c] = float(np.nansum(h[c][m]))
        for c in STATE:
            if c in h:
                e[c + "_end"] = float(h[c][m][-1])
        res["runs"][r] = e
        dt = 0.25
        edges = np.arange(0, t1 + 1e-9, dt)
        idx = np.digitize(h["time"][m], edges) - 1
        nb = len(edges) - 1
        sr = dict(x=[round(float(v + dt / 2), 3) for v in edges[:-1]])
        for c in SERIES:
            if c not in h:
                continue
            v = np.bincount(idx, weights=h[c][m], minlength=nb + 1)[:nb]
            sr[c] = [float("%.4g" % q) for q in v / (dt * T_MYR)]
        for c in ["mstar", "1-ME", "tot-E"]:
            if c not in h:
                continue
            v = np.bincount(idx, weights=h[c][m], minlength=nb + 1)[:nb]
            k = np.bincount(idx, minlength=nb + 1)[:nb]
            sr[c] = [float("%.5g" % q) if kk else None for q, kk in zip(v / np.maximum(k, 1), k)]
        res["series"][r] = sr

    lt = {r: loop_time(f"{rb}/{r}/{PID}.loop_time.txt", 48) for r in RUNS}
    c1 = min(lt[r][-1, 0] for r in RUNS) if all(len(lt[r]) for r in RUNS) else 0
    res["cost"] = {r: dict(s_per_cycle=float(lt[r][lt[r][:, 0] <= c1, 2].mean() / 48),
                           ti_per_cycle=float(lt[r][lt[r][:, 0] <= c1, 3].mean() / 48))
                   for r in RUNS}
    res["cost"]["cycles"] = int(c1)

    first = sorted(glob.glob(f"{rb}/A/{PID}.out2.*.athdf"))[0]
    with h5py.File(first, "r") as f:
        loc = f["LogicalLocations"][:]
        nbx = int(f.attrs["MeshBlockSize"][0])
        nx = int(f.attrs["RootGridSize"][0])
    res["events"] = {r: events(f"{rb}/{r}", loc, nbx, nx) for r in RUNS}
    ev = subprocess.run([sys.executable, EVENTS_PY, f"{rb}/A", f"{rb}/B", "--by-stage"],
                        capture_output=True, text=True)
    res["events_txt"] = ev.stdout + ev.stderr

    nums = sorted(set.intersection(*[
        {int(re.search(r"out2\.(\d+)\.athdf$", p).group(1))
         for p in glob.glob(f"{rb}/{r}/{PID}.out2.*.athdf")} for r in RUNS]))
    snaps = []
    for n in nums:
        done = all(os.path.exists(f"{img}/{k}_{n:05d}.png") for k in ["mid", "yz"])
        if n in old and done:
            snaps.append(old[n])
        else:
            print("snapshot", n, flush=True)
            snaps.append(snapshot(rb, n, img))
    res["snaps"] = snaps
    for r in RUNS:
        try:
            with open(f"{rb}/{r}/out.txt") as f:
                cyc = [l for l in f if l.startswith("cycle=")]
            res["runs"][r]["last_cycle"] = cyc[-1].strip() if cyc else ""
        except OSError:
            pass
    if a.jobid:
        sq = subprocess.run(["squeue", "-j", a.jobid, "-h", "-o", "%T %M %L"],
                            capture_output=True, text=True).stdout.strip()
        res["job"] = dict(id=a.jobid, squeue=sq)
    with open(f"{a.outdir}/ab.json", "w") as f:
        json.dump(res, f)
    if a.html:
        tpl = open(os.path.join(HERE, "ab_page.html")).read()
        with open(f"{a.outdir}/index.html", "w") as f:
            f.write(tpl.replace("__DATA__", json.dumps(res).replace("</", "<\\/")))
    print(json.dumps({k: res[k] for k in ["t1", "cost"]}, indent=1))


if __name__ == "__main__":
    main()
