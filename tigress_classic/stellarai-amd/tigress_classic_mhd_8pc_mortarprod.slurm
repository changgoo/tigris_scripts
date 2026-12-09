#!/bin/bash
#SBATCH --job-name=LGR4-mhd8prod
#SBATCH --account=eost
#SBATCH --partition=cpu
#SBATCH -N 8
#SBATCH --ntasks-per-node=96   # 768 ranks = 768 meshblocks (BlockFFT: 1 block/rank)
#SBATCH --exclusive
#SBATCH --exclude=sai-n07n14   # node failures on 2026-10-14 and 10-16
#SBATCH --time=24:00:00        # LGR4 250 -> 700 ~18 h, R8 250 -> 750 ~20 h (141 s per unit); chains via -r
#SBATCH --mail-type=all
#SBATCH --mail-user=changgoo@princeton.edu
#SBATCH --output=%x-%j.out
#
# Pure MHD, 8 pc, mortar production rerun of LGR4 or R8 from the original runs at t = 250
# (both written with dual energy, remap, uct_hlld), with
#   - the mortar split shear face (shear_scheme = split, shear_split_emf = mortar; B1 on
#     the outer face projected onto the inner one at the restart, shear_mortar_project = true)
#   - ct_method = ctc (the mortar refuses uct_hlld, which the checkpoints used)
#   - no dual energy (PHYSICS=mhd; the dual-energy scalar of the checkpoint is skipped)
# Branch lgr4-mortar-prod (see tigress_classic_crmhd_8pc_mortarprod.slurm).
#   mesh 128x128x1536 over +-512 x +-512 x +-6144 pc, 32^3 blocks -> 768 blocks
#   cost (LGR4 mortar test, t = 450 -> 460): ~141 s per unit time
#
# Usage (the job name sets the model's runs apart in squeue and the slice report):
#   MODEL=LGR4 sbatch -J LGR4-mhd8prod tigress_classic_mhd_8pc_mortarprod.slurm      # first segment
#   MODEL=R8   sbatch -J R8-mhd8prod   tigress_classic_mhd_8pc_mortarprod.slurm
#   MODEL=...  sbatch -J ...           tigress_classic_mhd_8pc_mortarprod.slurm -r   # continue
#   env MODEL  : LGR4 | R8 (restart file, run directory, end time) [default: LGR4]
#   env SUFFIX : exe suffix, tigris_mhd-blockfft-gcc-<SUFFIX>.exe [default: mortarprod]
#   env CC     : toolchain [default: gcc]
#   env RST_LAST: with -r, set output4/next_time once (see the CRMHD script).
# Stops on the walltime soft limit (exit code 3) and resubmits itself with -r.
# After every segment it submits tigress_classic_postproc.slurm.

STARTFLAG=$1
MODEL=${MODEL:-LGR4}
CC=${CC:-gcc}
SUFFIX=${SUFFIX:-mortarprod}
PHYSICS=mhd
T0=250

PID=TIGRESS
SLURMDIR=$HOME/tigris_scripts/tigress_classic/stellarai-amd
SCRIPT=tigress_classic_mhd_8pc_mortarprod.slurm
TBLDIR=$HOME/tigris/inputs/tables
[ -d "$TBLDIR" ] || TBLDIR=$HOME/tigris/.worktrees/mortar-prod3/inputs/tables   # main checkout without inputs/tables
RSTDIR=/scratch/gpfs/EOST/$USER/tigress_classic_sync/rst   # copies: /projects is not mounted on compute nodes
case $MODEL in
    # midtall_LGR4_mhd_duale-8pc-...-icpx TIGRESS.00005.rst (t = 250.0002)
    LGR4) SRC_RST=$RSTDIR/LGR4_mhd.00005.rst; TLIM=750 ;;   # 700 until 2026-12-09, extended by 50 (user)
    # R8_mhd_duale-8pc-...-icpx TIGRESS.00005.rst (t = 250.0007)
    R8)   SRC_RST=$RSTDIR/R8_mhd.00005.rst;   TLIM=750 ;;
    *) echo "ERROR: MODEL must be LGR4 or R8"; exit 1 ;;
esac
RUNDIR=/scratch/gpfs/EOST/$USER/tigress_classic/${MODEL}-mhd-8pc-mortarprod-t${T0}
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

# Switches that are not in the checkpoint's input.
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
    echo "$MODEL: restarting from $SRC_RST (t = $T0)"
    srun --cpu-bind=cores "./$EXE" -r "$SRC_RST" -i athinput.restart_add -t $TWALL \
        time/tlim=$TLIM output1/file_number=0 output5/file_number=0 output4/next_time=$T0 \
        1> out.txt 2> err.txt
else
    RSTINPUT=$PID.final.rst
    [ -f "$RSTINPUT" ] || RSTINPUT=$(ls -1 $PID.[0-9]*.rst 2>/dev/null | sort | tail -1)
    if [ -z "$RSTINPUT" ]; then echo "ERROR: no restart file in $RUNDIR"; exit 1; fi
    rstnum=$(ls out*.txt 2>/dev/null | wc -l)
    echo "$MODEL: restarting from $RUNDIR/$RSTINPUT"
    srun --cpu-bind=cores "./$EXE" -r "$RSTINPUT" -i athinput.restart_add -t $TWALL time/tlim=$TLIM \
        ${RST_LAST:+output4/next_time=$RST_LAST} 1> out.r${rstnum}.txt 2> err.r${rstnum}.txt
fi
EXITCODE=$?
set +o pipefail
echo "EXITCODE = $EXITCODE"

if [[ $EXITCODE -eq 3 ]]; then
    echo "Resubmitting"
    cd "$SLURMDIR" && MODEL=$MODEL CC=$CC SUFFIX=$SUFFIX RST_LAST= \
        sbatch -J "$SLURM_JOB_NAME" "$SCRIPT" -r
fi

# Quick-look figures and movies of everything written so far.
PPNAME=pp-$(basename "$RUNDIR")   # wait for any postproc of this run still queued or running
PPDEP=$(squeue -h -u $USER -n $PPNAME -o %i | paste -sd: -)
cd "$SLURMDIR" && sbatch -J $PPNAME ${PPDEP:+--dependency=afterany:$PPDEP} --ntasks-per-node=24 tigress_classic_postproc.slurm "$RUNDIR"
