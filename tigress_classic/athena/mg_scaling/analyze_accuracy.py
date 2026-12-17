#!/usr/bin/env python3
"""Accuracy of the multigrid potential against BlockFFT, from the rho/phi dumps of mg_scaling.pbs.

For each resolution and repeat of one job, the runs are compared in pairs (reference, test):
(fft, mg), (fft, mgconv) and (mgconv, mg). fft-mgconv is the difference of the two discrete
operators (and boundary treatments) at convergence, mgconv-mg the iteration error of the
fixed V-cycle count. Each dump the two have in common (TIGRESS.acc1.00000.athdf: end of the
first cycle; TIGRESS.acc.NNNNN.athdf: every 50 cycles) is compared over the active cells:

  phi   dphi = phi_mg - phi_fft. Its mean (a gauge offset; none is expected, as both solve
        with the same open vertical boundaries) is reported and removed; the rest is
        normalised by the rms of phi_fft about its mean and by the range of phi_fft.
  g     g = -grad phi (centred differences, cells next to the mesh faces left out): |dg| over
        rms |g|, the mass-weighted sum(rho |dg|) / sum(rho |g|), and the same per z plane.
  g_z   the horizontally averaged vertical acceleration <g_z>(z) of both runs (the term that
        sets the vertical equilibrium) and its difference.
  rho   the density difference of the two runs, which grows with time as their states drift
        apart: the phi difference at later dumps holds this drift as well as the solver error.
        Reported as the rms, the number of cells off by more than 1e-3 and 1e-2, and the
        place of the largest difference. Sink particles that formed in only one run (from the
        TIGRESS.par<pid>.csv files) are listed: a different potential can flip a formation.
  bins  the g error and its share of sum(rho |dg|) in density quantile bins.
  hist  cell-by-cell distributions: 2D histogram of log10 |g| (reference vs test) and 1D
        histograms of log10 |dg|/|g| and of log10 |g_test|/|g_ref|, each by volume (cell
        counts) and by mass.

    analyze_accuracy.py RUNBASE JOBID [--out accuracy.json] [--reps 1 ...]
                        [--files acc1] [--pairs fft:mg ...]

--reps, --files (a substring of the dump name) and --pairs restrict the comparisons.

Writes a JSON file of scalars and z profiles for the report.
"""

import argparse
import glob
import json
import os
import re

import h5py
import numpy as np


def read_athdf(path, names=("rho", "phi")):
    """A uniform-mesh athdf file as {name: array (nz, ny, nx)} plus metadata."""
    with h5py.File(path, "r") as f:
        attrs = f.attrs
        dsets = [d.decode() if isinstance(d, bytes) else d for d in attrs["DatasetNames"]]
        nvars = list(attrs["NumVariables"])
        vnames = [v.decode() if isinstance(v, bytes) else v for v in attrs["VariableNames"]]
        nx = tuple(int(n) for n in attrs["RootGridSize"])
        bs = tuple(int(n) for n in attrs["MeshBlockSize"])
        loc = f["LogicalLocations"][()]
        out = {"time": float(attrs["Time"]), "cycle": int(attrs["NumCycles"])}
        # global uniform face coordinates (the x?f datasets are per meshblock)
        for a, key in enumerate(("x1f", "x2f", "x3f")):
            lo, hi = (float(v) for v in attrs[f"RootGridX{a + 1}"][:2])
            out[key] = np.linspace(lo, hi, nx[a] + 1)
        vstart = 0
        for dname, nv in zip(dsets, nvars):
            for iv in range(nv):
                name = vnames[vstart + iv]
                if name not in names:
                    continue
                data = f[dname][iv]  # (nblocks, bz, by, bx)
                full = np.empty((nx[2], nx[1], nx[0]), dtype=np.float32)
                for b in range(data.shape[0]):
                    i, j, k = (int(v) for v in loc[b])
                    full[k * bs[2]:(k + 1) * bs[2], j * bs[1]:(j + 1) * bs[1],
                         i * bs[0]:(i + 1) * bs[0]] = data[b]
                out[name] = full
            vstart += nv
    # cell widths (uniform)
    out["dx"] = tuple(float(np.diff(out[k][:2])[0]) for k in ("x1f", "x2f", "x3f"))
    out["z"] = 0.5 * (out["x3f"][1:] + out["x3f"][:-1])
    return out


def grad(phi, dx):
    """-grad phi with centred differences, on the cells one away from every mesh face."""
    p = phi.astype(np.float64)
    gx = -(p[1:-1, 1:-1, 2:] - p[1:-1, 1:-1, :-2]) / (2 * dx[0])
    gy = -(p[1:-1, 2:, 1:-1] - p[1:-1, :-2, 1:-1]) / (2 * dx[1])
    gz = -(p[2:, 1:-1, 1:-1] - p[:-2, 1:-1, 1:-1]) / (2 * dx[2])
    return gx, gy, gz


def compare(fft, mg):
    r = {"time_fft": fft["time"], "time_mg": mg["time"], "cycle": fft["cycle"]}
    pf = fft["phi"].astype(np.float64)
    pm = mg["phi"].astype(np.float64)
    d = pm - pf
    offset = d.mean()
    d -= offset
    pf_dev = pf - pf.mean()
    prange = pf.max() - pf.min()
    r["phi_offset_over_range"] = offset / prange
    r["phi_rms_err"] = float(np.sqrt((d**2).mean()) / np.sqrt((pf_dev**2).mean()))
    r["phi_max_err_over_range"] = float(np.abs(d).max() / prange)
    del pm

    gf = grad(fft["phi"], fft["dx"])
    gm = grad(mg["phi"], fft["dx"])
    gmag2 = sum(c**2 for c in gf)
    dg2 = sum((a - b) ** 2 for a, b in zip(gm, gf))
    gmag, dg = np.sqrt(gmag2), np.sqrt(dg2)
    rho = fft["rho"][1:-1, 1:-1, 1:-1].astype(np.float64)
    r["g_rms_err"] = float(np.sqrt(dg2.mean() / gmag2.mean()))
    r["g_max_err_over_max"] = float(dg.max() / gmag.max())
    r["g_massweighted_err"] = float((rho * dg).sum() / (rho * gmag).sum())
    gfloor = 1e-30 + 1e-6 * gmag.max()
    r["g_p99_pointwise_rel"] = float(np.percentile(dg / np.maximum(gmag, gfloor), 99))
    # z profiles (interior planes)
    z = fft["z"][1:-1]
    r["z"] = z.tolist()
    r["prof_g_rms_err"] = (np.sqrt(dg2.mean(axis=(1, 2)) / gmag2.mean(axis=(1, 2)))).tolist()
    r["prof_phi_rms_err"] = (np.sqrt((d[1:-1] ** 2).mean(axis=(1, 2)))
                             / np.sqrt((pf_dev**2).mean())).tolist()
    r["prof_gz_fft"] = gf[2].mean(axis=(1, 2)).tolist()
    r["prof_gz_mg"] = gm[2].mean(axis=(1, 2)).tolist()
    r["prof_rho"] = rho.mean(axis=(1, 2)).tolist()
    # density drift between the two runs
    rf = fft["rho"].astype(np.float64)
    rm = mg["rho"].astype(np.float64)
    r["rho_rms_rel_diff"] = float(np.sqrt(((rm - rf) ** 2).mean() / (rf**2).mean()))
    drel = np.abs((rm - rf) / rf)
    r["rho_max_rel_diff"] = float(drel.max())
    r["rho_ncells_diff_1e-3"] = int((drel > 1e-3).sum())
    r["rho_ncells_diff_1e-2"] = int((drel > 1e-2).sum())
    kk, jj, ii = np.unravel_index(np.argmax(np.abs(rm - rf)), rf.shape)
    r["rho_maxdiff_at"] = {
        "z": float(fft["z"][kk]),
        "y": float(0.5 * (fft["x2f"][jj] + fft["x2f"][jj + 1])),
        "x": float(0.5 * (fft["x1f"][ii] + fft["x1f"][ii + 1])),
        "rho_ref": float(rf[kk, jj, ii]),
        "rho_test": float(rm[kk, jj, ii]),
    }
    del rf, rm, drel
    # g error by density quantile
    q = [0, 0.5, 0.9, 0.99, 0.999, 0.9999, 1]
    edges = np.quantile(rho, q)
    num = (rho * dg).sum()
    bins = []
    for n, (lo, hi) in enumerate(zip(edges[:-1], edges[1:])):
        m = (rho >= lo) & (rho <= hi)
        bins.append({"q": [q[n], q[n + 1]], "rho": [float(lo), float(hi)], "n": int(m.sum()),
                     "median_rel": float(np.median(dg[m] / np.maximum(gmag[m], 1e-300))),
                     "share_err": float((rho[m] * dg[m]).sum() / num),
                     "share_mass": float(rho[m].sum() / rho.sum())})
    r["bins"] = bins
    zc = np.abs(fft["z"][1:-1])
    for lab, m in (("mid", zc < 300), ("disk", (zc >= 300) & (zc < 3000)), ("halo", zc >= 3000)):
        r[f"g_rms_err_{lab}"] = float(np.sqrt(dg2[m].mean() / gmag2[m].mean()))
    # midplane slice of dphi (downsampled to <= 128 x 128) for a figure
    k0 = int(np.argmin(np.abs(fft["z"])))
    s = d[k0]
    step = max(1, s.shape[0] // 128)
    prms = np.sqrt((pf_dev**2).mean())
    r["slice_dphi_mid"] = (s[::step, ::step] / prms).astype(np.float32).tolist()
    r["slice_phi_mid"] = (pf_dev[k0, ::step, ::step] / prms).astype(np.float32).tolist()
    r["hist"] = histograms(gmag, np.sqrt(sum(c**2 for c in gm)), dg, rho)
    return r


def histograms(gref, gtest, dg, rho, nb=160):
    """Cell-by-cell distributions of |g| (test against reference) and of the error."""
    tiny = 1e-300
    lr, lt = np.log10(np.maximum(gref, tiny)).ravel(), np.log10(np.maximum(gtest, tiny)).ravel()
    w = rho.ravel()
    lo = float(np.floor(np.percentile(lr, 0.01) * 4) / 4)
    hi = float(np.ceil(lr.max() * 4) / 4)
    edges = np.linspace(lo, hi, nb + 1)
    ratio = lt - lr
    lr, lt = np.clip(lr, lo, hi), np.clip(lt, lo, hi)  # out-of-range cells go to the end bins
    h_vol = np.histogram2d(lr, lt, bins=[edges, edges])[0]
    h_mass = np.histogram2d(lr, lt, bins=[edges, edges], weights=w)[0]
    rel_edges = np.linspace(-9, 1, 101)
    rel = np.log10(np.maximum(dg.ravel(), tiny) / np.maximum(gref.ravel(), tiny))
    ratio_edges = np.linspace(-0.5, 0.5, 101)
    out = {"edges": edges.tolist(), "g2d_vol": h_vol.astype(np.int64).tolist(),
           "g2d_mass": [[float(f"{v:.4g}") for v in row] for row in h_mass / w.sum()],
           "rel_edges": rel_edges.tolist(), "ratio_edges": ratio_edges.tolist()}
    for name, x, e in (("rel", rel, rel_edges), ("ratio", ratio, ratio_edges)):
        xc = np.clip(x, e[0], e[-1])  # out-of-range values go to the end bins
        out[f"{name}_vol"] = (np.histogram(xc, bins=e)[0] / x.size).tolist()
        out[f"{name}_mass"] = (np.histogram(xc, bins=e, weights=w)[0] / w.sum()).tolist()
    out["ncells"] = int(lr.size)
    return out


def sink_ids(rundir):
    return {int(re.search(r"par(\d+)\.csv$", f).group(1))
            for f in glob.glob(os.path.join(rundir, "TIGRESS.par*.csv"))}


PAIRS = (("fft", "mg"), ("fft", "mgconv"), ("mgconv", "mg"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("runbase")
    ap.add_argument("jobid")
    ap.add_argument("--out", default=None)
    ap.add_argument("--reps", nargs="+", type=int, default=None)
    ap.add_argument("--files", default=None, help="substring of the dump file name")
    ap.add_argument("--pairs", nargs="+", default=None, help="ref:test, e.g. fft:mg")
    args = ap.parse_args()
    pairs = [tuple(p.split(":")) for p in args.pairs] if args.pairs else PAIRS
    results = []
    runs = {}
    # jobid may list several jobs (a,b,c): a run of a later job replaces the same run of an
    # earlier one (reruns of failed runs)
    for job in args.jobid.split(","):
        for d in glob.glob(os.path.join(args.runbase, f"*-{job}.r*")):
            m = re.match(r"(.+)-(fft|afft|mg|mgconv)-(\d+)\.r(\d+)$", os.path.basename(d))
            if m and os.path.exists(os.path.join(d, "TIGRESS.acc1.00000.athdf")):
                runs[(m.group(1), m.group(2), int(m.group(4)))] = d
    for (res, ref, rep), ref_dir in sorted(runs.items()):
        if args.reps and rep not in args.reps:
            continue
        for pref, ptest in pairs:
            if ref != pref or (res, ptest, rep) not in runs:
                continue
            test_dir = runs[(res, ptest, rep)]
            only_ref = sorted(sink_ids(ref_dir) - sink_ids(test_dir))
            only_test = sorted(sink_ids(test_dir) - sink_ids(ref_dir))
            for f in sorted(glob.glob(os.path.join(ref_dir, "TIGRESS.acc*.athdf"))):
                g = os.path.join(test_dir, os.path.basename(f))
                if args.files and args.files not in os.path.basename(f):
                    continue
                if not os.path.exists(g):
                    continue
                a, b = read_athdf(f), read_athdf(g)
                r = compare(a, b)
                r.update(res=res, rep=rep, ref=pref, test=ptest, file=os.path.basename(f),
                         dx=a["dx"][0], ncells=int(a["phi"].size),
                         sinks_only_ref=only_ref, sinks_only_test=only_test)
                print(f"{res} r{rep} {ptest} vs {pref} {r['file']} cycle {r['cycle']}: "
                      f"phi rms {r['phi_rms_err']:.2e} "
                      f"max/range {r['phi_max_err_over_range']:.2e} offset/range "
                      f"{r['phi_offset_over_range']:.2e} | g rms {r['g_rms_err']:.2e} mass-w "
                      f"{r['g_massweighted_err']:.2e} max {r['g_max_err_over_max']:.2e} | "
                      f"rho cells >1e-3: {r['rho_ncells_diff_1e-3']} | sinks only in "
                      f"{pref}: {only_ref}, only in {ptest}: {only_test}", flush=True)
                results.append(r)
                del a, b
    out = args.out or os.path.join(args.runbase, f"accuracy-{args.jobid}.json")
    with open(out, "w") as fh:
        json.dump(results, fh)
    print("wrote", out)


if __name__ == "__main__":
    main()
