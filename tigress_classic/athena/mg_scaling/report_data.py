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
            z = np.array(a["z"])
            n = max(1, len(z) // 192)
            e["z"] = z[::n].round(1).tolist()
            for k in ("prof_g_rms_err", "prof_phi_rms_err", "prof_rho", "prof_gz_fft",
                      "prof_gz_mg"):
                v = np.array(a[k])
                # max over each group of n planes keeps the peaks of the error profile
                if k.startswith("prof_g") or k.startswith("prof_phi"):
                    m = len(v) // n * n
                    v = v[:m].reshape(-1, n).max(axis=1) if n > 1 else v
                else:
                    v = v[::n]
                e[k] = [float(f"{x:.3g}") for x in v]
            s = np.array(a["slice_dphi_mid"])
            st = max(1, s.shape[0] // 64)
            e["slice_dphi"] = [[float(f"{x:.3g}") for x in row] for row in s[::st, ::st]]
        out.append(e)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--timing", nargs="+", required=True)
    ap.add_argument("--accuracy", required=True)
    ap.add_argument("--html", nargs=2, type=Path, metavar=("TEMPLATE", "OUT"))
    ap.add_argument("--spend", default="")
    a = ap.parse_args()
    data = {"timing": timing(a.runs, a.timing), "accuracy": accuracy(a.runs, a.accuracy),
            "spend": a.spend}
    text = json.dumps(data, separators=(",", ":"))
    a.out.write_text(text)
    print(f"wrote {a.out} ({a.out.stat().st_size / 1024:.0f} KB)")
    if a.html:
        tpl, out = a.html
        out.write_text(tpl.read_text().replace("__DATA__", text.replace("</", "<\\/")))
        print(f"wrote {out}")


if __name__ == "__main__":
    main()
