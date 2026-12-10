#!/bin/bash
# Build the tigress_cr_prod production executables (CRMHD and MHD, BlockFFT gravity, HLLD, gcc)
# from the worktree ~/tigris/.worktrees/tigress_cr_prod (branch tigress_cr_prod), as used by
# tigress_classic_8pc_cr_prod.slurm:
#   stellarai-amd/tigris_crmhd-blockfft-gcc-tigress_cr_prod.exe (+ .buildinfo)
#   stellarai-amd/tigris_mhd-blockfft-gcc-tigress_cr_prod.exe   (+ .buildinfo)
# Run on the visualization node (stellarai-vis1), not on a compute node.
#   ./build_tigress_cr_prod.sh            # both
#   ./build_tigress_cr_prod.sh crmhd      # one
# --flux=hll gives HLLD with -b (configure: --flux=hlld). The two builds share the worktree's
# obj/, so they run one after the other.

set -e
cd "$(dirname "${BASH_SOURCE[0]}")/.."
WT=$HOME/tigris/.worktrees/tigress_cr_prod
if [ -n "$(git -C "$WT" status --porcelain --untracked-files=no)" ]; then
    echo "WARNING: $WT has uncommitted changes (recorded as dirty in the .buildinfo)"
fi
for p in ${@:-crmhd mhd}; do
    nice ./build_tigress.sh --machine=stellarai-amd --cc=gcc --physics=$p --grav=blockfft \
        --flux=hll --worktree=tigress_cr_prod --exe_suffix=tigress_cr_prod
    grep -E "^(exe|commit|dirty|configure):" stellarai-amd/tigris_$p-blockfft-gcc-tigress_cr_prod.buildinfo
done
