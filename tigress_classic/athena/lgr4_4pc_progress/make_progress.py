"""Progress data for the LGR4 CRMHD 4 pc tigress_cr_prod run on NASA Athena (t = 550 -> TLIM).

    python make_progress.py                     # rebuild OUT (data.json, index.html, slices/)
    python make_progress.py --mark-published    # after publishing the files in OUT/pending.json
    python make_progress.py --render            # in a PBS job (render_frames.pbs): a sprite for
                                                # every prim dump, then the movies

Writes OUT/data.json (status, PBS segments, speed, cost, disk, history series, slice index),
copies page.html next to it as OUT/index.html, and renders slice sprites (nH, T, Bx, Pc; the
renderer of ../../lgr4_mortar_progress/slices.py) of every 5th prim dump and the latest one.
--render (PBS) renders every prim dump and builds one animated WebP per field, OUT/movies/<f>.webp,
with the time stamped on each frame; the page build lists them from OUT/movies/index.json.
Sprites are cached in SPRITES; OUT/pending.json lists the files not published yet (the artifact
keeps files a publish leaves out). PBS keeps finished jobs only for a few days, so the segments
seen are cached in STATE. Run on a login node with ~/myenv/bin/python (h5py, PIL, matplotlib).
"""
import argparse
import datetime as dt
import glob
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import time
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "lgr4_mortar_progress"))
RUN = "/nobackup/ckim14/tigress_classic/LGR4-crmhd-4pc-crprod-t550"
JOBNAME = "LGR4-cr4cp"
BASE = "/nobackup/ckim14/tigress_classic/lgr4_4pc_progress"
OUT, SPRITES, STATE = f"{BASE}/site", f"{BASE}/sprites", f"{BASE}/state.json"
PUBLISHED = f"{BASE}/published.json"
T0, NCELL, NODES, SBU_RATE = 550.0, 256 * 256 * 3072, 24, 12.19
QUOTA_SOFT, QUOTA_HARD = 3 * 2**40, 5 * 2**40   # bytes; fallback (lfs quota reports KiB: 3 / 5 TiB)
MU, TU, AREA = 50 / 2021.69, 0.9778, 1024.0 ** 2   # Msun per code mass, Myr per code time, pc^2
SLICE_EVERY = 5
MOVIE_FPS = 8
TIMERS = ["TimeIntegratorTaskList", "OpSplit", "SelfGravity", "AssignNewParticleIDs", "NewDt",
          "MassReturn", "Userwork"]


def sh(cmd):
    try:
        return subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=120).stdout
    except Exception:
        return ""


def read_hst(fname):
    names, rows = None, []
    for line in open(fname):
        if line.startswith("# ["):
            names = re.findall(r"\[\d+\]=(\S+)", line)
        elif not line.startswith("#") and line.strip():
            rows.append(line.split())
    n = len(names)
    d = np.array([[float(x) for x in r[:n]] for r in rows if len(r) >= n])
    t = d[:, 0]
    keep, tmin = np.zeros(len(t), bool), np.inf
    for i in range(len(t) - 1, -1, -1):   # the last-written row for each time (restarts overwrite)
        if t[i] < tmin:
            keep[i], tmin = True, t[i]
    return {k: d[keep, i] for i, k in enumerate(names)}


def reduce(fname, width):
    """bin averages of width `width` from T0 (rates per cell update, surface densities in Msun)"""
    h = read_hst(fname)
    m0 = h["time"] > T0
    h = {k: v[m0] for k, v in h.items()}
    t = h["time"]
    keys = ["t", "Sgas", "Ssfr", "outflow", "Ec", "ME", "KE", "Eth", "mceil", "nbad_d",
            "nbad_p", "nfofc", "nfofc_ec", "dm_floor"]
    S = {k: [] for k in keys}
    if len(t) < 3:
        return S
    dtc = np.diff(np.r_[T0, t])
    cum = h["mass_loss_upper"] - h["mass_loss_lower"]
    for a in np.arange(T0, t[-1] - width + 1e-6, width):
        m = (t > a) & (t <= a + width + 1e-9)
        if m.sum() < 3:
            continue
        idx = np.where(m)[0]
        sp = dtc[m].sum()
        upd = (dtc[m] / h["dt"][m]).sum() * NCELL
        s = lambda k: h[k][m].sum()
        mean = lambda k: h[k][m].mean()
        M = mean("mass")
        ke = mean("1-KE") + mean("2-KE") + mean("3-KE")
        me = mean("1-ME") + mean("2-ME") + mean("3-ME")
        i0 = idx[0] - 1 if idx[0] > 0 else idx[0]
        S["t"].append(a + width / 2)
        S["Sgas"].append(M * MU / AREA)
        S["Ssfr"].append(mean("mstar10") * MU / 1e7 / (AREA / 1e6))
        S["outflow"].append((cum[idx[-1]] - cum[i0]) / max(t[idx[-1]] - t[i0], 1e-9)
                            * MU / (TU * 1e6) / (AREA / 1e6))
        S["Ec"].append(mean("0-Ec"))
        S["ME"].append(me)
        S["KE"].append(ke)
        S["Eth"].append(mean("tot-E") - ke - me)
        S["mceil"].append(s("mass_added") / sp / M)
        S["dm_floor"].append(s("dm_floor") / sp / M)
        for k in ("nbad_d", "nbad_p", "nfofc", "nfofc_ec"):
            S[k].append(s(k) / upd)
    return {k: [float(f"{x:.{7 if k == 't' else 4}g}") for x in v] for k, v in S.items()}


def cycles(fname):
    first = last = None
    with open(fname, errors="replace") as f:
        for line in f:
            if line.startswith("cycle="):
                m = re.match(r"cycle=(\d+) time=(\S+) dt=(\S+)", line)
                if m:
                    rec = (int(m.group(1)), float(m.group(2)), float(m.group(3)))
                    first, last = first or rec, rec
    return first, last


def hours(s):
    m = re.match(r"(\d+):(\d+):(\d+)", s or "")
    return int(m.group(1)) + int(m.group(2)) / 60 + int(m.group(3)) / 3600 if m else None


def pbs_jobs():
    """this run's PBS jobs (queued, running, finished), merged into the cache STATE"""
    st = json.load(open(STATE)) if os.path.exists(STATE) else {"jobs": {}}
    ids = [m.group(1) for m in re.finditer(r"^(\d+)\.", sh("qstat -x -u ckim14"), re.M)]
    for num in ids:
        f = sh(f"qstat -x -f {num}")
        get = lambda k: (re.search(rf"^\s*{re.escape(k)} = (.*)$", f, re.M) or [None, None])[1]
        if get("Job_Name") != JOBNAME:
            continue
        j = st["jobs"].get(num, {})
        j.update({"job": num, "state": get("job_state"), "queue": get("queue"),
                  "start": get("stime"), "end": get("obittime"),
                  "elapsed": get("resources_used.walltime") or j.get("elapsed"),
                  "walltime": get("Resource_List.walltime"),
                  "nodes": int((get("Resource_List.select") or "0").split(":")[0] or 0),
                  "exit": get("Exit_status"), "comment": get("comment")})
        st["jobs"][num] = j
    os.makedirs(BASE, exist_ok=True)
    json.dump(st, open(STATE, "w"), indent=1)
    return sorted(st["jobs"].values(), key=lambda j: int(j["job"]))


def segments(jobs):
    """PBS jobs that started, matched in order to out.txt, out.r1.txt, ..."""
    outs = sorted(glob.glob(f"{RUN}/out*.txt"),
                  key=lambda f: -1 if f.endswith("/out.txt") else int(re.findall(r"\.r(\d+)\.", f)[0]))
    started = [j for j in jobs if j.get("start")]
    segs = []
    for i, j in enumerate(started):
        s = dict(j, t0=None, t1=None, cycle=None, dt=None)
        if i < len(outs):
            first, last = cycles(outs[i])
            if first:
                s.update(t0=first[1], t1=last[1], cycle=last[0], dt=last[2])
        hrs = hours(s.get("elapsed"))
        s["sbu"] = round(hrs * (s.get("nodes") or NODES) * SBU_RATE, 1) if hrs else None
        s["rate"] = (s["t1"] - s["t0"]) / hrs if s["t0"] is not None and hrs and hrs > 0.3 else None
        segs.append(s)
    segs += [dict(j, t0=None, t1=None, cycle=None, dt=None, sbu=None, rate=None)
             for j in jobs if not j.get("start")]
    return segs


def timers():
    """median per-cycle seconds of each loop timer (summed over ranks / ranks) over the last
    20 samples, and the s/cycle series"""
    fn = f"{RUN}/TIGRESS.loop_time.txt"
    if not os.path.exists(fn):
        return None
    rows = []
    for line in open(fn):
        d = dict(kv.split("=", 1) for kv in line.strip().split(",") if "=" in kv)
        if "All" in d:
            rows.append(d)
    rows = rows[1:]   # the first sample includes the start-up
    if not rows:
        return None
    nb = float(rows[-1]["Nblocks"])
    last = rows[-20:]
    med = lambda k: float(np.median([float(r.get(k, 0)) for r in last])) / nb
    series = [(float(r["time"]), float(r["All"]) / nb) for r in rows]
    step = max(1, len(series) // 400)
    return {"all": med("All"), "parts": {k: med(k) for k in TIMERS},
            "series": [[round(t, 3), round(v, 4)] for t, v in series[::step]]}


def disk():
    q = sh("lfs quota -u ckim14 /nobackupp17").splitlines()
    used, soft, hard = None, QUOTA_SOFT, QUOTA_HARD
    for l in q:   # kbytes quota limit (KiB)
        p = l.split()
        if p and p[0].endswith("/nobackupp17") and len(p) > 3:
            used, soft, hard = (float(x.rstrip("*")) * 1024 for x in p[1:4])
    run = sh(f"du -s --block-size=1 {RUN}").split()
    kinds = {}
    for pat, lab in (("*.out2.*.athdf", "prim"), ("*.out7.*.athdf", "uov"), ("*.rst", "restart"),
                     ("*.parbin", "parbin"), ("*.zprof", "zprof")):
        fs = glob.glob(f"{RUN}/{pat}")
        kinds[lab] = {"n": len(fs), "bytes": sum(os.path.getsize(f) for f in fs)}
    rst = []
    for f in sorted(glob.glob(f"{RUN}/TIGRESS.*.rst")):
        try:
            b = open(f, "rb").read(1 << 20)
            p = b.index(b"\n", b.index(b"<par_end>")) + 1
            rst.append([os.path.basename(f), round(struct.unpack("d", b[p + 120:p + 128])[0], 3)])
        except Exception:
            rst.append([os.path.basename(f), None])
    return {"used": used, "soft": soft, "hard": hard,
            "run": float(run[0]) if run else None, "kinds": kinds, "rst": rst}


def tlim_of():
    try:
        for line in open(f"{RUN}/athinput.runtime"):
            m = re.match(r"\s*tlim\s*=\s*(\S+)", line)
            if m:
                return float(m.group(1))
    except OSError:
        pass
    return 650.0


def _sprite(job):
    import slices
    from PIL import Image
    prefix, f, fields = job
    try:
        snap = slices.Snapshot(f)
        try:
            imgs = [slices.strip(snap, fld) for fld in fields]
        finally:
            snap.close()
        w, h = imgs[0].size
        out = Image.new("RGBA", (w, h * len(imgs)), (0, 0, 0, 0))
        for k, im in enumerate(imgs):
            out.paste(im, (0, k * h))
        out.save(f"{SPRITES}/{prefix}.webp", "WEBP", quality=86, method=6)
        return prefix, None
    except Exception as e:   # a dump being written or unreadable: try next time
        return prefix, str(e)


def render_all(nproc=32):
    """a sprite for every finished prim dump (PBS job: each reads ~1% of a 20 GB file)"""
    from multiprocessing import Pool
    os.makedirs(SPRITES, exist_ok=True)
    fields = ["nH", "T", "Bx", "Pc"]
    num = lambda f: int(re.findall(r"out2\.(\d+)\.athdf$", f)[0])
    dumps = {num(f): f for f in glob.glob(f"{RUN}/TIGRESS.out2.*.athdf")
             if time.time() - os.path.getmtime(f) > 300}
    todo = [(f"t{n:04d}", dumps[n], fields) for n in sorted(dumps)
            if not os.path.exists(f"{SPRITES}/t{n:04d}.webp")]
    print(f"rendering {len(todo)} sprites of {len(dumps)} dumps", flush=True)
    if todo:
        with Pool(min(nproc, len(todo))) as pool:
            for prefix, err in pool.imap_unordered(_sprite, todo):
                print(f"sprite {prefix} {'skipped: ' + err if err else 'ok'}", flush=True)


def build_movies():
    """one animated WebP per field from all sprites, with t (code units and Myr) stamped"""
    from PIL import Image, ImageDraw, ImageFont
    fields = ["nH", "T", "Bx", "Pc"]
    frames = sorted(glob.glob(f"{SPRITES}/t*.webp"))
    if len(frames) < 2:
        return
    ts = [int(os.path.basename(f)[1:5]) for f in frames]
    os.makedirs(f"{OUT}/movies", exist_ok=True)
    font = ImageFont.load_default(size=22)
    for k, fld in enumerate(fields):
        imgs = []
        for t, f in zip(ts, frames):
            im = Image.open(f).convert("RGB")
            h = im.height // len(fields)
            fr = im.crop((0, k * h, im.width, (k + 1) * h))
            ImageDraw.Draw(fr).text((10, 8), f"t = {t}  ({t * TU:.0f} Myr)", font=font,
                                    fill="white", stroke_width=3, stroke_fill="black")
            imgs.append(fr)
        imgs[0].save(f"{OUT}/movies/{fld}.webp", "WEBP", save_all=True, append_images=imgs[1:],
                     duration=round(1000 / MOVIE_FPS), loop=0, quality=80, method=4)
        print(f"movie {fld}: {len(imgs)} frames, "
              f"{os.path.getsize(f'{OUT}/movies/{fld}.webp') / 1e6:.1f} MB", flush=True)
    gaps = [b for a, b in zip(ts, ts[1:]) if b - a != 1]
    json.dump({"fields": fields, "n": len(ts), "t0": ts[0], "t1": ts[-1], "fps": MOVIE_FPS,
               "gaps": gaps, "built": dt.datetime.now().astimezone().isoformat(timespec="minutes")},
              open(f"{OUT}/movies/index.json", "w"))
    # the movies change in place: always republish them after a rebuild
    _add_pending([f"movies/{f}.webp" for f in fields])


def _add_pending(paths):
    mp = f"{OUT}/movies/pending.json"
    old = json.load(open(mp)) if os.path.exists(mp) else []
    old = [p if "/" in p else f"movies/{p}.webp" for p in old]   # older entries: field names
    json.dump(sorted(set(old) | set(paths)), open(mp, "w"))


PP_TITLES = {"cr_snapshot": "CR snapshot: midplane and edge-on slices",
             "cr_slices": "CR slices: edge-on slices of n_H, T, v_z, σ_∥, v, v_A,i, v_cr and pressures",
             "cr_snapshot_prj": "CR snapshot: projections",
             "snapshot": "Snapshot: surface density, projections and slices with star particles"}


def web_movies():
    """web copies (1920 px wide, H.264, faststart) of plot_slices.py's RUNDIR/movies/*.mp4"""
    import imageio_ffmpeg
    exe = imageio_ffmpeg.get_ffmpeg_exe()
    os.makedirs(f"{OUT}/movies", exist_ok=True)
    out, new = [], []
    base = os.path.basename(RUN)
    for src in sorted(glob.glob(f"{RUN}/movies/*.mp4")):
        key = os.path.basename(src)[len(base) + 1:-4] if os.path.basename(src).startswith(base) \
            else os.path.basename(src)[:-4]
        dst = f"{OUT}/movies/pp_{key}.mp4"
        if not os.path.exists(dst) or os.path.getmtime(dst) < os.path.getmtime(src):
            r = subprocess.run([exe, "-y", "-loglevel", "error", "-i", src, "-vf",
                                "scale='min(1920,iw)':-2", "-c:v", "libx264", "-crf", "26",
                                "-preset", "slow", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                                "-an", dst], capture_output=True, text=True)
            if r.returncode:
                print(f"web movie {key} failed: {r.stderr[-400:]}", flush=True)
                continue
            new.append(f"movies/pp_{key}.mp4")
            print(f"web movie {key}: {os.path.getsize(dst) / 1e6:.1f} MB", flush=True)
        out.append({"key": key, "file": f"movies/pp_{key}.mp4", "title": PP_TITLES.get(key, key),
                    "size": os.path.getsize(dst), "updated": dt.datetime.fromtimestamp(
                        os.path.getmtime(src)).astimezone().isoformat(timespec="minutes")})
    json.dump(out, open(f"{OUT}/movies/pp.json", "w"))
    if new:
        _add_pending(new)


def update_slices(nproc=6):
    from multiprocessing import Pool
    from matplotlib import colormaps
    import slices
    fields = ["nH", "T", "Bx", "Pc"]
    os.makedirs(SPRITES, exist_ok=True)
    os.makedirs(f"{OUT}/slices", exist_ok=True)
    num = lambda f: int(re.findall(r"out2\.(\d+)\.athdf$", f)[0])
    dumps = {num(f): f for f in glob.glob(f"{RUN}/TIGRESS.out2.*.athdf")
             if time.time() - os.path.getmtime(f) > 300}
    want = sorted(n for n in dumps if n % SLICE_EVERY == 0)
    if dumps and max(dumps) not in want:
        want.append(max(dumps))
    todo = [(f"t{n:04d}", dumps[n], fields) for n in want
            if not os.path.exists(f"{SPRITES}/t{n:04d}.webp")]
    if todo:
        print(f"rendering {len(todo)} sprites")
        with Pool(min(nproc, len(todo))) as pool:
            for prefix, err in pool.imap_unordered(_sprite, todo):
                if err:
                    print(f"sprite {prefix} skipped: {err}")
    have = sorted(int(os.path.basename(f)[1:5]) for f in glob.glob(f"{SPRITES}/t*.webp"))
    # keep every 5th time and the latest; an older 'latest' drops out of the page
    times = [n for n in have if n % SLICE_EVERY == 0 or n == max(have)]
    for n in times:
        nm = f"t{n:04d}.webp"
        if not os.path.exists(f"{OUT}/slices/{nm}"):
            shutil.copy(f"{SPRITES}/{nm}", f"{OUT}/slices/{nm}")
    published = set(json.load(open(PUBLISHED))) if os.path.exists(PUBLISHED) else set()
    pend = [f"slices/t{n:04d}.webp" for n in times if f"t{n:04d}.webp" not in published]
    mp = f"{OUT}/movies/pending.json"
    if os.path.exists(mp):
        pend += [p if "/" in p else f"movies/{p}.webp" for p in json.load(open(mp))]
    json.dump(pend, open(f"{OUT}/pending.json", "w"))
    meta = {}
    for fld in fields:
        cmap, lo, hi, log = slices.ALL_FIELDS[fld]
        cm = colormaps[cmap]
        stops = ["#%02x%02x%02x" % tuple(int(255 * c) for c in cm(u)[:3]) for u in np.linspace(0, 1, 11)]
        meta[fld] = {"lo": lo, "hi": hi, "log": bool(log), "stops": stops}
    return {"times": times, "fields": meta, "sprite": fields, "zcrop": slices.ZCROP}


def mark_published():
    pend = json.load(open(f"{OUT}/pending.json"))
    published = set(json.load(open(PUBLISHED))) if os.path.exists(PUBLISHED) else set()
    published |= {os.path.basename(p) for p in pend}
    json.dump(sorted(published), open(PUBLISHED, "w"))
    json.dump([], open(f"{OUT}/pending.json", "w"))
    if os.path.exists(f"{OUT}/movies/pending.json"):
        json.dump([], open(f"{OUT}/movies/pending.json", "w"))
    print(f"marked {len(pend)} files published")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mark-published", action="store_true")
    ap.add_argument("--render", action="store_true", help="PBS: all sprites, then the movies")
    a = ap.parse_args()
    if a.mark_published:
        return mark_published()
    if a.render:
        render_all()
        build_movies()
        return web_movies()
    os.makedirs(OUT, exist_ok=True)
    now = dt.datetime.now().astimezone()
    tlim = tlim_of()
    jobs = pbs_jobs()
    segs = segments(jobs)
    live = [s for s in segs if s.get("state") in ("R", "Q", "H")]
    done = [s for s in segs if s.get("t1") is not None]
    last = done[-1] if done else {}
    tnow = last.get("t1") or T0
    rate = next((s["rate"] for s in reversed(segs) if s.get("rate")), None)
    status = {"R": "running", "Q": "queued", "H": "held"}.get(live[0]["state"]) if live else \
        ("finished" if tnow >= tlim - 0.01 else "stopped")
    eta_h = (tlim - tnow) / rate if rate and status in ("running", "queued", "held") else None
    sbu_used = sum(s["sbu"] or 0 for s in segs)
    tm = timers()
    width = 1.0 if tnow - T0 >= 10 else 0.1
    data = {
        "updated": now.isoformat(timespec="minutes"),
        "run": {"dir": RUN, "t0": T0, "tlim": tlim, "t": tnow, "cycle": last.get("cycle"),
                "dt": last.get("dt"), "nodes": NODES, "ranks": 6144},
        "status": status, "rate": rate, "eta_h": eta_h,
        "sbu": {"used": round(sbu_used, 1), "rate": SBU_RATE,
                "remaining": round(eta_h * NODES * SBU_RATE, 0) if eta_h else None,
                "balance": (lambda m: float(m.group(1)) if m else None)(
                    re.search(r"s2800\s+\S+\s+\S+\s+\S+\s+\S+\s+\S+\s+([\d.]+)", sh("acct_ytd")))},
        "segments": segs,
        "timers": tm,
        "disk": disk(),
        "bin": width,
        "series": reduce(f"{RUN}/TIGRESS.hst", width) if os.path.exists(f"{RUN}/TIGRESS.hst") else {},
        "slices": update_slices(),
        "movies": (json.load(open(f"{OUT}/movies/index.json"))
                   if os.path.exists(f"{OUT}/movies/index.json") else None),
        "ppmovies": (json.load(open(f"{OUT}/movies/pp.json"))
                     if os.path.exists(f"{OUT}/movies/pp.json") else []),
    }
    bi = f"{RUN}/tigris_crmhd-blockfft-gcc-tigress_cr_prod.buildinfo"
    if os.path.exists(bi):
        data["run"]["commit"] = (re.search(r"^commit:\s+(\w{9})", open(bi).read(), re.M) or [None, None])[1]
    json.dump(data, open(f"{OUT}/data.json", "w"), separators=(",", ":"))
    shutil.copy(f"{HERE}/page.html", f"{OUT}/index.html")
    npend = len(json.load(open(f"{OUT}/pending.json")))
    print(f"t = {tnow:.3f} / {tlim}, {status}, rate {rate}, SBU {sbu_used:.0f}, "
          f"slice times {data['slices']['times']}, {npend} slice files pending -> {OUT}")


if __name__ == "__main__":
    main()
