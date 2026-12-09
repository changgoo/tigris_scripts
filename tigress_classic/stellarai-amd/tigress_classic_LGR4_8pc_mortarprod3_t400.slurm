#!/bin/bash
#SBATCH --job-name=LGR4-p3
#SBATCH --account=eost
#SBATCH --partition=cpu
#SBATCH -N 8
#SBATCH --ntasks-per-node=96   # 768 ranks = 768 meshblocks (BlockFFT: 1 block/rank)
#SBATCH --exclusive
#SBATCH --exclude=sai-n07n14   # node failures on 2026-10-14 and 10-16
#SBATCH --time=24:00:00        # crmhd; mhd is submitted with --time=08:00:00
#SBATCH --mail-type=all
#SBATCH --mail-user=changgoo@princeton.edu
#SBATCH --output=%x-%j.out
#
# LGR4, 8 pc, short runs t = 400 -> 500 (CRMHD or MHD) from the mortar production reruns'
# t = 400 checkpoints, with branch mortar-prod3:
#   tigris-master @ 0fa22df18 (mortar #394, CR multi-bin #392, CR shear restart #395)
#   + PR #396 (FOFC tested with the field of the CT update: <hydro>/fofc_ct_predict,
#     default on with FOFC)
#   + PR #397 (CT-consistent energy flux: <field>/ct_energy_flux, switched on here)
#   + prod-extra-fixes (sink merge across the shear boundary, non-dual restart)
#   + fix-cr-startup-rename (master's start-up CR pass called a renamed function)
# Everything else as in the mortarprod reruns (split shear face with the mortar, ctc,
# CR hll_speeds = zhao, no dual energy); the checkpoints carry those settings.
#   mesh 128x128x1536 over +-512 x +-512 x +-6144 pc, 32^3 blocks -> 768 blocks
#   baseline cost at t = 400 (mortarprod, 768 ranks): crmhd 878 s, mhd 155 s per unit time
#   -> crmhd ~24 h (2 segments), mhd ~4.3 h
#
# Usage:
#   PHYSICS=crmhd sbatch -J LGR4-cr8p3  tigress_classic_LGR4_8pc_mortarprod3_t400.slurm
#   PHYSICS=mhd   sbatch -J LGR4-mhd8p3 --time=08:00:00 tigress_classic_LGR4_8pc_mortarprod3_t400.slurm
#   ... -r to continue from the run directory (done automatically on the walltime limit)
#   env PHYSICS: crmhd | mhd [required]
#   env SUFFIX : exe suffix, tigris_<PHYSICS>-blockfft-gcc-<SUFFIX>.exe [default: mortarprod3]
#   env CC     : toolchain [default: gcc]
# Stops on the walltime soft limit (exit code 3) and resubmits itself with -r.
# After every segment it submits tigress_classic_postproc.slurm (quick-look frames + movies).

STARTFLAG=$1
CC=${CC:-gcc}
SUFFIX=${SUFFIX:-mortarprod3}
T0=400
TLIM=500

PID=TIGRESS
SLURMDIR=$HOME/tigris_scripts/tigress_classic/stellarai-amd
SCRIPT=tigress_classic_LGR4_8pc_mortarprod3_t400.slurm
TBLDIR=$HOME/tigris/inputs/tables
RSTDIR=/scratch/gpfs/EOST/$USER/tigress_classic_sync/rst   # copies: /projects is not mounted on compute nodes
case $PHYSICS in
    # /projects/EOSTRIKE/TIGRESSPP-CR/DiverseEnv/LGR4-crmhd-8pc-mortarprod-t250/TIGRESS.00021.rst (t = 400)
    crmhd) SRC_RST=$RSTDIR/LGR4_crmhd_mortarprod.00021.rst
           TWALL=23:30:00; TIME=24:00:00; RSTCOST="6.3 GB each" ;;
    # /projects/EOSTRIKE/TIGRESSPP-CR/DiverseEnv/LGR4-mhd-8pc-mortarprod-t250/TIGRESS.00020.rst (t = 400)
    mhd)   SRC_RST=$RSTDIR/LGR4_mhd_mortarprod.00020.rst
           TWALL=07:30:00; TIME=08:00:00; RSTCOST="4.4 GB each" ;;
    *) echo "ERROR: PHYSICS must be crmhd or mhd"; exit 1 ;;
esac
RUNDIR=/scratch/gpfs/EOST/$USER/tigress_classic/LGR4-${PHYSICS}-8pc-mortarprod3-t${T0}

source "$SLURMDIR/env.sh"
load_toolchain "$CC" || exit 1
EXE=tigris_${PHYSICS}-blockfft-${CC}-${SUFFIX}.exe
if [ ! -x "$SLURMDIR/$EXE" ]; then
    echo "ERROR: executable not found: $SLURMDIR/$EXE"
    echo "  build: build_tigress.sh --machine=stellarai-amd --cc=$CC --physics=$PHYSICS --grav=blockfft --worktree=mortar-prod3 --exe_suffix=$SUFFIX"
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
# <mesh>: the LGR4 CRMHD checkpoints of the mortarprod rerun before t = 620 still carry the
# 16 pc input block (64x64x384, x3 = +-3072); the header (which sets the mesh) is right.
# pyathena reads the domain from athinput.runtime, so set the real mesh (MHD: unchanged).
cat > athinput.restart_add <<EOF
<mesh>
nx1   = 128
x1min = -512
x1max = 512
nx2   = 128
x2min = -512
x2max = 512
nx3   = 1536
x3min = -6144
x3max = 6144
<hydro>
fofc_ct_predict = true   # PR 396 (the default): FOFC tests the field of the CT update
<field>
ct_energy_flux  = true   # PR 397: face Poynting flux from the corner EMFs
<output4>
dt = 10     # rst every 10 units ($RSTCOST)
EOF

set -o pipefail
if [[ $STARTFLAG != "-r" ]]; then
    # Outputs and their numbering continue from the checkpoint (hst/phase_hst 0.01,
    # prim/parbin/zprof 1, uov 10, rst 10); history files start fresh in this directory.
    echo "LGR4 $PHYSICS: restarting from $SRC_RST (t = $T0)"
    srun --cpu-bind=cores "./$EXE" -r "$SRC_RST" -i athinput.restart_add -t $TWALL \
        time/tlim=$TLIM 1> out.txt 2> err.txt
else
    RSTINPUT=$PID.final.rst
    [ -f "$RSTINPUT" ] || RSTINPUT=$(ls -1 $PID.[0-9]*.rst 2>/dev/null | sort | tail -1)
    if [ -z "$RSTINPUT" ]; then echo "ERROR: no restart file in $RUNDIR"; exit 1; fi
    rstnum=$(ls out*.txt 2>/dev/null | wc -l)
    echo "LGR4 $PHYSICS: restarting from $RUNDIR/$RSTINPUT"
    srun --cpu-bind=cores "./$EXE" -r "$RSTINPUT" -i athinput.restart_add -t $TWALL \
        1> out.r${rstnum}.txt 2> err.r${rstnum}.txt
fi
EXITCODE=$?
set +o pipefail
echo "EXITCODE = $EXITCODE"

if [[ $EXITCODE -eq 3 ]]; then
    echo "Resubmitting"
    cd "$SLURMDIR" && PHYSICS=$PHYSICS CC=$CC SUFFIX=$SUFFIX \
        sbatch -J "$SLURM_JOB_NAME" --time=$TIME "$SCRIPT" -r
fi

# Quick-look figures and movies of everything written so far.
PPNAME=pp-$(basename "$RUNDIR")   # wait for any postproc of this run still queued or running
PPDEP=$(squeue -h -u $USER -n $PPNAME -o %i | paste -sd: -)
cd "$SLURMDIR" && sbatch -J $PPNAME ${PPDEP:+--dependency=afterany:$PPDEP} --ntasks-per-node=24 tigress_classic_postproc.slurm "$RUNDIR"
