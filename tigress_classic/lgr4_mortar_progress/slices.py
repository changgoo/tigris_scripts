"""Slice strips for the LGR4 progress page.

One WebP image per (run, time, field): four panels side by side, all 512 px tall:
  midplane xy slice (|x|, |y| <= 512 pc), then yz slices at the inner x1 face (first cell),
  at x = 0, and at the outer x1 face (last cell), each |y| <= 512 pc wide and |z| <= 1024 pc tall.
Only the MeshBlocks a slice crosses are read from the athdf file. Color scales are fixed per
field so runs and times compare directly; the page draws the color bars.
"""
import os
import h5py
import numpy as np
from matplotlib import colormaps
from PIL import Image

ZCROP = 1024.0          # pc, half height of the yz panels
H = 512                 # strip height in px; xy panel is H x H, yz panels are H/2 x H
GAP = 6                 # px between panels
FIELDS = {  # name: (colormap, lo, hi, log)
    "nH": ("viridis", -4.0, 2.0, True),        # cm^-3
    "T": ("RdYlBu_r", 1.0, 8.0, True),         # K
    "Bx": ("RdBu_r", -10.0, 10.0, False),      # micro G
}
# CR fields (CRMHD runs only; not in FIELDS, so sprites of the LGR4 progress page keep their
# three rows). "symlog": sign(v) log10(1 + |v|/SYMLOG_F0), lo/hi in those units.
B_FIELDS = {  # the other field components, same scale as Bx (not in FIELDS, as for CR_FIELDS)
    "By": ("RdBu_r", -10.0, 10.0, False),        # micro G
    "Bz": ("RdBu_r", -10.0, 10.0, False),
}
CR_FIELDS = {
    "Pc": ("magma", 2.0, 5.0, True),             # P_c/k_B = E_c/3/k_B [K cm^-3]
    "Fc1": ("PuOr_r", -3.0, 3.0, "symlog"),      # F_c,x [erg cm^-2 s^-1]
    "Fc2": ("PuOr_r", -3.0, 3.0, "symlog"),      # F_c,y
    "Fc3": ("PuOr_r", -3.0, 3.0, "symlog"),      # F_c,z
    "sig": ("cividis", -32.0, -26.0, True),      # sigma_par (diffusive, along B) [s cm^-2]
}
ALL_FIELDS = {**FIELDS, **B_FIELDS, **CR_FIELDS}
SYMLOG_F0 = 1e-6                                # erg cm^-2 s^-1, linear below this
E_UNIT = 1.4271 * 1.6726e-24 * 1e10             # erg cm^-3 per code energy density
VMAX_CGS = 2e9                                  # <cr>/vmax of the LGR4 and R8 runs [cm/s]
# the dump's Sigma_diff1 is v_max/kappa_par in code units (pc, km/s): sigma_par [s cm^-2] =
# Sigma_diff1 * t_unit / (v_max,code * l_unit^2)
SIG_UNIT = 3.0857e13 / (VMAX_CGS / 1e5) / 3.0857e18 ** 2
TMU_UNIT = 1.6726e-24 * 1e10 / 1.3807e-16      # (P/rho in code units) -> T/mu [K]
B_UNIT = np.sqrt(4 * np.pi * 1.4271 * 1.6726e-24 * 1e10) * 1e6   # code B -> micro G
_cool = None


def mu_of(tmu):
    global _cool
    if _cool is None:
        # header: 5 lines (two of them the table sizes), then "# logT_mu mu cool heat" and the rows
        # the main checkout, or the production worktree when the main checkout is on a branch
        # without inputs/tables
        f = next((p for p in (os.path.expanduser(f"~/tigris/{d}inputs/tables/tigress_coolftn.txt")
                              for d in ("", ".worktrees/mortar-prod3/")) if os.path.exists(p)),
                 os.path.expanduser("~/tigris/inputs/tables/tigress_coolftn.txt"))
        tab = np.loadtxt(f, comments="#", skiprows=5)
        _cool = (tab[:, 0], tab[:, 1])
    lt, mu = _cool
    return np.interp(np.log10(np.clip(tmu, 1e-30, None)), lt, mu)


class Snapshot:
    def __init__(self, fname):
        self.f = h5py.File(fname, "r")
        a = self.f.attrs
        self.time = float(a["Time"])
        self.bs = np.array(a["MeshBlockSize"])          # nx1, nx2, nx3
        self.nroot = np.array(a["RootGridSize"])
        self.xmin = np.array([a["RootGridX1"][0], a["RootGridX2"][0], a["RootGridX3"][0]])
        self.xmax = np.array([a["RootGridX1"][1], a["RootGridX2"][1], a["RootGridX3"][1]])
        self.dx = (self.xmax - self.xmin) / self.nroot
        names = [v.decode() for v in a["VariableNames"]]
        nprim = int(a["NumVariables"][0])
        self.var = {n: (("prim", i) if i < nprim else ("B", i - nprim)) for i, n in enumerate(names)}
        self.loc = np.array(self.f["LogicalLocations"])
        self.bid = {tuple(l): b for b, l in enumerate(self.loc)}

    def close(self):
        self.f.close()

    def plane(self, name, axis, gidx, lo2=None, hi2=None):
        """2D array of variable `name` on the plane of global cell index gidx along axis (0=x, 2=z).
        For axis 0 the result is [z, y] (rows z, cropped to the global z index range [lo2, hi2));
        for axis 2 it is [y, x]."""
        ds, iv = self.var[name]
        d = self.f[ds]
        nx, ny, nz = self.nroot
        bx, by, bz = self.bs
        if axis == 2:
            out = np.empty((ny, nx), np.float32)
            lz, kl = divmod(gidx, bz)
            for lx in range(nx // bx):
                for ly in range(ny // by):
                    b = self.bid[(lx, ly, lz)]
                    out[ly * by:(ly + 1) * by, lx * bx:(lx + 1) * bx] = d[iv, b, kl, :, :]
            return out
        out = np.empty((hi2 - lo2, ny), np.float32)
        lx, il = divmod(gidx, bx)
        for lz in range(lo2 // bz, (hi2 - 1) // bz + 1):
            for ly in range(ny // by):
                b = self.bid[(lx, ly, lz)]
                blk = d[iv, b, :, :, il]                    # [k, j]
                k0, k1 = max(lo2, lz * bz), min(hi2, (lz + 1) * bz)
                out[k0 - lo2:k1 - lo2, ly * by:(ly + 1) * by] = blk[k0 - lz * bz:k1 - lz * bz, :]
        return out

    def field(self, fld, axis, gidx, lo2=None, hi2=None):
        get = lambda n: self.plane(n, axis, gidx, lo2, hi2).astype(np.float64)
        if fld == "nH":
            return get("rho")
        if fld == "T":
            tmu = get("press") / get("rho") * TMU_UNIT
            return mu_of(tmu) * tmu
        if fld == "Bx":
            return get("Bcc1") * B_UNIT
        if fld in ("By", "Bz"):
            return get("Bcc2" if fld == "By" else "Bcc3") * B_UNIT
        if fld == "sig":
            return get("0-Sigma_diff1") * SIG_UNIT
        if fld == "Pc":
            return get("0-Ec") / 3.0 * E_UNIT / 1.3807e-16
        if fld in ("Fc1", "Fc2", "Fc3"):            # the dump holds F_c / v_max
            return get("0-" + fld) * VMAX_CGS * E_UNIT
        raise KeyError(fld)

    def panels(self, fld):
        """midplane, inner, x=0, outer; planes straddling 0 are averaged over the two cells"""
        nx, ny, nz = self.nroot
        avg = lambda axis, i, *a: 0.5 * (self.field(fld, axis, i - 1, *a) + self.field(fld, axis, i, *a))
        mid = avg(2, nz // 2)
        kz = int(round(getattr(self, "zcrop", ZCROP) / self.dx[2]))   # zcrop: per-model override
        lo2, hi2 = nz // 2 - kz, nz // 2 + kz
        inner = self.field(fld, 0, 0, lo2, hi2)
        center = avg(0, nx // 2, lo2, hi2)
        outer = self.field(fld, 0, nx - 1, lo2, hi2)
        return mid, inner, center, outer


def colorize(a, fld):
    cmap, lo, hi, log = ALL_FIELDS[fld]
    if log == "symlog":
        v = np.sign(a) * np.log10(1.0 + np.abs(a) / SYMLOG_F0)
    else:
        v = np.log10(np.clip(a, 1e-30, None)) if log else a
    u = np.clip((v - lo) / (hi - lo), 0, 1)
    rgb = (colormaps[cmap](u)[..., :3] * 255).astype(np.uint8)
    return rgb[::-1]                  # rows from top = high y (xy) or high z (yz)


def resize(rgb, w, h):
    return np.asarray(Image.fromarray(rgb).resize((w, h), Image.NEAREST))


def strip(snap, fld, bg=(0, 0, 0, 0)):
    mid, inner, center, outer = snap.panels(fld)
    w_yz = H // 2
    W = H + 3 * w_yz + 3 * GAP
    img = np.zeros((H, W, 4), np.uint8)
    img[...] = bg
    x = 0
    for a, w in ((mid, H), (inner, w_yz), (center, w_yz), (outer, w_yz)):
        img[:, x:x + w, :3] = resize(colorize(a, fld), w, H)
        img[:, x:x + w, 3] = 255
        x += w + GAP
    return Image.fromarray(img, "RGBA")


def render(athdf, outdir, prefix):
    """write <outdir>/<prefix>_<field>.webp for every field; returns the written paths"""
    snap = Snapshot(athdf)
    paths = []
    try:
        for fld in FIELDS:
            p = os.path.join(outdir, f"{prefix}_{fld}.webp")
            strip(snap, fld).save(p, "WEBP", quality=88, method=6)
            paths.append(p)
    finally:
        snap.close()
    return paths
