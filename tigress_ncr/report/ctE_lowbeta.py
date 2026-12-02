#!/usr/bin/env python
"""Compare the dense, low-beta gas of the ct_energy_flux run (crmhd-ncr-8pc-v3-ctE) with v3
in one full prim output (TIGRESS_NCR.out2.NNNNN.athdf of both runs, same time).

Writes, into OUTDIR:
  lowbeta_NNNNN.json   statistics (cell counts, percentiles, floors) for the progress page
  lowbeta_hist_NNNNN.png  nH-beta occupancy of both runs, and PDFs of P/k and T in the mask
  lowbeta_slice_NNNNN.png x-y slices at the height with the most dense low-beta cells:
                       nH, beta, P/k, T for v3 and ctE, and log10(ctE/v3) of P/k and T

Usage: ctE_lowbeta.py NUM OUTDIR [--nmin 10] [--betamax 0.1]
"""
import argparse
import glob
import json
import os

import h5py
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import LogNorm, TwoSlopeNorm

BASE = "/scratch/gpfs/changgoo/tigress_ncr"
RUNS = [("v3", f"{BASE}/crmhd-ncr-8pc-v3"), ("ctE", f"{BASE}/crmhd-ncr-8pc-v3-ctE")]
MUH = 1.4271                      # mean mass per H (units.cpp SetDensityConversion)
MH, KB = 1.6738234e-24, 1.380649e-16
POK = MH * 1e10 / KB              # code pressure (m_H cm^-3 (km/s)^2) -> P/k_B [K cm^-3]
PFLOOR = 1e-8                     # <hydro>/pfloor (code)
GAMMA = 5.0 / 3.0


def load(path):
    with h5py.File(path, "r") as f:
        names = [n.decode() for n in f.attrs["VariableNames"]]
        loc = f["LogicalLocations"][:]
        nb = f.attrs["MeshBlockSize"]
        rs = f.attrs["RootGridSize"]
        t = float(f.attrs["Time"])
        x1 = np.sort(np.unique(f["x1v"][:]))
        x2 = np.sort(np.unique(f["x2v"][:]))
        x3 = np.sort(np.unique(f["x3v"][:]))

        def glob3(arr):
            out = np.empty((rs[2], rs[1], rs[0]), np.float32)
            for b in range(arr.shape[0]):
                i, j, k = loc[b] * nb
                out[k:k + nb[2], j:j + nb[1], i:i + nb[0]] = arr[b]
            return out

        P = f["prim"]
        g = {n: glob3(P[names.index(n)]) for n in ["rho", "press", "rH2", "rEL"]}
        B = f["B"]
        b2 = sum(glob3(B[i]).astype(np.float64) ** 2 for i in range(3))
    d = dict(t=t, x=x1, y=x2, z=x3)
    rho, p = g["rho"].astype(np.float64), g["press"].astype(np.float64)
    d["nH"] = rho / MUH
    d["pok"] = p * POK
    d["T"] = p / rho * MUH * POK / (1.1 + g["rEL"] - g["rH2"])
    d["beta"] = 2 * p / np.maximum(b2, 1e-300)
    d["pmin"] = p <= 1.0001 * PFLOOR
    return d


def pct(a, q=(5, 25, 50, 75, 95)):
    return [float("%.4g" % v) for v in np.percentile(a, q)] if a.size else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("num", type=int)
    ap.add_argument("outdir")
    ap.add_argument("--nmin", type=float, default=10.0, help="dense: nH > nmin [cm^-3]")
    ap.add_argument("--betamax", type=float, default=0.1, help="low beta: beta < betamax")
    a = ap.parse_args()
    os.makedirs(a.outdir, exist_ok=True)
    D = {k: load(f"{d}/TIGRESS_NCR.out2.{a.num:05d}.athdf") for k, d in RUNS}
    t = D["v3"]["t"]
    assert abs(D["ctE"]["t"] - t) < 1e-6, (D["ctE"]["t"], t)

    stats = dict(num=a.num, t=t, nmin=a.nmin, betamax=a.betamax, runs={})
    for k, d in D.items():
        dense = d["nH"] > a.nmin
        low = d["beta"] < a.betamax
        m = dense & low
        s = dict(ncell=int(d["nH"].size), dense=int(dense.sum()), lowbeta=int(low.sum()),
                 dense_lowbeta=int(m.sum()), pfloor_cells=int(d["pmin"].sum()),
                 pfloor_in_mask=int((d["pmin"] & m).sum()),
                 beta_lt_1em2=int((d["beta"] < 1e-2).sum()),
                 beta_lt_1em3=int((d["beta"] < 1e-3).sum()),
                 T_lt_100_in_mask=int((m & (d["T"] < 100)).sum()),
                 T_lt_10_in_mask=int((m & (d["T"] < 10)).sum()),
                 pok_pct=pct(d["pok"][m]), T_pct=pct(d["T"][m]),
                 nH_pct=pct(d["nH"][m]), beta_pct=pct(d["beta"][m]),
                 mass_frac_in_mask=float(d["nH"][m].sum() / d["nH"].sum()))
        stats["runs"][k] = s
    # cell-by-cell agreement in the union of both masks
    mu = ((D["v3"]["nH"] > a.nmin) & (D["v3"]["beta"] < a.betamax)) | \
         ((D["ctE"]["nH"] > a.nmin) & (D["ctE"]["beta"] < a.betamax))
    for q in ["pok", "T", "nH", "beta"]:
        r = np.log10(D["ctE"][q][mu] / D["v3"][q][mu])
        stats[f"dlog_{q}"] = dict(median=float(np.median(r)), mean=float(np.mean(r)),
                                  p05=float(np.percentile(r, 5)), p95=float(np.percentile(r, 95)),
                                  frac_gt_0p3=float(np.mean(np.abs(r) > 0.3)))
    stats["union_cells"] = int(mu.sum())
    # where the masked cells sit: the shear-periodic x faces (i = 0 inner, nx1-1 outer)
    nx = D["v3"]["nH"].shape[2]
    for k, d in D.items():
        i = np.nonzero((d["nH"] > a.nmin) & (d["beta"] < a.betamax))[2]
        stats["runs"][k]["cols"] = dict(inner=int((i == 0).sum()), outer=int((i == nx - 1).sum()),
                                        interior=int(((i > 0) & (i < nx - 1)).sum()))
    dp = np.abs(np.log10(D["ctE"]["pok"] / D["v3"]["pok"]))
    stats["dlogP_gt_0p3"] = dict(faces=float((dp[:, :, [0, nx - 1]] > 0.3).mean()),
                                 interior=float((dp[:, :, 8:nx - 8] > 0.3).mean()))
    # the budget event log of the ctE run, by x column
    ev = sorted(glob.glob(f"{RUNS[1][1]}/ct_energy_events.*.bin"))
    if ev:
        with h5py.File(f"{RUNS[1][1]}/TIGRESS_NCR.out2.{a.num:05d}.athdf", "r") as f:
            loc = f["LogicalLocations"][:]
            nbx = int(f.attrs["MeshBlockSize"][0])
        e = np.concatenate([np.fromfile(x, np.float64).reshape(-1, 20) for x in ev])
        gi = loc[e[:, 2].astype(int), 0] * nbx + (e[:, 5].astype(int) - 4)   # nghost = 4
        stats["events_cols"] = dict(n=int(len(e)), inner=int((gi == 0).sum()),
                                    outer=int((gi == nx - 1).sum()),
                                    interior=int(((gi > 0) & (gi < nx - 1)).sum()))

    # ---- figure 1: occupancy and PDFs
    fig, ax = plt.subplots(1, 4, figsize=(17, 3.9), constrained_layout=True)
    nb = np.logspace(-6, 4, 81); bb = np.logspace(-6, 4, 81)
    for i, (k, d) in enumerate(D.items()):
        h, _, _ = np.histogram2d(d["nH"].ravel(), d["beta"].ravel(), bins=[nb, bb])
        im = ax[i].pcolormesh(nb, bb, h.T, norm=LogNorm(1, 1e5), cmap="viridis")
        ax[i].set(xscale="log", yscale="log", xlabel=r"$n_{\rm H}$ [cm$^{-3}$]",
                  ylabel=r"$\beta$", title=f"{k}: cells, t = {d['t']:.2f}")
        ax[i].axvline(a.nmin, c="w", lw=0.8, ls="--"); ax[i].axhline(a.betamax, c="w", lw=0.8, ls="--")
    fig.colorbar(im, ax=ax[1], label="cells")
    cols = {"v3": "#2a78d6", "ctE": "#eb6834"}
    for q, axx, lab, rng in [("pok", ax[2], r"$P/k_B$ [K cm$^{-3}$]", (1e-3, 1e7)),
                             ("T", ax[3], r"$T$ [K]", (1, 1e7))]:
        bins = np.logspace(np.log10(rng[0]), np.log10(rng[1]), 61)
        for k, d in D.items():
            m = (d["nH"] > a.nmin) & (d["beta"] < a.betamax)
            axx.hist(np.clip(d[q][m], *rng), bins=bins, histtype="step", lw=2, color=cols[k],
                     label=f"{k} ({m.sum():,} cells)")
        axx.set(xscale="log", yscale="log", xlabel=lab, ylabel="cells",
                title=fr"$n_{{\rm H}}>{a.nmin:g}$, $\beta<{a.betamax:g}$")
        axx.legend(fontsize=8, frameon=False)
    fig.savefig(f"{a.outdir}/lowbeta_hist_{a.num:05d}.png", dpi=110)
    plt.close(fig)

    # ---- figure 2: x-y slices at the z with the most dense low-beta cells (both runs)
    m3 = (D["v3"]["nH"] > a.nmin) & (D["v3"]["beta"] < a.betamax)
    kz = int(np.argmax(m3.sum(axis=(1, 2)) + mu.sum(axis=(1, 2))))
    stats["slice_z"] = float(D["v3"]["z"][kz])
    stats["slice_cells"] = int(mu[kz].sum())
    x, y = D["v3"]["x"], D["v3"]["y"]
    ext = [x[0] - 4, x[-1] + 4, y[0] - 4, y[-1] + 4]
    spec = [("nH", r"$n_{\rm H}$", LogNorm(1e-3, 1e3), "Spectral_r"),
            ("beta", r"$\beta$", LogNorm(1e-4, 1e2), "RdBu"),
            ("pok", r"$P/k_B$", LogNorm(1e-1, 1e5), "magma"),
            ("T", r"$T$", LogNorm(1e1, 1e8), "RdYlBu_r")]
    fig, ax = plt.subplots(3, 4, figsize=(16, 12.6), constrained_layout=True)
    for r, k in enumerate(["v3", "ctE"]):
        for c, (q, lab, norm, cmap) in enumerate(spec):
            im = ax[r, c].imshow(D[k][q][kz], origin="lower", extent=ext, norm=norm, cmap=cmap)
            ax[r, c].contour(x, y, mu[kz].astype(float), levels=[0.5], colors="k", linewidths=0.5)
            ax[r, c].set_title(f"{k}: {lab}", fontsize=11)
            if r == 1:
                fig.colorbar(im, ax=ax[:2, c], shrink=0.6, location="bottom")
    for c, q in enumerate(["nH", "beta", "pok", "T"]):
        dl = np.log10(D["ctE"][q][kz] / D["v3"][q][kz])
        im = ax[2, c].imshow(dl, origin="lower", extent=ext, cmap="PuOr_r",
                             norm=TwoSlopeNorm(0, -1, 1))
        ax[2, c].contour(x, y, mu[kz].astype(float), levels=[0.5], colors="k", linewidths=0.5)
        ax[2, c].set_title(fr"$\log_{{10}}$(ctE / v3): {dict((s[0], s[1]) for s in spec)[q]}",
                           fontsize=11)
    fig.colorbar(im, ax=ax[2, :], shrink=0.4, location="bottom")
    for axx in ax.flat:
        axx.set(xlabel="x [pc]", ylabel="y [pc]")
    fig.suptitle(f"t = {t:.2f}, x-y slice at z = {stats['slice_z']:.0f} pc; black contour: "
                 fr"$n_{{\rm H}}>{a.nmin:g}$ and $\beta<{a.betamax:g}$ in either run", fontsize=12)
    fig.savefig(f"{a.outdir}/lowbeta_slice_{a.num:05d}.png", dpi=80)
    plt.close(fig)

    # ---- figure 3: y-z maps of the two shear-boundary columns (inner i = 0, outer i = nx-1)
    z = D["v3"]["z"]
    ext = [y[0] - 4, y[-1] + 4, z[0] - 4, z[-1] + 4]
    fig, ax = plt.subplots(1, 8, figsize=(16, 11.5), constrained_layout=True, sharey=True)
    panels = [(q, k, ic) for q in ["beta", "T"] for ic in [0, nx - 1] for k in ["v3", "ctE"]]
    for axx, (q, k, ic) in zip(ax, panels):
        lab, norm, cmap = {s[0]: s[1:] for s in spec}[q]
        im = axx.imshow(D[k][q][:, :, ic], origin="lower", extent=ext, norm=norm, cmap=cmap,
                        aspect="auto")
        axx.set_title(f"{k}, {'inner' if ic == 0 else 'outer'}\n{lab}", fontsize=10)
        axx.set_xlabel("y [pc]")
        if axx is ax[3] or axx is ax[7]:
            fig.colorbar(im, ax=ax[:4] if q == "beta" else ax[4:], location="bottom", shrink=0.6)
    ax[0].set_ylabel("z [pc]")
    fig.suptitle(f"t = {t:.2f}: the shear-periodic x boundary columns (inner x = {x[0]:.0f} pc, "
                 f"outer x = {x[-1]:.0f} pc)", fontsize=12)
    fig.savefig(f"{a.outdir}/lowbeta_xfaces_{a.num:05d}.png", dpi=80)
    plt.close(fig)

    with open(f"{a.outdir}/lowbeta_{a.num:05d}.json", "w") as f:
        json.dump(stats, f, indent=1)
    print(json.dumps(stats, indent=1))


if __name__ == "__main__":
    main()
