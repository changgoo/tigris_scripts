#!/usr/bin/env python
"""Comparison report of the original 8 pc CRMHD TIGRESS-NCR run and its reruns.

--report v2 (default) compares the original run with v2 (shear-face limiter);
--report v3 compares the original run, v2 and v3 (split-face shear boundary).
Reads the history (.hst, .hst.phaseN), Athena stdout (out*.txt), loop timers
(.loop_time.txt) and the snapshot PNGs of the run directories, and writes

  <outdir>/index.html      standalone page (public_html)
  <outdir>/artifact.html   the same page without the document skeleton (claude.ai Artifact)
  <outdir>/cmp_<movie>.mp4 the runs' frames stacked (original on top), t >= restart
  <outdir>/cmp_<movie>.jpg poster of each movie
  <outdir>/stamp.txt       generation time and the last time of each run

Composited movie frames are cached in --workdir, so a rerun only adds the new frames.
Run it with the pyathena env python (numpy + PIL); ffmpeg comes from imageio_ffmpeg or
PATH. Every run of the job script tigress_ncr_crmhd_8pc_tc.slurm calls it through the
run directory's post_segment.sh after the snapshots of a segment are made.
"""
import argparse
import datetime
import glob
import json
import os
import re
import shutil
import subprocess

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------------------------------
# Code units of TIGRESS-NCR (src/microphysics/units.cpp): [L]=pc, [M]=m_H pc^3,
# [t]=pc/(km/s)
PC = 3.0856776e18
MH = 1.6738234e-24
MSUN = 1.98841e33
MYR = 3.15576e13
M_MSUN = MH * PC**3 / MSUN            # code mass in Msun
T_MYR = PC / 1e5 / MYR                # code time in Myr
E_ERG = MH * PC**3 * 1e10             # code energy in erg
AREA = 1024.0 * 1024.0                # Lx*Ly in pc^2
NZONES = 128 * 128 * 768
NRANKS = 384

# The 27 history columns the lgr4-crmhd-run build adds after x1flux_dIEN_right (its
# ray-tracing columns follow them). The v2 file has no header: every segment restarted.
EXTRA = (["dm_floor", "de_floor"] + [f"ds{i}_floor" for i in range(7)]
         + ["dec0_floor", "de_ceil"]
         + ["dm_x1i", "dm_x1o", "dm_x2i", "dm_x2o", "dm_x3i", "dm_x3o"]
         + [f"ds{i}_ceil" for i in range(7)] + ["m_sn", "m_sn_rw", "m_rw_launch"])
EXTRA_AFTER = "x1flux_dIEN_right"
# The CR source-term fallback columns that pgen-shared-tigress-v2 builds write after the
# problem generator's other columns, before the ray-tracing ones (v3 from its swap to
# that executable); earlier rows lack them.
CRSRC_BEFORE = "Ltot0"
NCRG = 1
CRSRC = (["de_crsrc", "n_crsrc_eg"]
         + [c for g in range(NCRG) for c in (f"dec{g}_crsrc", f"n{g}_crsrc")])

ALL_RUNS = {
    "orig": dict(key="orig", label="Original", name="crmhd-ncr-8pc",
                 dir="/scratch/gpfs/changgoo/tigress_ncr/crmhd-ncr-8pc",
                 eras=[(0.0, "no limiter", "09-22 build, Open MPI"),
                       (71.66, "no limiter", "c6172c369, Open MPI"),
                       (113.70, "hydro limiter ε=0.1", "dfccb803a, Open MPI"),
                       (135.62, "hydro limiter ε=0.1", "bd1dbd8d0, Open MPI")]),
    "v2": dict(key="v2", label="v2", name="crmhd-ncr-8pc-v2",
               dir="/projects/EOSTRIKE/TIGRESSPP-NCRCR/crmhd-ncr-8pc-v2",
               eras=[(71.66, "hydro + CR limiter ε=0.5",
                      "7ab66b084 (lgr4-crmhd-run), Intel MPI")]),
    "v3": dict(key="v3", label="v3", name="crmhd-ncr-8pc-v3",
               dir="/scratch/gpfs/changgoo/tigress_ncr/crmhd-ncr-8pc-v3",
               eras=[(71.66, "split face, no limiter",
                      "3837daa2f (crmhd-v3-run), Intel MPI"),
                     ("out.r2.txt", "split face (piece averages), no limiter",
                      "33f93068c (pgen-shared-tigress-v2 + shear-split), Intel MPI")]),
}
# An era whose start is a stdout file name starts at that file's first cycle; it is
# left out until the file exists (v3 swapped executables after its second segment).
# One entry per report. Windows: (name, start, end, note) in code time; a window
# compares the runs that reach past its start, up to the last time all of them reached.
REPORTS = {
    "v2": dict(runs=["orig", "v2"], template="crmhd_compare.html",
               outdir="/tigress/changgoo/public_html/claude/crmhd-ncr-8pc-v2-report",
               workdir="/scratch/gpfs/changgoo/tigress_ncr/report_work", width=1920,
               windows=[("71.7–113.7", 71.66, 113.70, "original without limiter"),
                        ("113.7–end", 113.70, 1e9, "original with hydro limiter ε=0.1")]),
    "v3": dict(runs=["orig", "v2", "v3"], template="crmhd_compare_v3.html",
               outdir="/tigress/changgoo/public_html/claude/crmhd-ncr-8pc-v3-report",
               workdir="/scratch/gpfs/changgoo/tigress_ncr/report_work_v3", width=1600,
               windows=[("71.7–113.7", 71.66, 113.70, "original without limiter"),
                        ("113.7–198.5", 113.70, 198.48, "original with hydro limiter ε=0.1"),
                        ("198.5–end", 198.48, 1e9, "after the original run's end")]),
}
RUNS = []      # the selected report's runs, set in main()
MOVIES = [("snapshot_ncr", "snapshot_ncr/snapshot.{n:05d}.png",
           "Projections and slices (snapshot_ncr)"),
          ("ncr_slices", "ncr_slices/{name}_{n:05d}.png", "x–z slices (ncr_slices)")]
PID = "TIGRESS_NCR"
PHASES = ["CNM", "UNM", "WNM", "WHIM", "HIM"]
MOVIE_MAX_BYTES = 14_000_000   # Artifact files must stay under 15 MB


# ---------------------------------------------------------------------------------------
def later_wins(t):
    """Mask of rows kept when a restart from an earlier checkpoint rewrites a stretch:
    a row survives only if every later row has a larger time."""
    fut = np.minimum.accumulate(t[::-1])[::-1]
    keep = np.ones(len(t), bool)
    keep[:-1] = t[:-1] < fut[1:]
    return keep


def header_names(path):
    names = None
    with open(path) as f:
        for line in f:
            if line.startswith("#") and "[1]=" in line:
                names = [m.group(1) for m in re.finditer(r"\[\d+\]=(\S+)", line)]
            elif not line.startswith("#") and names is not None:
                break
    return names


def load_rows(path):
    """History rows as a list of arrays (their width changes when a segment runs an
    executable that writes more columns)."""
    rows = []
    with open(path) as f:
        for line in f:
            if line.startswith("#") or not line.strip():
                continue
            rows.append(np.array(line.split(), float))
    return rows


def load_hst(path, ref_names=None):
    rows = load_rows(path)
    widths = {len(r) for r in rows}
    names = header_names(path)
    if names is not None and widths == {len(names)}:
        d = np.array(rows)
    else:
        names = list(ref_names)
        if max(widths) >= len(names) + len(EXTRA):
            i = names.index(EXTRA_AFTER) + 1
            names = names[:i] + EXTRA + names[i:]
        if len(names) + len(CRSRC) in widths:
            # rows without the CR fallback columns get NaN there
            j = names.index(CRSRC_BEFORE)
            rows = [r if len(r) > len(names) else
                    np.concatenate([r[:j], np.full(len(CRSRC), np.nan), r[j:]])
                    for r in rows]
            names = names[:j] + CRSRC + names[j:]
        if {len(r) for r in rows} != {len(names)}:
            raise RuntimeError(f"{path}: {sorted(widths)} columns, cannot map names")
        d = np.array(rows)
    d = d[later_wins(d[:, 0])]
    return {n: d[:, k] for k, n in enumerate(names)}


def load_loop_time(path):
    rows = []
    with open(path) as f:
        for line in f:
            kv = dict(p.split("=", 1) for p in line.strip().split(",") if "=" in p)
            try:
                rows.append({k: float(v) for k, v in kv.items()})
            except ValueError:
                continue
    keys = sorted(set().union(*rows))
    arr = {k: np.array([r.get(k, np.nan) for r in rows]) for k in keys}
    keep = later_wins(arr["time"])
    return {k: v[keep] for k, v in arr.items()}


def segments(rundir, lt):
    """One row per Athena stdout file, in run order."""
    files = sorted(glob.glob(f"{rundir}/out*.txt"),
                   key=lambda f: -1 if f.endswith("out.txt")
                   else int(re.search(r"out\.r(\d+)", f).group(1)))
    segs = []
    for f in files:
        first = last = None
        cpu = zcs = None
        walltime_stop = False
        with open(f, errors="replace") as fh:
            for line in fh:
                if line.startswith("cycle="):
                    m = re.match(r"cycle=(\d+) time=(\S+)", line)
                    if m:
                        c, t = int(m.group(1)), float(m.group(2))
                        if first is None:
                            first = (c, t)
                        last = (c, t)
                elif line.startswith("cpu time used"):
                    cpu = float(line.split("=")[1])
                elif line.startswith("zone-cycles/cpu_second"):
                    zcs = float(line.split("=")[1])
                elif "Terminating on wall-time limit" in line:
                    walltime_stop = True
        if first is None:
            continue
        age = datetime.datetime.now().timestamp() - os.path.getmtime(f)
        if cpu is not None:
            status = "walltime" if walltime_stop else "finished"
            wall, est = cpu, False
        else:
            status = "running" if age < 900 else "stopped early"
            # loop timers: rank-summed seconds per cycle, one row per 100 cycles
            m = (lt["ncycle"] > first[0]) & (lt["ncycle"] <= last[0])
            wall, est = float(np.nansum(lt["All"][m]) / NRANKS * 100), True
        ncyc = last[0] - first[0]
        segs.append(dict(file=os.path.basename(f), t0=first[1], t1=last[1],
                         cycles=ncyc, wall_h=wall / 3600, est=est, status=status,
                         zcs=(zcs if zcs is not None else
                              (NZONES * ncyc / wall if wall > 0 else None)),
                         myr_per_day=((last[1] - first[1]) * T_MYR / (wall / 86400)
                                      if wall > 0 else None)))
    return segs


# ---------------------------------------------------------------------------------------
def bin_edges(tmax, dt):
    return np.arange(0.0, tmax + dt, dt)


def binned(t, y, edges, how):
    idx = np.digitize(t, edges) - 1
    out = np.full(len(edges) - 1, np.nan)
    ok = (idx >= 0) & (idx < len(out)) & np.isfinite(y)
    if not ok.any():
        return out
    idx, y = idx[ok], y[ok]
    if how == "rate":          # per-output-interval sums -> rate per code time
        s = np.bincount(idx, y, len(out))
        n = np.bincount(idx, None, len(out))
        dt = edges[1] - edges[0]
        out = np.where(n > 0, s / dt, np.nan)
    elif how == "mean":
        s = np.bincount(idx, y, len(out))
        n = np.bincount(idx, None, len(out))
        out = np.where(n > 0, s / np.maximum(n, 1), np.nan)
    elif how in ("min", "max"):
        f = np.minimum if how == "min" else np.maximum
        init = np.inf if how == "min" else -np.inf
        out = np.full(len(out), init)
        f.at(out, idx, y)
        out[~np.isfinite(out)] = np.nan
    return out


def sig(a, n=4):
    """JSON-ready list rounded to n significant digits; NaN/inf -> None."""
    out = []
    for v in np.asarray(a, float):
        out.append(None if not np.isfinite(v) else float(f"{v:.{n}g}"))
    return out


# ---------------------------------------------------------------------------------------
# Series of the page. Each entry: id, group, title, unit, log, how, function of the
# history dict h (and phases ph) -> array per row. A run lacking a column gets None.
def phys_series():
    m = M_MSUN / AREA
    S = []

    def add(**kw):
        kw.setdefault("log", False)
        kw.setdefault("how", "mean")
        S.append(kw)
    add(id="sgas", title="Gas surface density", unit="M⊙ pc⁻²",
        f=lambda h, ph: h["mass"] * m)
    add(id="sstar", title="Stellar mass formed", unit="M⊙ pc⁻²",
        f=lambda h, ph: h["mstar"] * m)
    add(id="sfr10", title="SFR surface density (10 Myr)", unit="M⊙ kpc⁻² yr⁻¹",
        f=lambda h, ph: h["mstar10"] * M_MSUN / (AREA * 1e-6) / 10e6)
    add(id="sfr40", title="SFR surface density (40 Myr)", unit="M⊙ kpc⁻² yr⁻¹",
        f=lambda h, ph: h["mstar40"] * M_MSUN / (AREA * 1e-6) / 40e6)
    add(id="outflow", title="Cumulative mass through the z boundaries", unit="M⊙ pc⁻²",
        f=lambda h, ph: (h["mass_loss_upper"] - h["mass_loss_lower"]) * m)
    add(id="sigz", title="Mass-weighted vertical velocity dispersion", unit="km s⁻¹",
        f=lambda h, ph: np.sqrt(2 * h["3-KE"] / h["mass"]))
    e = E_ERG / AREA
    add(id="ekin", title="Kinetic energy", unit="erg pc⁻²", log=True,
        f=lambda h, ph: (h["1-KE"] + h["2-KE"] + h["3-KE"]) * e)
    add(id="eth", title="Thermal energy", unit="erg pc⁻²", log=True,
        f=lambda h, ph: (h["tot-E"] - h["1-KE"] - h["2-KE"] - h["3-KE"]
                         - h["1-ME"] - h["2-ME"] - h["3-ME"]) * e)
    add(id="emag", title="Magnetic energy", unit="erg pc⁻²", log=True,
        f=lambda h, ph: (h["1-ME"] + h["2-ME"] + h["3-ME"]) * e)
    add(id="ecr", title="Cosmic-ray energy", unit="erg pc⁻²", log=True,
        f=lambda h, ph: h["0-Ec"] * e)
    for k, p in enumerate(PHASES):
        add(id=f"ph{k+1}", title=f"{p} mass fraction", unit="", log=(p in ("HIM",)),
            f=(lambda k: lambda h, ph: ph[k] / h["mass"] if ph is not None else None)(k))
    add(id="fesc0", title="LyC escape fraction", unit="", how="ratio",
        f=lambda h, ph: (h.get("Lesc0"), h.get("Ltot0")))
    add(id="cool", title="Cooling rate", unit="erg s⁻¹ pc⁻²", log=True, how="rate",
        f=lambda h, ph: np.abs(h["e_cool"]) * E_ERG / AREA / (PC / 1e5))
    add(id="heat", title="Heating rate", unit="erg s⁻¹ pc⁻²", log=True, how="rate",
        f=lambda h, ph: np.abs(h["e_heat"]) * E_ERG / AREA / (PC / 1e5))
    return S


def err_series():
    S = []

    def add(**kw):
        kw.setdefault("log", True)
        kw.setdefault("how", "rate")
        kw.setdefault("v2only", False)
        S.append(kw)
    # rates are per code time ~ per Myr; the page labels them per Myr
    perMyr = 1 / T_MYR
    add(id="mass_added", title="Mass added by the velocity ceiling", unit="M⊙ Myr⁻¹",
        f=lambda h: h["mass_added"] * M_MSUN * perMyr)
    add(id="nbad_d", title="Ceiling cells (nbad_d)", unit="cells Myr⁻¹",
        f=lambda h: h["nbad_d"] * perMyr)
    add(id="e_floor_eos", title="Energy added by the pressure floor (e_floor_eos)",
        unit="erg Myr⁻¹", f=lambda h: h["e_floor_eos"] * E_ERG * perMyr)
    add(id="nbad_p", title="Pressure-floor cells (nbad_p)", unit="cells Myr⁻¹",
        f=lambda h: h["nbad_p"] * perMyr)
    add(id="nfofc", title="First-order flux corrections (nfofc)", unit="cells Myr⁻¹",
        f=lambda h: h["nfofc"] * perMyr)
    add(id="nfofc_ec", title="CR first-order flux corrections (nfofc_ec)",
        unit="cells Myr⁻¹", f=lambda h: h["nfofc_ec"] * perMyr)
    add(id="nbad_ec", title="CR energy-floor cells (nbad_ec)", unit="cells Myr⁻¹",
        f=lambda h: h["nbad_ec"] * perMyr)
    add(id="rho_min", title="Minimum density", unit="m_H cm⁻³", how="min",
        f=lambda h: h["rho_min"])
    add(id="temp_max", title="Maximum temperature", unit="K", how="max",
        f=lambda h: h["temp_max"])
    add(id="vel_max", title="Maximum speed", unit="km s⁻¹", how="max",
        f=lambda h: h["vel_max"])
    add(id="vA_max", title="Maximum Alfvén speed", unit="km s⁻¹", how="max",
        f=lambda h: h["vA_max"])
    add(id="ecr_min", title="Minimum CR energy density", unit="code", how="min",
        f=lambda h: h["ecr_min"])
    add(id="dm_floor", title="Mass added by the density floor (dm_floor)",
        unit="M⊙ Myr⁻¹", v2only=True, f=lambda h: h.get("dm_floor") * M_MSUN * perMyr
        if "dm_floor" in h else None)
    add(id="dec0_floor", title="CR energy added by the CR floor (dec0_floor)",
        unit="erg Myr⁻¹", v2only=True,
        f=lambda h: h["dec0_floor"] * E_ERG * perMyr if "dec0_floor" in h else None)
    add(id="de_ceil", title="Energy removed by the ceiling (−de_ceil)",
        unit="erg Myr⁻¹", v2only=True,
        f=lambda h: -h["de_ceil"] * E_ERG * perMyr if "de_ceil" in h else None)
    add(id="de_floor", title="Energy added by the floors (de_floor)",
        unit="erg Myr⁻¹", v2only=True,
        f=lambda h: h["de_floor"] * E_ERG * perMyr if "de_floor" in h else None)
    add(id="n0_crsrc", title="CR source-term fallbacks (n0_crsrc, v3 after the swap)",
        unit="cells Myr⁻¹",
        f=lambda h: h["n0_crsrc"] * perMyr if "n0_crsrc" in h else None)
    return S


PERF_KEYS = ["All", "TimeIntegratorTaskList", "SelfGravity", "Photchem", "RayT",
             "OpSplit", "Userwork"]


# ---------------------------------------------------------------------------------------
def window_stats(h, a, b):
    t = h["time"]
    m = (t > a) & (t <= b)
    if m.sum() < 2:
        return None
    T = (t[m][-1] - t[m][0]) * T_MYR
    efe = h["e_floor_eos"][m]
    top10 = np.sort(efe)[-10:].sum() / efe.sum() if efe.sum() > 0 else np.nan
    return dict(
        t0=float(t[m][0] * T_MYR), t1=float(t[m][-1] * T_MYR),
        mass_added=float(h["mass_added"][m].sum() * M_MSUN / T),
        mass_added_max=float(h["mass_added"][m].max() * M_MSUN),
        mass_added_p99=float(np.percentile(h["mass_added"][m], 99) * M_MSUN),
        nbad_d=float(h["nbad_d"][m].sum() / T),
        e_floor_eos=float(efe.sum() * E_ERG / T),
        e_floor_top10=float(top10),
        nbad_p_med=float(np.median(h["nbad_p"][m])),
        nfofc=float(h["nfofc"][m].sum() / T),
        nfofc_ec=float(h["nfofc_ec"][m].sum() / T),
        nbad_ec=float(h["nbad_ec"][m].sum() / T),
        rho_min=float(h["rho_min"][m].min()),
        vel_max=float(h["vel_max"][m].max()),
        temp_max=float(h["temp_max"][m].max()),
        sgas_end=float(h["mass"][m][-1] * M_MSUN / AREA),
        sstar_end=float(h["mstar"][m][-1] * M_MSUN / AREA),
        sfr10_mean=float(np.mean(h["mstar10"][m]) * M_MSUN / (AREA * 1e-6) / 10e6),
        outflow=float(((h["mass_loss_upper"] - h["mass_loss_lower"])[m][-1]
                       - (h["mass_loss_upper"] - h["mass_loss_lower"])[m][0])
                      * M_MSUN / AREA),
    )


def perf_window(lt, a, b):
    m = (lt["time"] > a) & (lt["time"] <= b)
    if m.sum() < 2:
        return None
    return {k: float(np.nanmean(lt[k][m]) / NRANKS) for k in PERF_KEYS if k in lt}


# ---------------------------------------------------------------------------------------
def ffmpeg_bin():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return shutil.which("ffmpeg")


def resolve_eras(run):
    eras = []
    for t0, lab, build in run["eras"]:
        if isinstance(t0, str):
            path = os.path.join(run["dir"], t0)
            if not os.path.exists(path):
                continue
            with open(path, errors="replace") as fh:
                m = next((re.match(r"cycle=\d+ time=(\S+)", line) for line in fh
                          if line.startswith("cycle=")), None)
            if m is None:
                continue
            t0 = float(m.group(1))
        eras.append((t0, lab, build))
    return eras


def era_label(run, t):
    lab = run["eras"][0][1]
    for t0, l, _ in run["eras"]:
        if t >= t0 - 1e-6:
            lab = l
    return lab


def build_movies(runs, workdir, outdir, width):
    """One frame per snapshot number from the restart on, the runs stacked in order.
    With two runs both must have the snapshot; with more, the frames follow the last
    (newest) run, and a run without that snapshot shows an empty tile."""
    from PIL import Image, ImageDraw, ImageFont
    import matplotlib
    font_path = os.path.join(os.path.dirname(matplotlib.__file__),
                             "mpl-data/fonts/ttf/DejaVuSans.ttf")
    font = ImageFont.truetype(font_path, 26)
    out = []
    t_start = runs[1]["eras"][0][0]
    for key, pattern, title in MOVIES:
        frames = []
        n = int(np.ceil(t_start))
        while True:
            paths = [os.path.join(r["dir"], pattern.format(n=n, name=r["name"])) for r in runs]
            have = [os.path.exists(p) for p in paths]
            if not (all(have) if len(runs) == 2 else have[-1]):
                break
            frames.append((n, [p if h else None for p, h in zip(paths, have)]))
            n += 1
        if not frames:
            continue
        cache = os.path.join(workdir, key)
        os.makedirs(cache, exist_ok=True)
        made = 0
        for n, paths in frames:
            dst = os.path.join(cache, f"{n:05d}.jpg")
            if os.path.exists(dst) and os.path.getmtime(dst) > max(
                    os.path.getmtime(p) for p in paths if p):
                continue
            tiles = []
            size = Image.open(paths[-1]).size
            for r, p in zip(runs, paths):
                if p:
                    im = Image.open(p).convert("RGB")
                else:
                    im = Image.new("RGB", size, (235, 235, 235))
                    ImageDraw.Draw(im).text((size[0] // 2 - 400, size[1] // 2 - 60),
                                            "no snapshot", fill=(120, 120, 120),
                                            font=ImageFont.truetype(font_path, 120))
                h = round(im.height * width / im.width)
                im = im.resize((width, h), Image.LANCZOS)
                bar = Image.new("RGB", (width, 40), (255, 255, 255))
                ImageDraw.Draw(bar).text(
                    (12, 6), f"{r['label']} ({r['name']}) · {era_label(r, n)}",
                    fill=(20, 20, 20), font=font)
                tiles += [bar, im]
            H = sum(t.height for t in tiles)
            H += H % 2
            canvas = Image.new("RGB", (width, H), (255, 255, 255))
            y = 0
            for t in tiles:
                canvas.paste(t, (0, y))
                y += t.height
            canvas.save(dst, quality=92)
            made += 1
        mp4 = os.path.join(outdir, f"cmp_{key}.mp4")
        poster = os.path.join(outdir, f"cmp_{key}.jpg")
        n_frames = len(frames)
        if made or not os.path.exists(mp4):
            ff = ffmpeg_bin()
            crf = 26
            while True:
                tmp = mp4 + ".tmp.mp4"
                cmd = [ff, "-y", "-loglevel", "error", "-framerate", "6",
                       "-pattern_type", "glob", "-i", os.path.join(cache, "*.jpg"),
                       "-c:v", "libx264", "-preset", "slow", "-crf", str(crf),
                       "-pix_fmt", "yuv420p", "-movflags", "+faststart", tmp]
                subprocess.run(cmd, check=True)
                if os.path.getsize(tmp) <= MOVIE_MAX_BYTES or crf >= 40:
                    os.replace(tmp, mp4)
                    break
                crf += 3
            im = Image.open(os.path.join(cache, f"{frames[-1][0]:05d}.jpg"))
            im.thumbnail((1280, 1280))
            im.save(poster, quality=80)
        out.append(dict(key=key, title=title, file=os.path.basename(mp4),
                        poster=os.path.basename(poster), n0=frames[0][0],
                        n1=frames[-1][0], nframes=n_frames,
                        mb=round(os.path.getsize(mp4) / 1e6, 1)))
    return out


# ---------------------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--report", choices=sorted(REPORTS), default="v2",
                    help="which report: its runs, template, windows and directories")
    ap.add_argument("--outdir", help="override the report's output directory")
    ap.add_argument("--workdir", help="override the report's frame-cache directory")
    ap.add_argument("--no-movies", action="store_true")
    ap.add_argument("--width", type=int, help="movie width in pixels")
    ap.add_argument("--dt", type=float, default=0.5, help="bin width (code time)")
    args = ap.parse_args()
    rep = REPORTS[args.report]
    args.outdir = args.outdir or rep["outdir"]
    args.workdir = args.workdir or rep["workdir"]
    args.width = args.width or rep["width"]
    RUNS[:] = [dict(ALL_RUNS[k], eras=resolve_eras(ALL_RUNS[k])) for k in rep["runs"]]
    os.makedirs(args.outdir, exist_ok=True)
    os.makedirs(args.workdir, exist_ok=True)

    ref_names = header_names(os.path.join(RUNS[0]["dir"], f"{PID}.hst"))
    H, PH, LT, SEG = {}, {}, {}, {}
    for r in RUNS:
        h = load_hst(os.path.join(r["dir"], f"{PID}.hst"), ref_names)
        H[r["key"]] = h
        ph = []
        for k in range(len(PHASES)):
            p = load_hst(os.path.join(r["dir"], f"{PID}.hst.phase{k+1}"),
                         header_names(os.path.join(RUNS[0]["dir"], f"{PID}.hst.phase{k+1}")))
            # align on the main history times
            ph.append(np.interp(h["time"], p["time"], p["mass"]))
        PH[r["key"]] = ph
        LT[r["key"]] = load_loop_time(os.path.join(r["dir"], f"{PID}.loop_time.txt"))
        SEG[r["key"]] = segments(r["dir"], LT[r["key"]])

    tmax = max(h["time"][-1] for h in H.values())
    edges = bin_edges(tmax, args.dt)
    x = (edges[:-1] + 0.5 * args.dt) * T_MYR
    data = dict(x=sig(x, 5), phys=[], err=[], perf=dict(x=None, series={}))

    def pack(defs, err):
        res = []
        for s in defs:
            item = dict(id=s["id"], title=s["title"], unit=s["unit"], log=s["log"],
                        v2only=s.get("v2only", False), y={})
            for r in RUNS:
                h = H[r["key"]]
                try:
                    y = s["f"](h) if err else s["f"](h, PH[r["key"]])
                except KeyError:
                    y = None
                if y is None:
                    continue
                if s["how"] == "ratio":
                    num, den = y
                    if num is None or den is None:
                        continue
                    a = binned(h["time"], num, edges, "mean")
                    b = binned(h["time"], den, edges, "mean")
                    yb = np.where(b > 0, a / np.where(b > 0, b, 1), np.nan)
                elif s["how"] == "rate":
                    # bin sums are per code time; the f() already converted to per Myr
                    yb = binned(h["time"], y, edges, "rate")
                else:
                    yb = binned(h["time"], y, edges, s["how"])
                if s["log"]:
                    yb = np.where(yb > 0, yb, np.nan)
                item["y"][r["key"]] = sig(yb)
            res.append(item)
        return res
    data["phys"] = pack(phys_series(), False)
    data["err"] = pack(err_series(), True)

    # loop timers, 1 code time bins, seconds per cycle per rank
    pedges = bin_edges(tmax, 1.0)
    data["perf"]["x"] = sig((pedges[:-1] + 0.5) * T_MYR, 5)
    for r in RUNS:
        lt = LT[r["key"]]
        data["perf"]["series"][r["key"]] = {
            k: sig(binned(lt["time"], lt[k] / NRANKS, pedges, "mean"))
            for k in PERF_KEYS if k in lt}

    t_common = min(h["time"][-1] for h in H.values())
    tables = []
    for name, a, b, note in rep["windows"]:
        keys = [r["key"] for r in RUNS if H[r["key"]]["time"][-1] > a]
        if len(keys) < 2:
            continue
        b = min([b] + [H[k]["time"][-1] for k in keys])
        tables.append(dict(name=name, note=note, a=a * T_MYR, b=b * T_MYR, runs=keys,
                           stats={k: window_stats(H[k], a, b) for k in keys},
                           perf={k: perf_window(LT[k], a, b) for k in keys}))

    movies = [] if args.no_movies else build_movies(RUNS, args.workdir, args.outdir,
                                                     args.width)
    if args.no_movies:   # keep what an earlier run made
        for key, _, title in MOVIES:
            mp4 = os.path.join(args.outdir, f"cmp_{key}.mp4")
            if os.path.exists(mp4):
                movies.append(dict(key=key, title=title, file=os.path.basename(mp4),
                                   poster=f"cmp_{key}.jpg", n0=None, n1=None, nframes=None,
                                   mb=round(os.path.getsize(mp4) / 1e6, 1)))

    now = datetime.datetime.now().astimezone()
    meta = dict(
        generated=now.strftime("%Y-%m-%d %H:%M %Z"),
        t_myr=T_MYR,
        runs=[dict(key=r["key"], label=r["label"], name=r["name"], dir=r["dir"],
                   t_last=float(H[r["key"]]["time"][-1] * T_MYR),
                   t_last_code=float(H[r["key"]]["time"][-1]),
                   eras=[dict(t=e[0] * T_MYR, t_code=e[0], label=e[1], build=e[2])
                         for e in r["eras"]],
                   segments=SEG[r["key"]],
                   dt=[float(np.nanmin(H[r["key"]]["dt"])),
                       float(np.nanmax(H[r["key"]]["dt"]))])
              for r in RUNS],
        t_common=float(t_common * T_MYR), tables=tables, movies=movies,
        zones=NZONES, ranks=NRANKS)
    data["meta"] = meta

    with open(os.path.join(HERE, rep["template"])) as f:
        page = f.read()
    blob = json.dumps(data, separators=(",", ":"), allow_nan=False).replace("</", "<\\/")
    page = page.replace("__REPORT_DATA__", blob)
    with open(os.path.join(args.outdir, "artifact.html"), "w") as f:
        f.write(page)
    with open(os.path.join(args.outdir, "index.html"), "w") as f:
        f.write('<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
                '<meta name="viewport" content="width=device-width, initial-scale=1, '
                'viewport-fit=cover">\n</head>\n<body>\n' + page + "\n</body>\n</html>\n")
    with open(os.path.join(args.outdir, "stamp.txt"), "w") as f:
        f.write(f"{meta['generated']} " + " ".join(
            f"{r['key']}={r['t_last_code']:.2f}" for r in meta["runs"]) + "\n")
    print(f"report written to {args.outdir} ({meta['generated']}); "
          + ", ".join(f"{r['key']} t={r['t_last_code']:.2f}" for r in meta["runs"]))


if __name__ == "__main__":
    main()
