#!/usr/bin/env python3
"""Collect timing-*.json and accuracy-*.json into one compact JSON for the report page.

usage: report_data.py RUNS_DIR OUT.json --timing JOB [JOB ...] --accuracy JOB
                      [--short-timing JOB ...] [--short-accuracy FILE ...]
                      [--html report_template.html OUT.html] [--spend TEXT]
                      [--v2-timing JOB ...] [--v2-short-timing JOB ...]
                      [--v2-accuracy FILE ...] [--v2-commit TEXT]
                      [--v3-timing JOB ...] [--v3-short-timing JOB ...] [--v3-accuracy FILE ...] [--v3-commit TEXT]
                      [--v4-... as --v3-...]

Timing: phase means are averaged over repeats; per-solve MG costs use 2 solves per cycle
(the VL2 integrator solves gravity in both stages). Accuracy: rep 1, the first-cycle dump
(acc1), where both runs advanced from the same restart, plus the last dump (cycle 5047750).
Short box (z = +-1536, 192 ranks per node): timing as above plus the x3-face stage timers;
accuracy as scalar metrics from the accuracy_hist.pbs outputs (first-cycle dump only).
v2: the same two sets rerun with a newer solver (AlexanderCMayer 75ad25926, x3-face root FFT
spread over all ranks); --v2-accuracy takes the accuracy_hist.pbs outputs of both boxes.
v3: both boxes rerun again with AlexanderCMayer d4d6dbc98 (face-rank inverse FFT spread over
the face group, persistent face buffers).
v4: AlexanderCMayer 6ac75b592 (x3 face potential evaluated at the face, no self-cell term).
"""
import argparse
import json
import math
import statistics
from pathlib import Path

import numpy as np

PHASES = ["All", "SelfGravity", "TimeIntegratorTaskList", "OpSplit"]


def timing(runs, jobs, drop=()):
    """jobs: job ids, or job:solver[,solver] to take only those solvers from a job."""
    rows = {}
    for spec in jobs:
        job, _, only = spec.partition(":")
        only = set(only.split(",")) if only else None
        for r in json.loads((runs / f"timing-{job}.json").read_text()):
            if only and r["solver"] not in only:
                continue
            # a run killed after its start-up can still carry ok: require rc 0 and windows
            if (not r.get("ok") or r.get("rc") != 0 or not r.get("windows")
                    or r["name"] in drop):
                continue
            key = (r["res"], r["solver"])
            rows.setdefault(key, []).append(r)
    out = []
    for (res, solver), rs in sorted(rows.items()):
        e = {"res": res, "solver": solver, "nranks": rs[0]["nranks"], "nodes": rs[0]["nodes"],
             "reps": len(rs), "jobs": sorted({r["job"] for r in rs})}
        for p in PHASES:
            e[p] = statistics.mean(r["phases"][p]["mean"] for r in rs)
            e[p + "_slow"] = statistics.mean(r["phases"][p]["slowest"] for r in rs)
            e[p + "_spread"] = (max(r["phases"][p]["mean"] for r in rs)
                                - min(r["phases"][p]["mean"] for r in rs))
        e["Other"] = e["All"] - e["SelfGravity"] - e["TimeIntegratorTaskList"] - e["OpSplit"]
        mg = rs[0].get("mg")
        if mg:
            e["vcycles"] = mg["vcycles_mean"]
            e["vcycles_max"] = mg["vcycles_max"]
            e["solves"] = mg["solves"]
            e["defect_med"] = mg["defect_end_median"]
            e["defect_max"] = mg["defect_end_max"]
        # time-integrator tasks grouped by physics (s/cycle, per-rank mean); MHD takes the
        # hydro, field, EMF and Primitives tasks; TIgap is the task-list time outside tasks
        comp = {}
        for r in rs:
            for k, t in r["tasks"]["TimeIntegrator"]["tasks"].items():
                g = ("CR" if "CR" in k else "Scalars" if "Scalar" in k
                     else "Particles" if "Particle" in k else "MHD")
                comp[g] = comp.get(g, 0.0) + t / len(rs)
        comp["TIgap"] = e["TimeIntegratorTaskList"] - sum(comp.values())
        e["comp"] = comp
        # x3-face stage timers (ms per solve: mean over ranks, slowest rank), MG exe with
        # root_fft_timers.patch only
        fr = [r["faces"] for r in rs if r.get("faces")]
        if fr:
            e["faces"] = {k: {q: statistics.mean(f[k][q] for f in fr)
                              for q in ("mean_ms", "max_ms")} for k in fr[0]}
        ti = rs[0]["tasks"]["TimeIntegrator"]["tasks"]
        e["ti_tasks"] = {k: statistics.mean(r["tasks"]["TimeIntegrator"]["tasks"][k] for r in rs)
                         for k in sorted(ti, key=lambda k: -ti[k])[:8]}
        out.append(e)
    return out


def accuracy(runs, job):
    acc = json.loads((runs / f"accuracy-{job}.json").read_text())
    out = []
    for a in acc:
        if a["rep"] != 1:
            continue
        # acc1.00000: after the first cycle; acc.00000/00001: cycles 5047700 and 5047750
        dump = "first" if "acc1" in a["file"] else ("mid" if a["file"].endswith("00000.athdf")
                                                   else "last")
        if dump == "mid":
            continue
        e = {k: a[k] for k in a if not isinstance(a[k], (list, dict))}
        e["dump"] = dump
        e["bins"] = a["bins"]
        e["sinks_only_ref"], e["sinks_only_test"] = a["sinks_only_ref"], a["sinks_only_test"]
        e["rho_maxdiff_at"] = a["rho_maxdiff_at"]
        if dump == "first" and a["ref"] == "fft" and a["test"] == "mg":
            # group n planes (n = 1 at 16 and 8 pc, 2 at 4 pc): z and rho by mean, the error
            # profiles by max so the peaks survive; all arrays keep the same length
            z = np.array(a["z"])
            n = max(1, len(z) // 1024)
            m = len(z) // n * n
            e["z"] = z[:m].reshape(-1, n).mean(axis=1).round(1).tolist()
            for k in ("prof_g_rms_err", "prof_phi_rms_err", "prof_rho", "prof_gz_fft",
                      "prof_gz_mg"):
                v = np.array(a[k])[:m].reshape(-1, n)
                v = v.max(axis=1) if k.startswith(("prof_g_", "prof_phi")) else v.mean(axis=1)
                e[k] = [float(f"{x:.3g}") for x in v]
            s = np.array(a["slice_dphi_mid"])
            st = max(1, s.shape[0] // 64)
            e["slice_dphi"] = [[float(f"{x:.3g}") for x in row] for row in s[::st, ::st]]
        out.append(e)
    return out


def short_accuracy(paths):
    """Scalar metrics of the first-cycle comparisons (accuracy_hist.pbs output), from the
    lowest repeat present for each (res, ref, test)."""
    best = {}
    for path in paths:
        for a in json.loads(Path(path).read_text()):
            if "acc1" not in a["file"]:
                continue
            key = (a["res"], a["ref"], a["test"])
            if key in best and best[key]["rep"] <= a["rep"]:
                continue
            e = {k: a[k] for k in a if not isinstance(a[k], (list, dict))}
            e["sinks_only_ref"], e["sinks_only_test"] = a["sinks_only_ref"], a["sinks_only_test"]
            # g difference relative to rms g, plane by plane, rms over the planes within
            # 100 pc of the x3 faces (z holds interior planes only)
            z, pg = a.get("z"), a.get("prof_g_rms_err")
            if z and pg:
                zf = max(abs(v) for v in z) + a["dx"]
                pf = [p for v, p in zip(z, pg) if abs(v) > zf - 100]
                e["g_rms_err_face"] = math.sqrt(sum(p * p for p in pf) / len(pf))
            best[key] = e
    return list(best.values())


def histograms(path, rebin=2):
    """The cell-by-cell g histograms of the first-cycle MG vs FFT comparison, rep 1."""
    out = {}
    for a in json.loads(path.read_text()):
        if a["rep"] != 1 or "acc1" not in a["file"] or (a["ref"], a["test"]) != ("fft", "mg"):
            continue
        h = a["hist"]
        n = len(h["edges"]) - 1
        m = n // rebin * rebin

        def coarse(x):
            x = np.asarray(x, dtype=float)[:m, :m]
            return x.reshape(m // rebin, rebin, m // rebin, rebin).sum(axis=(1, 3))
        vol, mass = coarse(h["g2d_vol"]), coarse(h["g2d_mass"])
        out[a["res"]] = {
            "edges": [round(v, 4) for v in h["edges"][:m + 1:rebin]],
            "g2d_vol": [[float(f"{v:.3g}") for v in row] for row in vol / vol.sum()],
            "g2d_mass": [[float(f"{v:.3g}") for v in row] for row in mass / mass.sum()],
            "ncells": h["ncells"],
            **{k: [float(f"{v:.3g}") for v in h[k]] for k in
               ("rel_edges", "ratio_edges", "rel_vol", "rel_mass", "ratio_vol", "ratio_mass")}}
    return out


def finite(x):
    """NaN and inf -> None: JSON.parse rejects them (e.g. the halo metric of the short box,
    which has no cells at |z| > 3000 pc), and one bad value stops the whole page."""
    if isinstance(x, float):
        return x if math.isfinite(x) else None
    if isinstance(x, dict):
        return {k: finite(v) for k, v in x.items()}
    if isinstance(x, list):
        return [finite(v) for v in x]
    return x


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--timing", nargs="+", required=True)
    ap.add_argument("--accuracy", required=True)
    ap.add_argument("--short-timing", nargs="+", default=[])
    ap.add_argument("--short-accuracy", nargs="+", default=[], type=Path)
    ap.add_argument("--html", nargs=2, type=Path, metavar=("TEMPLATE", "OUT"))
    ap.add_argument("--spend", default="")
    ap.add_argument("--hist", nargs=2, type=Path, metavar=("ACCURACY_HIST.json", "OUT.json"),
                    help="accuracy_hist.pbs output -> histogram file the page fetches")
    ap.add_argument("--v2-timing", nargs="+", default=[])
    ap.add_argument("--v2-short-timing", nargs="+", default=[])
    ap.add_argument("--v2-accuracy", nargs="+", default=[], type=Path)
    ap.add_argument("--v2-commit", default="")
    ap.add_argument("--v2-drop", nargs="+", default=[],
                    help="run names left out of the v2 means (disturbed repeats)")
    for v in ("v3", "v4"):
        ap.add_argument(f"--{v}-timing", nargs="+", default=[])
        ap.add_argument(f"--{v}-short-timing", nargs="+", default=[])
        ap.add_argument(f"--{v}-accuracy", nargs="+", default=[], type=Path)
        ap.add_argument(f"--{v}-commit", default="")
        ap.add_argument(f"--{v}-drop", nargs="+", default=[])
    a = ap.parse_args()
    data = {"timing": timing(a.runs, a.timing), "accuracy": accuracy(a.runs, a.accuracy),
            "spend": a.spend, "short": timing(a.runs, a.short_timing),
            "short_acc": short_accuracy(a.short_accuracy)}
    if a.v2_timing or a.v2_short_timing:
        data["v2"] = {"timing": timing(a.runs, a.v2_timing, a.v2_drop),
                      "short": timing(a.runs, a.v2_short_timing, a.v2_drop),
                      "dropped": a.v2_drop,
                      "acc": short_accuracy(a.v2_accuracy), "commit": a.v2_commit,
                      "jobs": a.v2_timing + a.v2_short_timing}
    for v in ("v3", "v4"):
        tj, sj, drop = getattr(a, f"{v}_timing"), getattr(a, f"{v}_short_timing"), getattr(a, f"{v}_drop")
        if tj or sj:
            data[v] = {"timing": timing(a.runs, tj, drop), "short": timing(a.runs, sj, drop),
                       "dropped": drop, "acc": short_accuracy(getattr(a, f"{v}_accuracy")),
                       "commit": getattr(a, f"{v}_commit"), "jobs": tj + sj}
    text = json.dumps(finite(data), separators=(",", ":"), allow_nan=False)
    a.out.write_text(text)
    print(f"wrote {a.out} ({a.out.stat().st_size / 1024:.0f} KB)")
    if a.hist:
        a.hist[1].write_text(json.dumps(finite(histograms(*a.hist[:1])), separators=(",", ":"),
                                        allow_nan=False))
        print(f"wrote {a.hist[1]} ({a.hist[1].stat().st_size / 1024:.0f} KB)")
    if a.html:
        tpl, out = a.html
        out.write_text(tpl.read_text().replace("__DATA__", text.replace("</", "<\\/")))
        print(f"wrote {out}")


if __name__ == "__main__":
    main()
