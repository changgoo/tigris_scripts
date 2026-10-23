#!/bin/bash
#SBATCH --job-name=spiral-short
#SBATCH --account=eost
#SBATCH --partition=cpu
#SBATCH -N 1                   # node count
#SBATCH --ntasks-per-node=96   # 96 ranks = 96 meshblocks (1 block/rank)
#SBATCH --exclusive
#SBATCH --time=04:00:00
#SBATCH --mail-type=all
#SBATCH --mail-user=changgoo@princeton.edu
#SBATCH --output=spiral-short-%j.out
#
# TIGRESS-classic R8 spiral-arm model in a short box (|z| < 768 pc) on stellarai-amd, from
# t = 0, without supernovae but with sink formation, to compare the two forms of the star
# particle equations of motion in the spiral-arm frame
# (<orbital_advection> particle_spiral_eom = kko2020 | gas).
#   128 x 128 x 192 cells over 1024 x 1024 x 1536 pc, 32^3 blocks
#   -> 4*4*6 = 96 blocks -> 96 ranks (1 block/rank) = 1 full node.
# Input: ../athinput.tigress_classic_spiral_short (rseed fixed, so both forms start from
# the same turbulence).
# Executable: built from the tigris branch frame-regression-tests:
#   build_tigress.sh --machine=stellarai-amd --physics=hydro --grav=blockfft \
#                    --worktree=frame-regression-tests --exe_suffix=frame
#
# Usage:
#   sbatch tigress_classic_spiral_short.slurm <kko2020|gas> [-r|-i] [TAG]
#     -r  : restart from the newest restart file in the run directory (-i: fresh start)
#   env PHYS    : physics of the exe [default: hydro]
#   env PARAMS  : extra input overrides for a fresh start (with a TAG)
#   env CC      : toolchain [default: DEFAULT_TOOLCHAIN of env.sh]
#   env RUNBASE : parent of the run directory [default: $SCRATCH_BASE/tigress_classic]
# Chains itself via restart when it stops on the walltime soft limit (exit code 3).

EOM=$1
STARTFLAG=$2
TAG=$3

SCRIPTDIR=$HOME/tigris_scripts/tigress_classic
SLURMDIR=$SCRIPTDIR/stellarai-amd
SCRIPT=tigress_classic_spiral_short.slurm
source "$SLURMDIR/env.sh"
CC=${CC:-$DEFAULT_TOOLCHAIN}
PHYS=${PHYS:-hydro}
load_toolchain "$CC" || exit 1

case "$EOM" in
  kko2020|gas) ;;
  *) echo "ERROR: particle EoM must be kko2020 or gas (got '$EOM')"
     exit 1 ;;
esac
EXE=tigris_${PHYS}-blockfft-${CC}-frame.exe
EXEPATH=$SLURMDIR/$EXE
INPUT=$SCRIPTDIR/athinput.tigress_classic_spiral_short
TBLDIR=$HOME/tigris/.worktrees/frame-regression-tests/inputs/tables
PID=TIGRESS

RUNBASE=${RUNBASE:-$SCRATCH_BASE/tigress_classic}
RUNDIR=$RUNBASE/R8-spiral-short-8pc-${PHYS}-${EOM}${TAG}
echo "RUNDIR = $RUNDIR"
echo "EXE    = $EXEPATH"
[ -x "$EXEPATH" ] || { echo "ERROR: executable not found: $EXEPATH"; exit 1; }

if [ -d "$RUNDIR" ] && [[ $STARTFLAG != "-r" ]] && compgen -G "$RUNDIR/*.rst" > /dev/null; then
  echo "ERROR: $RUNDIR holds restart files; use -r, or move them away for a fresh start"
  exit 1
fi
mkdir -p "$RUNDIR" && cd "$RUNDIR"
cp "$SLURMDIR/$SCRIPT" .
cp "$EXEPATH" "${EXEPATH%.exe}.buildinfo" .
cp "$TBLDIR/tigress_coolftn.txt" "$TBLDIR/Z014_GenevaV00.txt" .

if [[ $STARTFLAG != "-r" ]]; then
  echo "Starting fresh"
  cp "$INPUT" .
  echo "PARAMS = $PARAMS"
  $MPI_LAUNCH "./$EXE" -i "$(basename "$INPUT")" -t 03:45:00 \
    orbital_advection/particle_spiral_eom=$EOM $PARAMS 1> out.txt 2> err.txt
else
  RST=$PID.final.rst
  [ -f "$RST" ] || RST=$(ls -1 $PID.[0-9]*.rst 2>/dev/null | sort | tail -1)
  [ -n "$RST" ] && [ -f "$RST" ] || { echo "ERROR: no restart file in $RUNDIR"; exit 1; }
  echo "Restarting from $RST"
  n=$(ls out*.txt 2>/dev/null | wc -l)
  $MPI_LAUNCH "./$EXE" -r "$RST" -t 03:45:00 1> out.r$n.txt 2> err.r$n.txt
fi
EXITCODE=$?
echo "EXITCODE = $EXITCODE"

# walltime soft limit: continue from the final restart
if [[ $EXITCODE -eq 3 ]]; then
  cd "$SLURMDIR" && CC=$CC PHYS=$PHYS RUNBASE=$RUNBASE sbatch "$SCRIPT" "$EOM" -r "$TAG"
fi
