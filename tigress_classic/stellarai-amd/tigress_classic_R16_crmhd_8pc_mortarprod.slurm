#!/bin/bash
#SBATCH --job-name=R16-cr8prod
#SBATCH --account=eost
#SBATCH --partition=cpu
#SBATCH -N 11
#SBATCH --ntasks=1024          # 1024 meshblocks of 64x64x32 (merged checkpoint), 1 per rank (BlockFFT)
#SBATCH --ntasks-per-node=94   # at most; 11 x 94 >= 1024
#SBATCH --exclusive
#SBATCH --exclude=sai-n07n14   # node failures on 2026-10-14 and 10-16
#SBATCH --time=24:00:00        # site maximum (QOS medium); chains via -r
#SBATCH --mail-type=all
#SBATCH --mail-user=changgoo@princeton.edu
#SBATCH --output=%x-%j.out
#
# SUPERSEDED (2026-12-17): these runs used ext_grav = force without the factor R0 in the
# dark-matter force (tigris PR #451), so they had almost no dark-matter gravity. New R16 runs:
#   MODEL=R16 PHYSICS=crmhd TLIM=1650 sbatch -J R16-cr8cp -N 22 -n 2048 tigress_classic_8pc_cr_prod.slurm
# This script still continues the old run (-r); a fresh start needs ALLOW_OLD_GRAVITY=1.
#
# CRMHD, 8 pc, mortar production rerun of R16 from the original run (crmhd_duale-8pc-R16_tall,
# NASA, b4a50efce, remap + uct_hlld + dual energy, 4096 ranks) at t = 1150, to t = 1600.
# Same scheme as tigress_classic_crmhd_8pc_mortarprod.slurm (LGR4/R8): split shear face with the
# mortar EMF (B1 projected at the restart), ct_method = ctc, CR hll_speeds = zhao, fix A, no
# dual energy (the checkpoint's dual-energy scalar is skipped). Branch lgr4-mortar-prod @ 1ea410118.
# R16 settings (user, 2026-11-25): floors dfloor = pfloor = 1e-8 (original 1e-6), r_return 200,
# prim + parbin every 5, uov every 20, rst every 50, zprof 1, hst/phase_hst 0.01.
#   mesh 256x256x2048 over +-1024 x +-1024 x +-8192 pc, 32^3 blocks -> 4096 blocks
#   BlockFFT builds one FFT brick per meshblock, so ranks = meshblocks. The original checkpoint
#   has 4096 blocks of 32^3; tigris_tools refine_restart (branch block-merge, --refine 1
#   --block-size 64,64,32) merged it into 1024 blocks for 1024 ranks
#   (tigress_classic_sync/merge_r16_crmhd.slurm). The restart file is chosen by the rank count.
#   cost estimate (LGR4/R8 CR reruns: 0.12-0.13 s per cycle per 32^3 cells per rank, dt 1.2e-4):
#     measured (1024 ranks, 830 cycles, 2026-11-25): crcompute 0.355 s/cycle, 3.80e8 zone-cycles/cpu-s
#     (mortarprod 0.412 s, 3.27e8) -> 0.82 h per unit, 1150 -> 1600 ~15 days; 2048 ranks ~8-9 days
# Dump numbers: athena moves a next_time given at the restart on by one dt, so nothing is written
# at t = 1150: prim and parbin N at t = 5 (N + 1) (out2.00230 = t 1155), uov N at t = 20 (N + 1)
# (out7.00058 = t 1180), zprof N at t = N.
#
# Usage:
#   sbatch tigress_classic_R16_crmhd_8pc_mortarprod.slurm                       # first segment, 1024 ranks
#   sbatch -N 22 -n 2048 tigress_classic_R16_crmhd_8pc_mortarprod.slurm         # 2048 blocks of 64x32x32
#   sbatch -N 44 -n 4096 tigress_classic_R16_crmhd_8pc_mortarprod.slurm         # original 4096 blocks
#   SRC_RST=<file> NBLOCKS=<n> sbatch -N .. -n <n> ...                           # another merged file
#   sbatch [-N .. -n ..] tigress_classic_R16_crmhd_8pc_mortarprod.slurm -r      # continue
#   TEST=1 sbatch -t 00:30:00 tigress_classic_R16_crmhd_8pc_mortarprod.slurm    # start-up/speed test:
#          run directory tmp/r16-setup/test-crmhd-<suffix>-n<ranks>, to t = TEST_TLIM (default 1150.1),
#          no resubmission, no postproc
#   env HLL, SUFFIX, CC, RST_LAST: as in tigress_classic_crmhd_8pc_mortarprod.slurm
# Stops on the walltime soft limit (exit code 3) and resubmits itself with -r on the same number
# of nodes and ranks. After every segment it submits tigress_classic_postproc.slurm with 6 tasks
# (R16 dumps need ~30-40 GB per task).

STARTFLAG=$1
if [[ $STARTFLAG != "-r" && -z $TEST && $ALLOW_OLD_GRAVITY != 1 ]]; then
    echo "ERROR: superseded (no dark-matter gravity); use tigress_classic_8pc_cr_prod.slurm," \
         "or set ALLOW_OLD_GRAVITY=1"; exit 1
fi
CC=${CC:-gcc}
SUFFIX=${SUFFIX:-crcompute}   # lgr4-mortar-prod + CR vectorization (branch mortar-prod-crcompute)
HLL=${HLL:-zhao}
PHYSICS=crmhd
MODEL=R16
T0=1150
TLIM=1650   # 1600 until 2026-12-09, extended by 50 (user)

PID=TIGRESS
SLURMDIR=$HOME/tigris_scripts/tigress_classic/stellarai-amd
SCRIPT=tigress_classic_R16_crmhd_8pc_mortarprod.slurm
TBLDIR=$HOME/tigris/inputs/tables
[ -d "$TBLDIR" ] || TBLDIR=$HOME/tigris/.worktrees/mortar-prod3/inputs/tables   # main checkout without inputs/tables
RSTDIR=/scratch/gpfs/EOST/$USER/tigress_classic_sync/rst   # copies: /projects is not mounted on compute nodes
# crmhd_duale-8pc-R16_tall-rst TIGRESS.00050.rst (t = 1150.0001), 4096 blocks; merged copy with 1024
case $SLURM_NTASKS in
    4096) SRC_RST=${SRC_RST:-$RSTDIR/R16_crmhd.00050.rst}; NBLOCKS=${NBLOCKS:-4096} ;;
    2048) SRC_RST=${SRC_RST:-$RSTDIR/R16_crmhd-mb64x32x32.00050.rst}; NBLOCKS=${NBLOCKS:-2048} ;;
    1024) SRC_RST=${SRC_RST:-$RSTDIR/R16_crmhd-mb64x64x32.00050.rst}; NBLOCKS=${NBLOCKS:-1024} ;;
esac
HTAG=$([ "$HLL" == zhao ] || echo "-$HLL")
RUNDIR=/scratch/gpfs/EOST/$USER/tigress_classic/${MODEL}-crmhd-8pc-mortarprod${HTAG}-t${T0}
TWALL=23:30:00  # athena soft limit, inside the slurm limit
if [[ -n $TEST ]]; then
    RUNDIR=/scratch/gpfs/EOST/$USER/tmp/r16-setup/test-crmhd-${SUFFIX}-n${SLURM_NTASKS}
    TLIM=${TEST_TLIM:-1150.1}
    TWALL=00:25:00
fi
if [[ $STARTFLAG != "-r" && ( -z $SRC_RST || $NBLOCKS != "$SLURM_NTASKS" ) ]]; then
    echo "ERROR: BlockFFT needs one meshblock per rank: no restart file for $SLURM_NTASKS ranks"
    echo "  (4096, 2048 or 1024, or set SRC_RST and NBLOCKS)"; exit 1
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
<cr>
hll_speeds           = $HLL
shear_flux_limiter   = false
<particle1>
r_return             = 200
<output2>
dt = 5      # prim (original: none)
<output3>
dt = 5      # parbin
<output4>
dt = 50     # rst (~35 GB each)
<output7>
dt = 20     # uov (original: none)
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
    cd "$SLURMDIR" && CC=$CC SUFFIX=$SUFFIX HLL=$HLL RST_LAST= \
        sbatch -J "$SLURM_JOB_NAME" -N "$SLURM_JOB_NUM_NODES" -n "$SLURM_NTASKS" "$SCRIPT" -r
fi

# Quick-look figures and movies of everything written so far.
PPNAME=pp-$(basename "$RUNDIR")   # wait for any postproc of this run still queued or running
PPDEP=$(squeue -h -u $USER -n $PPNAME -o %i | paste -sd: -)
cd "$SLURMDIR" && sbatch -J $PPNAME ${PPDEP:+--dependency=afterany:$PPDEP} --ntasks-per-node=6 tigress_classic_postproc.slurm "$RUNDIR"
