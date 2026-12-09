#!/bin/bash
#SBATCH --job-name=LGR4-mhd8prod
#SBATCH --account=eost
#SBATCH --partition=cpu
#SBATCH -N 8
#SBATCH --ntasks-per-node=96   # 768 ranks = 768 meshblocks (BlockFFT: 1 block/rank)
#SBATCH --exclusive
#SBATCH --exclude=sai-n07n14   # node failures on 2026-10-14 and 10-16
#SBATCH --time=14:00:00        # t = 450 -> 700 takes ~10 h (450 -> 460 test: 141 s per unit)
#SBATCH --mail-type=all
#SBATCH --mail-user=changgoo@princeton.edu
#SBATCH --output=LGR4-mhd8prod-%j.out
#
# LGR4 pure MHD, 8 pc, mortar production: the counterpart of the CRMHD mortar production,
# from the colleague's midtall_LGR4_mhd_duale run (remap, uct_hlld, dual energy) at
# t = 450 (TIGRESS.00009.rst, copied to tigress_classic_sync/rst/mhd.00009.rst) to t = 700 with
#   - the mortar split shear face (shear_scheme = split, shear_split_emf = mortar; B1 on
#     the outer face projected onto the inner one at the restart, shear_mortar_project = true)
#   - ct_method = ctc (the mortar refuses uct_hlld, which the checkpoint used)
#   - no dual energy (PHYSICS=mhd; the dual-energy scalar of the checkpoint is skipped)
# Branch lgr4-mortar-prod = tigris-master @ 73a9e2290 + tigris_seam @ 60e42d60b (mortar) +
# PR #389 @ 4c3bd6598 + sink-merge fix (81a5c58f1) + non-dual restart fix (11ee581be).
#   mesh 128x128x1536 over +-512 x +-512 x +-6144 pc, 32^3 blocks -> 768 blocks
#
# Usage:
#   sbatch tigress_classic_LGR4_mhd_8pc_mortarprod.slurm        # first segment, from $SRC_RST
#   sbatch tigress_classic_LGR4_mhd_8pc_mortarprod.slurm -r     # continue from the run directory
#   env SUFFIX : exe suffix, tigris_mhd-blockfft-gcc-<SUFFIX>.exe [default: mortarprod]
#   env CC     : toolchain [default: gcc]
#   env RST_LAST: with -r, set output4/next_time once (see the CRMHD script).
# Stops on the walltime soft limit (exit code 3) and resubmits itself with -r.
# After every segment it submits tigress_classic_postproc.slurm.

STARTFLAG=$1
CC=${CC:-gcc}
SUFFIX=${SUFFIX:-mortarprod}
PHYSICS=mhd
TLIM=700

PID=TIGRESS
SLURMDIR=$HOME/tigris_scripts/tigress_classic/stellarai-amd
SCRIPT=tigress_classic_LGR4_mhd_8pc_mortarprod.slurm
TBLDIR=$HOME/tigris/inputs/tables
SRC_RST=/scratch/gpfs/EOST/$USER/tigress_classic_sync/rst/mhd.00009.rst   # t = 450; copy of the colleague's TIGRESS.00009.rst (/projects is not mounted on the compute nodes)
RUNDIR=/scratch/gpfs/EOST/$USER/tigress_classic/LGR4-mhd-8pc-mortarprod-t450
TWALL=13:30:00  # athena soft limit, inside the slurm limit

source "$SLURMDIR/env.sh"
load_toolchain "$CC" || exit 1
EXE=tigris_${PHYSICS}-blockfft-${CC}-${SUFFIX}.exe
if [ ! -x "$SLURMDIR/$EXE" ]; then
    echo "ERROR: executable not found: $SLURMDIR/$EXE"
    echo "  build: build_tigress.sh --machine=stellarai-amd --cc=$CC --physics=$PHYSICS --grav=blockfft --worktree=<branch> --exe_suffix=$SUFFIX"
    exit 1
fi

if [[ $STARTFLAG != "-r" ]]; then
    if compgen -G "$RUNDIR/*.rst" > /dev/null; then
        echo "ERROR: $RUNDIR holds restart files; use -r"; exit 1
    fi
    mkdir -p "$RUNDIR"
fi
cd "$RUNDIR" || exit 1
cp "$SLURMDIR/$SCRIPT" "$SLURMDIR/$EXE" "$SLURMDIR/${EXE%.exe}.buildinfo" .
cp "$TBLDIR/tigress_coolftn.txt" "$TBLDIR/Z014_GenevaV00.txt" .

# Switches that are not in the t = 450 checkpoint's input.
cat > athinput.restart_add <<EOF
<orbital_advection>
shear_scheme         = split    # shear-face fluxes in two pieces per face (default remap)
shear_split_emf      = mortar   # piece face EMFs + mortar for B1 on the shear faces
shear_mortar_project = true     # project the outer-face B1 at restart (from a remap run)
<hydro>
ct_method            = ctc      # required by the mortar (checkpoint: uct_hlld)
shear_flux_limiter   = false
<output4>
dt = 10     # rst every 10 units (4.7 GB each; ~25 min of compute)
EOF

set -o pipefail
if [[ $STARTFLAG != "-r" ]]; then
    # Production outputs of the checkpoint are kept (hst/phase_hst 0.01, prim/parbin/zprof 1,
    # uov 10), rst every 10; history files start fresh in this directory.
    echo "Restarting from $SRC_RST (t = 450)"
    srun --cpu-bind=cores "./$EXE" -r "$SRC_RST" -i athinput.restart_add -t $TWALL \
        time/tlim=$TLIM output1/file_number=0 output5/file_number=0 output4/next_time=450 \
        1> out.txt 2> err.txt
else
    RSTINPUT=$PID.final.rst
    [ -f "$RSTINPUT" ] || RSTINPUT=$(ls -1 $PID.[0-9]*.rst 2>/dev/null | sort | tail -1)
    if [ -z "$RSTINPUT" ]; then echo "ERROR: no restart file in $RUNDIR"; exit 1; fi
    rstnum=$(ls out*.txt 2>/dev/null | wc -l)
    echo "Restarting from $RUNDIR/$RSTINPUT"
    srun --cpu-bind=cores "./$EXE" -r "$RSTINPUT" -i athinput.restart_add -t $TWALL \
        ${RST_LAST:+output4/next_time=$RST_LAST} 1> out.r${rstnum}.txt 2> err.r${rstnum}.txt
fi
EXITCODE=$?
set +o pipefail
echo "EXITCODE = $EXITCODE"

if [[ $EXITCODE -eq 3 ]]; then
    echo "Resubmitting"
    cd "$SLURMDIR" && CC=$CC SUFFIX=$SUFFIX RST_LAST= sbatch -J "$SLURM_JOB_NAME" "$SCRIPT" -r
fi

# Quick-look figures and movies of everything written so far.
PPNAME=pp-$(basename "$RUNDIR")   # wait for any postproc of this run still queued or running
PPDEP=$(squeue -h -u $USER -n $PPNAME -o %i | paste -sd: -)
cd "$SLURMDIR" && sbatch -J $PPNAME ${PPDEP:+--dependency=afterany:$PPDEP} --ntasks-per-node=24 tigress_classic_postproc.slurm "$RUNDIR"
