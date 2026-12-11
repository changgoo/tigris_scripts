#!/usr/bin/env python3
"""Accuracy of the multigrid potential against BlockFFT, from the rho/phi dumps of mg_scaling.pbs.

For each resolution, the FFT and MG runs of one job and repeat are paired, and each dump the
two have in common (TIGRESS.acc1.00000.athdf: end of the first cycle; TIGRESS.acc.NNNNN.athdf:
every 50 cycles) is compared over the active cells:

  phi   dphi = phi_mg - phi_fft. Its mean (a gauge offset; none is expected, as both solve
        with the same open vertical boundaries) is reported and removed; the rest is
        normalised by the rms of phi_fft about its mean and by the range of phi_fft.
  g     g = -grad phi (centred differences, cells next to the mesh faces left out): |dg| over
        rms |g|, the mass-weighted sum(rho |dg|) / sum(rho |g|), and the same per z plane.
  g_z   the horizontally averaged vertical acceleration <g_z>(z) of both runs (the term that
        sets the vertical equilibrium) and its difference.
  rho   the density difference of the two runs, which grows with time as their states drift
        apart: the phi difference at later dumps holds this drift as well as the solver error.

    analyze_accuracy.py RUNBASE JOBID [--out accuracy.json]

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
        out = {
            "time": float(attrs["Time"]),
            "cycle": int(attrs["NumCycles"]),
            "x1f": f["x1f"][0],
            "x2f": f["x2f"][0],
            "x3f": f["x3f"][0],
        }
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
    r["g_p99_pointwise_rel"] = float(np.percentile(dg / np.maximum(gmag, 1e-30 + 1e-6 * gmag.max()), 99))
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
    r["rho_max_rel_diff"] = float(np.abs((rm - rf) / rf).max())
    # midplane slice of dphi (downsampled to <= 128 x 128) for a figure
    k0 = int(np.argmin(np.abs(fft["z"])))
    s = d[k0]
    step = max(1, s.shape[0] // 128)
    r["slice_dphi_mid"] = (s[::step, ::step] / np.sqrt((pf_dev**2).mean())).astype(np.float32).tolist()
    r["slice_phi_mid"] = (pf_dev[k0, ::step, ::step] / np.sqrt((pf_dev**2).mean())).astype(np.float32).tolist()
    return r


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("runbase")
    ap.add_argument("jobid")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    results = []
    for fft_dir in sorted(glob.glob(os.path.join(args.runbase, f"*-fft-{args.jobid}.r*"))):
        m = re.match(r"(.+)-fft-(\d+)\.r(\d+)$", os.path.basename(fft_dir))
        res, _, rep = m.groups()
        mg_dir = fft_dir.replace("-fft-", "-mg-")
        if not os.path.isdir(mg_dir):
            continue
        for f in sorted(glob.glob(os.path.join(fft_dir, "TIGRESS.acc*.athdf"))):
            g = os.path.join(mg_dir, os.path.basename(f))
            if not os.path.exists(g):
                continue
            a, b = read_athdf(f), read_athdf(g)
            r = compare(a, b)
            r.update(res=res, rep=int(rep), file=os.path.basename(f),
                     dx=a["dx"][0], ncells=int(a["phi"].size))
            print(f"{res} r{rep} {r['file']} cycle {r['cycle']}: phi rms {r['phi_rms_err']:.2e} "
                  f"max/range {r['phi_max_err_over_range']:.2e} offset/range "
                  f"{r['phi_offset_over_range']:.2e} | g rms {r['g_rms_err']:.2e} mass-w "
                  f"{r['g_massweighted_err']:.2e} max {r['g_max_err_over_max']:.2e} | "
                  f"rho drift rms {r['rho_rms_rel_diff']:.2e}", flush=True)
            results.append(r)
            del a, b
    out = args.out or os.path.join(args.runbase, f"accuracy-{args.jobid}.json")
    with open(out, "w") as fh:
        json.dump(results, fh)
    print("wrote", out)


if __name__ == "__main__":
    main()
