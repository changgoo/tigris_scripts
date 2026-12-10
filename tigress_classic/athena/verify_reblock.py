#!/usr/bin/env python
"""Check that a re-blocked restart (tigris_tools refine-restart --refine 1) holds exactly the
data of its source: every output MeshBlock must be a bitwise copy of its region of the source
MeshBlock (hydro, face fields, CR, scalars, ghost cells included), and the particles of each
source block must be split over its children without loss or change.

    python verify_reblock.py <source.rst> <reblocked.rst>
"""
import sys

import numpy as np

from tigris_tools.refine_restart import layout
from tigris_tools.refine_restart.convert import _parse_payload, infer_schema
from tigris_tools.refine_restart.reader import RestartReader


def main(src_path, dst_path):
    with RestartReader(src_path) as src, RestartReader(dst_path) as dst:
        s_schema, d_schema = infer_schema(src), infer_schema(dst)
        sh, dh = src.index.header, dst.index.header
        assert (sh.time, sh.dt, sh.ncycle) == (dh.time, dh.dt, dh.ncycle), "time/dt/ncycle"
        sms, dms = sh.mesh_size, dh.mesh_size
        assert (sms.nx1, sms.nx2, sms.nx3) == (dms.nx1, dms.nx2, dms.nx3), "mesh changed"
        sb, db = s_schema.block_size, d_schema.block_size
        chunks = tuple(s // d for s, d in zip(sb, db))
        assert all(c * d == s for c, d, s in zip(chunks, db, sb)), "block sizes"
        assert dh.nbtotal == sh.nbtotal * chunks[0] * chunks[1] * chunks[2], "block count"
        by_loc = {b.loc: b for b in dst.index.blocks}
        assert len(by_loc) == dh.nbtotal, "duplicate output locations"
        g = layout.NGHOST
        n = [d + 2 * g for d in db]   # x1, x2, x3 lengths with ghosts
        npar_src = npar_dst = 0
        seen = 0
        for ib, block in enumerate(src.index.blocks):
            p = _parse_payload(src.read_block_bytes(block), s_schema)
            par_children = []
            for cz in range(chunks[2]):
                for cy in range(chunks[1]):
                    for cx in range(chunks[0]):
                        loc = layout.LogicalLocation(
                            block.loc.lx1 * chunks[0] + cx,
                            block.loc.lx2 * chunks[1] + cy,
                            block.loc.lx3 * chunks[2] + cz,
                            dh.root_level,
                        )
                        c = _parse_payload(dst.read_block_bytes(by_loc[loc]), d_schema)
                        i, j, k = cx * db[0], cy * db[1], cz * db[2]
                        cell = (slice(k, k + n[2]), slice(j, j + n[1]), slice(i, i + n[0]))
                        for key in ("hydro", "cr", "scalars"):
                            if p[key] is not None:
                                assert np.array_equal(
                                    c[key], p[key][(Ellipsis,) + cell]
                                ), f"{key} differs at {loc}"
                        if p["bx1"] is not None:
                            f1 = (cell[0], cell[1], slice(i, i + n[0] + 1))
                            f2 = (cell[0], slice(j, j + n[1] + 1), cell[2])
                            f3 = (slice(k, k + n[2] + 1), cell[1], cell[2])
                            for key, sl in (("bx1", f1), ("bx2", f2), ("bx3", f3)):
                                assert np.array_equal(c[key], p[key][sl]), f"{key} at {loc}"
                        if c["particles"] is not None:
                            par_children.append(c["particles"])
                        seen += 1
            if p["particles"] is not None:
                npar, _, ints, reals = p["particles"]
                cints = np.concatenate([q[2] for q in par_children], axis=1)
                creals = np.concatenate([q[3] for q in par_children], axis=1)
                assert creals.shape[1] == npar, f"particle count at {block.loc}"
                o1 = np.lexsort(np.vstack([reals, ints]))
                o2 = np.lexsort(np.vstack([creals, cints]))
                assert np.array_equal(reals[:, o1], creals[:, o2]), f"particles at {block.loc}"
                assert np.array_equal(ints[:, o1], cints[:, o2]), f"particle ints {block.loc}"
                npar_src += npar
                npar_dst += creals.shape[1]
            if (ib + 1) % 128 == 0:
                print(f"verified {ib + 1}/{len(src.index.blocks)} source blocks", flush=True)
        assert seen == dh.nbtotal, "not every output block was compared"
        print(
            f"OK: {sh.nbtotal} blocks {sb} -> {dh.nbtotal} blocks {db}, t = {dh.time}, "
            f"all cell, face, CR and scalar data identical; particles {npar_src} -> {npar_dst}"
        )


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
