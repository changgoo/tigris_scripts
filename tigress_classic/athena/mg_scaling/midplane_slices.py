#!/usr/bin/env python3
"""Midplane (z ~ 0) slices of rho and phi from uniform-mesh athdf files, for the report page.

usage: midplane_slices.py OUT.json KEY=RUNDIR [KEY=RUNDIR ...] [--file TIGRESS.acc1.00000.athdf]
                          [--phi-only] [--merge]

KEY names the entry in OUT.json (e.g. 16pc/fft). --phi-only skips rho; --merge adds to OUT.json.

Reads only the meshblocks that hold the plane, so it is light enough for a login node. The plane
is the one analyze_accuracy.py slices: the cell centre nearest z = 0 (the first of the two).
rho is stored as round(100 log10 rho) at full resolution, phi downsampled to <= 128 x 128.
"""
import argparse
import json
from pathlib import Path

import h5py
import numpy as np


def midplane(path):
    with h5py.File(path, "r") as f:
        at = f.attrs
        nx = [int(n) for n in at["RootGridSize"]]
        bs = [int(n) for n in at["MeshBlockSize"]]
        vnames = [v.decode() for v in at["VariableNames"]]
        dset = at["DatasetNames"][0].decode()
        lo, hi = (float(v) for v in at["RootGridX3"][:2])
        z = lo + (np.arange(nx[2]) + 0.5) * (hi - lo) / nx[2]
        k0 = int(np.argmin(np.abs(z)))
        kb, kk = divmod(k0, bs[2])
        loc = f["LogicalLocations"][()]
        blocks = np.flatnonzero(loc[:, 2] == kb)
        out = {"time": float(at["Time"]), "cycle": int(at["NumCycles"]), "z": float(z[k0]),
               "x1": [float(v) for v in at["RootGridX1"][:2]],
               "x2": [float(v) for v in at["RootGridX2"][:2]]}
        for name in ("rho", "phi"):
            data = f[dset][vnames.index(name), blocks, kk]  # (nblocks, by, bx)
            plane = np.empty((nx[1], nx[0]), dtype=np.float64)
            for b, d in zip(blocks, data):
                i, j = int(loc[b, 0]), int(loc[b, 1])
                plane[j * bs[1]:(j + 1) * bs[1], i * bs[0]:(i + 1) * bs[0]] = d
            out[name] = plane
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("runs", nargs="+", help="KEY=RUNDIR")
    ap.add_argument("--file", default="TIGRESS.acc1.00000.athdf")
    ap.add_argument("--phi-only", action="store_true")
    ap.add_argument("--merge", action="store_true")
    a = ap.parse_args()
    res = json.loads(a.out.read_text()) if a.merge and a.out.exists() else {}
    for item in a.runs:
        name, rundir = item.split("=", 1)
        s = midplane(Path(rundir) / a.file)
        st = max(1, s["phi"].shape[0] // 128)
        res[name] = {"time": s["time"], "cycle": s["cycle"], "z": s["z"], "x1": s["x1"],
                     "x2": s["x2"], "run": Path(rundir).name,
                     "phi": [[float(f"{v:.4g}") for v in row] for row in s["phi"][::st, ::st]]}
        if not a.phi_only:
            res[name]["log_rho_x100"] = np.rint(100 * np.log10(s["rho"])).astype(int).tolist()
        print(f"{name}: z={s['z']} rho {s['rho'].min():.3g}..{s['rho'].max():.3g} "
              f"phi {s['phi'].min():.4g}..{s['phi'].max():.4g}")
    a.out.write_text(json.dumps(res, separators=(",", ":")))
    print(f"wrote {a.out} ({a.out.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
