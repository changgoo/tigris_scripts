#!/usr/bin/env python
"""Space-time (t, z) diagrams of the horizontally averaged warm+cold mass flux, outflow and
inflow, for the report models that set "spacetime" (R8-gfix, R16-gfix): every run of the model
side by side, the new runs filling in as they go.

The figure is TIGRESS-CR's plotting_scripts.plot_massflux_tz (~/TIGRESS-CR/python): warm+cold
is CNM+UNM+WNM, the flux is mom3 of the zprof (an area sum) over the box area; the top row is
the outflow (vz > 0 above the midplane, vz < 0 below), the bottom row the inflow. Its input,
LoadSimTIGRESSPP objects with zp_ph, is built here from a per-run cache of only the columns it
reads, so the zprof files (12 per code time unit) are parsed once:

  CACHE/spacetime/<model>_<run>.npz    nums, time, z, mom3[time, vz_dir (+1, -1), z] (wc sum)
  CACHE/spacetime/<model>.webp         the figure; <model>.sig is what it was drawn from

  python spacetime.py R8-gfix [--nproc 8] [--out DIR]     # one model by hand
"""
import glob, hashlib, json, os, sys
from multiprocessing import Pool

import numpy as np

TCR = os.path.expanduser("~/TIGRESS-CR/python")
WC = ("CNM", "UNM", "WNM")
VERSION = "1"            # bump to redraw every figure after changing the plot


def _header(fname):
    with open(fname) as fp:
        h = fp.readline()
    t = float(h[h.find("time"):h.find("cycle")].split("=")[-1])
    ph = h[h.find("phase"):h.find("vz_dir")].split("=")[-1].strip()
    vz = int(h[h.find("vz_dir"):h.find("variable")].split("=")[-1])
    return t, ph, vz


def _read_num(args):
    """(num, time, z, mom3[2, nz]) summed over the warm+cold phases, or (num, None, why)"""
    import pandas as pd
    basedir, num = args
    try:
        files = glob.glob(f"{basedir}/TIGRESS.{num:05d}.phase?.?vz.zprof")
        out, times, z = np.zeros(2), set(), None
        got = set()
        for f in files:
            t, ph, vz = _header(f)
            if ph not in WC:
                continue
            df = pd.read_csv(f, skiprows=1, usecols=["x3v", "mom3"])
            if z is None:
                z = df["x3v"].values
                out = np.zeros((2, z.size))
            elif df.shape[0] != z.size:
                return num, None, f"{os.path.basename(f)}: {df.shape[0]} rows, not {z.size}"
            out[0 if vz > 0 else 1] += df["mom3"].values
            times.add(t)
            got.add((ph, vz))
        if len(got) != 2 * len(WC) or len(times) != 1:
            return num, None, f"{len(got)} of {2 * len(WC)} warm+cold files, times {sorted(times)}"
        return num, times.pop(), z, out
    except Exception as e:  # a file being written: try again next time
        return num, None, repr(e)


def reduce_run(basedir, cachefile, nproc=4, done=False):
    """the cached reduction of run basedir, extended by the zprof snapshots it has gained.
    Unless done (the run is finished), the newest snapshot is left for next time: it may be
    being written."""
    have = dict(np.load(cachefile)) if os.path.exists(cachefile) else None
    nums = sorted({int(os.path.basename(f).split(".")[1])
                   for f in glob.glob(f"{basedir}/TIGRESS.*.phase1.pvz.zprof")})
    if nums and not done:
        nums = nums[:-1]
    old = set(have["nums"].tolist()) if have is not None else set()
    new = [n for n in nums if n not in old]
    if not new:
        return have
    print(f"spacetime: reading {len(new)} zprof snapshots of {os.path.basename(basedir)}")
    rows = []
    with Pool(nproc) as pool:
        for r in pool.imap_unordered(_read_num, [(basedir, n) for n in new], chunksize=4):
            if r[1] is None:
                print(f"  {r[0]:05d} skipped: {r[2]}")
            else:
                rows.append(r)
    if not rows:
        return have
    rows.sort(key=lambda r: r[0])
    z = rows[0][2]
    if any(r[2].size != z.size for r in rows) or (have is not None and have["z"].size != z.size):
        raise RuntimeError(f"{basedir}: zprof grid changed")
    add = dict(nums=np.array([r[0] for r in rows]), time=np.array([r[1] for r in rows]),
               mom3=np.array([r[3] for r in rows]))
    if have is not None:
        add = {k: np.concatenate([have[k], add[k]]) for k in add}
        order = np.argsort(add["nums"])
        add = {k: v[order] for k, v in add.items()}
    add["z"] = z
    tmp = cachefile + ".tmp.npz"
    np.savez(tmp, **add)
    os.replace(tmp, cachefile)
    return add


def _sim(basedir, red):
    """a LoadSimTIGRESSPP of basedir (units, domain) with zp_ph from the reduction red"""
    import xarray as xr
    if TCR not in sys.path:
        sys.path.insert(0, TCR)
    from load_sim_tigresspp import LoadSimTIGRESSPP
    s = LoadSimTIGRESSPP(basedir, verbose=False)
    mom3 = xr.DataArray(red["mom3"][:, :, None, :], dims=("time", "vz_dir", "phase", "z"),
                        coords=dict(time=red["time"], vz_dir=[1, -1], phase=["wc"], z=red["z"]))
    s.zp_ph = xr.Dataset(dict(mom3=mom3))
    return s


def make(m, M, run_dir, cache, nproc=4, done=lambda k: True):
    """reduce every run of model m (MODELS entry M), draw the figure if anything changed.
    run_dir(v): a run's directory; done(k): whether run k has finished.
    Returns {"file": "spacetime/<m>.webp", "sig", "t": {run: last time}} or None."""
    os.makedirs(f"{cache}/spacetime", exist_ok=True)
    reds, dirs = {}, {}
    for k, v in M["runs"].items():
        d = run_dir(v)
        if not os.path.isdir(d):
            continue
        r = reduce_run(d, f"{cache}/spacetime/{m}_{k}.npz", nproc, done(k))
        if r is not None and len(r["nums"]):
            reds[k], dirs[k] = r, d
    if not reds:
        return None
    sig = hashlib.sha1((VERSION + json.dumps(
        {k: [int(r["nums"][-1]), len(r["nums"])] for k, r in reds.items()}, sort_keys=True)
    ).encode()).hexdigest()[:10]
    fig_file, sig_file = f"{cache}/spacetime/{m}.webp", f"{cache}/spacetime/{m}.sig"
    if not (os.path.exists(fig_file) and os.path.exists(sig_file)
            and open(sig_file).read().strip() == sig):
        draw(m, M, {k: _sim(dirs[k], r) for k, r in reds.items()}, fig_file)
        open(sig_file, "w").write(sig)
    return {"file": f"spacetime/{m}.webp", "sig": sig,
            "t": {k: round(float(r["time"][-1]), 1) for k, r in reds.items()}}


def draw(m, M, sims, fname):
    """plot_massflux_tz of the runs in MODELS order, over the model's time range, as WebP"""
    import io
    import matplotlib
    matplotlib.use("Agg")
    if TCR not in sys.path:
        sys.path.insert(0, TCR)
    import plotting_scripts as ps
    import matplotlib.pyplot as plt
    from PIL import Image
    color = {"crmhd": "#2a78d6", "mhd": "#d2621e"}
    order = [k for k in M["runs"] if k in sims]
    names, colors = {}, {}
    for k in order:
        lab, phys, kind = M["runs"][k][:3]
        names[k] = ("CRMHD" if phys == "crmhd" else "MHD") + "\n" + (
            "DM gravity fixed" if kind == "mortar" else "mortar rerun, no DM")
        colors[k] = color[phys]
    ps.setup(os.path.dirname(fname), names, colors)
    s0 = sims[order[0]]
    fig = ps.plot_massflux_tz({m: {k: sims[k] for k in order}}, m, tmin=M["t0"] * s0.u.Myr,
                              tmax=M["tlim"] * s0.u.Myr, savefig=False)
    fig.set_size_inches(3.2 * len(order), 5.6)
    axes = np.array(fig.axes[:2 * len(order)]).reshape(2, len(order))
    Myr, tmax = s0.u.Myr, M["tlim"] * s0.u.Myr
    for k, col in zip(order, axes.T):
        tl = float(sims[k].zp_ph.time[-1]) * Myr
        if tl < tmax - 1:       # still running: grey, so white keeps meaning no wc flux
            for ax in col:
                ax.axvspan(tl, tmax, color="0.82", lw=0, zorder=3)
            col[0].text(0.5 * (tl + tmax), 0, f"running\n{tl:.0f} Myr", ha="center",
                        va="center", fontsize="small", color="0.35", zorder=4)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150)
    plt.close(fig)
    buf.seek(0)
    Image.open(buf).convert("RGB").save(fname + ".tmp", "WEBP", quality=85, method=6)
    os.replace(fname + ".tmp", fname)


if __name__ == "__main__":
    import argparse, shutil
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import make_report as mr
    ap = argparse.ArgumentParser()
    ap.add_argument("model")
    ap.add_argument("--nproc", type=int, default=4)
    ap.add_argument("--out", default=None, help="copy the figure here as <model>.webp")
    a = ap.parse_args()
    info = make(a.model, mr.MODELS[a.model], mr.run_dir, mr.CACHE, a.nproc)
    print(info)
    if info and a.out:
        os.makedirs(a.out, exist_ok=True)
        shutil.copy2(f"{mr.CACHE}/{info['file']}", f"{a.out}/{a.model}.webp")
