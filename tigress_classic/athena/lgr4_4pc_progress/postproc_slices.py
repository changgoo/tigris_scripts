"""Run TIGRESS-CR/python/plot_slices.py on a run directory that a job is still writing.

    mpiexec -n N python -m mpi4py postproc_slices.py RUNDIR [SAVDIR] [--min-age MIN]

SAVDIR (plot_slices.py's second argument since TIGRESS-CR f4ba7df) defaults to RUNDIR.

plot_slices.py is run unchanged (runpy, as __main__), with LoadSimTIGRESSPP patched so that
the snapshot lists it loops over hold only
  - finished dumps: HDF5 files unmodified for MIN minutes (default 10); a dump being written
    would fail on one rank and leave the others waiting at the final barrier;
  - snapshots not done yet: the first loop skips a num whose cr_slices PNG exists, the second
    one whose last product exists (pdf/nH-pok_mag.NNNNN.nc for CR runs, else the windpdf;
    the joint PDFs are cached per file, so a partly done snapshot only adds what is missing),
    so a rerun after each segment only adds the new dumps;
  - the outputs the second loop handles (the default prim output and "d,P,Ec"; others would
    reach plt.close(f) with no figure).
`head` and `f` are preset because plot_slices.py defines them only inside its loops, and the
movie step on rank 0 needs `head` even when rank 0 had nothing to plot. The movies are remade
from all PNGs at the end.
"""

import os
import os.path as osp
import re
import runpy
import sys
import time

CR = osp.expanduser("~/TIGRESS-CR/python")
sys.path.insert(0, CR)
import load_sim_tigresspp as L  # noqa: E402

args = sys.argv[1:]
min_age = 10.0
if "--min-age" in args:
    i = args.index("--min-age")
    min_age = float(args[i + 1])
    del args[i : i + 2]
rundir = osp.abspath(args[0])
savdir = osp.abspath(args[1]) if len(args) > 1 else rundir

_init = L.LoadSimTIGRESSPP.__init__


def _num(f):
    return int(re.findall(r"\.(\d+)\.athdf$", f)[0])


def _init_filtered(self, *a, **k):
    _init(self, *a, **k)
    now = time.time()
    keep = {"d,P,Ec", self._hdf5_outvar_def}
    ids = [(i, v) for i, v in zip(self.hdf5_outid, self.hdf5_outvar) if v in keep]
    self.hdf5_outid, self.hdf5_outvar = [i for i, _ in ids], [v for _, v in ids]
    for v in list(self.nums_hdf5):
        files = self.files["hdf5"].get(v, [])
        done = {_num(f) for f in files if now - os.path.getmtime(f) > 60 * min_age}
        self.nums_hdf5[v] = [n for n in self.nums_hdf5[v] if n in done]
    base = self.basename
    d0 = self._hdf5_outvar_def
    self.nums = [n for n in self.nums_hdf5[d0]
                 if not osp.exists(osp.join(self.savdir, "cr_slices", f"{base}_{n:04d}.png"))]
    last = ("pdf/nH-pok_mag.{:05d}.nc" if self.options.get("cosmic_ray")   # get_crpdf's last
            else "windpdf/windpdf.{:05d}.nc")
    self.nums_hdf5[d0] = [n for n in self.nums_hdf5[d0]
                          if not osp.exists(osp.join(self.savdir, "snapshot", f"snapshot_{n:05d}.png"))
                          or not osp.exists(osp.join(self.savdir, last.format(n)))]
    if getattr(self, "verbose", False):
        print(f"postproc_slices: loop 1 nums {self.nums}; loop 2 "
              f"{ {v: self.nums_hdf5[v] for v in self.hdf5_outvar} }", flush=True)


L.LoadSimTIGRESSPP.__init__ = _init_filtered
sys.argv = [osp.join(CR, "plot_slices.py"), rundir, savdir]
runpy.run_path(sys.argv[0], init_globals={"head": "cr", "f": None}, run_name="__main__")
