#!/usr/bin/env python3
"""Collect timing-*.json and accuracy-*.json into one compact JSON for the report page.

usage: report_data.py RUNS_DIR OUT.json --timing JOB [JOB ...] --accuracy JOB
                      [--html report_template.html OUT.html] [--spend TEXT]

Timing: phase means are averaged over repeats; per-solve MG costs use 2 solves per cycle
(the VL2 integrator solves gravity in both stages). Accuracy: rep 1, the first-cycle dump
(acc1), where both runs advanced from the same restart, plus the last dump (cycle 5047750).
"""
import argparse
import json
import statistics
from pathlib import Path

import numpy as np

PHASES = ["All", "SelfGravity", "TimeIntegratorTaskList", "OpSplit"]


def timing(runs, jobs):
    rows = {}
    for job in jobs:
        for r in json.loads((runs / f"timing-{job}.json").read_text()):
            if not r.get("ok"):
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--timing", nargs="+", required=True)
    ap.add_argument("--accuracy", required=True)
    ap.add_argument("--html", nargs=2, type=Path, metavar=("TEMPLATE", "OUT"))
    ap.add_argument("--spend", default="")
    ap.add_argument("--hist", nargs=2, type=Path, metavar=("ACCURACY_HIST.json", "OUT.json"),
                    help="accuracy_hist.pbs output -> histogram file the page fetches")
    a = ap.parse_args()
    data = {"timing": timing(a.runs, a.timing), "accuracy": accuracy(a.runs, a.accuracy),
            "spend": a.spend}
    text = json.dumps(data, separators=(",", ":"))
    a.out.write_text(text)
    print(f"wrote {a.out} ({a.out.stat().st_size / 1024:.0f} KB)")
    if a.hist:
        a.hist[1].write_text(json.dumps(histograms(*a.hist[:1]), separators=(",", ":")))
        print(f"wrote {a.hist[1]} ({a.hist[1].stat().st_size / 1024:.0f} KB)")
    if a.html:
        tpl, out = a.html
        out.write_text(tpl.read_text().replace("__DATA__", text.replace("</", "<\\/")))
        print(f"wrote {out}")


if __name__ == "__main__":
    main()
