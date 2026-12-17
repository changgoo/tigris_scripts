# Machine environment for stellarai-amd CPU nodes
#   2x AMD EPYC 9475F (Turin, Zen 5), 96 cores/node, 2 NUMA domains, 16 CCDs x 6 cores
#
# Machine-env contract (see ../bench/BENCHMARK_SPEC.md and ../bench/env_template.sh).
# Sourced by build_tigress.sh (--machine=stellarai-amd), the benchmark scripts in ../bench,
# and the production slurm scripts in this directory, so builds and jobs always load the
# same modules.
#
#   source env.sh
#   load_toolchain <toolchain>   # loads modules, sets CXX_PRESET and TC_CXXFLAGS
#
# Toolchains (MPI-enabled HDF5 and AOCL-FFTW in every stack; there is no fftw module).
# gcc is the default: since the iallreduce ray-tracing termination (2026-10-04) it is the
# fastest stack, tied with gcc-impi on MHD and 9% faster on CRMHD (see README.md).
#   gcc-impi  : GCC 14                + Intel MPI 2021.18
#   aocc-impi : AOCC 5.2 clang++      + Intel MPI 2021.18  (I_MPI_CXX=clang++, gcc-built HDF5)
#   icpx-impi : oneAPI 2026.0 icpx    + Intel MPI 2021.18
#   aocc      : AOCC 5.2 clang++      + Open MPI 5.0.10
#   gcc       : GCC 14                + Open MPI 5.0.10
#   icpx      : oneAPI 2026.0 icpx    + Open MPI 5.0.10
#
# Compiler flags: TC_CXXFLAGS is the COMPLETE flag set (optimization, arch, LTO/IPO, math
# mode, -std); build_tigress.sh writes it over configure.py's preset flags. The values per
# compiler are the winners of the flag sweep in flag_variants.txt (see README.md).
# -std=c++17 since 2026-12-17 (tigris-master made C++17 the configure default in #437).
#
# Notes
# - configure.py's "icpx" preset hard-codes -xhost, which on AMD produces a binary that
#   refuses to run ("can only be run on Intel(R) processors"). icpx builds therefore use
#   the clang++ preset only to run configure; mpicxx still calls icpx.
# - /projects is mounted on login nodes only; bench/submit.sh stages the checkpoints from
#   BENCH_DATA to BENCH_CACHE on scratch before submitting.

# --- machine description ------------------------------------------------------------
MACHINE_CPU="2x AMD EPYC 9475F (Zen 5)"
CORES_PER_NODE=96
SLURM_PARTITION=cpu
SLURM_ACCOUNT=eost
SLURM_MAX_JOBS=5                       # QOSMaxSubmitJobPerUserLimit (and ~2 running)
SLURM_EXTRA=""
SCRATCH_BASE=/scratch/gpfs/EOST/$USER  # /scratch/gpfs/$USER does not exist here
MAKE_JOBS=16
MPI_LAUNCH="srun --cpu-bind=cores"

# --- toolchains ---------------------------------------------------------------------
TOOLCHAINS="gcc gcc-impi aocc-impi icpx-impi aocc icpx"
DEFAULT_TOOLCHAIN=gcc

# --- benchmark checkpoints (8 pc, 384 meshblocks) ------------------------------------
BENCH_DATA=/projects/EOSTRIKE/tigris-benchmark   # shared by Princeton clusters (login nodes)
BENCH_CACHE=$SCRATCH_BASE/tigris-benchmark      # compute-node visible copy
BENCH_RST_mhd=mhd-ncr-8pc/TIGRESS_NCR.00006.rst      # t=300
BENCH_RST_crmhd=crmhd-ncr-8pc/TIGRESS_NCR.00003.rst  # t=150, CR<->NCR coupled

# --- production flags per compiler: complete sets --------------------------------------
# Flag sweep (2026-10-03, flag_variants.txt, 3 runs each, Intel MPI): fast math is worth 6-17%
# over plain -O3, and -fno-math-errno/-fno-trapping-math alone recovers only part of it. The
# GCC/AOCC variants with fast math + LTO tie within the ~2-3% run-to-run noise. Winners:
# GCC preset-v512, AOCC preset (-zopt miscompiles: MHD history wrong), icpx fast2.
# NaN checks (2026-10-04): -ffast-math (GCC/AOCC) and -fp-model=fast=2 (icpx) assume finite
# math, so every NaN test in the solver (C2P floors, CR-FOFC, CRAverage, the NCR bail-out)
# compiles to false and x/x folds to 1. The production flags therefore add
# -fno-finite-math-only (GCC/AOCC) and use fp-model=fast (icpx); build_tigress.sh refuses
# flags that remove NaN checks (bench/nan_check.cpp).
# Re-measured with these flags and iallreduce termination (2026-10-04, MHD/CRMHD s/cycle,
# Intel MPI): GCC 0.282/0.204 (Open MPI: 0.276/0.186), AOCC 0.307/0.215, icpx 0.325/0.260.
FLAGS_GCC="-O3 -std=c++17 -march=znver5 -ffast-math -fno-finite-math-only -fopenmp-simd -flto=auto -fwhole-program -fprefetch-loop-arrays -mprefer-vector-width=512"
FLAGS_AOCC="-O3 -std=c++17 -march=znver5 -ffast-math -fno-finite-math-only -fopenmp-simd -flto -fuse-ld=lld"
FLAGS_ICPX="-O3 -std=c++17 -march=znver5 -ipo -qopenmp-simd -fp-model=fast -Wno-tautological-constant-compare -Wno-array-bounds"

load_toolchain() {
    local tc=${1:-$DEFAULT_TOOLCHAIN}
    local fftw_gcc=aocl/gcc/ST/5.3.0
    local fftw_aocc=aocl/aocc/ST/5.3.0
    module purge
    unset I_MPI_CXX
    # Open MPI 5 coll/han deadlocks in OMPIO collective HDF5 writes across nodes (all
    # ranks spin in mca_coll_han_comm_create inside H5Dwrite; ito-tracer job 46137,
    # 2026-11-17). han is only an optimization; tuned collectives replace it. Intel MPI
    # ignores the variable.
    export OMPI_MCA_coll=^han
    case "$tc" in
        gcc-impi)
            module load gcc/14 intel-mpi/gcc/2021.18 hdf5/gcc/intel-mpi/1.14.6 $fftw_gcc
            CXX_PRESET=g++;     TC_CXXFLAGS=$FLAGS_GCC ;;
        aocc-impi)
            module load aocc/5.2.0 intel-mpi/gcc/2021.18 hdf5/gcc/intel-mpi/1.14.6 $fftw_aocc
            export I_MPI_CXX=clang++
            CXX_PRESET=clang++; TC_CXXFLAGS=$FLAGS_AOCC ;;
        icpx-impi)
            module load intel-oneapi/2026.0 intel-mpi/oneapi/2021.18 \
                hdf5/oneapi-2026.0/intel-mpi/1.14.6 $fftw_gcc
            CXX_PRESET=clang++; TC_CXXFLAGS=$FLAGS_ICPX ;;
        aocc)
            module load aocc/5.2.0 openmpi/aocc-5.2.0/5.0.10 \
                hdf5/aocc-5.2.0/openmpi-5.0.10/1.14.6 $fftw_aocc
            CXX_PRESET=clang++; TC_CXXFLAGS=$FLAGS_AOCC ;;
        gcc)
            module load gcc/14 openmpi/gcc/5.0.10 hdf5/gcc/openmpi-5.0.10/1.14.6 $fftw_gcc
            CXX_PRESET=g++;     TC_CXXFLAGS=$FLAGS_GCC ;;
        icpx)
            module load intel-oneapi/2026.0 openmpi/oneapi-2026.0/5.0.10 \
                hdf5/oneapi-2026.0/openmpi-5.0.10/1.14.6 $fftw_gcc
            CXX_PRESET=clang++; TC_CXXFLAGS=$FLAGS_ICPX ;;
        *)
            echo "load_toolchain: unknown toolchain '$tc' ($TOOLCHAINS)" >&2
            return 1 ;;
    esac
}
