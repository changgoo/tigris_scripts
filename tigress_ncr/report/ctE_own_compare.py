#!/usr/bin/env python
"""Three-way comparison at one full output of the v3 restart tests of the CT energy flux:

  v3     production (no flux)                         crmhd-ncr-8pc-v3
  owner  ct_energy_flux, ct_energy_shear = owner      crmhd-ncr-8pc-v3-ctE   (419126f4e)
  own_S  ct_energy_flux, ct_energy_shear = own        crmhd-ncr-8pc-v3-ctE2  (7353d01f0: S_h only)
  own    ct_energy_flux, ct_energy_shear = own        crmhd-ncr-8pc-v3-ctE3  (ef0e29868: S_h + work)

All restart from TIGRESS_NCR.00005.rst (t = 250). Writes OUTDIR/own_NNNNN.json and
OUTDIR/own_yz_NNNNN.png (inner/outer shear-boundary columns, beta and T, all runs).

Usage: ctE_own_compare.py NUM OUTDIR [--tag TAG] [--runs NAME=DIR ...]
  --runs replaces the run list (first is the reference; DIR relative to BASE);
  --tag names the outputs TAG_NNNNN.json / TAG_yz_NNNNN.png [default: own]
"""
import glob
import json
import os
import sys

import h5py
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import LogNorm

import crmhd_compare as C
import ctE_lowbeta as LB

BASE = "/scratch/gpfs/changgoo/tigress_ncr"
RUNS = [("v3", f"{BASE}/crmhd-ncr-8pc-v3"), ("owner", f"{BASE}/crmhd-ncr-8pc-v3-ctE"),
        ("own_S", f"{BASE}/crmhd-ncr-8pc-v3-ctE2"), ("own", f"{BASE}/crmhd-ncr-8pc-v3-ctE3")]
T0 = 250.0


def load_hst(path, ref):
    """The restarted files have no header. owner/v3 widths are handled by crmhd_compare;
    own (ct_energy_shear = own) has one more built-in column, dE-shear, before 2-KEp."""
    rows = C.load_rows(path)
    w = {len(r) for r in rows}
    base = list(ref)
    i = base.index(C.EXTRA_AFTER) + 1
    base = base[:i] + C.EXTRA + base[i:]
    if w == {len(base) + 1}:
        j = base.index("2-KEp")
        names = base[:j] + ["dE-shear"] + base[j:]
        d = np.array(rows)
        d = d[C.later_wins(d[:, 0])]
        return {n: d[:, k] for k, n in enumerate(names)}
    # tigris-master-based flux builds: the CR source-term fallback columns (as v3) and
    # dE-shear (ct_energy_shear_match) before 2-KEp
    j = base.index(C.CRSRC_BEFORE)
    base_cr = base[:j] + C.CRSRC + base[j:]
    if w == {len(base_cr) + 1}:
        j = base_cr.index("2-KEp")
        names = base_cr[:j] + ["dE-shear"] + base_cr[j:]
        d = np.array(rows)
        d = d[C.later_wins(d[:, 0])]
        return {n: d[:, k] for k, n in enumerate(names)}
    return C.load_hst(path, ref)


def events_cols(rundir, loc, nbx, nx, t1):
    files = glob.glob(f"{rundir}/ct_energy_events.*.bin")
    if not files:
        return dict(n=0, inner=0, outer=0, interior=0, est=0)
    e = np.concatenate([np.fromfile(x, np.float64).reshape(-1, 20) for x in files])
    e = e[e[:, 0] <= t1 + 1e-9]
    gid = e[:, 2].astype(int)
    gi = loc[gid, 0] * nbx + (e[:, 5].astype(int) - 4)
    est = float(sum(e[gid == g, 6].max() for g in np.unique(gid))) if len(e) else 0.0
    return dict(n=int(len(e)), est=est, inner=int((gi == 0).sum()), outer=int((gi == nx - 1).sum()),
                interior=int(((gi > 0) & (gi < nx - 1)).sum()),
                mis_max=float(np.abs(e[:, 14]).max()) if len(e) else 0.0)


def main(num, outdir, tag="own"):
    os.makedirs(outdir, exist_ok=True)
    ref = C.header_names(f"{BASE}/crmhd-ncr-8pc/TIGRESS_NCR.hst")
    D = {k: LB.load(f"{d}/TIGRESS_NCR.out2.{num:05d}.athdf") for k, d in RUNS}
    t = D[RUNS[0][0]]["t"]
    nx = D[RUNS[0][0]]["nH"].shape[2]
    with h5py.File(f"{RUNS[0][1]}/TIGRESS_NCR.out2.{num:05d}.athdf", "r") as f:
        loc = f["LogicalLocations"][:]
        nbx = int(f.attrs["MeshBlockSize"][0])
    out = dict(num=num, t=t, runs={})
    for k, d in RUNS:
        g = D[k]
        r = {}
        for lab, m in [("b1em2", g["beta"] < 1e-2), ("b1em3", g["beta"] < 1e-3),
                       ("dense", (g["nH"] > 1) & (g["beta"] < 0.1))]:
            i = np.nonzero(m)[2]
            r[lab] = dict(inner=int((i == 0).sum()), outer=int((i == nx - 1).sum()),
                          interior=int(((i > 0) & (i < nx - 1)).sum()))
        m = g["beta"] < 1e-2
        r["b1em2_med"] = dict(nH=float(np.median(g["nH"][m])), pok=float(np.median(g["pok"][m])),
                              T=float(np.median(g["T"][m])))
        h = load_hst(f"{d}/TIGRESS_NCR.hst", ref)
        mm = (h["time"] > T0) & (h["time"] <= t + 1e-6)
        for c in ["nbad_p", "nfofc", "nbad_ec", "de_floor", "dm_floor", "e_floor_eos", "dE-shear"]:
            if c in h:
                r[c] = float(np.nansum(h[c][mm]))
        r["dtotE"] = float(h["tot-E"][mm][-1] - h["tot-E"][mm][0])
        r["totE"] = float(h["tot-E"][mm][-1])
        r["hst_t"] = [float(h["time"][mm][0]), float(h["time"][mm][-1])]
        if glob.glob(f"{d}/ct_energy_events.*.bin"):
            r["events"] = events_cols(d, loc, nbx, nx, t)
        out["runs"][k] = r
    for k in [k for k, _ in RUNS[1:]]:
        dp = np.abs(np.log10(D[k]["pok"] / D[RUNS[0][0]]["pok"]))
        out["runs"][k]["dlogP_gt_0p3_vs_v3"] = dict(
            faces=float((dp[:, :, [0, nx - 1]] > 0.3).mean()),
            interior=float((dp[:, :, 8:nx - 8] > 0.3).mean()))

    y, z = D[RUNS[0][0]]["y"], D[RUNS[0][0]]["z"]
    dy = y[1] - y[0]
    ext = [y[0] - dy / 2, y[-1] + dy / 2, z[0] - dy / 2, z[-1] + dy / 2]
    spec = {"beta": (r"$\beta$", LogNorm(1e-4, 1e2), "RdBu"),
            "T": (r"$T$ [K]", LogNorm(1e1, 1e8), "RdYlBu_r")}
    nr = len(RUNS)
    fig, ax = plt.subplots(1, 4 * nr, figsize=(6.3 * nr, 11), constrained_layout=True, sharey=True)
    n = 0
    for q in ["beta", "T"]:
        lab, norm, cmap = spec[q]
        for ic, side in [(0, "inner"), (nx - 1, "outer")]:
            for k, _ in RUNS:
                im = ax[n].imshow(D[k][q][:, :, ic], origin="lower", extent=ext, norm=norm,
                                  cmap=cmap, aspect="auto")
                ax[n].set_title(f"{k}\n{side} {lab.split(' [')[0]}", fontsize=10)
                ax[n].set_xlabel("y [pc]")
                n += 1
        fig.colorbar(im, ax=ax[n - 2 * nr:n], location="bottom", shrink=0.7, label=lab)
    ax[0].set_ylabel("z [pc]")
    fig.suptitle(f"t = {t:.2f}: shear-periodic x boundary columns (inner x = -508 pc, outer "
                 f"x = +508 pc). " + ", ".join(k for k, _ in RUNS), fontsize=12)
    fig.savefig(f"{outdir}/{tag}_yz_{num:05d}.png", dpi=72)
    plt.close(fig)
    with open(f"{outdir}/{tag}_{num:05d}.json", "w") as f:
        json.dump(out, f, indent=1)
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("num", type=int)
    ap.add_argument("outdir")
    ap.add_argument("--tag", default="own")
    ap.add_argument("--runs", nargs="+")
    a = ap.parse_args()
    if a.runs:
        RUNS[:] = [(r.split("=", 1)[0], f"{BASE}/{r.split('=', 1)[1]}") for r in a.runs]
    main(a.num, a.outdir, a.tag)
