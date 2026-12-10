#!/usr/bin/env python
"""Progress report of the December 2026 TIGRESS-NCR production runs (ncr-prod build).

Reads, for each run directory, the Athena stdout (out*.txt), the loop timers
(TIGRESS_NCR.loop_time.txt), the history (TIGRESS_NCR.hst, .hst.phaseN), the error files,
the snapshots and movies of the automatic post-processing (snapshot_ncr/, ncr_slices/,
movies/), and the Slurm queue, and writes

  <page>/index.html, <page>/data.json, <page>/img/*.jpg   the report (a claude.ai artifact)
  <public>/<run>_<movie>.mp4                             copies of the movies, linked from it

Run it with the pyathena env python (numpy + PIL):
  ~/.conda/envs/pyathena/bin/python prod_monitor.py [--suffix -dbg]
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

from crmhd_compare import (M_MSUN, T_MYR, E_ERG, header_names, load_rows,
                           later_wins, load_loop_time)

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = "/scratch/gpfs/changgoo/tigress_ncr"
PUBLIC_DIR = "/tigress/changgoo/public_html/claude/ncr-prod-2026-12"
PUBLIC_URL = "https://tigress-web.princeton.edu/~changgoo/claude/ncr-prod-2026-12"
PAGE_DIR = os.path.join(HERE, "ncr_prod_page")
PID = "TIGRESS_NCR"
TLIM = 500.0                     # athinput.tigress_ncr <time>/tlim (code units)
AREA = 1024.0 * 1024.0           # Lx*Ly in pc^2
PHASES = ["CNM", "UNM", "WNM", "WHIM", "HIM"]
RUNS = [
    dict(key="mhd", label="MHD", name="mhd-ncr-8pc", job="mhd-ncr-8pc",
         box="1024 × 1024 × 6144 pc", grid="128 × 128 × 768", nodes=4),
    # CRMHD: 16 pc to t = 500 (extended from 200 on 2026-12-09); its t = 100 restart file (t100/) is refined to 8 pc with tigris_tools
    dict(key="crmhd", label="CRMHD 16 pc", name="crmhd-ncr-16pc", job="crncr-16pc",
         box="1024 × 1024 × 12288 pc", grid="64 × 64 × 768", nodes=1, tlim=500.0),
    # CRMHD 8 pc: the 16 pc t = 150 restart file (00014) refined with tigris_tools, to t = 500
    dict(key="crmhd8", label="CRMHD 8 pc", name="crmhd-ncr-8pc-t150", job="crncr-8pc",
         box="1024 × 1024 × 12288 pc", grid="128 × 128 × 1536", nodes=8,
         hst_header="crmhd-ncr-16pc"),   # its history files have no header line
]
MOVIES = [("snapshot_ncr", "Projections and slices"), ("ncr_slices", "x–z slices")]
RATE_WINDOW_H = 6.0              # wall hours for the current speed


# ---------------------------------------------------------------------------------------
def load_hst(path, header_path=None):
    """header_path: a file with the same columns whose header to use when path has none
    (a run started from a restart file writes its history without a header)."""
    names = header_names(path)
    if not names and header_path and os.path.exists(header_path):
        names = header_names(header_path)
    rows = [r for r in load_rows(path) if names and len(r) == len(names)]
    if not rows:
        return None
    d = np.array(rows)
    d = d[later_wins(d[:, 0])]
    return {n: d[:, k] for k, n in enumerate(names)}


def tail_text(path, nbytes=200_000):
    with open(path, "rb") as f:
        f.seek(0, 2)
        size = f.tell()
        f.seek(max(0, size - nbytes))
        return f.read().decode(errors="replace")


def out_files(rundir):
    return sorted(glob.glob(f"{rundir}/out*.txt"),
                  key=lambda f: -1 if f.endswith("/out.txt")
                  else int(re.search(r"out\.r(\d+)", f).group(1)))


def last_cycle(path):
    m = None
    for m in re.finditer(r"^cycle=(\d+) time=(\S+) dt=(\S+)", tail_text(path, 64_000), re.M):
        pass
    return (int(m.group(1)), float(m.group(2)), float(m.group(3))) if m else None


def sh(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=60).stdout
    except Exception:
        return ""


def job_state(jobname):
    q = sh(["squeue", "-h", "-u", os.environ.get("USER", ""), "-n", jobname,
            "-o", "%i|%T|%M|%L|%R"]).split("\n")
    q = [l.split("|") for l in q if l.strip()]
    if q:
        jid, st, el, left, why = q[0]
        return dict(id=jid, state=st.lower(), elapsed=el, left=left,
                    reason=why if st != "RUNNING" else "", queued=len(q))
    a = sh(["sacct", "-n", "-X", "-P", "--name", jobname, "-S", "2026-12-02",
            "-o", "JobID,State,Elapsed,End,ExitCode"]).split("\n")
    a = [l.split("|") for l in a if l.strip()]
    a.sort(key=lambda l: l[3])          # by end time: job ids do not follow start order
    if a:
        jid, st, el, end, ex = a[-1]
        return dict(id=jid, state=st.split()[0].lower(), elapsed=el, left="",
                    reason=f"ended {end.replace('T', ' ')}, exit {ex}", queued=0)
    return dict(id="", state="none", elapsed="", left="", reason="no job", queued=0)


def dir_bytes(d):
    tot = 0
    for e in os.scandir(d):
        if e.is_file(follow_symlinks=False):
            tot += e.stat().st_size
        elif e.is_dir(follow_symlinks=False):
            for f in os.scandir(e.path):
                if f.is_file(follow_symlinks=False):
                    tot += f.stat().st_size
    return tot


def health(rundir):
    """Lines of the error files and stdout that point at trouble, newest last."""
    issues = []
    pat = re.compile(r"FATAL|[Ee]rror|\bnan\b|NaN|Segmentation|Abort|STALL|"
                     r"Killed|CANCELLED|oom", re.M)
    for f in sorted(glob.glob(f"{rundir}/err*.txt")) + out_files(rundir)[-1:]:
        text = tail_text(f)
        # the walltime stop (Athena exit code 3) makes srun report every node's tasks
        # and cancel the step: that is the normal end of a segment
        walltime = "Exited with exit code 3" in text
        for line in text.splitlines():
            if "DEBUG" in line or not pat.search(line):
                continue
            if walltime and ("Exited with exit code 3" in line
                             or "DUE TO TASK FAILURE" in line):
                continue
            issues.append(f"{os.path.basename(f)}: {line.strip()[:200]}")
    for d in glob.glob(f"{rundir}/stall_stacks.*"):
        msg = f"stall watchdog fired: {os.path.basename(d)}"
        summ = f"{d}/summary.txt"
        if os.path.exists(summ):  # the most common stack over the ranks
            lines = open(summ).read().splitlines()
            top = [l.strip() for l in lines[2:4] if l.strip()]
            msg += f" ({lines[1].split(';')[0]}; top: {' | '.join(top) or 'none'})"
        else:
            msg += " (no stack summary)"
        issues.append(msg)
    return issues[-12:]


def bin_series(t, ys, nbin=700):
    """Means over equal time bins (Myr); ys: dict name -> array or None."""
    tmax = t[-1]
    dtb = max(tmax / nbin, 0.01 / T_MYR * 5)
    edges = np.arange(t[0], tmax + dtb, dtb)
    idx = np.clip(np.digitize(t, edges) - 1, 0, len(edges) - 2)
    n = np.bincount(idx, minlength=len(edges) - 1)
    ok = n > 0
    out = {"t": rnd(((edges[:-1] + edges[1:]) / 2)[ok] * T_MYR)}
    for k, y in ys.items():
        if y is None:
            continue
        y = np.where(np.isfinite(y), y, 0.0)
        s = np.bincount(idx, y, minlength=len(edges) - 1)
        out[k] = rnd((s / np.maximum(n, 1))[ok])
    return out


# Top-level timers of the loop_time output, in plotting (stacking) order; their sum falls
# short of All by the untimed rest (NewDt, AMR, particle IDs, output, ...), shown as other.
# CRIntegrator is not a loop_time timer: it is the CR share of TimeIntegratorTaskList,
# from the per-task times of task_time.txt (see split_cr), and TimeIntegratorTaskList
# then holds the MHD rest.
PERF_TASKS = ["TimeIntegratorTaskList", "CRIntegrator", "SelfGravity", "RayT", "Photchem",
              "OpSplit", "Userwork"]


def cr_task_fraction(path):
    """CR share of the TimeIntegrator task list, by cycle, from <PID>.task_time.txt.

    Each record (every ncycle_out_timing cycles) gives the compute time of every task,
    summed over the MeshBlocks; the CR tasks are the ones with CR in their name
    (CalculateCRFlux, IntegrateCR, AddSourceTermsCR, CROpacity, the CR sends and
    boundaries). Returns (ncycle, fraction) or None when the file has no CR task."""
    if not os.path.exists(path):
        return None
    ncyc, frac = [], []
    cur = None
    with open(path) as f:
        for line in f:
            if line.startswith("#"):
                if cur and cur[1] > 0:
                    ncyc.append(cur[0])
                    frac.append(cur[2] / cur[1])
                m = re.match(r"# ncycle=(\d+), TaskList=TimeIntegrator,", line)
                cur = [int(m.group(1)), 0.0, 0.0] if m else None
            elif cur is not None:
                m = re.match(r"\s*(\w+), time=([^,]+),", line)
                if m:
                    v = float(m.group(2))
                    cur[1] += v
                    if "CR" in m.group(1):
                        cur[2] += v
    if cur and cur[1] > 0:
        ncyc.append(cur[0])
        frac.append(cur[2] / cur[1])
    if not ncyc or max(frac) == 0:
        return None
    ncyc, frac = np.array(ncyc, float), np.array(frac)
    keep = later_wins(ncyc)
    return ncyc[keep], frac[keep]


def split_cr(lt, crf):
    """Split the TimeIntegratorTaskList column of lt into MHD and CRIntegrator in place.

    The task times exclude the waiting inside the task list, so the wall time of the
    list is shared out in proportion to compute time."""
    if crf is None or "TimeIntegratorTaskList" not in lt:
        return
    fr = np.interp(lt["ncycle"], crf[0], crf[1], left=np.nan, right=crf[1][-1])
    fr = np.where(np.isfinite(fr), fr, np.nanmean(crf[1]))
    ti = lt["TimeIntegratorTaskList"]
    lt["CRIntegrator"] = ti * fr
    lt["TimeIntegratorTaskList"] = ti * (1 - fr)


def perf_series(lt, nbin=100):
    """Speed and wall seconds per cycle by timer, over equal bins of simulation time.

    A loop_time row covers the dn cycles since the previous row; X/Nblocks is the wall
    time per cycle of timer X over those cycles (the timers are summed over the blocks)."""
    t = lt["time"]
    dn = np.diff(lt["ncycle"], prepend=0)
    dt = np.diff(t, prepend=0.0)
    per = {k: np.nan_to_num(lt[k]) / lt["Nblocks"] for k in PERF_TASKS + ["All"] if k in lt}
    edges = np.linspace(0, t[-1], min(nbin, len(t)) + 1)
    idx = np.clip(np.digitize(t, edges) - 1, 0, len(edges) - 2)
    ncyc = np.bincount(idx, dn, minlength=len(edges) - 1)
    ok = ncyc > 0
    wall = np.bincount(idx, per["All"] * dn, minlength=len(edges) - 1)
    out = {"t": rnd(((edges[:-1] + edges[1:]) / 2)[ok] * T_MYR),
           "speed": rnd((np.bincount(idx, dt, minlength=len(edges) - 1) * T_MYR
                         / (wall / 86400))[ok]),
           "spc": rnd((wall / np.maximum(ncyc, 1))[ok])}
    rest = wall.copy()
    for k in PERF_TASKS:
        if k not in per:
            continue
        w = np.bincount(idx, per[k] * dn, minlength=len(edges) - 1)
        rest -= w
        out[k] = rnd((w / np.maximum(ncyc, 1))[ok])
    out["other"] = rnd((np.maximum(rest, 0) / np.maximum(ncyc, 1))[ok])
    return out


def rnd(a, n=4):
    return [None if not np.isfinite(v) else float(f"{v:.{n}g}") for v in np.asarray(a, float)]


def series(h, ph, cr):
    m = M_MSUN / AREA
    e = E_ERG / AREA
    ke = h["1-KE"] + h["2-KE"] + h["3-KE"]
    me = h["1-ME"] + h["2-ME"] + h["3-ME"]
    s = dict(
        sgas=h["mass"] * m,
        sstar=h["mstar"] * m,
        sfr10=h["mstar10"] * M_MSUN / (AREA * 1e-6) / 10e6,
        sfr40=h["mstar40"] * M_MSUN / (AREA * 1e-6) / 40e6,
        outflow=(h["mass_loss_upper"] - h["mass_loss_lower"]) * m,
        sigz=np.sqrt(2 * h["3-KE"] / h["mass"]),
        ekin=ke * e, eth=(h["tot-E"] - ke - me) * e, emag=me * e,
        ecr=h["0-Ec"] * e if cr else None,
        dt=h["dt"] * T_MYR * 1e3,
        nfofc=h["nfofc"], nbad_p=h["nbad_p"], nbad_d=h["nbad_d"],
        efloor=np.abs(h["e_floor_eos"]) * E_ERG,
        temp_max=h["temp_max"], vel_max=h["vel_max"], vA_max=h["vA_max"],
        rho_min=h["rho_min"],
        nfofc_ec=h["nfofc_ec"] if cr else None,
        nbad_ec=h["nbad_ec"] if cr else None,
    )
    if ph is not None:
        for k, p in enumerate(PHASES):
            if ph[k] is not None and len(ph[k]) == len(h["time"]):
                s[f"f_{p}"] = ph[k] / h["mass"]
    return s


def load_phases(rundir, t, hdrdir=None):
    out = []
    for k in range(len(PHASES)):
        hp = load_hst(f"{rundir}/{PID}.hst.phase{k+1}",
                      hdrdir and f"{hdrdir}/{PID}.hst.phase{k+1}") \
            if os.path.exists(f"{rundir}/{PID}.hst.phase{k+1}") else None
        out.append(np.interp(t, hp["time"], hp["mass"]) if hp else None)
    return out


def jpeg(src, dst, width=1600):
    from PIL import Image
    if os.path.exists(dst) and os.path.getmtime(dst) >= os.path.getmtime(src):
        return
    im = Image.open(src).convert("RGB")
    if im.width > width:
        im = im.resize((width, round(im.height * width / im.width)), Image.LANCZOS)
    im.save(dst, quality=82, optimize=True)


def latest_frame(rundir, sub):
    fs = glob.glob(f"{rundir}/{sub}/*.png")
    if not fs:
        return None, None
    f = max(fs, key=lambda p: int(re.findall(r"(\d+)\.png$", p)[0]))
    return f, int(re.findall(r"(\d+)\.png$", f)[0])


# ---------------------------------------------------------------------------------------
def run_report(run, suffix, img_dir, public_dir):
    rundir = f"{BASE}/{run['name']}{suffix}"
    tlim = run.get("tlim", TLIM)
    r = dict(key=run["key"], label=run["label"], name=run["name"] + suffix,
             box=run["box"], grid=run["grid"], nodes=run["nodes"],
             # debug tests were submitted as mhd-dbg / crmhd-dbg
             job=job_state(run["job"] if not suffix else f"{run['key']}{suffix}"),
             exists=os.path.isdir(rundir), tlim_myr=tlim * T_MYR)
    if not r["exists"]:
        return r
    outs = out_files(rundir)
    r["segments"] = len(outs)
    lc = last_cycle(outs[-1]) if outs else None
    if lc:
        r.update(cycle=lc[0], t_myr=lc[1] * T_MYR, dt_kyr=lc[2] * T_MYR * 1e3,
                 frac=lc[1] / tlim,
                 last_out_age_min=(datetime.datetime.now().timestamp()
                                   - os.path.getmtime(outs[-1])) / 60)
    lt_path = f"{rundir}/{PID}.loop_time.txt"
    if os.path.exists(lt_path):
        lt = load_loop_time(lt_path)
        split_cr(lt, cr_task_fraction(f"{rundir}/{PID}.task_time.txt"))
        if len(lt.get("time", [])) > 1:
            dn = np.diff(lt["ncycle"], prepend=0)
            wall = np.cumsum(lt["All"] / lt["Nblocks"] * dn) / 3600     # hours
            k0 = np.searchsorted(wall, wall[-1] - RATE_WINDOW_H)
            k0 = min(k0, len(wall) - 2)
            rate = (lt["time"][-1] - lt["time"][k0]) * T_MYR / (wall[-1] - wall[k0]) * 24
            r.update(wall_h=float(wall[-1]), rate_myr_day=float(rate),
                     rate_window_h=float(wall[-1] - wall[k0]),
                     s_per_cycle=float(np.mean(lt["All"][k0:] / lt["Nblocks"][k0:])))
            if rate > 0 and lc:
                r["eta_days"] = (tlim - lc[1]) * T_MYR / rate
            perf = {}
            for k in PERF_TASKS:
                if k in lt:
                    perf[k] = float(np.nanmean(lt[k][k0:]) / np.nanmean(lt["All"][k0:]))
            r["perf"] = perf
            r["perf_series"] = perf_series(lt)
    rsts = sorted(glob.glob(f"{rundir}/{PID}.[0-9]*.rst"))
    r["last_rst"] = os.path.basename(rsts[-1]) if rsts else None
    r["disk_gb"] = dir_bytes(rundir) / 1e9
    r["issues"] = health(rundir)
    # history
    hp = f"{rundir}/{PID}.hst"
    hdrdir = f"{BASE}/{run['hst_header']}" if run.get("hst_header") else None
    h = load_hst(hp, hdrdir and f"{hdrdir}/{PID}.hst") if os.path.exists(hp) else None
    if h is not None and len(h["time"]) > 2:
        cr = "0-Ec" in h
        s = series(h, load_phases(rundir, h["time"], hdrdir), cr)
        r["hst"] = bin_series(h["time"], s)
        r["now"] = {k: rnd([v[-1]])[0] for k, v in s.items() if v is not None}
        w = h["time"] > h["time"][-1] - 10 / T_MYR        # last 10 Myr
        r["recent"] = {k: rnd([np.nanmean(v[w])])[0] for k, v in s.items() if v is not None}
    # frames and movies
    r["frames"] = []
    for sub, title in MOVIES:
        f, n = latest_frame(rundir, sub)
        if f:
            dst = os.path.join(img_dir, f"{run['key']}_{sub}.jpg")
            jpeg(f, dst)
            r["frames"].append(dict(sub=sub, title=title, num=n,
                                    img=f"img/{os.path.basename(dst)}",
                                    count=len(glob.glob(f"{rundir}/{sub}/*.png"))))
    r["movies"] = []
    for sub, title in MOVIES:
        src = f"{rundir}/movies/{run['name']}{suffix}_{sub}.mp4"
        if not os.path.exists(src):
            continue
        dst = os.path.join(public_dir, os.path.basename(src))
        if not os.path.exists(dst) or os.path.getmtime(dst) < os.path.getmtime(src):
            shutil.copy2(src, dst)
            os.chmod(dst, 0o644)
        r["movies"].append(dict(title=title, url=f"{PUBLIC_URL}/{os.path.basename(src)}",
                                mb=round(os.path.getsize(src) / 1e6, 1),
                                updated=datetime.datetime.fromtimestamp(
                                    os.path.getmtime(src)).strftime("%Y-%m-%d %H:%M")))
    return r


def build_commit():
    info = os.path.join(HERE, "..", "stellar", "tigris_ncr_crmhd-fft-icpx-prod.buildinfo")
    try:
        for line in open(info):
            if line.startswith("commit:"):
                return line.split()[1][:9]
    except OSError:
        pass
    return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--suffix", default="", help="run-directory suffix, e.g. -dbg")
    ap.add_argument("--page", default=PAGE_DIR)
    a = ap.parse_args()
    img_dir = os.path.join(a.page, "img")
    os.makedirs(img_dir, exist_ok=True)
    os.makedirs(PUBLIC_DIR, exist_ok=True)
    os.chmod(PUBLIC_DIR, 0o755)
    now = datetime.datetime.now()
    data = dict(generated=now.strftime("%Y-%m-%d %H:%M %Z").strip(),
                generated_iso=now.isoformat(timespec="minutes"),
                commit=build_commit(), suffix=a.suffix, public=PUBLIC_URL,
                runs=[run_report(r, a.suffix, img_dir, PUBLIC_DIR) for r in RUNS])
    # drop images of frames the page no longer shows (e.g. a run started over)
    shown = {os.path.basename(fr["img"]) for r in data["runs"] for fr in r.get("frames", [])}
    for f in glob.glob(os.path.join(img_dir, "*.jpg")):
        if os.path.basename(f) not in shown:
            os.remove(f)
    with open(os.path.join(a.page, "data.json"), "w") as f:
        json.dump(data, f, separators=(",", ":"))
    shutil.copy(os.path.join(HERE, "prod_monitor.html"), os.path.join(a.page, "index.html"))
    for r in data["runs"]:
        print(f"{r['label']:6s} {r['job']['state']:10s} t={r.get('t_myr', 0):8.2f} Myr "
              f"rate={r.get('rate_myr_day', 0):6.2f} Myr/day issues={len(r.get('issues', []))}")


if __name__ == "__main__":
    main()
