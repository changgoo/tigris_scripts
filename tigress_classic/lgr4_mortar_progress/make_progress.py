"""Progress data for the LGR4 CRMHD 8 pc mortar reruns from t = 450.

Main run: fix A (CR shear ghosts' F_c,y boosted), hll_speeds = zhao (job 60355); with it the
same with symmetric speeds (job 60356) and the first try without A (job 55023, stopped at the
outer-face speckle). Short t = 450 -> 460 tests (A+B, A+B+C, pure MHD with the mortar, the
colleague's MHD remap run) appear in the slices at t = 460 only; FACES holds the shear-face
statistics at t = 460 (from tmp/lgr4-cr-asym/compareprod.py).

    python make_progress.py --out DIR            # rebuild DIR (data.json, index.html, slices/)
    python make_progress.py --out DIR --mark-published   # after publishing DIR/pending.json

Writes DIR/data.json (status, segments, speed, history series of this run and of the
reference runs), copies page.html next to it as DIR/index.html, and renders slice strips
(slices.py) of this run and the reference runs at every 10th time unit and at this run's latest
snapshot into DIR/slices/. The strips are cached in SLICE_CACHE; DIR/pending.json lists the
files not published yet (the artifact keeps files a publish leaves out). The page reads data.json.
Needs h5py and PIL: use /usr/licensed/anaconda3/2024.6/bin/python.
Run on a login node: the reference runs live on /projects, which compute nodes do not mount.
History reduction follows public_html/claude/lgr4-crmhd-report/make_report.py (1-unit bins).
"""
import argparse, datetime as dt, glob, json, os, re, shutil, subprocess
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
TC = "/scratch/gpfs/EOST/changgoo/tigress_classic"
RUN = f"{TC}/LGR4-crmhd-8pc-mortarA-zhao-t450"          # fix A, zhao speeds (main)
RUN_SYM = f"{TC}/LGR4-crmhd-8pc-mortarA-symmetric-t450"  # fix A, symmetric speeds
RUN_NOA = f"{TC}/LGR4-crmhd-8pc-mortar-t450"             # no fix A, stopped at t = 482.12
RUN1 = f"{TC}/LGR4-crmhd-8pc-mortar-t450-v1"   # first try (job 54384, shear_split_bx = recon), cancelled
PROD = {  # label: (run directory, job name, first job id of this run)
    "A": (RUN, "LGR4-cr8Azhao", 60355),
    "Asym": (RUN_SYM, "LGR4-cr8Asym", 60356),
    "mortar": (RUN_NOA, "LGR4-cr8mortar", 55023),
}
PRJ = "/projects/EOSTRIKE/TIGRESSPP-CR"
TMP = "/scratch/gpfs/EOST/changgoo/tmp/lgr4-cr-asym"
ONLY460 = {  # t = 450 -> 460 tests: slices at t = 460 only (cached; the tmp runs may be gone)
    "AB": f"{TMP}/t460/AB",
    "ABC": f"{TMP}/t460/ABC",
    "mhdm": f"{TMP}/mhd460/run",
    "mhdr": f"{PRJ}/midtall_LGR4_mhd_duale-8pc-b1-mhdbc_diode-fgas_0.90-r200-t2.5-icpx",
}
FACES = f"{TC}/lgr4_mortar_progress_faces460.json"
CACHE = f"{TC}/lgr4_mortar_progress_cache.json"
ORIG_CACHE = f"{TC}/lgr4_report/series_orig.json"  # original remap run, t = 300 -> 700
REFS = {  # label: (history file, cells)
    "limiter": (f"{PRJ}/LGR4-crmhd-8pc-t450/TIGRESS.hst", 128 * 128 * 1536),
    "split": (f"{PRJ}/LGR4-crmhd-8pc-split-t450/TIGRESS.hst", 128 * 128 * 1536),
    "4pc": (f"{PRJ}/LGR4-crmhd-4pc-t450/TIGRESS.hst", 256 * 256 * 3072),
    "mortar1": (f"{RUN1}/TIGRESS.hst", 128 * 128 * 1536),
}
SLICE_RUNS = {  # label: run directory with TIGRESS.out2.NNNNN.athdf (NNNNN = integer time)
    "A": RUN,
    "Asym": RUN_SYM,
    "mortar": RUN_NOA,
    "mortar1": RUN1,
    "limiter": f"{PRJ}/LGR4-crmhd-8pc-t450",
    "split": f"{PRJ}/LGR4-crmhd-8pc-split-t450",
    "4pc": f"{PRJ}/LGR4-crmhd-4pc-t450",
    "orig": f"{PRJ}/6kpc_LGR4_crmhd_duale-8pc-b1-mhdbc_diode-crbc_lngrad_out-fgas_0.90-r200-t2.5-icpx",
}
SLICE_CACHE = f"{TC}/lgr4_mortar_progress_slices"
PUBLISHED = f"{SLICE_CACHE}/published.json"
SPLIT_LOOP = f"{PRJ}/LGR4-crmhd-8pc-split-t450/TIGRESS.loop_time.txt"
T0, TLIM, NCELL = 450.0, 700.0, 128 * 128 * 1536
MU, TU, AREA = 50 / 2021.69, 0.9778, 1024.0 ** 2  # Msun per code mass, Myr per code time, pc^2
KEYS = ["t", "Sgas", "Ssfr", "outflow", "Ec", "ME", "KE", "Eth", "mceil", "nbad_d", "nbad_p",
        "nfofc", "ndual", "dm_floor"]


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
    keep = np.zeros(len(t), bool)
    tmin = np.inf
    for i in range(len(t) - 1, -1, -1):  # keep the last-written row for each time (restarts overwrite)
        if t[i] < tmin:
            keep[i] = True
            tmin = t[i]
    return {k: d[keep, i] for i, k in enumerate(names)}


def reduce(fname, ncell, tstart=T0):
    h = read_hst(fname)
    m0 = h["time"] > tstart
    h = {k: v[m0] for k, v in h.items()}
    t = h["time"]
    S = {k: [] for k in KEYS}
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
        upd = (dtc[m] / h["dt"][m]).sum() * ncell  # cell updates in the bin
        s = lambda k: h[k][m].sum()
        mean = lambda k: h[k][m].mean()
        M = mean("mass")
        ke = mean("1-KE") + mean("2-KE") + mean("3-KE")
        me = mean("1-ME") + mean("2-ME") + mean("3-ME")
        i0 = idx[0] - 1 if idx[0] > 0 else idx[0]
        S["t"].append(a + 0.5)
        S["Sgas"].append(M * MU / AREA)
        S["Ssfr"].append(mean("mstar10") * MU / 1e7 / (AREA / 1e6))
        S["outflow"].append((cum[idx[-1]] - cum[i0]) / (t[idx[-1]] - t[i0]) * MU / (TU * 1e6) / (AREA / 1e6))
        S["Ec"].append(mean("0-Ec"))
        S["ME"].append(me)
        S["KE"].append(ke)
        S["Eth"].append(mean("tot-E") - ke - me)
        S["mceil"].append(s("mass_added") / sp / M)
        S["nbad_d"].append(s("nbad_d") / upd)
        S["nbad_p"].append(s("nbad_p") / upd)
        S["nfofc"].append(s("nfofc") / upd)
        S["ndual"].append(s("ndual") / upd if "ndual" in h else None)
        S["dm_floor"].append(s("dm_floor") / sp / M if "dm_floor" in h else None)
    return {k: [None if x is None else float(f"{x:.4g}") for x in v] for k, v in S.items()}


def references():
    # finished runs: reduce once and cache
    if os.path.exists(CACHE):
        return json.load(open(CACHE))
    out = {lab: reduce(fn, nc) for lab, (fn, nc) in REFS.items()}
    orig = json.load(open(ORIG_CACHE))
    out["orig"] = {k: [x for x, tt in zip(orig.get(k, [None] * len(orig["t"])), orig["t"]) if tt > T0]
                   for k in KEYS if k in orig}
    json.dump(out, open(CACHE, "w"), separators=(",", ":"))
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
                m = re.match(r"cycle=(\d+) time=(\S+) dt=(\S+)", line)
                if m:
                    rec = (int(m.group(1)), float(m.group(2)), float(m.group(3)))
                    first = first or rec
                    last = rec
    return first, last


def segments(lab):
    run, jobname, first_job = PROD[lab]
    jobs = []
    for line in sh(f"sacct -n -X -P --name={jobname} -S 2026-11-20 "
                   "-o JobID,State,Start,End,Elapsed,ExitCode").splitlines():
        p = line.split("|")
        if len(p) == 6 and int(re.match(r"\d+", p[0]).group()) >= first_job:
            jobs.append(dict(zip(["job", "state", "start", "end", "elapsed", "exit"], p), run=lab))
    outs = sorted(glob.glob(f"{run}/out*.txt"),
                  key=lambda f: -1 if f.endswith("out.txt") else int(re.findall(r"\.r(\d+)\.", f)[0]))
    segs = []
    for i, f in enumerate(outs):
        first, last = last_cycle(f)
        seg = {"run": lab, "file": os.path.basename(f), "t0": first[1] if first else None,
               "t1": last[1] if last else None, "cycle": last[0] if last else None,
               "dt": last[2] if last else None}
        if i < len(jobs):
            seg.update(jobs[i])
        segs.append(seg)
    for j in jobs[len(outs):]:  # queued, no output yet
        segs.append(dict(j, file=None, t0=None, t1=None, cycle=None, dt=None))
    return segs


def hours(el):
    m = re.match(r"(?:(\d+)-)?(\d+):(\d+):(\d+)", el or "")
    if not m:
        return None
    d, h, mi, s = (int(x or 0) for x in m.groups())
    return d * 24 + h + mi / 60 + s / 3600


def loop_cost(fname, t1=None):
    """mean of the 'All' timer per 100 cycles over [450, t1] (relative cost per cycle)"""
    v = []
    for line in open(fname):
        m = re.search(r"time=([\d.]+),.*?All=([\d.]+)", line)
        if m and float(m.group(1)) > T0 + 0.02 and (t1 is None or float(m.group(1)) <= t1):
            v.append(float(m.group(2)))
    return (float(np.median(v)), len(v)) if v else (None, 0)


def first_try():
    """final state of the cancelled first try (RUN1, job 54384); finished, so cached"""
    fn = f"{TC}/lgr4_mortar_progress_first.json"
    if os.path.exists(fn):
        return json.load(open(fn))
    first, last = last_cycle(f"{RUN1}/out.txt")
    acct = sh("sacct -n -X -P -j 54384 -o JobID,State,Start,End,Elapsed").strip().split("|")
    cost, n = loop_cost(f"{RUN1}/TIGRESS.loop_time.txt")
    cost_split, _ = loop_cost(SPLIT_LOOP, t1=last[1])
    d = {"job": "54384", "state": acct[1].split()[0], "start": acct[2], "end": acct[3],
         "elapsed": acct[4], "t0": first[1], "t1": last[1], "cycle": last[0], "dt": last[2],
         "cost": cost, "cost_split": cost_split, "exe": "tigris_crmhd_duale-blockfft-gcc-mortarzhao.exe",
         "commit": "81a5c58f1", "bx": "recon"}
    json.dump(d, open(fn, "w"))
    return d


SPRITES = f"{SLICE_CACHE}/sprites"   # one WebP per (run, time): the fields stacked top to bottom


def _sprite(job):
    """write SPRITES/<prefix>.webp: the field strips of one snapshot stacked vertically, from the
    per-field cache when present, else rendered from the athdf file"""
    import slices
    from PIL import Image
    prefix, f = job
    cached = [f"{SLICE_CACHE}/{prefix}_{fld}.webp" for fld in slices.FIELDS]
    try:
        if all(os.path.exists(c) for c in cached):
            imgs = [Image.open(c).convert("RGBA") for c in cached]
        else:
            snap = slices.Snapshot(f)
            try:
                imgs = [slices.strip(snap, fld) for fld in slices.FIELDS]
            finally:
                snap.close()
        w, h = imgs[0].size
        out = Image.new("RGBA", (w, h * len(imgs)), (0, 0, 0, 0))
        for k, im in enumerate(imgs):
            out.paste(im, (0, k * h))
        out.save(f"{SPRITES}/{prefix}.webp", "WEBP", quality=88, method=6)
        return prefix, None
    except Exception as e:  # a dump being written or unreadable: try next time
        return prefix, str(e)


def update_slices(out, nproc=8):
    """render missing sprites into SPRITES, copy them to out/slices; returns the slice index.
    Every integer time of the main run, for every run with a dump at that time (ONLY460 runs:
    t <= 460)."""
    import time
    from multiprocessing import Pool
    import slices
    os.makedirs(SPRITES, exist_ok=True)
    os.makedirs(f"{out}/slices", exist_ok=True)
    num = lambda f: int(re.findall(r"out2\.(\d+)\.athdf$", f)[0])
    fresh = lambda d: sorted(num(f) for f in glob.glob(f"{d}/TIGRESS.out2.*.athdf")
                             if time.time() - os.path.getmtime(f) > 120)   # skip a dump being written
    times = sorted(n for n in set(fresh(RUN)) | set(fresh(RUN_SYM)) | set(fresh(RUN_NOA)) if n > T0)
    index, todo = {}, []
    for n in times:
        for lab, d in list(SLICE_RUNS.items()) + list(ONLY460.items()):
            if lab in ONLY460 and n > 460:
                continue
            prefix = f"{lab}_{n:04d}"
            f = f"{d}/TIGRESS.out2.{n:05d}.athdf"
            if os.path.exists(f"{SPRITES}/{prefix}.webp"):
                index.setdefault(str(n), []).append(lab)
            elif os.path.exists(f) or all(os.path.exists(f"{SLICE_CACHE}/{prefix}_{fld}.webp")
                                          for fld in slices.FIELDS):
                todo.append((prefix, f))
    if todo:
        print(f"rendering {len(todo)} sprites on {nproc} processes")
        with Pool(nproc) as pool:
            for prefix, err in pool.imap_unordered(_sprite, todo):
                if err:
                    print(f"sprite {prefix} skipped: {err}")
                else:
                    lab, n = prefix.rsplit("_", 1)
                    index.setdefault(str(int(n)), []).append(lab)
    order = list(SLICE_RUNS) + list(ONLY460)
    index = {n: sorted(labs, key=order.index) for n, labs in sorted(index.items(), key=lambda x: int(x[0]))}
    names = [f"{lab}_{int(n):04d}.webp" for n, labs in index.items() for lab in labs]
    for nm in names:
        if not os.path.exists(f"{out}/slices/{nm}"):
            shutil.copy(f"{SPRITES}/{nm}", f"{out}/slices/{nm}")
    published = set(json.load(open(PUBLISHED))) if os.path.exists(PUBLISHED) else set()
    json.dump([f"slices/{nm}" for nm in names if nm not in published], open(f"{out}/pending.json", "w"))
    from matplotlib import colormaps
    fields = {}
    for fld, (cmap, lo, hi, log) in slices.FIELDS.items():
        cm = colormaps[cmap]
        stops = ["#%02x%02x%02x" % tuple(int(255 * c) for c in cm(u)[:3]) for u in np.linspace(0, 1, 11)]
        fields[fld] = {"lo": lo, "hi": hi, "log": log, "stops": stops}
    return {"times": sorted(int(n) for n in index), "runs": index, "fields": fields,
            "sprite": list(slices.FIELDS), "zcrop": slices.ZCROP}


def mark_published(out):
    pend = json.load(open(f"{out}/pending.json"))
    published = set(json.load(open(PUBLISHED))) if os.path.exists(PUBLISHED) else set()
    published |= {os.path.basename(p) for p in pend}
    json.dump(sorted(published), open(PUBLISHED, "w"))
    json.dump([], open(f"{out}/pending.json", "w"))
    print(f"marked {len(pend)} files published")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--mark-published", action="store_true")
    args = ap.parse_args()
    if args.mark_published:
        return mark_published(args.out)
    os.makedirs(args.out, exist_ok=True)
    now = dt.datetime.now().astimezone()

    prod, segs_all = {}, []
    for lab in PROD:
        segs = segments(lab)
        segs_all += segs
        live = [s for s in segs if s.get("state") in ("RUNNING", "PENDING")]
        rates = []  # time units per wall hour of each finished or running segment with output
        for s in segs:
            hrs = hours(s.get("elapsed"))
            if s.get("t0") and s.get("t1") and hrs and hrs > 0.5:
                rates.append((s["t1"] - s["t0"]) / hrs)
        last = ([s for s in segs if s.get("t1")] or [{}])[-1]
        prod[lab] = {"t": last.get("t1") or T0, "cycle": last.get("cycle"), "dt": last.get("dt"),
                     "rate": rates[-1] if rates else None, "end": last.get("end"),
                     "status": live[0]["state"] if live else (segs[-1].get("state") if segs else "unknown")}
    A = prod["A"]
    tnow, rate = A["t"], A["rate"]
    eta_h = (TLIM - tnow) / rate if rate and A["status"] in ("RUNNING", "PENDING") else None

    cost_new, n_new = loop_cost(f"{RUN}/TIGRESS.loop_time.txt")
    cost_split, _ = loop_cost(SPLIT_LOOP, t1=min(tnow, 491.0))

    data = {
        "updated": now.isoformat(timespec="minutes"),
        "run": {"dir": RUN, "t0": T0, "tlim": TLIM, "t": tnow,
                "exe": "tigris_crmhd-blockfft-gcc-ghostboost.exe",
                "commit": "11ee581be", "branch": "lgr4-mortar-run"},
        "status": A["status"],
        "rate": rate, "eta_h": eta_h,
        "cost": {"mortar": cost_new, "split": cost_split, "n": n_new},
        "prod": prod,
        "segments": segs_all,
        "first": first_try(),
        "series": {lab: reduce(f"{PROD[lab][0]}/TIGRESS.hst", NCELL) for lab in PROD} | references(),
        "faces": json.load(open(FACES)) if os.path.exists(FACES) else None,
        "slices": update_slices(args.out),
    }
    json.dump(data, open(f"{args.out}/data.json", "w"), separators=(",", ":"))
    shutil.copy(f"{HERE}/page.html", f"{args.out}/index.html")
    npend = len(json.load(open(f"{args.out}/pending.json")))
    print(f"t = {tnow:.2f}, status {data['status']}, rate {rate}, "
          f"slice times {data['slices']['times']}, {npend} files pending -> {args.out}")


if __name__ == "__main__":
    main()
