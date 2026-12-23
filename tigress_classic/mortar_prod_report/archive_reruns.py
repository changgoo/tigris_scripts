#!/usr/bin/env python
"""Back up the mortar production reruns to /projects and purge their large files from /scratch.

For each rerun directory (make_report.MODELS, kind "mortar"), one pass:
  1. rsync every file untouched for 10 min (or under 100 MiB, like the history files) to
     DEST/<run directory name>/, restart files first (they are the biggest purge that does
     not wait for the postproc).
  2. Delete from /scratch only files whose backup has the same size and mtime:
     - restart files TIGRESS.NNNNN.rst, except the newest one (TIGRESS.final.rst is never
       touched; the job script restarts from it);
     - prim dumps TIGRESS.out2.NNNNN.athdf, once the postproc (tigress_classic_postproc.slurm,
       submitted after every job segment) has drawn all of the dump's frames
       (snapshot/snapshot_NNNNN.png, <head>_slices/<run>_NNNN.png, and for CRMHD also
       cr_snapshot/<run>_NNNN.png), no postproc of the run is running, and, at the slice
       report's times, the report's sprite exists.
     Everything else (hst, zprof, parbin, xdmf, logs, frames, movies) stays on /scratch.

  python archive_reruns.py --dry-run     # list what a pass would copy and delete
  python archive_reruns.py               # one pass
  python archive_reruns.py --loop 3600   # a pass every hour; stops when STOP exists in the
                                         # cache directory or once every rerun has ended and
                                         # nothing is left to copy or delete
The log of the loop is CACHE/archive.log; a lock keeps two passes from overlapping.
"""
import argparse, datetime as dt, fcntl, glob, os, re, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import make_report as R  # noqa: E402

DEST = R.BACKUP
AGE = 600                       # s untouched before a file is copied or deleted
LOCK = f"{R.CACHE}/archive.lock"
STOP = f"{R.CACHE}/STOP"
GB = 2 ** 30
SMALL = 100 * 2 ** 20           # files below this (hst, logs) are copied even while written


def log(*a):
    print(dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


def old(st):
    return time.time() - st.st_mtime > AGE


def same(src, dst):
    try:
        a, b = os.stat(src), os.stat(dst)
    except FileNotFoundError:
        return False
    return a.st_size == b.st_size and abs(a.st_mtime - b.st_mtime) < 1


def squeue_names():
    r = subprocess.run(["squeue", "-h", "-u", os.environ.get("USER", ""), "-o", "%j %T"],
                       capture_output=True, text=True)
    return {tuple(x.split()) for x in r.stdout.splitlines() if x.strip()}


def frames(d, phys, n):
    base = os.path.basename(d)
    head = "cr" if phys.startswith("crmhd") else "mhd"
    need = [f"snapshot/snapshot_{n:05d}.png", f"{head}_slices/{base}_{n:04d}.png"]
    if head == "cr":
        need.append(f"cr_snapshot/{base}_{n:04d}.png")
    return all(os.path.exists(f"{d}/{x}") for x in need)


def backup(d, dry, stage):
    """rsync the restart files (stage "rst") or the other files of d that are untouched for AGE
    or small to DEST; returns (files, bytes) to copy"""
    dst = f"{DEST}/{os.path.basename(d)}"
    rst, rest, nbytes = [], [], 0
    for root, _, files in os.walk(d):
        for f in files:
            p = os.path.join(root, f)
            try:
                st = os.lstat(p)
            except FileNotFoundError:           # transient files (e.g. *.lock) vanish mid-walk
                continue
            if not (old(st) or st.st_size < SMALL) or same(p, f"{dst}/{os.path.relpath(p, d)}"):
                continue
            if f.endswith(".rst") != (stage == "rst"):
                continue
            (rst if f.endswith(".rst") else rest).append(os.path.relpath(p, d))
            nbytes += st.st_size
    if dry or not (rst or rest):
        return len(rst) + len(rest), nbytes
    os.makedirs(dst, exist_ok=True)
    for lst in (rst, rest):
        if not lst:
            continue
        with tempfile.NamedTemporaryFile("w", dir=R.CACHE, suffix=".lst", delete=False) as fl:
            fl.write("\n".join(lst) + "\n")
        r = subprocess.run(["rsync", "-a", "--no-o", f"--files-from={fl.name}", f"{d}/", f"{dst}/"],
                           capture_output=True, text=True)
        os.unlink(fl.name)
        if r.returncode:
            log(f"  rsync exit {r.returncode}: {r.stderr.strip()[:500]}")
    return len(rst) + len(rest), nbytes


def purgeable(m, k, d, phys, t0, src, running_pp, stage):
    """files of d that may go, each with its kind"""
    dst = f"{DEST}/{os.path.basename(d)}"
    out = []
    if stage == "rst":
        rsts = sorted(glob.glob(f"{d}/TIGRESS.[0-9]*.rst"))
        for f in rsts[:-1]:                     # keep the newest numbered restart
            if old(os.stat(f)) and same(f, f"{dst}/{os.path.basename(f)}"):
                out.append((f, "rst"))
        return out
    if running_pp:
        return out
    for f in sorted(glob.glob(f"{d}/TIGRESS.out2.*.athdf")):
        n = int(re.findall(r"out2\.(\d+)\.athdf$", f)[0])
        if not (old(os.stat(f)) and same(f, f"{dst}/{os.path.basename(f)}") and frames(d, phys, n)):
            continue
        t = R.dump_time(src, n)                 # dump number n -> time (R16: (n + 1) * 5)
        if t > t0 and (t - t0) % R.DT == 0 and not os.path.exists(f"{R.SPRITES}/{m}_{k}_{t:04d}.webp"):
            continue
        out.append((f, "athdf"))
    return out


def runs():
    """the reruns, pure MHD first (they write dumps fastest)"""
    out = [(m, k, v[1], v[3], v[4], M["t0"], R.source(v)) for m, M in R.MODELS.items()
           for k, v in M["runs"].items() if v[2] == "mortar" and os.path.isdir(v[3])]
    return sorted(out, key=lambda r: (not r[1].startswith("mhd"), r[0] != "R8"))


def one_pass(dry):
    q = squeue_names()
    busy = {j for j, st in q}
    todo_left, live = 0, 0
    for stage in ("rst", "rest"):           # restart files of every run first
        for m, k, phys, d, job, t0, src in runs():
            pp = f"pp-{os.path.basename(d)}"
            running_pp = (pp, "RUNNING") in q
            if stage == "rst":
                live += job in busy or pp in busy
            nf, nb = backup(d, dry, stage)
            gone = purgeable(m, k, d, phys, t0, src, running_pp, stage)
            size = sum(os.path.getsize(f) for f, _ in gone)
            log(f"{m} {k} {stage}: {'would copy' if dry else 'copied'} {nf} files ({nb / GB:.1f} GiB); "
                f"{'would delete' if dry else 'deleted'} {len(gone)} {'rst' if stage == 'rst' else 'athdf'} "
                f"({size / GB:.1f} GiB)"
                f"{' [postproc running: dumps kept]' if running_pp and stage != 'rst' else ''}")
            if not dry:
                for f, _ in gone:
                    os.remove(f)
            todo_left += nf + len(gone)
    if not dry:
        todo_left += sum(len(glob.glob(f"{d}/TIGRESS.out2.*.athdf")) for _, _, _, d, _, _, _ in runs())
    return live, todo_left


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--loop", type=int, default=0, help="seconds between passes (0: one pass)")
    a = ap.parse_args()
    lock = open(LOCK, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit("another pass is running")
    while True:
        if os.path.exists(STOP):
            log(f"{STOP} exists: stopping")
            break
        live, left = one_pass(a.dry_run)
        if not a.loop or a.dry_run:
            break
        if not live and not left:
            log("every rerun has ended and is archived: stopping")
            break
        time.sleep(a.loop)
