#!/bin/bash
#SBATCH --job-name=c2p-timing
#SBATCH --account=eost
#SBATCH --partition=cpu
#SBATCH -N 8
#SBATCH --ntasks-per-node=96   # LGR4: 768 ranks = 768 meshblocks (BlockFFT: 1 block/rank)
#SBATCH --exclusive
#SBATCH --exclude=sai-n07n14
#SBATCH --qos=short
#SBATCH --time=03:00:00
#SBATCH --output=/scratch/gpfs/EOST/changgoo/tmp/c2p-simd/perf/%x-%j.out
#
# Production timing of the vectorized ConservedToPrimitive (branch c2p-simd, src/eos only)
# against the tigress_cr_prod executables (d624c82fc, gcc 14, LTO), on the LGR4 8 pc models.
#   base: ~/tigris_scripts/tigress_classic/stellarai-amd/tigris_<phys>-blockfft-gcc-tigress_cr_prod.exe
#   c2p : the same commit + the c2p-simd src/eos diff (built with the same build_tigress.sh)
# Executables and runs live in $P (scratch). Build the c2p executables on stellarai-vis1:
#   git -C ~/tigris worktree add --detach $P/src-c2p d624c82fc
#   git -C ~/tigris/.worktrees/c2p-simd diff -- src/eos | git -C $P/src-c2p apply
#   TMPDIR=<scratch dir> ../build_tigress.sh --machine=stellarai-amd --cc=gcc --physics=<phys> \
#       --grav=blockfft --flux=hll --srcdir=$P/src-c2p --exe_suffix=c2ptime   (crmhd, mhd)
#   and move tigris_<phys>-blockfft-gcc-c2ptime.{exe,buildinfo} to $P; copy the base ones there.
# Each run restarts the production checkpoint (t = 250) with the production restart additions
# and runs NCYC cycles; output_timing every 10 cycles. Order per model: base c2p c2p base.
# Analysis: python3 c2p_timing_analyze.py (drops the first 100 cycles as warm-up).
#   sbatch c2p_timing.slurm
# The run writes a final restart (forced at the end of every run; 6.7 / 4.7 GB); it is
# deleted after each run. hst/phase_hst outputs (dt 0.01) are written as in production.

P=/scratch/gpfs/EOST/changgoo/tmp/c2p-simd/perf
SLURMDIR=$HOME/tigris_scripts/tigress_classic/stellarai-amd
TBLDIR=$HOME/tigris/.worktrees/tigress_cr_prod/inputs/tables
RSTDIR=/scratch/gpfs/EOST/changgoo/tigress_classic_sync/rst
NCYC=600

source "$SLURMDIR/env.sh"
load_toolchain gcc || exit 1

# run <phys> <build> <rep>
run() {
    local phys=$1 build=$2 rep=$3 rst nc0 exe
    case $phys in
        crmhd) rst=$RSTDIR/LGR4_crmhd.00006.rst; nc0=1464324 ;;
        mhd)   rst=$RSTDIR/LGR4_mhd.00005.rst;   nc0=525643 ;;
    esac
    case $build in
        base) exe=$P/tigris_$phys-blockfft-gcc-tigress_cr_prod.exe ;;
        c2p)  exe=$P/tigris_$phys-blockfft-gcc-c2ptime.exe ;;
    esac
    local dir=$P/runs/$phys-$build-$rep
    mkdir -p "$dir" && cd "$dir" || return 1
    cp "$TBLDIR/tigress_coolftn.txt" "$TBLDIR/Z014_GenevaV00.txt" .
    cat "$SLURMDIR/tigress_cr_prod/athinput.LGR4_$phys" \
        "$SLURMDIR/tigress_cr_prod/athinput.new_options" > athinput.restart_add
    echo "$(date +%T) $phys $build $rep: $exe"
    local t0=$SECONDS
    srun --cpu-bind=cores "$exe" -r "$rst" -i athinput.restart_add \
        time/nlim=$((nc0 + NCYC)) job/output_timing=true \
        time/ncycle_out=100 time/ncycle_out_timing=10 \
        1> out.txt 2> err.txt
    echo "$(date +%T) $phys $build $rep: exit $? after $((SECONDS - t0)) s"
    grep -E "zone-cycles/cpu_second" out.txt
}

run crmhd base 1
rm -f /scratch/gpfs/EOST/changgoo/tmp/c2p-simd/perf/runs/crmhd-base-1/TIGRESS.final.rst
run crmhd c2p 1
rm -f /scratch/gpfs/EOST/changgoo/tmp/c2p-simd/perf/runs/crmhd-c2p-1/TIGRESS.final.rst
run crmhd c2p 2
rm -f /scratch/gpfs/EOST/changgoo/tmp/c2p-simd/perf/runs/crmhd-c2p-2/TIGRESS.final.rst
run crmhd base 2
rm -f /scratch/gpfs/EOST/changgoo/tmp/c2p-simd/perf/runs/crmhd-base-2/TIGRESS.final.rst
run mhd base 1
rm -f /scratch/gpfs/EOST/changgoo/tmp/c2p-simd/perf/runs/mhd-base-1/TIGRESS.final.rst
run mhd c2p 1
rm -f /scratch/gpfs/EOST/changgoo/tmp/c2p-simd/perf/runs/mhd-c2p-1/TIGRESS.final.rst
run mhd c2p 2
rm -f /scratch/gpfs/EOST/changgoo/tmp/c2p-simd/perf/runs/mhd-c2p-2/TIGRESS.final.rst
run mhd base 2
rm -f /scratch/gpfs/EOST/changgoo/tmp/c2p-simd/perf/runs/mhd-base-2/TIGRESS.final.rst

python3 "$SLURMDIR/c2p_timing_analyze.py"
