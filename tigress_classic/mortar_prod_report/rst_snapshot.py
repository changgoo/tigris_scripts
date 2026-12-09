"""Read the slice planes of a TIGRESS++ restart file with the interface of slices.Snapshot.

For original runs that wrote no prim dumps (R16 CRMHD: restart files every 5 code units only).
The fields are rebuilt per meshblock by tigris_tools.restart_slices (conserved -> density,
pressure, cell-centred B; CR E_c and F_c as stored; sigma_parallel from the restart's CR
parameters, the same DefaultOpacity path as the code). Only the meshblocks crossed by the planes
slices.Snapshot.panels asks for are read: z = 0 (two planes) and x = inner face, two centre
columns, outer face within |z| < zcrop.
"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path.home() / "tigris_tools" / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lgr4_mortar_progress"))
import slices  # noqa: E402
from tigris_tools.refine_restart.convert import _parse_payload  # noqa: E402
from tigris_tools.refine_restart.layout import NGHOST as NG  # noqa: E402
from tigris_tools.restart_slices.cr import CRReconstructor  # noqa: E402
from tigris_tools.restart_slices.extract import RestartSource, _reconstruct_block  # noqa: E402

TABLES = Path.home() / "tigris" / "inputs" / "tables"   # tigress_coolftn.txt for sigma_parallel
# slices.Snapshot variable names -> tigris_tools reconstructed field names
NAMES = {"rho": "density", "press": "pressure", "Bcc1": "cell_centered_B1",
         "Bcc2": "cell_centered_B2", "Bcc3": "cell_centered_B3", "0-Ec": "0-Ec",
         "0-Fc1": "0-Fc1", "0-Fc2": "0-Fc2", "0-Fc3": "0-Fc3", "0-Sigma_diff1": "0-Sigma_diff1"}


class RstSnapshot:
    field = slices.Snapshot.field      # same derived fields and panels as the prim dumps
    panels = slices.Snapshot.panels

    def __init__(self, fname, zcrop):
        self._src = RestartSource(fname)
        self._src.__enter__()
        idx, sch = self._src.index, self._src.schema
        mesh = idx.header.mesh_size
        self.time = float(idx.header.time)
        self.bs = np.array(sch.block_size)
        self.nroot = np.array([mesh.nx1, mesh.nx2, mesh.nx3])
        self.xmin = np.array([mesh.x1min, mesh.x2min, mesh.x3min])
        self.xmax = np.array([mesh.x1max, mesh.x2max, mesh.x3max])
        self.dx = (self.xmax - self.xmin) / self.nroot
        self.zcrop = zcrop
        self._blocks = {(b.loc.lx1, b.loc.lx2, b.loc.lx3): b for b in idx.blocks}
        self._cr = CRReconstructor(idx.params, TABLES) if sch.cr_enabled else None
        self._planes = None

    def close(self):
        self._src.__exit__(None, None, None)

    def _load(self):
        nx, ny, nz = (int(v) for v in self.nroot)
        bx, by, bz = (int(v) for v in self.bs)
        kz = int(round(self.zcrop / self.dx[2]))
        self._crop = lo2, hi2 = nz // 2 - kz, nz // 2 + kz
        zs, xs = {nz // 2 - 1, nz // 2}, {0, nx // 2 - 1, nx // 2, nx - 1}
        need = {(lx, ly, g // bz) for g in zs for lx in range(nx // bx) for ly in range(ny // by)}
        need |= {(g // bx, ly, lz) for g in xs for ly in range(ny // by)
                 for lz in range(lo2 // bz, (hi2 - 1) // bz + 1)}
        planes = {("z", g): {n: np.zeros((ny, nx), np.float32) for n in NAMES} for g in zs}
        planes.update({("x", g): {n: np.zeros((hi2 - lo2, ny), np.float32) for n in NAMES} for g in xs})
        idx, sch = self._src.index, self._src.schema
        spacing = tuple(float(v) for v in self.dx)
        for loc in sorted(need, key=lambda l: self._blocks[l].file_offset):
            payload = _parse_payload(self._src.read_block_bytes(self._blocks[loc]), sch)
            # arrays [k, j, i] with NG ghost cells on every side
            f = _reconstruct_block(payload, idx, sch, self._cr, spacing)
            lx, ly, lz = loc
            for g in zs:
                if g // bz == lz:
                    for n, src in NAMES.items():
                        if src in f:
                            planes[("z", g)][n][ly * by:(ly + 1) * by, lx * bx:(lx + 1) * bx] = \
                                f[src][NG + g - lz * bz, NG:NG + by, NG:NG + bx]
            for g in xs:
                if g // bx == lx:
                    k0, k1 = max(lo2, lz * bz), min(hi2, (lz + 1) * bz)
                    for n, src in NAMES.items():
                        if src in f:
                            planes[("x", g)][n][k0 - lo2:k1 - lo2, ly * by:(ly + 1) * by] = \
                                f[src][NG + k0 - lz * bz:NG + k1 - lz * bz, NG:NG + by, NG + g - lx * bx]
        self._planes = planes

    def plane(self, name, axis, gidx, lo2=None, hi2=None):
        if self._planes is None:
            self._load()
        if axis == 2:
            return self._planes[("z", gidx)][name]
        if (lo2, hi2) != self._crop:
            raise ValueError(f"z range {lo2}..{hi2} differs from the loaded {self._crop}")
        return self._planes[("x", gidx)][name]
