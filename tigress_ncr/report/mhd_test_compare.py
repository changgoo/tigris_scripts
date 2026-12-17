#!/usr/bin/env python
"""Early evolution of the December 2026 TIGRESS-NCR MHD test runs against the production run
mhd-ncr-8pc, from the same t = 0 initial conditions.

  rwb1  fbinary = 0.7 (runaways), beta0 = 1 (initial field 10x stronger in energy)
  mret  fgas = 0.9, r_return = 200 pc (sink mass return)

Both tests run the master + rayt-pp-transfer-updates build (ncr-test worktree, commit
3ddc269e9) with the revised input; the production run is the ncr-prod build (3171972e0).

Writes <outdir>/evolution.png (gas, SFR, outflow and magnetic energy) and <outdir>/speed.png
(wall seconds per cycle and Myr per day from loop_time), and data.json with the numbers the
page quotes. History rows from the first NaN on are dropped and the run is marked as crashed.
Run it with the pyathena env python:
  ~/.conda/envs/pyathena/bin/python mhd_test_compare.py [--outdir DIR] [--tmax T]
"""
import argparse
import json
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from crmhd_compare import (M_MSUN, T_MYR, header_names, later_wins, load_loop_time,  # noqa: E402
                           load_rows)

HERE = os.path.dirname(os.path.abspath(__file__))
NCR = "/scratch/gpfs/changgoo/tigress_ncr"
AREA = 1024.0 ** 2                         # pc^2
E_CODE = M_MSUN * 1.989e33 * 1e10          # code energy in erg (code mass x (km/s)^2)
# validated default categorical slots 1, 2, 3 (dataviz palette.md), fixed per run
RUNS = [
    ("mhd-ncr-8pc", "production (beta0 = 10, fbinary = 0, no mass return)", "#257de0"),
    ("mhd-ncr-8pc-rwb1", "rwb1: fbinary = 0.7, beta0 = 1", "#f47230"),
    ("mhd-ncr-8pc-mret", "mret: fgas = 0.9, r_return = 200 pc", "#00b894"),
]
COLS = ["time", "mass", "mstar10", "mass_loss_upper", "mass_loss_lower",
        "1-ME", "2-ME", "3-ME", "1-mom"]


def load(run):
    path = f"{NCR}/{run}/TIGRESS_NCR.hst"
    names = header_names(path)
    idx = [names.index(c) for c in COLS]
    d = np.array([r[idx] for r in load_rows(path) if len(r) >= len(names)])
    d = d[later_wins(d[:, 0])]
    bad = ~np.isfinite(d).all(axis=1)
    crash = None
    if bad.any():
        crash = d[np.argmax(bad), 0] * T_MYR
        d = d[:np.argmax(bad)]
    h = {c: d[:, k] for k, c in enumerate(COLS)}
    h["crash"] = crash
    return h


def binned(h, width, tmax):
    t = h["time"]
    cum = h["mass_loss_upper"] - h["mass_loss_lower"]
    eb = h["1-ME"] + h["2-ME"] + h["3-ME"]
    edges = np.arange(0.0, min(t[-1], tmax / T_MYR) + 1e-9, width)
    out = {k: [] for k in ("t", "sgas", "ssfr", "sout", "eb")}
    for a, b in zip(edges[:-1], edges[1:]):
        m = (t > a) & (t <= b + 1e-9)
        if m.sum() < 5 or t[m][-1] - t[m][0] < 0.8 * width:
            continue
        i = np.where(m)[0]
        out["t"].append(0.5 * (a + b) * T_MYR)
        out["sgas"].append(h["mass"][m].mean() * M_MSUN / AREA)
        out["ssfr"].append(h["mstar10"][m].mean() * M_MSUN / 1e7 / (AREA / 1e6))
        out["sout"].append((cum[i[-1]] - cum[i[0]]) / (t[i[-1]] - t[i[0]])
                           * M_MSUN / (T_MYR * 1e6) / (AREA / 1e6))
        out["eb"].append(eb[m].mean() * E_CODE / 1e51)
    return {k: np.array(v) for k, v in out.items()}


def speed(run, tmax):
    lt = load_loop_time(f"{NCR}/{run}/TIGRESS_NCR.loop_time.txt")
    t, n, spc = lt["time"], lt["ncycle"], lt["All"] / lt["Nblocks"]   # s per cycle
    dt = np.diff(t)
    dn = np.diff(n)
    ok = (dn > 0) & (dt > 0)
    tm = 0.5 * (t[1:] + t[:-1])[ok] * T_MYR
    s = spc[1:][ok]
    myr_day = dt[ok] * T_MYR / (dn[ok] * s) * 86400
    keep = tm <= tmax
    return tm[keep], s[keep], myr_day[keep]


def smooth(x, n):
    if len(x) < n:
        return x
    return np.convolve(x, np.ones(n) / n, mode="same")


QUANT = [
    ("sgas", r"$\Sigma_{\rm gas}$ [M$_\odot$ pc$^{-2}$]", "linear"),
    ("ssfr", r"$\Sigma_{\rm SFR}$ [M$_\odot$ kpc$^{-2}$ yr$^{-1}$]", "log"),
    ("sout", r"$\dot\Sigma_{\rm out}$ [M$_\odot$ kpc$^{-2}$ yr$^{-1}$]", "log"),
    ("eb", r"$E_B$ [$10^{51}$ erg]", "log"),
]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--outdir", default=os.path.join(HERE, "mhd_test_compare"))
    ap.add_argument("--tmax", type=float, default=None,
                    help="x-axis limit [Myr]; default 1.5x the longest test run, >= 20")
    ap.add_argument("--width", type=float, default=1.0, help="bin width [code time]")
    a = ap.parse_args()
    os.makedirs(a.outdir, exist_ok=True)
    hst = {r: load(r) for r, _, _ in RUNS}
    tend = {r: h["time"][-1] * T_MYR for r, h in hst.items()}
    tmax = a.tmax or max(20.0, 10 * np.ceil(1.5 * max(tend[r] for r, _, _ in RUNS[1:]) / 10))
    plt.rcParams.update({"font.size": 10, "axes.spines.top": False,
                         "axes.spines.right": False, "axes.edgecolor": "#888888",
                         "xtick.color": "#555555", "ytick.color": "#555555"})

    data = {"tmax": tmax, "runs": {}}
    fig, axes = plt.subplots(len(QUANT), 1, figsize=(10, 9.6), sharex=True,
                             layout="constrained")
    for run, label, c in RUNS:
        h = hst[run]
        s = binned(h, a.width, tmax)
        for ax, (key, ylabel, yscale) in zip(axes, QUANT):
            y = s[key]
            if yscale == "log":
                y = np.where(y > 0, y, np.nan)
            ax.plot(s["t"], y, color=c, lw=1.5, label=label)
            if h["crash"] is not None and len(s["t"]):
                ax.plot(s["t"][-1], y[-1], marker="X", ms=9, color=c,
                        mec="white", mew=1.0, ls="none")
        data["runs"][run] = {"label": label, "t_end": tend[run], "crash": h["crash"],
                             "t_bins": s["t"].tolist(),
                             **{k: s[k].tolist() for k, *_ in QUANT}}
    for ax, (key, ylabel, yscale) in zip(axes, QUANT):
        ax.set_yscale(yscale)
        ax.set_ylabel(ylabel)
        ax.grid(True, color="#e6e6e6", lw=0.6)
        ax.set_axisbelow(True)
    axes[0].legend(frameon=False, fontsize=8.5, loc="upper left", bbox_to_anchor=(1.01, 1))
    axes[-1].set_xlim(0, tmax)
    axes[-1].set_xlabel("t [Myr]")
    fig.suptitle("TIGRESS-NCR MHD 8 pc: test runs vs production, from the same t = 0 setup "
                 "(X = run crashed)", fontsize=11)
    fig.savefig(f"{a.outdir}/evolution.png", dpi=150)
    plt.close(fig)

    fig, axes = plt.subplots(2, 1, figsize=(10, 5.6), sharex=True, layout="constrained")
    for run, label, c in RUNS:
        tm, s, md = speed(run, tmax)
        axes[0].plot(tm, smooth(s, 5), color=c, lw=1.2, label=label)
        axes[1].plot(tm, smooth(md, 5), color=c, lw=1.2)
        # common window: from 2 Myr (after the start-up rows) to the end of the rwb1 run
        m = (tm > 2.0) & (tm <= tend["mhd-ncr-8pc-rwb1"])
        data["runs"][run].update({"s_per_cycle": float(np.median(s[m])) if m.any() else None,
                                  "myr_per_day": float(np.median(md[m])) if m.any() else None})
    axes[0].set_ylabel("wall s / cycle")
    axes[1].set_ylabel("Myr / day")
    for ax in axes:
        ax.grid(True, color="#e6e6e6", lw=0.6)
        ax.set_axisbelow(True)
        ax.set_ylim(bottom=0)
    axes[0].legend(frameon=False, fontsize=8.5, loc="upper left", bbox_to_anchor=(1.01, 1))
    axes[-1].set_xlim(0, tmax)
    axes[-1].set_xlabel("t [Myr]")
    fig.suptitle("Speed (100-cycle loop_time rows, 5-row running mean; all on 4 nodes, "
                 "384 meshblocks)", fontsize=11)
    fig.savefig(f"{a.outdir}/speed.png", dpi=150)
    plt.close(fig)

    with open(f"{a.outdir}/data.json", "w") as f:
        json.dump(data, f, indent=1)
    for run, d in data["runs"].items():
        print(f"{run:20s} t_end={d['t_end']:7.2f} crash={d['crash']} "
              f"s/cyc={d['s_per_cycle']} Myr/day={d['myr_per_day']}")


if __name__ == "__main__":
    main()
