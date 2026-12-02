#!/bin/bash
#SBATCH --job-name=lgr4-ab
#SBATCH --account=eost
#SBATCH -N 1
#SBATCH --ntasks-per-node=96   # two runs of 48 ranks (48 MeshBlocks of 32^3 each)
#SBATCH --exclusive
#SBATCH --time=20:00:00        # MHD (PHYS=mhd) needs far less: submit with --time
#SBATCH --mail-type=all
#SBATCH --mail-user=changgoo@princeton.edu
#SBATCH --output=lgr4ab-%j.out
#SBATCH --error=lgr4ab-%j.err
#
# A/B stress test of <field>/ct_energy_flux (tigris face-energy-shear,
# tst/ct_energy/TIGRESS_AB_TEST.md) in a small LGR4 box: 512 x 512 x 3072 pc at 8 pc
# (64 x 64 x 384), CRMHD + NCR, fresh start with a fixed perturbation seed, t = 0 -> 10.
#   A: ct_energy_flux = false, ct_energy_diag = true
#   B: ct_energy_flux = true,  ct_energy_diag = true, ct_energy_shear = $SHEAR
# Both run at the same time on one node, so their timings are comparable.
#
# Usage: sbatch lgr4_ab.slurm      (from this directory)
#   env RUNBASE : parent of the run directories [default: /scratch/gpfs/$USER/tigress_ncr/lgr4-8pc-ab]
#   env PHYS    : crmhd | mhd [default: crmhd]; mhd runs without cosmic rays
#   env EXE_SUFFIX : executable tag [default: ctE]  (tigris_ncr_<PHYS>-fft-icpx-impi-<tag>.exe)
#   env SHEAR   : <field>/ct_energy_shear of run B (owner | own) [default: owner]
#   env NLIM    : cycle limit for a quick check, e.g. NLIM=200 sbatch --time=0:30:00 lgr4_ab.slurm
#                 (runs in $RUNBASE-test)

WORKTREE=face-energy-shear
SRCDIR=$HOME/tigris/.worktrees/$WORKTREE
HERE=$HOME/tigris_scripts/tigress_ncr/lgr4_ab
SLURMDIR=$HOME/tigris_scripts/tigress_ncr/stellar
PHYS=${PHYS:-crmhd}
SHEAR=${SHEAR:-owner}
EXE=tigris_ncr_${PHYS}-fft-icpx-impi-${EXE_SUFFIX:-ctE}.exe   # build_tigress.sh --physics=$PHYS --worktree=face-energy-shear --exe_suffix=...
INPUT=athinput.lgr4_8pc
if [ $PHYS = crmhd ]; then RB=lgr4-8pc-ab; else RB=lgr4-8pc-ab-$PHYS; fi
RUNBASE=${RUNBASE:-/scratch/gpfs/$USER/tigress_ncr/$RB}
WALL=19:30:00
if [ -n "$NLIM" ]; then RUNBASE=$RUNBASE-test; WALL=00:20:00; fi
TBLDIR=$SRCDIR/inputs/tables
COOL_TBL=tigress_coolftn_ncr.txt
POPSYNTH_TBL=Z014_GenevaV00.txt

source "$SLURMDIR/env.sh"
load_toolchain icpx-impi || exit 1

params="job/output_timing=true \
        ray_tracing/rayt_sparse=true ray_tracing/dist_xy_max=2048 ray_tracing/eps_extinct=1.e-8 \
        photchem_ncr/coolftn_file=$COOL_TBL feedback/pop_synth_file=$POPSYNTH_TBL"
[ $PHYS = crmhd ] && params="$params cr/photchem_flag=1"
[ -n "$NLIM" ] && params="$params time/nlim=$NLIM"
echo "PHYS=$PHYS EXE=$EXE SHEAR(B)=$SHEAR RUNBASE=$RUNBASE"

declare -A FLUX=([A]=false [B]=true)
declare -A XTRA=([A]="" [B]="field/ct_energy_shear=$SHEAR")
pids=()
for v in A B; do
    d=$RUNBASE/$v
    if compgen -G "$d/*.rst" > /dev/null; then
        echo "ERROR: $d holds restart files; move them away first"; exit 1
    fi
    mkdir -p "$d" && cd "$d" || exit 1
    rm -f ct_energy_events.*.bin
    cp "$SLURMDIR/$EXE" "$HERE/$INPUT" "$TBLDIR/$COOL_TBL" "$TBLDIR/$POPSYNTH_TBL" .
    cp "$HERE/lgr4_ab.slurm" .
    echo "$v: $d, field/ct_energy_flux=${FLUX[$v]} ${XTRA[$v]}"
    srun --exact -n 48 --mem=350G --cpu-bind=cores "./$EXE" -i "$INPUT" -t $WALL $params \
        field/ct_energy_flux=${FLUX[$v]} ${XTRA[$v]} 1> out.txt 2> err.txt &
    pids+=($!)
done
for p in "${pids[@]}"; do wait "$p"; echo "step $p exit $?"; done
