#!/bin/bash
#SBATCH --job-name=R16-mhd8prod
#SBATCH --account=eost
#SBATCH --partition=cpu
#SBATCH -N 6
#SBATCH --ntasks=512           # 512 meshblocks of 64^3 -> 1 per rank (the most ranks possible)
#SBATCH --ntasks-per-node=86   # at most; 6 x 86 >= 512
#SBATCH --exclusive
#SBATCH --exclude=sai-n07n14   # node failures on 2026-10-14 and 10-16
#SBATCH --time=24:00:00        # site maximum (QOS medium); chains via -r
#SBATCH --mail-type=all
#SBATCH --mail-user=changgoo@princeton.edu
#SBATCH --output=%x-%j.out
#
# SUPERSEDED (2026-12-17): these runs used ext_grav = force without the factor R0 in the
# dark-matter force (tigris PR #451), so they had almost no dark-matter gravity. New R16 runs:
#   MODEL=R16 PHYSICS=mhd TLIM=1650 sbatch -J R16-mhd8cp -N 6 -n 512 tigress_classic_8pc_cr_prod.slurm
# This script still continues the old run (-r); a fresh start needs ALLOW_OLD_GRAVITY=1.
#
# Pure MHD, 8 pc, mortar production rerun of R16 from the original run
# (8kpc_R16_mhd_duale-8pc-b10-...-icpx, c7d6d3579, remap + uct_hlld + dual energy) at t = 1150,
# to t = 1600. Same scheme as tigress_classic_mhd_8pc_mortarprod.slurm (LGR4/R8): split shear
# face with the mortar EMF (B1 projected at the restart), ct_method = ctc, no dual energy (the
# checkpoint's dual-energy scalar is skipped). Branch lgr4-mortar-prod @ 1ea410118.
# R16 settings (user, 2026-11-25): floors dfloor = pfloor = 1e-8 (original 1e-6), r_return 200
# (original 100), prim + parbin every 5, uov every 20, rst every 50, zprof 1, hst/phase_hst 0.01.
#   mesh 256x256x2048 over +-1024 x +-1024 x +-8192 pc, 64^3 blocks -> 512 blocks
#   cost estimate (R8 MHD rerun: 0.083 s per cycle per 32^3 block per rank, dt 8.5e-4; 8x the
#   cells per rank here): ~4-5 units per hour if dt is similar -> 1150 -> 1600 ~4-5 days
# Dump numbers: athena moves a next_time given at the restart on by one dt, so nothing is written
# at t = 1150: prim and parbin N at t = 5 (N + 1) (out2.00230 = t 1155), uov N at t = 20 (N + 1)
# (out7.00058 = t 1180), zprof N at t = N.
#
# Usage:
#   sbatch tigress_classic_R16_mhd_8pc_mortarprod.slurm         # first segment
#   sbatch tigress_classic_R16_mhd_8pc_mortarprod.slurm -r      # continue
#   TEST=1 sbatch -t 00:30:00 tigress_classic_R16_mhd_8pc_mortarprod.slurm   # start-up test
#   env SUFFIX, CC, RST_LAST: as in tigress_classic_mhd_8pc_mortarprod.slurm
# Stops on the walltime soft limit (exit code 3) and resubmits itself with -r on the same number
# of nodes and ranks. After every segment it submits tigress_classic_postproc.slurm with 6 tasks
# (R16 dumps need ~30-40 GB per task).

STARTFLAG=$1
if [[ $STARTFLAG != "-r" && -z $TEST && $ALLOW_OLD_GRAVITY != 1 ]]; then
    echo "ERROR: superseded (no dark-matter gravity); use tigress_classic_8pc_cr_prod.slurm," \
         "or set ALLOW_OLD_GRAVITY=1"; exit 1
fi
CC=${CC:-gcc}
SUFFIX=${SUFFIX:-mortarprod}
PHYSICS=mhd
MODEL=R16
T0=1150
TLIM=1650   # 1600 until 2026-12-09, extended by 50 (user)
NBLOCKS=512

PID=TIGRESS
SLURMDIR=$HOME/tigris_scripts/tigress_classic/stellarai-amd
SCRIPT=tigress_classic_R16_mhd_8pc_mortarprod.slurm
TBLDIR=$HOME/tigris/inputs/tables
[ -d "$TBLDIR" ] || TBLDIR=$HOME/tigris/.worktrees/mortar-prod3/inputs/tables   # main checkout without inputs/tables
RSTDIR=/scratch/gpfs/EOST/$USER/tigress_classic_sync/rst   # copies: /projects is not mounted on compute nodes
SRC_RST=$RSTDIR/R16_mhd.00022.rst   # 8kpc_R16_mhd_duale-8pc-b10-...-icpx TIGRESS.00022.rst (t = 1150.0009)
RUNDIR=/scratch/gpfs/EOST/$USER/tigress_classic/${MODEL}-mhd-8pc-mortarprod-t${T0}
TWALL=23:30:00  # athena soft limit, inside the slurm limit
if [[ -n $TEST ]]; then
    RUNDIR=/scratch/gpfs/EOST/$USER/tmp/r16-setup/test-mhd-${SUFFIX}-n${SLURM_NTASKS}
    TLIM=${TEST_TLIM:-1150.5}
    TWALL=00:25:00
fi
if (( NBLOCKS % SLURM_NTASKS )); then
    echo "ERROR: $SLURM_NTASKS ranks do not divide $NBLOCKS meshblocks (BlockFFT)"; exit 1
fi

source "$SLURMDIR/env.sh"
load_toolchain "$CC" || exit 1
EXE=tigris_${PHYSICS}-blockfft-${CC}-${SUFFIX}.exe
if [ ! -x "$SLURMDIR/$EXE" ]; then
    echo "ERROR: executable not found: $SLURMDIR/$EXE"; exit 1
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

# Switches that are not in the checkpoint's input (applied again at every continuation).
cat > athinput.restart_add <<EOF
<orbital_advection>
shear_scheme         = split    # shear-face fluxes in two pieces per face (default remap)
shear_split_emf      = mortar   # piece face EMFs + mortar for B1 on the shear faces
shear_mortar_project = true     # project the outer-face B1 at restart (from a remap run)
<hydro>
ct_method            = ctc      # required by the mortar (checkpoint: uct_hlld)
shear_flux_limiter   = false
dfloor               = 1.e-8    # original 1.e-6
pfloor               = 1.e-8
<particle1>
r_return             = 200      # original 100
<output2>
dt = 5      # prim (original: 10)
<output3>
dt = 5      # parbin (original: 10)
<output4>
dt = 50     # rst (~18 GB each)
<output7>
dt = 20     # uov (original: 10)
EOF

set -o pipefail
if [[ $STARTFLAG != "-r" ]]; then
    # first prim/parbin at t = 1155 as number 230, first uov at t = 1180 as 58, first rst at 1250
    # (athena adds dt to each next_time given here); history files start fresh in this directory.
    echo "$MODEL: restarting from $SRC_RST (t = $T0) on $SLURM_NTASKS ranks, $SLURM_JOB_NUM_NODES nodes"
    srun --cpu-bind=cores "./$EXE" -r "$SRC_RST" -i athinput.restart_add -t $TWALL \
        time/tlim=$TLIM output1/file_number=0 output5/file_number=0 \
        output2/next_time=$T0 output2/file_number=$((T0 / 5)) \
        output3/next_time=$T0 output3/file_number=$((T0 / 5)) \
        output7/next_time=1160 output7/file_number=58 output4/next_time=1200 \
        1> out.txt 2> err.txt
else
    RSTINPUT=$PID.final.rst
    [ -f "$RSTINPUT" ] || RSTINPUT=$(ls -1 $PID.[0-9]*.rst 2>/dev/null | sort | tail -1)
    if [ -z "$RSTINPUT" ]; then echo "ERROR: no restart file in $RUNDIR"; exit 1; fi
    rstnum=$(ls out*.txt 2>/dev/null | wc -l)
    echo "$MODEL: restarting from $RUNDIR/$RSTINPUT on $SLURM_NTASKS ranks"
    srun --cpu-bind=cores "./$EXE" -r "$RSTINPUT" -i athinput.restart_add -t $TWALL time/tlim=$TLIM \
        ${RST_LAST:+output4/next_time=$RST_LAST} 1> out.r${rstnum}.txt 2> err.r${rstnum}.txt
fi
EXITCODE=$?
set +o pipefail
echo "EXITCODE = $EXITCODE"
[[ -n $TEST ]] && exit $EXITCODE

if [[ $EXITCODE -eq 3 ]]; then
    echo "Resubmitting"
    cd "$SLURMDIR" && CC=$CC SUFFIX=$SUFFIX RST_LAST= \
        sbatch -J "$SLURM_JOB_NAME" -N "$SLURM_JOB_NUM_NODES" -n "$SLURM_NTASKS" "$SCRIPT" -r
fi

# Quick-look figures and movies of everything written so far.
PPNAME=pp-$(basename "$RUNDIR")   # wait for any postproc of this run still queued or running
PPDEP=$(squeue -h -u $USER -n $PPNAME -o %i | paste -sd: -)
cd "$SLURMDIR" && sbatch -J $PPNAME ${PPDEP:+--dependency=afterany:$PPDEP} --ntasks-per-node=6 tigress_classic_postproc.slurm "$RUNDIR"
