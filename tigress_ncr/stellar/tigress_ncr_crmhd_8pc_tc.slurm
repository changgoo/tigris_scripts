#!/bin/bash
#SBATCH --job-name=crncr-8pc   # short name for the job
#SBATCH --account=eost
#SBATCH -N 8                   # node count
#SBATCH --ntasks-per-node=96   # 768 ranks = 768 meshblocks (1 block/rank)
#SBATCH --exclusive
#SBATCH --time=24:00:00        # total run time limit (HH:MM:SS)
#SBATCH --mail-type=all
#SBATCH --mail-user=changgoo@princeton.edu
#SBATCH --output=crncr8pc-%j.out
#SBATCH --error=crncr8pc-%j.err
#
# 8 pc CRMHD + NCR *coupling* run of the TIGRESS-NCR executable on Stellar
# (4x Intel Xeon Platinum 8268 Cascade Lake, 96 cores/node), built with --physics=crmhd
# (-b --cr=mg --flux=hlld -ncr).
#
# The coupling (both directions) is turned on at runtime by cr/photchem_flag=1:
#   - CR energy density  -> per-cell NCR cosmic-ray ionization rate (xi_cr)
#   - NCR ion/neutral abundances -> CR scattering coefficient (CROpacity)
# It requires <cr>/self_consistent_flag=1 and <photchem>/mode=ncr (both set in
# athinput.tigress_ncr) and the 10-column cooling table of the ncr-cr-coupling branch.
#
# Runs the production input (athinput.tigress_ncr) but overrides the mesh to 8 pc in a
# box twice as tall as the MHD run's:
#   128x128x1536 over 1024x1024x12288 pc (|z| <= 6144 pc), 32^3 blocks
#   -> 4*4*48 = 768 blocks -> 768 ranks (1 block/rank) = 8 full nodes.
#
# Production path: not a fresh start (a fresh 8 pc start in the tall box puts first-order
# fluxes and floors on ~30% of the cells above |z| = 3 kpc), but the t = 150 restart file of
# the 16 pc run refined with tigris_tools refine-restart --refine 2 into
# $RUNBASE/crmhd-ncr-8pc-t150, continued with: sbatch tigress_ncr_crmhd_8pc_tc.slurm -r -t150
# If the floors fire too often at 16 pc, raise hydro/dfloor (1e-8) in athinput.restart_add.
#
# Toolchain: built by build_tigress.sh --machine=stellar --cc=<toolchain>; the
# matching modules come from env.sh. The default is DEFAULT_TOOLCHAIN of env.sh, the
# production choice (icpx + Open MPI since 2026-12-08; see README.md).
#
# This is the env.sh version of tigress_ncr_crmhd_8pc.slurm (which keeps its fixed icpx +
# Open MPI modules and tigris_ncr_crmhd-fft.exe). Both use the run directory
# $RUNBASE/crmhd-ncr-8pc[TAG], so -r continues a run started by the other script.
#
# Long production run: chains itself via restart when it stops on the walltime
# soft limit (athena exit code 3).
#
# Restart files: one every 10 code units (output4 of athinput.tigress_ncr). At the start and
# end of every segment, prune_rst deletes the numbered ones except those at multiples of
# RST_KEEP_DT (t = 50, 100, ...; the time is read from the file header) and the newest;
# final.rst is never deleted. Files in subdirectories are left alone.
#
# Usage:
#   sbatch tigress_ncr_crmhd_8pc_tc.slurm [-r] [TAG]
#     -r  : restart from $PID.final.rst in the run directory, or, if there is none,
#           from the newest $PID.NNNNN.rst there (e.g. a checkpoint copied from another cluster)
#     TAG : suffix of the run-directory name
#   env CC      : toolchain [default: DEFAULT_TOOLCHAIN of env.sh]
#   env RUNBASE : parent of the run directory [default: /scratch/gpfs/$USER/tigress_ncr]
#   env WORKTREE   : tigris worktree the exe was built from [default: ncr-prod-2612, i.e.
#                    tigris-master 467ba8589 + vectorization/p2-cr-opacity + #451, since 2026-12-17]
#   env EXE_SUFFIX : --exe_suffix of the build [default: prod2612, i.e.
#                    tigris_ncr_crmhd-fft-icpx-prod2612.exe; EXE_SUFFIX= for no suffix]
#   env STALL_MIN  : minutes without new Athena stdout before the step counts as hung; the
#                    stack of every rank goes to stall_stacks.<jobid>/ in the run directory,
#                    the step is killed and the job is not resubmitted [default: 30; 0 = off]
#   env RESUBMIT   : 0 runs a single segment: no resubmission on the walltime exit [default: 1]
#   env ATH_WALL   : Athena's walltime soft limit (-t) [default: 23:30:00]
#   env EXTRA_PARAMS : more runtime parameters, appended on a fresh start
#   env RST_KEEP_DT: keep the numbered restart files at multiples of this time [default: 50]
#   Debug test (the stellar-debug QOS takes jobs of <= 30 min):
#     RESUBMIT=0 ATH_WALL=00:15:00 sbatch --time=00:30:00 <this script> "" -dbg

STARTFLAG=$1
TAG=$2

# Problem definition and paths
physics=crmhd
grav=fft
prob=tigress_ncr
PID=TIGRESS_NCR
WORKTREE=${WORKTREE:-ncr-prod-2612}
EXE_SUFFIX=${EXE_SUFFIX-prod2612}
SRCDIR=$HOME/tigris/.worktrees/$WORKTREE  # worktree the exe was built from (10-column cooling table)
SCRIPTDIR=$HOME/tigris_scripts/$prob         # holds athinput.$prob
SLURMDIR=$SCRIPTDIR/stellar            # holds the exe, env.sh and this script
SCRIPT=${prob}_${physics}_8pc_tc.slurm

source "$SLURMDIR/env.sh"
CC=${CC:-$DEFAULT_TOOLCHAIN}  # a resubmitted segment keeps the CC of the first one
load_toolchain "$CC" || exit 1

# Executable (under $SLURMDIR) and input file
EXE=tigris_ncr_${physics}-${grav}-${CC}${EXE_SUFFIX:+-$EXE_SUFFIX}.exe  # e.g. tigris_ncr_crmhd-fft-icpx.exe
EXEPATH=${SLURMDIR}/$EXE
INPUT=${SCRIPTDIR}/athinput.${prob}

# --- 8 pc override: refine the 16 pc input to 8 pc and double the box height ----
HIRES="mesh/nx1=128 mesh/nx2=128 mesh/nx3=1536 mesh/x3min=-6144 mesh/x3max=6144"
# ------------------------------------------------------------------------------

# Data tables
TBLDIR="$SRCDIR/inputs/tables"
COOL_TBL="tigress_coolftn_ncr.txt"
POPSYNTH_TBL="Z014_GenevaV00.txt"

# Informative run-directory name: <physics>-ncr-<res>pc (res from box / override nx1)
mesh_val () {
    grep -E "^[[:space:]]*$1[[:space:]]*=" "$INPUT" | head -1 | sed -E 's/#.*//; s/[^=]*=[[:space:]]*//; s/[[:space:]]*$//'
}
x1min=$(mesh_val x1min); x1max=$(mesh_val x1max)
nx1=$(echo "$HIRES" | grep -oE 'nx1=[0-9]+' | head -1 | cut -d= -f2)
res=$(( (x1max - x1min) / nx1 ))
RUNNAME=${physics}-ncr-${res}pc${TAG}
RUNBASE=${RUNBASE:-/scratch/gpfs/$USER/tigress_ncr}
RUNDIR=$RUNBASE/$RUNNAME

# Runtime parameter overrides (data-table filenames must be relative to RUNDIR).
# cr/photchem_flag=1 turns on the CR<->NCR coupling.
params="job/problem_id=$PID job/output_timing=true $HIRES cr/photchem_flag=1 \
        ray_tracing/rayt_sparse=true ray_tracing/dist_xy_max=2048 ray_tracing/eps_extinct=1.e-8 \
        photchem_ncr/coolftn_file=$COOL_TBL feedback/pop_synth_file=$POPSYNTH_TBL $EXTRA_PARAMS"
ATH_WALL=${ATH_WALL:-23:30:00}
RST_KEEP_DT=${RST_KEEP_DT:-50}

echo "RUNDIR = $RUNDIR"
echo "EXE    = $EXEPATH"
echo "INPUT  = $INPUT"

if [ ! -x "$EXEPATH" ]; then
    echo "ERROR: executable not found: $EXEPATH"
    echo "       build it with: build_tigress.sh --machine=stellar --cc=$CC --physics=$physics --worktree=$WORKTREE${EXE_SUFFIX:+ --exe_suffix=$EXE_SUFFIX}"
    exit 1
fi

# Create/clean the run directory. A fresh start never deletes restart files.
if [ -d "$RUNDIR" ] ; then
    echo "directory exists"
    if [[ $STARTFLAG != "-r" ]]; then
        if compgen -G "$RUNDIR/*.rst" > /dev/null; then
            echo "ERROR: $RUNDIR holds restart files; use -r, or move them away for a fresh start"
            exit 1
        fi
        echo "cleaning up"
        rm -rf "$RUNDIR"/*
    fi
else
    mkdir -p "$RUNDIR"
fi

cd "$RUNDIR"
echo "params = $params"
set -o pipefail

# Stage the executable and tables on every segment so a toolchain change takes effect.
cp "${SLURMDIR}/$SCRIPT" .
cp "$EXEPATH" .
cp "$TBLDIR/$COOL_TBL" .
cp "$TBLDIR/$POPSYNTH_TBL" .

# Stall watchdog: a hung MPI step prints nothing until the walltime kills it. When the
# Athena stdout ($2) stops growing for STALL_MIN minutes, dump the stack of every rank
# with gstack and kill the step (srun, PID $1). The ranks are found by process name: Slurm
# starts them by absolute path, and the kernel keeps the first 15 characters of the name.
# stall_stacks.<jobid>/ gets <node>.<pid>.txt (stack), <node>.ps.txt (process list),
# and summary.txt (the most common tigris frames over the ranks, also in the job output).
STALL_MIN=${STALL_MIN:-30}
stall_summary () {
    local d=$1 f
    for f in "$d"/*.[0-9]*.txt; do
        [ -e "$f" ] || continue
        # main thread (Thread 1, or the whole file for one thread): innermost three
        # frames outside the system and MPI libraries
        awk '/^Thread /{main=($2==1)} (main||!seen_thread) && /^#[0-9]/ && !/ from \/(usr|lib|opt)/ {
                 for (k=1;k<=NF;k++) if ($k=="in") {print $(k+1); break} }
             /^Thread /{seen_thread=1}' "$f" | head -3 | paste -sd'<' -
    done | sort | uniq -c | sort -rn
}
watch_stall () {
    local last=-1 idle=0 size d n
    while kill -0 "$1" 2>/dev/null; do
        sleep 60
        size=$(stat -c %s "$2" 2>/dev/null || echo 0)
        if [[ $size -ne $last ]]; then last=$size; idle=0; continue; fi
        idle=$((idle+1))
        if (( idle >= STALL_MIN )); then
            d=$RUNDIR/stall_stacks.$SLURM_JOB_ID
            echo "STALL: $2 unchanged for $STALL_MIN min at $(date); stacks in $d"
            mkdir -p "$d"
            # --mem=0: the hung step holds all the job's memory
            timeout 900 srun --overlap --mem=0 -N "$SLURM_JOB_NUM_NODES" --ntasks-per-node=1 bash -c \
                "h=\$(hostname -s); ps -u $USER -o pid,stat,pcpu,rss,etime,args > $d/\$h.ps.txt
                 for p in \$(pgrep -u $USER -x '${EXE:0:15}'); do
                     timeout 600 gstack \$p > $d/\$h.\$p.txt 2>&1 &
                 done; wait"
            n=$(ls "$d" | grep -vc -e '\.ps\.txt$' -e '^summary')
            { echo "stall at $(date) after: $(tail -1 "$2")"
              echo "stacks of $n ranks; count, innermost tigris frames:"
              stall_summary "$d" | head -20; } > "$d/summary.txt"
            echo "STALL: stacks of $n ranks; summary.txt:"; sed 's/^/  /' "$d/summary.txt"
            kill -TERM "$1"; sleep 60; kill -KILL "$1" 2>/dev/null
            return
        fi
    done
}

# Delete the numbered restart files except those at multiples of RST_KEEP_DT and the newest;
# final.rst is kept. The time of a file comes from its header: a numbered restart file
# stores the next_time of the *next* dump, so its own time is next_time - dt. (Its number
# does not give the time: a restart from a final.rst written exactly at an output time
# skips that time, so 00010 of this run is at t = 110.)
rst_time () {
    head -c 300000 "$1" | strings | awk '
        /^<output/ {blk=1; rst=0; nt=""; dt=""; next}
        /^</       {blk=0}
        blk && /^file_type/ && $3=="rst" {rst=1}
        blk && /^next_time/ {nt=$3}
        blk && /^dt/        {dt=$3}
        rst && nt!="" && dt!="" {printf "%.6f\n", nt-dt; exit}'
}
prune_rst () {
    local newest f t
    newest=$(ls -1 $PID.[0-9]*.rst 2>/dev/null | sort | tail -1)
    for f in $PID.[0-9]*.rst; do
        [ -f "$f" ] && [ "$f" != "$newest" ] || continue
        t=$(rst_time "$f")
        [ -n "$t" ] || { echo "prune_rst: no time in $f; kept"; continue; }
        awk -v t="$t" -v k="$RST_KEEP_DT" 'BEGIN{r=t-k*int(t/k+0.5); exit !(r<1e-6 && r>-1e-6)}' \
            && continue
        echo "prune_rst: deleting $f (t = $t)"
        rm -f "$f"
    done
}
prune_rst

RSTINPUT=$PID.final.rst
if [[ $STARTFLAG == "-r" && ! -f "$RSTINPUT" ]]; then
    RSTINPUT=$(ls -1 $PID.[0-9]*.rst 2>/dev/null | sort | tail -1)
fi

if [[ $STARTFLAG != "-r" ]]; then
    echo "Starting fresh"
    cp "$INPUT" .
    OUTFILE=$RUNDIR/out.txt
    srun --cpu-bind=cores "./$EXE" -i "$(basename "$INPUT")" -t $ATH_WALL $params \
        1> "$OUTFILE" 2> "$RUNDIR/err.txt" &
elif [ -n "$RSTINPUT" ] && [ -f "$RSTINPUT" ]; then
    echo "Restarting from $RSTINPUT"
    rstnum=$(ls out*.txt 2>/dev/null | wc -l)
    # Parameters absent from the restart file (e.g. a new <hydro> switch) cannot be
    # set on the command line; put them in $RESTART_ADD in the run directory.
    RESTART_ADD=athinput.restart_add
    ADDARG=""
    if [ -f "$RESTART_ADD" ]; then
        ADDARG="-i $RESTART_ADD"
        echo "Restart add-on input: $RESTART_ADD"
    fi
    OUTFILE=$RUNDIR/out.r${rstnum}.txt
    srun --cpu-bind=cores "./$EXE" -r "$RSTINPUT" $ADDARG -t $ATH_WALL \
        1> "$OUTFILE" 2> "$RUNDIR/err.r${rstnum}.txt" &
else
    echo "ERROR: -r given but no restart file in $RUNDIR"
    exit 1
fi

SRUN_PID=$!
WATCH_PID=""
if (( STALL_MIN > 0 )); then
    watch_stall "$SRUN_PID" "$OUTFILE" &
    WATCH_PID=$!
fi
wait "$SRUN_PID"
EXITCODE=$?
[ -n "$WATCH_PID" ] && kill "$WATCH_PID" 2>/dev/null
echo "EXITCODE = $EXITCODE"
set +o pipefail
prune_rst

# Athena exits with code 3 when it stops on the walltime soft limit (-t): resubmit.
if [[ $EXITCODE -eq 3 && ${RESUBMIT:-1} == 0 ]]; then
    echo "RESUBMIT=0: not resubmitting"
elif [[ $EXITCODE -eq 3 ]]; then
    echo "Resubmitting"
    cd "$SLURMDIR"
    CC=$CC RUNBASE=$RUNBASE WORKTREE=$WORKTREE EXE_SUFFIX=$EXE_SUFFIX ATH_WALL=$ATH_WALL RST_KEEP_DT=$RST_KEEP_DT sbatch "$SCRIPT" -r "$TAG"
fi

# make quick snapshots (needs the pyathena conda env, which is not set up on this cluster yet)
cd "$RUNDIR"
pythonscript=$HOME/TIGRESS-CR/python/plot_slices_ncr.py
if [ -d "$HOME/.conda/envs/pyathena" ] && [ -f "$pythonscript" ]; then
    module purge; module load anaconda3/2024.6 openmpi/gcc/4.1.6; conda activate pyathena
    export PYTHONPATH="$HOME/pyathena_master:$PYTHONPATH"
    srun python -m mpi4py "$pythonscript" "$(pwd)"
else
    echo "Skipping snapshots: pyathena env or $pythonscript not found"
fi

# Per-run hook after the snapshots, e.g. the comparison report of crmhd-ncr-8pc-v2
# (tigress_ncr/report/crmhd_compare.py)
cd "$RUNDIR"
if [ -x post_segment.sh ]; then
    echo "Running post_segment.sh"
    ./post_segment.sh >> post_segment.log 2>&1 || echo "post_segment.sh failed; see post_segment.log"
fi
