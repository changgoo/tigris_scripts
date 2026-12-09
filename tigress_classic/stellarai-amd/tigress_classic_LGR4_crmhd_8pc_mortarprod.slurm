#!/bin/bash
#SBATCH --job-name=LGR4-cr8prod
#SBATCH --account=eost
#SBATCH --partition=cpu
#SBATCH -N 8
#SBATCH --ntasks-per-node=96   # 768 ranks = 768 meshblocks (BlockFFT: 1 block/rank)
#SBATCH --exclusive
#SBATCH --exclude=sai-n07n14   # node failures on 2026-10-14 and 10-16
#SBATCH --time=24:00:00        # site maximum since 2026-10-07 (QOS medium); chains via -r
#SBATCH --mail-type=all
#SBATCH --mail-user=changgoo@princeton.edu
#SBATCH --output=LGR4-cr8prod-%j.out
#
# LGR4 CRMHD, 8 pc, mortar production: from the t = 450 production checkpoint to t = 700 with
#   - the mortar split shear face (shear_scheme = split, shear_split_emf = mortar; B1 on
#     the outer face projected onto the inner one at the restart, shear_mortar_project = true)
#   - ct_method = ctc (the mortar refuses uct_hlld, which the checkpoint used)
#   - CR HLL speeds <cr>/hll_speeds = $HLL: zhao (Zhao, Bai & Ostriker 2026 Eq. 55) or
#     symmetric (the code's default)
#   - CR shear ghosts' F_c,y boosted to the receiving frame (fix A, PR #389: always on)
#   - no dual energy (PHYSICS=crmhd; the dual-energy scalar of the checkpoint is skipped)
# Branch lgr4-mortar-prod = tigris-master @ 73a9e2290 (incl. #385 hll_speeds) + tigris_seam
# @ 60e42d60b (mortar) + PR #389 @ 4c3bd6598 (fix A) + sink-merge fix (81a5c58f1) +
# non-dual restart fix (11ee581be).
#   mesh 128x128x1536 over +-512 x +-512 x +-6144 pc, 32^3 blocks -> 768 blocks
#   cost (split run, t = 450 -> 490): dt = 1.2e-4 (CR-limited), ~1235 s per unit time
#   -> ~86 h for t = 250, 4 segments
#
# Usage:
#   sbatch tigress_classic_LGR4_crmhd_8pc_mortar.slurm        # first segment, from $SRC_RST
#   sbatch tigress_classic_LGR4_crmhd_8pc_mortar.slurm -r     # continue from the run directory
#   env HLL    : <cr>/hll_speeds, zhao | symmetric [default: zhao]; picks the run directory
#   env PHYSICS: crmhd | crmhd_duale [default: crmhd]
#   env SUFFIX : exe suffix, tigris_<PHYSICS>-blockfft-gcc-<SUFFIX>.exe [default: mortarprod, branch lgr4-mortar-prod]
#   e.g. HLL=symmetric sbatch -J LGR4-cr8psym tigress_classic_LGR4_crmhd_8pc_mortarprod.slurm
#   env CC     : toolchain [default: gcc]
#   env RST_LAST: with -r, set output4/next_time once; athena adds dt to a next_time given
#                 at restart, so pass the time of the previous checkpoint.
#                 Cleared on the automatic resubmission.
# Stops on the walltime soft limit (exit code 3) and resubmits itself with -r.
# After every segment it submits tigress_classic_postproc.slurm (quick-look frames + movies;
#   redraws all frames each time).

STARTFLAG=$1
CC=${CC:-gcc}
SUFFIX=${SUFFIX:-mortarprod}
HLL=${HLL:-zhao}
PHYSICS=${PHYSICS:-crmhd}
TLIM=700

PID=TIGRESS
SLURMDIR=$HOME/tigris_scripts/tigress_classic/stellarai-amd
SCRIPT=tigress_classic_LGR4_crmhd_8pc_mortarprod.slurm
TBLDIR=$HOME/tigris/inputs/tables
SRC_RST=/scratch/gpfs/EOST/$USER/tigress_classic_sync/rst/crmhd.00014.rst   # t = 450
RUNDIR=/scratch/gpfs/EOST/$USER/tigress_classic/LGR4-crmhd-8pc-mortarprod-${HLL}-t450
TWALL=23:30:00  # athena soft limit, inside the slurm limit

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
<cr>
hll_speeds           = $HLL
shear_flux_limiter   = false
<output4>
dt = 10     # rst every 10 units (6.7 GB each; 3.4 h of compute)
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
    cd "$SLURMDIR" && CC=$CC SUFFIX=$SUFFIX HLL=$HLL PHYSICS=$PHYSICS RST_LAST= sbatch -J "$SLURM_JOB_NAME" "$SCRIPT" -r
fi

# Quick-look figures and movies of everything written so far.
PPNAME=pp-$(basename "$RUNDIR")   # wait for any postproc of this run still queued or running
PPDEP=$(squeue -h -u $USER -n $PPNAME -o %i | paste -sd: -)
cd "$SLURMDIR" && sbatch -J $PPNAME ${PPDEP:+--dependency=afterany:$PPDEP} --ntasks-per-node=24 tigress_classic_postproc.slurm "$RUNDIR"
