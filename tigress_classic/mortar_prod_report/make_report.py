#!/usr/bin/env python
"""Slice report of the mortar production reruns (LGR4 and R8, both from t = 250).

For each model: the original remap runs (CRMHD and pure MHD) at the restart time, then every
DT = 10 code units the mortar reruns beside the originals at the same time, as the reruns write
their prim dumps. Writes <out>/data.json and <out>/slices/<model>_<run>_<tttt>.webp (one sprite
per snapshot: nH, T and Bx strips stacked; the strips are the four panels of
../lgr4_mortar_progress/slices.py) and <out>/pending.json, the files not yet published.

  python make_report.py <out>                 # render what is new, write data.json
  python make_report.py <out> --mark-published

Every render also refreshes the tigress-web copy in WEB (--web DIR to move it, --web '' to skip):
https://tigress-web.princeton.edu/~changgoo/claude/mortar-prod-report/
The LGR4 CT-energy short runs (t = 400 -> 500) have their own report, with page_lgr4ct.html:
  python make_report.py <out2> --models LGR4cr,LGR4mhd    # web: claude/lgr4-ct-energy-runs/
and copies each rerun's movies (made by tigress_classic_postproc.slurm after every job segment)
to WEB/movies once they are finished; the page links them there.
"""
import argparse, datetime as dt, glob, json, os, re, shutil, subprocess, sys, time
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "lgr4_mortar_progress"))
import slices  # noqa: E402

TC = "/scratch/gpfs/EOST/changgoo/tigress_classic"
PRJ = "/projects/EOSTRIKE/TIGRESSPP-CR"
CACHE = f"{TC}/mortar_prod_report_slices"
SPRITES = f"{CACHE}/sprites"
PUBLISHED = f"{CACHE}/published.json"
WEB = "/tigress/changgoo/public_html/claude/mortar-prod-report"
BACKUP = f"{PRJ}/DiverseEnv"      # archive_reruns.py copies the reruns here and purges /scratch
WEB_URL = "https://tigress-web.princeton.edu/~changgoo/claude/mortar-prod-report"
MOVIES = f"{CACHE}/movies.json"   # movies copied to the web: name -> source mtime, size, frames
MOVIE_KINDS = {"snapshot": "Gas snapshot", "cr_snapshot": "CR snapshot", "cr_slices": "CR slices",
               "cr_snapshot_prj": "CR projections", "mhd_slices": "MHD slices",
               "mhd_snapshot_prj": "MHD projections"}
DT = 10
NCELL = 128 * 128 * 1536
MU, TU, AREA = 50 / 2021.69, 0.9778, 1024.0 ** 2  # Msun per code mass, Myr per code time, pc^2
ORIG_CACHE = f"{CACHE}/series_orig.json"          # the originals are finished: reduce once
FIRST_JOB = 68365                                  # first job of the t = 250 reruns
# FOFC counts in the history: the reruns' code (6c9636247) counts both stages of the rk2
# step, the originals' (c7d6d3579, July 2026) only the last; divide by these to get the
# fraction per cell-stage update
FOFC_STAGES = {"mortar": 2, "orig": 1}
KEYS = ["t", "Sgas", "Ssfr", "outflow", "Ec", "ME", "KE", "mceil", "nbad_d", "nbad_p", "nfofc"]
# the t = 450 attempts (68094 held, 68095 failed at start), superseded by the t = 250 reruns
IGNORE_JOBS = {"68094", "68095"}

# model: restart time, end time, half box width [pc], cells, half height of the yz panels [pc],
# restart files (for the page), runs (key: label, physics, kind, directory, slurm job name[,
# source]). The source says where a run's snapshots are: prim dumps TIGRESS.out2.N.athdf with
# N * num_dt = t (default num_dt = 1), and with "rst" also the numbered restart files (time
# from the header), for originals that wrote no prim dumps. With num0, t = (N + num0) * num_dt: the
# R16 reruns' first dump TIGRESS.out2.00230 is t = 1155 (athena moved the next_time given at the
# restart on by one dt, so nothing was written at t = 1150).
MAIN = ["LGR4", "R8", "R16"]   # the report at WEB (artifact "Mortar Production Slices")
MODELS = {
    "LGR4": {
        "t0": 250, "tlim": 750, "box": 512, "ncell": NCELL, "zcrop": 1024.0,
        "restarts": "LGR4 CRMHD TIGRESS.00006.rst, LGR4 MHD 00005",
        "runs": {
            "cr_mortar": ("CRMHD, mortar", "crmhd", "mortar",
                          f"{TC}/LGR4-crmhd-8pc-mortarprod-t250", "LGR4-cr8prod"),
            "cr_orig": ("CRMHD, original (remap)", "crmhd", "orig",
                        f"{PRJ}/6kpc_LGR4_crmhd_duale-8pc-b1-mhdbc_diode-crbc_lngrad_out-fgas_0.90-r200-t2.5-icpx", None),
            "mhd_mortar": ("MHD, mortar", "mhd", "mortar",
                           f"{TC}/LGR4-mhd-8pc-mortarprod-t250", "LGR4-mhd8prod"),
            "mhd_orig": ("MHD, original (remap)", "mhd", "orig",
                         f"{PRJ}/midtall_LGR4_mhd_duale-8pc-b1-mhdbc_diode-fgas_0.90-r200-t2.5-icpx", None),
        },
    },
    "R8": {
        "t0": 250, "tlim": 750, "box": 512, "ncell": NCELL, "zcrop": 1024.0,
        "restarts": "R8 CRMHD 00005, R8 MHD 00005",
        "runs": {
            "cr_mortar": ("CRMHD, mortar", "crmhd", "mortar",
                          f"{TC}/R8-crmhd-8pc-mortarprod-t250", "R8-cr8prod"),
            "cr_orig": ("CRMHD, original (remap)", "crmhd", "orig",
                        f"{PRJ}/6kpc_R8_crmhd-8pc-b1-mhdbc_diode-crbc_lngrad_out-fgas_0.90-r200-t2.5-icpx", None),
            "mhd_mortar": ("MHD, mortar", "mhd", "mortar",
                           f"{TC}/R8-mhd-8pc-mortarprod-t250", "R8-mhd8prod"),
            "mhd_orig": ("MHD, original (remap)", "mhd", "orig",
                         f"{PRJ}/R8_mhd_duale-8pc-b1-mhdbc_diode-fgas_0.90-r200-icpx", None),
        },
    },
    "R16": {
        "t0": 1150, "tlim": 1650, "box": 1024, "ncell": 256 * 256 * 2048, "zcrop": 2048.0,
        "restarts": "R16 CRMHD TIGRESS.00050.rst (NASA run, 4096 blocks), R16 MHD 00022",
        "runs": {
            "cr_mortar": ("CRMHD, mortar", "crmhd", "mortar",
                          f"{TC}/R16-crmhd-8pc-mortarprod-t1150", "R16-cr8prod", {"num_dt": 5, "num0": 1}),
            # no prim dumps: restart files every 5
            "cr_orig": ("CRMHD, original (remap)", "crmhd", "orig",
                        "/tigress/changgoo/nasa_athena/crmhd_duale-8pc-R16_tall-rst", None,
                        {"num_dt": 0, "rst": True}),
            "mhd_mortar": ("MHD, mortar", "mhd", "mortar",
                           f"{TC}/R16-mhd-8pc-mortarprod-t1150", "R16-mhd8prod", {"num_dt": 5, "num0": 1}),
            # prim dumps every 10 (if transferred), restart files every 50
            "mhd_orig": ("MHD, original (remap)", "mhd", "orig",
                         f"{PRJ}/8kpc_R16_mhd_duale-8pc-b10-mhdbc_diode-fgas_0.90-r200-icpx", None,
                         {"num_dt": 10, "rst": True}),
        },
    },
}
# R16 again from the same t = 1150 states with branch tigress_cr_prod (tigress_classic_8pc_cr_prod.slurm):
# the dark-matter gravity of ext_grav = force fixed (tigris PR #451; every earlier run had almost
# none) and the cr_prod scheme (fofc_ct_predict, ct_energy_flux). Beside the R16 mortar reruns,
# which are finished and in BACKUP: kind "orig" (their series reduced once), their FOFC counted
# over both stages like the new runs. Same keys as the other models, so page.html draws them;
# "short" names the slice rows.
for _m, _t0, _tl, _box, _nc, _zc, _src, _rst in (
        ("R16", 1150, 1650, 1024, 256 * 256 * 2048, 2048.0, {"num_dt": 5, "num0": 1},
         "CRMHD TIGRESS.00050.rst (merged to 2048 blocks), MHD 00022"),
        ("R8", 250, 750, 512, NCELL, 1024.0, {},
         "CRMHD TIGRESS.00005.rst, MHD 00005")):
    MAIN.append(f"{_m}-gfix")
    MODELS[f"{_m}-gfix"] = {
        "t0": _t0, "tlim": _tl, "box": _box, "ncell": _nc, "zcrop": _zc,
        "restarts": f"the {_m} mortar reruns' states: {_rst}",
        "spacetime": True,     # warm+cold mass-flux space-time figure (spacetime.py)
        "note": ("Solid: the new runs (tigress_cr_prod, dark-matter gravity of ext_grav = force fixed, "
                 "fofc_ct_predict and ct_energy_flux on). Dashed: the mortar reruns from the same "
                 "states, which had almost no dark-matter gravity; the new runs first adjust to the "
                 "stronger gravity (about 100-200 code time units). FOFC is a fraction of cell-stage "
                 "updates (both stages counted, divided by 2, in both). The floor counters are per cell "
                 "update as written. Energies are volume integrals in code units. Neither has dual energy."),
        "runs": {},
    }
    for _p, _ph, _j in (("cr", "crmhd", "cr8cp"), ("mhd", "mhd", "mhd8cp")):
        _P = "CRMHD" if _p == "cr" else "MHD"
        MODELS[f"{_m}-gfix"]["runs"].update({
            f"{_p}_mortar": (f"{_P}, cr_prod, DM gravity fixed", _ph, "mortar",
                             f"{TC}/{_m}-{_ph}-8pc-crprod-t{_t0}", f"{_m}-{_j}",
                             {**_src, "short": "cr_prod, DM gravity"}),
            f"{_p}_orig": (f"{_P}, mortar rerun (no DM gravity)", _ph, "orig",
                           f"{BACKUP}/{_m}-{_ph}-8pc-mortarprod-t{_t0}", None,
                           {**_src, "stages": 2, "short": "Mortar rerun (no DM gravity)"}),
        })
# The LGR4 short runs t = 400 -> 500 with branch mortar-prod3 (PR 396 fofc_ct_predict, PR 397
# ct_energy_flux), from the mortar reruns' t = 400 checkpoints, beside those reruns and the
# original remap runs: their own report (--models LGR4cr,LGR4mhd), one tab per physics (six
# runs in one atlas would exceed WEBP_MAX). "stages" overrides FOFC_STAGES for a run.
LGR4CT = "LGR4 CT Energy Runs"
for _p, _ph, _job, _rst, _orig in (
        ("cr", "crmhd", "LGR4-cr8p3", "TIGRESS.00021.rst",
         "6kpc_LGR4_crmhd_duale-8pc-b1-mhdbc_diode-crbc_lngrad_out-fgas_0.90-r200-t2.5-icpx"),
        ("mhd", "mhd", "LGR4-mhd8p3", "TIGRESS.00020.rst",
         "midtall_LGR4_mhd_duale-8pc-b1-mhdbc_diode-fgas_0.90-r200-t2.5-icpx")):
    _P = "CRMHD" if _p == "cr" else "MHD"
    MODELS[f"LGR4{_p}"] = {
        "t0": 400, "tlim": 500, "dt": 5, "box": 512, "ncell": NCELL, "zcrop": 1024.0,
        "title": LGR4CT, "label": _P, "page": "page_lgr4ct.html",
        "web": f"{os.path.dirname(WEB)}/lgr4-ct-energy-runs",
        "restarts": f"the LGR4 {_P} mortar rerun's {_rst}",
        "runs": {
            f"{_p}_new": (f"{_P}, mortar + CT energy", _ph, "mortar",
                          f"{PRJ}/LGR4-{_ph}-8pc-mortarprod3-t400", _job,   # moved from /scratch
                          # restarted from another run's checkpoint, so its history has no
                          # header: the columns are the mortar rerun's (checked, 117 columns)
                          {"hdr": f"{BACKUP}/LGR4-{_ph}-8pc-mortarprod-t250/TIGRESS.hst"}),
            f"{_p}_mortar": (f"{_P}, mortar rerun", _ph, "orig",
                             f"{BACKUP}/LGR4-{_ph}-8pc-mortarprod-t250", None, {"stages": 2}),
            f"{_p}_orig": (f"{_P}, original (remap)", _ph, "orig", f"{PRJ}/{_orig}", None),
        },
    }
RST_TIMES = f"{CACHE}/rst_times.json"   # restart file -> [size, mtime, time]
# The page loads one atlas per (model, time): the sprites of every run at that time stacked in
# the order of the model's runs (an artifact version holds at most 511 files). The signature
# (runs and sprite mtimes) is the atlas' version: it busts caches and tells what to republish.
ATLAS = f"{CACHE}/atlas"
ATLAS_INDEX = f"{CACHE}/atlas.json"     # atlas name -> signature it was built from
WEBP_MAX = 16383                        # px, the largest WebP dimension
# 70: the full runs (~145 atlases) stay under the 256 MB per artifact version (80 would be ~260 MB);
# no visible difference at 1:1 from the quality-80 sprites
ATLAS_Q = 70


def run_dir(v):
    """run directory of v: on /scratch while it runs; once a finished rerun is moved to /projects
    (its /scratch directory deleted), the copy in BACKUP"""
    d = v[3]
    if v[2] == "mortar" and not os.path.isdir(d):
        b = f"{BACKUP}/{os.path.basename(d)}"
        if os.path.isdir(b):
            return b
    return d


def source(v):
    """where the snapshots of run v are (see MODELS)"""
    return {"num_dt": 1, "num0": 0, "rst": False, **(v[5] if len(v) > 5 else {})}


def stages(v):
    """the stages per step that run v's FOFC counter counts (FOFC_STAGES by kind, or "stages")"""
    return (v[5] if len(v) > 5 else {}).get("stages", FOFC_STAGES[v[2]])


def dump_time(src, n):
    """code time of prim dump number n of a run with source src"""
    return (n + src["num0"]) * src["num_dt"]


def web_url(web):
    return web.replace("/tigress/changgoo/public_html", "https://tigress-web.princeton.edu/~changgoo")


def hst_names(fname):
    """column names of the last header in history file fname (None if it has none)"""
    names = None
    for line in open(fname):
        if line.startswith("# ["):
            names = re.findall(r"\[\d+\]=(\S+)", line)
    return names


def read_hst(fname, hdr=None):
    """history columns of fname; hdr: a history file whose header to use when fname has none"""
    names, rows = None, []
    for line in open(fname):
        if line.startswith("# ["):
            names = re.findall(r"\[\d+\]=(\S+)", line)
        elif not line.startswith("#") and line.strip():
            rows.append(line.split())
    if names is None and hdr:
        names = hst_names(hdr)
    if names is None or not rows or len(rows[0]) != len(names):
        return None                      # no header, no rows yet, or a header that does not fit
    n = len(names)
    d = np.array([[float(x) for x in r[:n]] for r in rows if len(r) >= n])
    t = d[:, 0]
    keep = np.zeros(len(t), bool)
    tmin = np.inf
    for i in range(len(t) - 1, -1, -1):  # keep the last-written row of each time (restarts overwrite)
        if t[i] < tmin:
            keep[i] = True
            tmin = t[i]
    return {k: d[keep, i] for i, k in enumerate(names)}


def reduce(fname, tstart, tend, stages, ncell=NCELL, area=AREA, hdr=None):
    """1-unit averages over (tstart, tend] of the disk and numerical-health quantities"""
    S = {k: [] for k in KEYS}
    if not os.path.exists(fname):
        return S
    h = read_hst(fname, hdr)
    if h is None:
        return S
    # a restart from an earlier checkpoint than the last time written appends rows that repeat
    # times: keep the latest segment's rows (drop each row not earlier than every later one)
    t = h["time"]
    later = np.r_[np.minimum.accumulate(t[::-1])[::-1][1:], np.inf]
    h = {k: v[t < later] for k, v in h.items()}
    m0 = (h["time"] > tstart) & (h["time"] <= tend + 1e-9)
    h = {k: v[m0] for k, v in h.items()}
    t = h["time"]
    if len(t) < 5:
        return S
    dtc = np.diff(np.r_[tstart, t])
    cum = h["mass_loss_upper"] - h["mass_loss_lower"]
    for a in np.arange(tstart, np.floor(t[-1]) - 1 + 1e-6, 1.0):
        m = (t > a) & (t <= a + 1 + 1e-9)
        if m.sum() < 5:
            continue
        idx = np.where(m)[0]
        sp = dtc[m].sum()
        upd = (dtc[m] / h["dt"][m]).sum() * ncell  # cell updates (per cycle) in the bin
        tot = lambda k: h[k][m].sum()
        mean = lambda k: h[k][m].mean()
        M = mean("mass")
        i0 = idx[0] - 1 if idx[0] > 0 else idx[0]
        S["t"].append(a + 0.5)
        S["Sgas"].append(M * MU / area)
        S["Ssfr"].append(mean("mstar10") * MU / 1e7 / (area / 1e6))
        S["outflow"].append((cum[idx[-1]] - cum[i0]) / (t[idx[-1]] - t[i0]) * MU / (TU * 1e6) / (area / 1e6))
        S["Ec"].append(mean("0-Ec") if "0-Ec" in h else None)
        S["ME"].append(mean("1-ME") + mean("2-ME") + mean("3-ME"))
        S["KE"].append(mean("1-KE") + mean("2-KE") + mean("3-KE"))
        S["mceil"].append(tot("mass_added") / sp / M if "mass_added" in h else None)
        S["nbad_d"].append(tot("nbad_d") / upd)
        S["nbad_p"].append(tot("nbad_p") / upd)
        S["nfofc"].append(tot("nfofc") / upd / stages)
    return {k: [None if x is None else float(f"{x:.4g}") for x in v] for k, v in S.items()}


def series(models):
    """{model: {run: 1-unit averages}}; the originals from the cache (once they have a history)"""
    cache = json.load(open(ORIG_CACHE)) if os.path.exists(ORIG_CACHE) else {}
    out, dirty = {}, False
    for m in models:
        M = MODELS[m]
        geo = (M["ncell"], (2.0 * M["box"]) ** 2)
        out[m] = {}
        for k, v in M["runs"].items():
            if v[2] == "orig":
                key = f"{m}_{k}"
                if key not in cache:
                    S = reduce(f"{v[3]}/TIGRESS.hst", M["t0"], M["tlim"], stages(v), *geo)
                    if not S["t"]:
                        out[m][k] = S        # no history (yet): look again next time
                        continue
                    cache[key] = S
                    dirty = True
                out[m][k] = cache[key]
            else:
                out[m][k] = reduce(f"{run_dir(v)}/TIGRESS.hst", M["t0"], M["tlim"], stages(v), *geo,
                                   hdr=(v[5] if len(v) > 5 else {}).get("hdr"))
    if dirty:
        json.dump(cache, open(ORIG_CACHE, "w"), separators=(",", ":"))
    return out


def sh(cmd):
    try:
        return subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=60).stdout
    except Exception:
        return ""


def last_cycle(fname):
    first = last = None
    with open(fname, errors="replace") as f:
        for line in f:
            if line.startswith("cycle="):
                mm = re.match(r"cycle=(\d+) time=(\S+) dt=(\S+)", line)
                if mm:
                    rec = (int(mm.group(1)), float(mm.group(2)), float(mm.group(3)))
                    first = first or rec
                    last = rec
    return first, last


def hours(el):
    mm = re.match(r"(?:(\d+)-)?(\d+):(\d+):(\d+)", el or "")
    if not mm:
        return None
    d, h, mi, sec = (int(x or 0) for x in mm.groups())
    return d * 24 + h + mi / 60 + sec / 3600


def progress(run_dir, jobname, t0, tlim):
    """job segments (sacct, from FIRST_JOB) matched in order to the out*.txt logs; current time,
    speed (time units per wall hour of the latest segment longer than 0.5 h), finish estimate,
    zone-cycles/cpu-s of the latest finished segment"""
    jobs = []
    for line in sh(f"sacct -n -X -P --name={jobname} -S 2026-11-24 "
                   "-o JobID,State,Start,End,Elapsed").splitlines():
        p = line.split("|")
        if len(p) == 5 and int(re.match(r"\d+", p[0]).group()) >= FIRST_JOB:
            jobs.append(dict(zip(["job", "state", "start", "end", "elapsed"], p)))
    outs = sorted(glob.glob(f"{run_dir}/out*.txt"),
                  key=lambda f: -1 if f.endswith("out.txt") else int(re.findall(r"\.r(\d+)\.", f)[0]))
    segs, zc = [], None
    for i, f in enumerate(outs):
        first, last = last_cycle(f)
        seg = {"t0": first[1] if first else None, "t1": last[1] if last else None}
        for line in open(f, errors="replace"):
            if line.startswith("zone-cycles/cpu_second"):
                zc = float(line.split("=")[1])
        if i < len(jobs):
            seg.update(jobs[i])
        segs.append(seg)
    for j in jobs[len(outs):]:
        segs.append(dict(j, t0=None, t1=None))
    rate = None
    for sg in segs:
        hrs = hours(sg.get("elapsed"))
        if sg.get("t0") is not None and sg.get("t1") is not None and hrs and hrs > 0.5:
            rate = (sg["t1"] - sg["t0"]) / hrs
    tnow = max([sg["t1"] for sg in segs if sg.get("t1") is not None], default=None)
    live = [sg for sg in segs if sg.get("state", "").startswith(("RUNNING", "PENDING"))]
    eta = (tlim - tnow) / rate if rate and tnow is not None and live else None
    return {"t": tnow, "rate": rate, "eta_h": eta, "zc": zc,
            "segments": [{k: sg.get(k) for k in ("job", "state", "elapsed", "t0", "t1")} for sg in segs]}


def rst_time(f, cache):
    """simulation time in the header of restart file f (cached by size and mtime)"""
    st = os.stat(f)
    c = cache.get(f)
    if c and c[0] == st.st_size and c[1] == st.st_mtime:
        return c[2]
    import struct
    with open(f, "rb") as fh:
        buf = fh.read(1 << 20)
    i = buf.find(b"<par_end>")
    p = buf.index(b"\n", i) + 1
    t = struct.unpack("d", buf[p + 120:p + 128])[0]   # after nbtotal, root_level, RegionSize
    cache[f] = [st.st_size, st.st_mtime, t]
    return t


def snapshots(v):
    """{integer time: file} of the complete snapshots of run v (skips files written in the last
    2 min): prim dumps in the run directory or in its backup (archive_reruns.py purges /scratch),
    N * num_dt = t; with "rst" also the numbered restart files whose time is within 0.01 of an
    integer, where there is no prim dump"""
    d, src = v[3], source(v)
    out = {}
    if src["num_dt"]:
        for f in glob.glob(f"{d}/TIGRESS.out2.*.athdf") + \
                glob.glob(f"{BACKUP}/{os.path.basename(d)}/TIGRESS.out2.*.athdf"):
            if time.time() - os.path.getmtime(f) > 120:
                t = dump_time(src, int(re.findall(r"out2\.(\d+)\.athdf$", f)[0]))
                if t not in out or f.startswith(d):
                    out[t] = f
    if src["rst"]:
        cache = json.load(open(RST_TIMES)) if os.path.exists(RST_TIMES) else {}
        for f in sorted(glob.glob(f"{d}/TIGRESS.[0-9]*.rst")):
            if os.path.getsize(f) > 0 and time.time() - os.path.getmtime(f) > 120:
                t = rst_time(f, cache)
                if abs(t - round(t)) < 0.01 and round(t) not in out:
                    out[round(t)] = f
        json.dump(cache, open(RST_TIMES, "w"), indent=0)
    return out


def job_state(name):
    """(state, job id) of the newest slurm job with this name, from squeue then sacct"""
    if not name:
        return None, None
    q = subprocess.run(["squeue", "-h", "-u", os.environ["USER"], "-n", name, "-o", "%i %T %r"],
                       capture_output=True, text=True).stdout.split("\n")
    q = [l.split() for l in q if l.strip() and l.split()[0] not in IGNORE_JOBS]
    if q:
        jid, st, reason = q[-1][0], q[-1][1], " ".join(q[-1][2:])
        if st == "PENDING" and reason == "JobHeldUser":
            st = "HELD"
        return st, jid
    a = subprocess.run(["sacct", "-n", "-X", "-u", os.environ["USER"], "--name", name, "-S", "2026-11-24",
                        "-o", "JobID,State"], capture_output=True, text=True).stdout.split("\n")
    a = [l.split() for l in a if l.strip() and l.split()[0] not in IGNORE_JOBS]
    if a:
        return a[-1][1], a[-1][0]
    return None, None


def sprite_fields(phys):
    """the stacked rows of a run's sprites: the CR fields only where there are CRs"""
    return (list(slices.FIELDS) + list(slices.B_FIELDS)
            + (list(slices.CR_FIELDS) if phys == "crmhd" else []))


def _sprite(job):
    from PIL import Image
    prefix, f, flds, zcrop = job
    try:
        if f.endswith(".rst"):
            from rst_snapshot import RstSnapshot
            snap = RstSnapshot(f, zcrop)
        else:
            snap = slices.Snapshot(f)
            snap.zcrop = zcrop
        try:
            imgs = [slices.strip(snap, fld) for fld in flds]
        finally:
            snap.close()
        w, h = imgs[0].size
        out = Image.new("RGBA", (w, h * len(imgs)), (0, 0, 0, 0))
        for k, im in enumerate(imgs):
            out.paste(im, (0, k * h))
        # quality 80: about 330 sprites over the full runs must stay under the 256 MB per artifact version
        out.save(f"{SPRITES}/{prefix}.webp", "WEBP", quality=80, method=6)
        return prefix, None
    except Exception as e:  # unreadable or being written: try next time
        return prefix, str(e)


def _atlas(job):
    from PIL import Image
    name, comps = job
    try:
        ims = [Image.open(c) for c in comps]
        w, h = ims[0].size[0], sum(im.size[1] for im in ims)
        if h > WEBP_MAX:
            raise ValueError(f"atlas height {h} px exceeds the WebP limit")
        out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        y = 0
        for im in ims:
            out.paste(im, (0, y))
            y += im.size[1]
        tmp = f"{ATLAS}/.{name}.tmp.webp"
        out.save(tmp, "WEBP", quality=ATLAS_Q, method=4)
        os.replace(tmp, f"{ATLAS}/{name}")
        return name, None
    except Exception as e:
        return name, str(e)


def frame_count(f):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=nb_frames", "-of", "csv=p=0", f], capture_output=True, text=True)
    try:
        return int(r.stdout.strip())
    except ValueError:
        return None


def sync_movies(web, models):
    """Copy the reruns' finished movies (untouched for 10 min) to <web>/movies when they are
    new or redone; return {model: {run: [movie, ...]}} for data.json. The frames are the prim
    dumps, one per num_dt code time units from the first one the postproc drew."""
    rec = json.load(open(MOVIES)) if os.path.exists(MOVIES) else {}
    found = {}
    for m in models:
        for k, v in MODELS[m]["runs"].items():
            kind, d, src = v[2], run_dir(v), source(v)
            if kind != "mortar":
                continue
            base = os.path.basename(d)
            # a finished run copied back to /scratch to be extended: its postproc movies cover
            # only the new frames, so take the full ones in BACKUP (until the new frames are
            # merged there and the movies remade)
            if os.path.isdir(f"{BACKUP}/{base}/movies"):
                d = f"{BACKUP}/{base}"
            for f in sorted(glob.glob(f"{d}/movies/{base}_*.mp4")):
                key = os.path.basename(f)[len(base) + 1:-4]
                if key not in MOVIE_KINDS:
                    continue
                name, st = f"{m}_{k}_{key}.mp4", os.stat(f)
                r = rec.get(name)
                done = st.st_size > 0 and time.time() - st.st_mtime > 600
                if web and done and (r is None or r["mtime"] != st.st_mtime):
                    nums = [int(x) for x in re.findall(r"_(\d{4,5})\.png$", "\n".join(
                        sorted(glob.glob(f"{d}/{key}/*.png"))), re.M)]
                    nf = frame_count(f) or len(nums)   # ffprobe here cannot open h264: the frames
                    os.makedirs(f"{web}/movies", mode=0o755, exist_ok=True)
                    tmp = f"{web}/movies/.{name}.tmp"
                    shutil.copy(f, tmp)
                    os.chmod(tmp, 0o644)
                    os.replace(tmp, f"{web}/movies/{name}")
                    t1 = dump_time(src, min(nums)) if nums else None
                    r = rec[name] = {"mtime": st.st_mtime, "mb": round(st.st_size / 2 ** 20),
                                     "t": [t1, t1 + (nf - 1) * src["num_dt"]] if t1 is not None and nf else None,
                                     "made": dt.datetime.fromtimestamp(st.st_mtime).astimezone()
                                     .isoformat(timespec="minutes")}
                    print(f"movie {name}: {r['mb']} MB, frames {r['t']}")
                if r:
                    found.setdefault(m, {}).setdefault(k, []).append(
                        {"key": key, "label": MOVIE_KINDS[key], "url": f"{web_url(web or WEB)}/movies/{name}",
                         "mb": r["mb"], "t": r["t"], "made": r["made"]})
    json.dump(rec, open(MOVIES, "w"), indent=1)
    order = list(MOVIE_KINDS)
    for runs in found.values():
        for v in runs.values():
            v.sort(key=lambda x: order.index(x["key"]))
    return found


def build(out, nproc=4, web=WEB, models=MAIN):
    from multiprocessing import Pool
    os.makedirs(SPRITES, exist_ok=True)
    os.makedirs(f"{out}/slices", exist_ok=True)
    data = {"updated": dt.datetime.now().astimezone().isoformat(timespec="minutes"), "dt": DT,
            "models": {}}
    todo, names = [], []
    for m in models:
        M = MODELS[m]
        t0, runs, mdt = M["t0"], M["runs"], M.get("dt", DT)
        snaps = {k: snapshots(v) for k, v in runs.items()}
        have = {k: set(snaps[k]) for k in runs}
        # the restart time from the originals, then every DT that a mortar rerun has reached
        reached = set()
        for k, v in runs.items():
            if v[2] == "mortar":
                reached |= {n for n in have[k] if n > t0 and (n - t0) % mdt == 0}
        times = sorted({t0} | reached)
        avail = {}
        for n in times:
            for k, v in runs.items():
                if n == t0 and v[2] == "mortar":
                    continue          # the reruns start from the originals' state
                if n not in have[k]:
                    continue
                prefix = f"{m}_{k}_{n:04d}"
                if os.path.exists(f"{SPRITES}/{prefix}.webp"):
                    avail.setdefault(str(n), []).append(k)
                else:
                    todo.append((prefix, snaps[k][n], sprite_fields(v[1]), M["zcrop"]))
        status = []
        for k, v in runs.items():
            if v[2] != "mortar":
                continue
            st, jid = job_state(v[4])
            last = max(have[k]) if have[k] else None
            status.append({"k": k, "name": v[0], "dir": os.path.basename(v[3]), "job": jid,
                           "state": st, "t": last, **progress(run_dir(v), v[4], t0, M["tlim"])})
        data["models"][m] = {"t0": t0, "tlim": M["tlim"], "times": times, "avail": avail,
                             "box": M["box"], "res": 8, "zcrop": M["zcrop"], "restarts": M["restarts"],
                             "frame_dt": {k: source(v)["num_dt"] for k, v in runs.items()
                                          if v[2] == "mortar"},
                             "runs": {k: {"name": v[0], "phys": v[1], "kind": v[2],
                                          "dir": os.path.basename(v[3]),
                                          "sprite": sprite_fields(v[1]),
                                          "short": (v[5] if len(v) > 5 else {}).get("short"),
                                          "last": max(have[k]) if have[k] else None}
                                      for k, v in runs.items()},
                             "status": status,
                             **{x: M[x] for x in ("dt", "label", "note") if x in M}}
    if todo:
        print(f"rendering {len(todo)} sprites on {nproc} processes")
        with Pool(nproc) as pool:
            for prefix, err in pool.imap_unordered(_sprite, todo):
                if err:
                    print(f"sprite {prefix} skipped: {err}")
                    continue
                m, rest = prefix.split("_", 1)
                k, n = rest.rsplit("_", 1)
                data["models"][m]["avail"].setdefault(str(int(n)), []).append(k)
    import hashlib
    os.makedirs(ATLAS, exist_ok=True)
    index = json.load(open(ATLAS_INDEX)) if os.path.exists(ATLAS_INDEX) else {}
    jobs, sigs = [], {}
    for m, D in data["models"].items():
        order = list(MODELS[m]["runs"])
        D["avail"] = {n: sorted(ks, key=order.index)
                      for n, ks in sorted(D["avail"].items(), key=lambda x: int(x[0]))}
        D["times"] = [t for t in D["times"] if str(t) in D["avail"]]
        D["atlas"] = {}
        for n, ks in D["avail"].items():
            comps = [f"{SPRITES}/{m}_{k}_{int(n):04d}.webp" for k in ks]
            sig = hashlib.sha1((f"q{ATLAS_Q}|" + ",".join(ks) + "|" + ",".join(
                str(int(os.path.getmtime(c))) for c in comps)).encode()).hexdigest()[:10]
            name = f"{m}_{int(n):04d}.webp"
            D["atlas"][n] = sigs[name] = sig
            names.append(name)
            if index.get(name) != sig or not os.path.exists(f"{ATLAS}/{name}"):
                jobs.append((name, comps))
    if jobs:
        print(f"stacking {len(jobs)} atlases on {nproc} processes")
        with Pool(nproc) as pool:
            for name, err in pool.imap_unordered(_atlas, jobs):
                if err:
                    print(f"atlas {name} failed: {err}")
                    continue
                index[name] = sigs[name]
        json.dump(index, open(ATLAS_INDEX, "w"), indent=0)
    names = [nm for nm in names if index.get(nm) == sigs[nm]]
    for m, D in data["models"].items():      # drop what could not be stacked this time
        D["atlas"] = {n: s for n, s in D["atlas"].items() if index.get(f"{m}_{int(n):04d}.webp") == s}
        D["avail"] = {n: ks for n, ks in D["avail"].items() if n in D["atlas"]}
        D["times"] = [t for t in D["times"] if str(t) in D["avail"]]
    for nm in names:
        dst = f"{out}/slices/{nm}"
        if not os.path.exists(dst) or os.path.getmtime(f"{ATLAS}/{nm}") > os.path.getmtime(dst):
            shutil.copy2(f"{ATLAS}/{nm}", dst)
    from matplotlib import colormaps
    fields = {}
    sup = lambda x: f"10<sup>{x:g}</sup>".replace("-", "−")
    for fld, (cmap, lo, hi, log) in slices.ALL_FIELDS.items():
        cm = colormaps[cmap]
        stops = ["#%02x%02x%02x" % tuple(int(255 * c) for c in cm(u)[:3]) for u in np.linspace(0, 1, 11)]
        if log == "symlog":   # |v| = F0 (10^|x| - 1) at the ends
            e = round(np.log10(slices.SYMLOG_F0 * (10 ** hi - 1)))
            ends = ["−" + sup(e), "0", "+" + sup(e)]
        elif log:
            ends = [sup(lo), "", sup(hi)]
        else:
            ends = [f"{lo:g}".replace("-", "−"), "0", f"+{hi:g}"]
        fields[fld] = {"lo": lo, "hi": hi, "log": log, "stops": stops, "ends": ends}
    import spacetime
    os.makedirs(f"{out}/spacetime", exist_ok=True)
    for m, D in data["models"].items():
        M = MODELS[m]
        if not M.get("spacetime"):
            continue
        done = lambda k: M["runs"][k][2] != "mortar" or (D["runs"][k]["last"] or 0) >= M["tlim"]
        try:
            st = spacetime.make(m, M, run_dir, CACHE, nproc, done)
        except Exception as e:      # never lose the rest of the report over it
            print(f"spacetime {m} failed: {e!r}")
            st = None
        if st:
            shutil.copy2(f"{CACHE}/{st['file']}", f"{out}/{st['file']}")
            D["spacetime"] = st
    data.update({"fields": fields, "symlog_f0": slices.SYMLOG_F0, "zcrop": slices.ZCROP,
                 "title": title(models), "series": series(models), "movies": sync_movies(web, models)})
    json.dump(data, open(f"{out}/data.json", "w"), separators=(",", ":"))
    published = load_published()
    pend = [f"slices/{nm}" for nm in names if published.get(nm) != sigs[nm]]
    pend += [D["spacetime"]["file"] for D in data["models"].values()
             if "spacetime" in D and published.get(D["spacetime"]["file"]) != D["spacetime"]["sig"]]
    json.dump(pend, open(f"{out}/pending.json", "w"))
    print(f"{len(names)} atlases in the index, {len(pend)} new or changed since the last publish")
    for m, D in data["models"].items():
        print(m, "times", D["times"], "status", [(s["k"], s["state"], s["job"], s["t"]) for s in D["status"]])
    return names


def sync_web(out, names, web):
    """Copy the page (as a full document), data.json and every sprite to the web directory.
    Sprites go first and data.json last, so the page never lists a sprite that is not there."""
    os.makedirs(f"{web}/slices", mode=0o755, exist_ok=True)
    new = 0
    for nm in names:
        src, dst = f"{ATLAS}/{nm}", f"{web}/slices/{nm}"
        if not os.path.exists(dst) or os.path.getmtime(src) > os.path.getmtime(dst):
            shutil.copy2(src, dst)
            os.chmod(dst, 0o644)
            new += 1
    D = json.load(open(f"{out}/data.json"))
    os.makedirs(f"{web}/spacetime", mode=0o755, exist_ok=True)
    for M in D["models"].values():       # before data.json, like the atlases
        if "spacetime" in M:
            dst = f"{web}/{M['spacetime']['file']}"
            shutil.copy2(f"{out}/{M['spacetime']['file']}", dst)
            os.chmod(dst, 0o644)
    page = page_html(D["title"], page_file(list(D["models"])))
    doc = ('<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
           '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
           + page + "\n</html>\n")
    for nm, src in (("index.html", None), ("data.json", f"{out}/data.json")):
        tmp = f"{web}/.{nm}.tmp"
        if src:
            shutil.copy(src, tmp)
        else:
            open(tmp, "w").write(doc)
        os.chmod(tmp, 0o644)
        os.replace(tmp, f"{web}/{nm}")
    old = [f for f in os.listdir(f"{web}/slices")       # per-run sprites of the pre-atlas page
           if re.fullmatch(r"[A-Z0-9]+_(cr|mhd)_(orig|mortar)_\d{4}\.webp", f)]
    for f in old:
        os.remove(f"{web}/slices/{f}")
    print(f"web: {web} ({new} atlases copied, {len(names)} in the index"
          + (f", {len(old)} old sprites removed)" if old else ")"))


def title(models):
    own = {MODELS[m].get("title") for m in models}
    if len(own) == 1 and None not in own:
        return own.pop()
    return "Mortar Production Slices" + ("" if models == MAIN else " " + " ".join(models))


def page_file(models):
    """the page template of a report: the models' own "page", else page.html"""
    return MODELS[models[0]].get("page", "page.html")


def page_html(ttl, page="page.html"):
    """the page template with the report's title (the artifact takes its name from <title>)"""
    page = open(os.path.join(HERE, page)).read()
    return page.replace("<title>Mortar Production Slices</title>", f"<title>{ttl}</title>") \
               .replace("<h1>Mortar Production Slices</h1>", f"<h1>{ttl}</h1>")


def load_published():
    """atlas name -> signature last published (the pre-atlas list of sprite names counts as none)"""
    p = json.load(open(PUBLISHED)) if os.path.exists(PUBLISHED) else {}
    return p if isinstance(p, dict) else {}


def mark_published(out):
    pend = json.load(open(f"{out}/pending.json"))
    D = json.load(open(f"{out}/data.json"))
    sigs = {f"{m}_{int(n):04d}.webp": s for m, M in D["models"].items() for n, s in M["atlas"].items()}
    published = load_published()
    sigs.update({M["spacetime"]["file"]: M["spacetime"]["sig"] for M in D["models"].values()
                 if "spacetime" in M})   # spacetime/<m>.webp, keyed by its path
    published.update({(p if p.startswith("spacetime/") else os.path.basename(p)):
                      sigs[p if p.startswith("spacetime/") else os.path.basename(p)] for p in pend})
    json.dump(published, open(PUBLISHED, "w"), indent=0)
    json.dump([], open(f"{out}/pending.json", "w"))
    print(f"marked {len(pend)} files published")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--mark-published", action="store_true")
    ap.add_argument("--nproc", type=int, default=4)
    ap.add_argument("--models", default=",".join(MAIN),
                    help="comma-separated models of this report [LGR4,R8]; e.g. R16 for its own page")
    ap.add_argument("--web", default=None,
                    help=f"tigress-web copy ('' to skip) [{WEB}, or {WEB}-<models> for other models]")
    a = ap.parse_args()
    models = a.models.split(",")
    if a.web is None:
        a.web = MODELS[models[0]].get("web") or (
            WEB if models == MAIN else WEB + "-" + "-".join(models).lower())
    if a.mark_published:
        mark_published(a.out)
    else:
        os.makedirs(a.out, exist_ok=True)
        open(os.path.join(a.out, "index.html"), "w").write(page_html(title(models), page_file(models)))
        names = build(a.out, a.nproc, a.web, models)
        if a.web:
            sync_web(a.out, names, a.web)
