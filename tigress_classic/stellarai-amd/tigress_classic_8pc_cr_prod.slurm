#!/bin/bash
#SBATCH --job-name=cr_prod
#SBATCH --account=eost
#SBATCH --partition=cpu
#SBATCH -N 8
#SBATCH --ntasks-per-node=96   # LGR4/R8: 768 ranks = 768 meshblocks (BlockFFT: 1 block/rank)
#SBATCH --exclusive
#SBATCH --exclude=sai-n07n14   # node failures on 2026-10-14 and 10-16
#SBATCH --time=24:00:00        # site maximum (QOS medium); chains via -r
#SBATCH --mail-type=all
#SBATCH --mail-user=changgoo@princeton.edu
#SBATCH --output=%x-%j.out
#
# TIGRESS-classic 8 pc production runs (LGR4, R8, R16; CRMHD or MHD) with branch
# tigress_cr_prod (build_tigress_cr_prod.sh):
#   tigris-master @ 6a868d99b (mortar #394 and #407, FOFC with the CT field #396, CT energy
#     flux #397, CR multi-bin #392, CR losses #401, particle AMR fixes #384, ...)
#   + prod-extra-fixes: sink merge across the shear boundary, non-dual restart from a
#     dual-energy restart, 1 MB restart header (d0403411b), particle receive order (62ece165f)
#   + the CR loss rate and nonlinear Landau damping of the mortarprod runs (bdb61b10f)
#   + bound-face-momentum (<time>/bound_face_momentum)
#   + the dark-matter gravity of ext_grav = force with its factor R0 (5f5274607, PR #451; the
#     mortarprod and original runs had essentially no dark-matter gravity)
# Restart additions: tigress_cr_prod/athinput.<MODEL>_<PHYSICS> (options the original runs have
# with another value) followed by tigress_cr_prod/athinput.new_options (options they lack:
# shear_scheme, hll_speeds, fofc_ct_predict, ct_energy_flux, bound_face_momentum, ...), copied
# into athinput.restart_add.
#
# Source restart (/projects is not mounted on compute nodes: copy it to $RSTDIR first):
#   SRC=orig (default): the original run's checkpoint used by the mortarprod reruns
#       (LGR4/R8 t = 250, R16 t = 1150; copies in $RSTDIR)
#   SRC_RST=<file>: any other restart, e.g. one of the original run's own restarts
#       cp /projects/EOSTRIKE/TIGRESSPP-CR/6kpc_R8_crmhd-8pc-b1-mhdbc_diode-crbc_lngrad_out-fgas_0.90-r200-t2.5-icpx/TIGRESS.00000.rst \
#          /scratch/gpfs/EOST/changgoo/tigress_classic_sync/rst/R8_crmhd.00000.rst          (t = 0)
#       (that run has TIGRESS.00000, 00002, 00005, 00010, 00012 and final: t = 0, 100, 250, 550,
#       650, 750, all with the same options). The start time T0 is read from the file's header.
#       SRC_NBLOCKS=<n> if its meshblock count differs from the model's (sbatch -n <n>).
#   SRC=final: a mortarprod run's TIGRESS.final.rst, copied to
#       $RSTDIR/<MODEL>_<PHYSICS>_mortarprod.final.rst (LGR4/R8 t = 750, R16 1650); its outputs
#       and their numbering continue.
#
# Usage (TLIM is required; the job name is used again by the resubmissions):
#   MODEL=LGR4 PHYSICS=crmhd TLIM=750 sbatch -J LGR4-cr8cp tigress_classic_8pc_cr_prod.slurm
#   MODEL=R8 PHYSICS=crmhd SRC_RST=$RSTDIR/R8_crmhd.00000.rst TLIM=750 \
#       sbatch -J R8-cr8cp tigress_classic_8pc_cr_prod.slurm
#   MODEL=R16 PHYSICS=mhd   TLIM=1650 sbatch -J R16-mhd8cp -N 6 -n 512 tigress_classic_8pc_cr_prod.slurm
#   MODEL=R16 PHYSICS=crmhd TLIM=1650 sbatch -J R16-cr8cp -N 22 -n 2048 tigress_classic_8pc_cr_prod.slurm
#   ... -r to continue from the run directory (done automatically on the walltime limit)
#   env MODEL  : LGR4 | R8 | R16 [required]
#   env PHYSICS: crmhd | mhd [required]
#   env TLIM   : end time [required]
#   env SRC, SRC_RST, SRC_NBLOCKS: see above
#   env SUFFIX : exe suffix, tigris_<PHYSICS>-blockfft-gcc-<SUFFIX>.exe [default: tigress_cr_prod]
#   env CC     : toolchain [default: gcc]
#   env RST_LAST: with -r, set output4/next_time once (athena adds dt to a next_time given at a
#            restart)
# Meshblocks (= ranks, BlockFFT): LGR4/R8 768; R16 MHD 512; R16 CRMHD 2048 (the merged 64x32x32
# copy of the original checkpoint; 1024 and 4096 also exist).
# Run directory: <MODEL>-<PHYSICS>-8pc-crprod-t<T0>. History files start fresh there.
# Stops on the walltime soft limit (exit code 3) and resubmits itself with -r on the same nodes
# and ranks. After every segment it submits tigress_classic_postproc.slurm.

STARTFLAG=$1
CC=${CC:-gcc}
SUFFIX=${SUFFIX:-tigress_cr_prod}
SRC=${SRC:-orig}

PID=TIGRESS
SLURMDIR=$HOME/tigris_scripts/tigress_classic/stellarai-amd
ADDDIR=$SLURMDIR/tigress_cr_prod
SCRIPT=tigress_classic_8pc_cr_prod.slurm
TBLDIR=$HOME/tigris/.worktrees/tigress_cr_prod/inputs/tables   # the build's own tables
RSTDIR=/scratch/gpfs/EOST/$USER/tigress_classic_sync/rst       # copies: /projects is not mounted on compute nodes

case $PHYSICS in crmhd|mhd) ;; *) echo "ERROR: PHYSICS must be crmhd or mhd"; exit 1 ;; esac
[[ -n $TLIM ]] || { echo "ERROR: set TLIM"; exit 1; }
case $MODEL in
    LGR4|R8)
        NBLOCKS=768; PPTASKS=24
        case $MODEL/$PHYSICS in
            # 6kpc_LGR4_crmhd_duale-8pc-...-icpx TIGRESS.00006.rst (t = 250.0000)
            LGR4/crmhd) ORIG_RST=$RSTDIR/LGR4_crmhd.00006.rst ;;
            # midtall_LGR4_mhd_duale-8pc-...-icpx TIGRESS.00005.rst (t = 250)
            LGR4/mhd)   ORIG_RST=$RSTDIR/LGR4_mhd.00005.rst ;;
            # 6kpc_R8_crmhd-8pc-...-icpx TIGRESS.00005.rst (t = 250.0001)
            R8/crmhd)   ORIG_RST=$RSTDIR/R8_crmhd.00005.rst ;;
            R8/mhd)     ORIG_RST=$RSTDIR/R8_mhd.00005.rst ;;
        esac ;;
    R16)
        PPTASKS=6   # R16 dumps need ~30-40 GB per postproc task
        if [[ $PHYSICS == crmhd ]]; then
            NBLOCKS=2048
            case $SLURM_NTASKS in   # crmhd_duale-8pc-R16_tall-rst TIGRESS.00050.rst (t = 1150.0001)
                4096) ORIG_RST=$RSTDIR/R16_crmhd.00050.rst; NBLOCKS=4096 ;;
                1024) ORIG_RST=$RSTDIR/R16_crmhd-mb64x64x32.00050.rst; NBLOCKS=1024 ;;
                *)    ORIG_RST=$RSTDIR/R16_crmhd-mb64x32x32.00050.rst ;;
            esac
        else
            NBLOCKS=512
            # 8kpc_R16_mhd_duale-8pc-b10-...-icpx TIGRESS.00022.rst (t = 1150.0009)
            ORIG_RST=$RSTDIR/R16_mhd.00022.rst
        fi ;;
    *) echo "ERROR: MODEL must be LGR4, R8 or R16"; exit 1 ;;
esac
case $SRC in
    orig)  SRC_RST=${SRC_RST:-$ORIG_RST} ;;
    final) SRC_RST=${SRC_RST:-$RSTDIR/${MODEL}_${PHYSICS}_mortarprod.final.rst} ;;
    *) echo "ERROR: SRC must be orig or final"; exit 1 ;;
esac
NBLOCKS=${SRC_NBLOCKS:-$NBLOCKS}

# start time from the restart header (after <par_end>: nbtotal, root_level, RegionSize, time)
if [[ -z $T0 ]]; then
    [ -f "$SRC_RST" ] || { echo "ERROR: no restart file $SRC_RST"; exit 1; }
    T0=$(python3 -c "
import struct, sys
b = open(sys.argv[1], 'rb').read(1 << 20)
p = b.index(b'\n', b.find(b'<par_end>')) + 1
print('%.0f' % struct.unpack('d', b[p + 120:p + 128])[0])" "$SRC_RST") || exit 1
fi
RUNDIR=/scratch/gpfs/EOST/$USER/tigress_classic/${MODEL}-${PHYSICS}-8pc-crprod-t${T0}
TWALL=23:30:00  # athena soft limit, inside the slurm limit

# Outputs at the first start. LGR4/R8: those of the restart file are kept (hst/phase_hst 0.01,
# prim/parbin/zprof 1, uov 10), rst every 10 from T0. R16 from the original checkpoints (which
# have no or other dumps): prim/parbin every 5 with N at t = 5 (N + 1), uov every 20, rst every 50;
# at t = 1150 exactly as the mortarprod reruns (first uov 1180 as 58, first rst 1250; athena
# adds dt to a next_time given at a restart). From a mortarprod final.rst nothing is reset.
FIRST=""
if [[ $SRC != final ]]; then
    case $MODEL in
        LGR4|R8) FIRST="output4/next_time=$T0" ;;
        R16) FIRST="output2/next_time=$T0 output2/file_number=$((T0 / 5))
                    output3/next_time=$T0 output3/file_number=$((T0 / 5))"
             if [[ $T0 == 1150 ]]; then
                 FIRST="$FIRST output7/next_time=1160 output7/file_number=58 output4/next_time=1200"
             else
                 FIRST="$FIRST output7/next_time=$T0 output7/file_number=$((T0 / 20))
                        output4/next_time=$T0"
             fi ;;
    esac
fi

if [[ $STARTFLAG != "-r" ]]; then
    [ -f "$SRC_RST" ] || { echo "ERROR: no restart file $SRC_RST"; exit 1; }
    if [[ $NBLOCKS != "$SLURM_NTASKS" ]]; then
        echo "ERROR: BlockFFT needs one meshblock per rank: $SRC_RST has $NBLOCKS blocks," \
             "the job $SLURM_NTASKS ranks (sbatch -n $NBLOCKS, or set SRC_NBLOCKS)"; exit 1
    fi
fi

source "$SLURMDIR/env.sh"
load_toolchain "$CC" || exit 1
EXE=tigris_${PHYSICS}-blockfft-${CC}-${SUFFIX}.exe
if [ ! -x "$SLURMDIR/$EXE" ]; then
    echo "ERROR: executable not found: $SLURMDIR/$EXE (build: build_tigress_cr_prod.sh)"; exit 1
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
# applied again at every continuation
cat "$ADDDIR/athinput.${MODEL}_${PHYSICS}" "$ADDDIR/athinput.new_options" > athinput.restart_add

set -o pipefail
if [[ $STARTFLAG != "-r" ]]; then
    # history files start fresh in this directory (file_number 0 writes their header)
    echo "$MODEL $PHYSICS: restarting from $SRC_RST (t = $T0) on $SLURM_NTASKS ranks," \
         "$SLURM_JOB_NUM_NODES nodes"
    srun --cpu-bind=cores "./$EXE" -r "$SRC_RST" -i athinput.restart_add -t $TWALL \
        time/tlim=$TLIM output1/file_number=0 output5/file_number=0 $FIRST \
        1> out.txt 2> err.txt
else
    RSTINPUT=$PID.final.rst
    [ -f "$RSTINPUT" ] || RSTINPUT=$(ls -1 $PID.[0-9]*.rst 2>/dev/null | sort | tail -1)
    if [ -z "$RSTINPUT" ]; then echo "ERROR: no restart file in $RUNDIR"; exit 1; fi
    rstnum=$(ls out*.txt 2>/dev/null | wc -l)
    echo "$MODEL $PHYSICS: restarting from $RUNDIR/$RSTINPUT on $SLURM_NTASKS ranks"
    srun --cpu-bind=cores "./$EXE" -r "$RSTINPUT" -i athinput.restart_add -t $TWALL \
        time/tlim=$TLIM ${RST_LAST:+output4/next_time=$RST_LAST} \
        1> out.r${rstnum}.txt 2> err.r${rstnum}.txt
fi
EXITCODE=$?
set +o pipefail
echo "EXITCODE = $EXITCODE"

if [[ $EXITCODE -eq 3 ]]; then
    echo "Resubmitting"
    cd "$SLURMDIR" && MODEL=$MODEL PHYSICS=$PHYSICS SRC=$SRC SRC_RST=$SRC_RST T0=$T0 TLIM=$TLIM \
        CC=$CC SUFFIX=$SUFFIX RST_LAST= \
        sbatch -J "$SLURM_JOB_NAME" -N "$SLURM_JOB_NUM_NODES" -n "$SLURM_NTASKS" "$SCRIPT" -r
fi

# Quick-look figures and movies of everything written so far.
PPNAME=pp-$(basename "$RUNDIR")   # wait for any postproc of this run still queued or running
PPDEP=$(squeue -h -u $USER -n $PPNAME -o %i | paste -sd: -)
cd "$SLURMDIR" && sbatch -J $PPNAME ${PPDEP:+--dependency=afterany:$PPDEP} \
    --ntasks-per-node=$PPTASKS tigress_classic_postproc.slurm "$RUNDIR"
