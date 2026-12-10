#!/usr/bin/env python
"""Disk evolution of the December 2026 TIGRESS-NCR production runs against the
TIGRESS-classic R8 runs: gas surface density, SFR surface density and outflow rate per area.

The classic runs (same 1024 x 1024 pc box, solar-neighbourhood R8 model) are in
/projects/EOSTRIKE/TIGRESSPP-CR/DiverseEnv: the originals (remap shear, from t = 0) and the
mortar-shear reruns from their t = 250 restart files. Both codes use the same units (code mass
m_H pc^3, code time pc / (km/s)), so the history columns convert alike.

  Sigma_gas = mass / area                      [Msun / pc^2]
  Sigma_SFR = mstar10 / 10 Myr / area          [Msun / kpc^2 / yr] (stars younger than 10 Myr)
  Sigma_out = d(mass_loss_upper - mass_loss_lower)/dt / area   [Msun / kpc^2 / yr]
              (net mass through the top and bottom boundaries)

Writes one figure per quantity to <outdir>/{sigma_gas,sigma_sfr,outflow}.png (and .svg).
Run it with the pyathena env python:
  ~/.conda/envs/pyathena/bin/python ncr_classic_compare.py [--outdir DIR] [--tmax 500]
"""
import argparse
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from crmhd_compare import M_MSUN, T_MYR, header_names, load_rows, later_wins  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
NCR = "/scratch/gpfs/changgoo/tigress_ncr"
CLS = "/projects/EOSTRIKE/TIGRESSPP-CR/DiverseEnv"
AREA = 1024.0 ** 2            # pc^2, both codes
# validated default categorical slots 1, 2, 3, 7 (dataviz palette.md), fixed per entity
C_NCR, C_ORIG, C_MORTAR, C_NCR16 = "#257de0", "#f47230", "#00b894", "#6a4ce2"

# (label, history file, header file if the history has none, color, line style, z_bc [pc])
RUNS = {
    "MHD": [
        ("NCR 8 pc", f"{NCR}/mhd-ncr-8pc/TIGRESS_NCR.hst", None, C_NCR, "-", 3072),
        ("classic 8 pc, original (remap)", f"{CLS}/R8_8pc_mhd/TIGRESS.hst", None,
         C_ORIG, "-", 6144),
        ("classic 8 pc, mortar rerun", f"{CLS}/R8-mhd-8pc-mortarprod-t250/TIGRESS.hst", None,
         C_MORTAR, "-", 6144),
    ],
    "CRMHD": [
        ("NCR 8 pc (from 16 pc t = 150)", f"{NCR}/crmhd-ncr-8pc-t150/TIGRESS_NCR.hst",
         f"{NCR}/crmhd-ncr-16pc/TIGRESS_NCR.hst", C_NCR, "-", 6144),
        ("NCR 16 pc", f"{NCR}/crmhd-ncr-16pc/TIGRESS_NCR.hst", None, C_NCR16, "--", 6144),
        ("classic 8 pc, original (remap)", f"{CLS}/R8_8pc_crmhd/TIGRESS.hst", None,
         C_ORIG, "-", 6144),
        ("classic 8 pc, mortar rerun", f"{CLS}/R8-crmhd-8pc-mortarprod-t250/TIGRESS.hst", None,
         C_MORTAR, "-", 6144),
    ],
}
COLS = ["time", "mass", "mstar10", "mass_loss_upper", "mass_loss_lower"]


def load(path, hdr=None):
    names = header_names(path) or (hdr and header_names(hdr))
    idx = [names.index(c) for c in COLS]
    n = len(names)
    d = np.array([r[idx] for r in load_rows(path) if len(r) >= n])
    d = d[later_wins(d[:, 0])]
    return {c: d[:, k] for k, c in enumerate(COLS)}


def binned(h, width):
    """bin averages over code-time bins of the given width: t [Myr], Sgas, Ssfr, Sout"""
    t = h["time"]
    cum = h["mass_loss_upper"] - h["mass_loss_lower"]
    edges = np.arange(np.floor(t[0] / width) * width, t[-1] + 1e-9, width)
    out = {k: [] for k in ("t", "sgas", "ssfr", "sout")}
    for a, b in zip(edges[:-1], edges[1:]):
        m = (t > a) & (t <= b + 1e-9)
        if m.sum() < 5 or t[m][-1] - t[m][0] < 0.8 * width:
            continue          # partial bin at a run's start or end
        i = np.where(m)[0]
        out["t"].append(0.5 * (a + b) * T_MYR)
        out["sgas"].append(h["mass"][m].mean() * M_MSUN / AREA)
        out["ssfr"].append(h["mstar10"][m].mean() * M_MSUN / 1e7 / (AREA / 1e6))
        out["sout"].append((cum[i[-1]] - cum[i[0]]) / (t[i[-1]] - t[i[0]])
                           * M_MSUN / (T_MYR * 1e6) / (AREA / 1e6))
    return {k: np.array(v) for k, v in out.items()}


QUANT = {
    "sigma_gas": ("sgas", r"$\Sigma_{\rm gas}$ [M$_\odot$ pc$^{-2}$]", "linear", 1.0,
                  "Gas surface density"),
    "sigma_sfr": ("ssfr", r"$\Sigma_{\rm SFR}$ [M$_\odot$ kpc$^{-2}$ yr$^{-1}$]", "log", 1.0,
                  "SFR surface density (stars younger than 10 Myr)"),
    "outflow": ("sout", r"$\dot\Sigma_{\rm out}$ [M$_\odot$ kpc$^{-2}$ yr$^{-1}$]", "log", 5.0,
                "Net outflow rate per area (top + bottom boundaries)"),
}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--outdir", default=os.path.join(HERE, "ncr_classic_compare"))
    ap.add_argument("--tmax", type=float, default=500.0, help="x-axis limit [Myr]")
    a = ap.parse_args()
    os.makedirs(a.outdir, exist_ok=True)
    hst = {p: [load(f, hdr) for _, f, hdr, *_ in runs] for p, runs in RUNS.items()}
    plt.rcParams.update({"font.size": 10, "axes.spines.top": False,
                         "axes.spines.right": False, "axes.edgecolor": "#888888",
                         "xtick.color": "#555555", "ytick.color": "#555555"})
    # means over a window all runs of a physics cover: t >= 100 Myr up to the shortest run
    tend = {p: min(h["time"][-1] for h in hs) * T_MYR for p, hs in hst.items()}
    summary = {}
    for name, (key, ylabel, yscale, width, title) in QUANT.items():
        fig, axes = plt.subplots(2, 1, figsize=(10, 6.4), sharex=True, layout="constrained")
        for ax, (phys, runs) in zip(axes, RUNS.items()):
            for (label, _, _, c, ls, zbc), h in zip(runs, hst[phys]):
                s = binned(h, width)
                y = s[key]
                if yscale == "log":
                    y = np.where(y > 0, y, np.nan)   # bins of net inflow are left out
                if name == "outflow":
                    label += f" (|z| = {zbc / 1e3:g} kpc)"
                ax.plot(s["t"], y, color=c, ls=ls, lw=1.5, label=label)
                m = (s["t"] >= 100) & (s["t"] <= tend[phys])
                summary.setdefault(name, {}).setdefault(phys, {})[label] = (
                    s["t"][-1], np.mean(s[key][m]) if m.any() else np.nan)
            ax.set_yscale(yscale)
            ax.set_ylabel(ylabel)
            ax.grid(True, color="#e6e6e6", lw=0.6)
            ax.set_axisbelow(True)
            ax.text(0.01, 0.97, phys, transform=ax.transAxes, va="top", fontweight="bold")
            ax.legend(frameon=False, fontsize=8.5, loc="upper left", bbox_to_anchor=(1.01, 1))
        axes[-1].set_xlim(0, a.tmax)
        axes[-1].set_xlabel("t [Myr]")
        fig.suptitle(f"{title}: TIGRESS-NCR vs TIGRESS-classic R8", fontsize=11)
        for ext in ("png", "svg"):
            fig.savefig(f"{a.outdir}/{name}.{ext}", dpi=150)
        plt.close(fig)
    for name, d in summary.items():
        print(f"== {name}  (last bin t [Myr]; mean over 100 Myr < t < end of the shortest run)")
        for phys, rows in d.items():
            print(f"  {phys}: mean over t = 100-{tend[phys]:.0f} Myr")
            for label, (tl, mean) in rows.items():
                print(f"    {label:58s} t_last={tl:7.1f}  mean={mean:.4g}")


if __name__ == "__main__":
    main()
