#!/usr/bin/env python3
"""Compare a coarsened restart (refine-restart --coarsen) with its source.

For each file: volume integrals of every conserved variable (hydro, CR, passive scalars) over
the active cells, the particle count and total particle mass, and for the coarse file the
largest |div B| * dx / |B| over the active cells. The integrals must agree to round-off.

    verify_coarsen.py SOURCE.rst COARSE.rst [COARSE2.rst ...]
"""

import sys

import numpy as np
from tigris_tools.refine_restart import layout
from tigris_tools.refine_restart.convert import _parse_payload, infer_schema
from tigris_tools.refine_restart.reader import RestartReader

G = layout.NGHOST


def integrals(path):
    with RestartReader(path) as reader:
        index = reader.index
        schema = infer_schema(reader)
        ms = index.header.mesh_size
        dv = (ms.x1len / ms.nx1) * (ms.x2len / ms.nx2) * (ms.x3len / ms.nx3)
        bs = schema.block_size
        act = (slice(G, G + bs[2]), slice(G, G + bs[1]), slice(G, G + bs[0]))
        sums = {}
        npar, mpar, divmax = 0, 0.0, 0.0
        for block in index.blocks:
            p = _parse_payload(reader.read_block_bytes(block), schema)
            for key in ("hydro", "cr", "scalars"):
                if p[key] is not None:
                    s = p[key][(Ellipsis, *act)].sum(axis=(-3, -2, -1)) * dv
                    sums[key] = sums.get(key, 0) + s
            if p["particles"] is not None:
                npar += p["particles"][0]
                mpar += p["particles"][3][0].sum()
            if p["bx1"] is not None:
                b1 = p["bx1"][act[0], act[1], G : G + bs[0] + 1]
                b2 = p["bx2"][act[0], G : G + bs[1] + 1, act[2]]
                b3 = p["bx3"][G : G + bs[2] + 1, act[1], act[2]]
                div = np.diff(b1, axis=2) + np.diff(b2, axis=1) + np.diff(b3, axis=0)
                bmag = np.abs(b1).max() + np.abs(b2).max() + np.abs(b3).max()
                if bmag > 0:
                    divmax = max(divmax, np.abs(div).max() / bmag)
        return index.header, sums, npar, mpar, divmax


def main(paths):
    ref = None
    ok = True
    for path in paths:
        header, sums, npar, mpar, divmax = integrals(path)
        ms = header.mesh_size
        print(f"{path}\n  mesh {ms.nx1}x{ms.nx2}x{ms.nx3}, {header.nbtotal} blocks, "
              f"t = {header.time:.6f}, particles {npar} (mass {mpar:.6e}), "
              f"max |div B| dx/|B| = {divmax:.2e}")
        for key, s in sums.items():
            print(f"  {key:8s} " + " ".join(f"{v: .10e}" for v in np.ravel(s)))
        if ref is None:
            ref = (sums, npar, mpar)
            continue
        for key, s in sums.items():
            r = np.ravel(ref[0][key])
            err = np.abs(np.ravel(s) - r) / np.maximum(np.abs(r), 1e-300)
            # momenta can be ~0 in total: compare with the largest |integral| of the group
            err = np.minimum(err, np.abs(np.ravel(s) - r) / np.abs(r).max())
            print(f"  {key:8s} max rel. difference {err.max():.2e}")
            ok &= bool(err.max() < 1e-10)
        ok &= npar == ref[1] and abs(mpar - ref[2]) <= 1e-12 * abs(ref[2])
        ok &= divmax < 1e-10
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
