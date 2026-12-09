#!/bin/bash
# Report-time post-processing: plot the snapshots of each run that have no slice frame yet
# (one tigress_ncr_slices.slurm job per run, at most 30 min) and wait for the jobs, so that
# prod_monitor.py shows the latest slices and movies.
#   postproc.sh [RUNNAME ...]      default: the production runs
# A snapshot written in the last 5 minutes is left for the next report (it may be open).
RUNBASE=/scratch/gpfs/$USER/tigress_ncr
PID=TIGRESS_NCR
SLURMDIR=$(cd "$(dirname "$0")/../stellar" && pwd)
runs=("$@")
[ ${#runs[@]} -eq 0 ] && runs=(mhd-ncr-8pc crmhd-ncr-16pc crmhd-ncr-8pc-t150)

cd "$SLURMDIR" || exit 1
pids=()
for run in "${runs[@]}"; do
    d=$RUNBASE/$run
    [ -d "$d" ] || continue
    nums=()
    for f in $(find "$d" -maxdepth 1 -name "$PID.out2.[0-9]*.athdf" -mmin +5 | sort); do
        n=$(basename "$f" | sed -E 's/.*\.out2\.([0-9]+)\.athdf/\1/')
        [ -f "$d/ncr_slices/${run}_$n.png" ] && [ -f "$d/snapshot_ncr/snapshot.$n.png" ] && continue
        nums+=($((10#$n)))
    done
    if [ ${#nums[@]} -eq 0 ]; then
        echo "$run: no new snapshots"
        continue
    fi
    echo "$run: plotting ${#nums[@]} snapshots (${nums[0]}..${nums[-1]})"
    sbatch --wait --parsable tigress_ncr_slices.slurm "$run" "${nums[@]}" &
    pids+=($!)
done
rc=0
for p in "${pids[@]}"; do wait "$p" || rc=1; done
exit $rc
