#!/bin/bash
# Build the two executables of the self-gravity weak-scaling test from one source tree, the
# worktree ~/tigris/.worktrees/cr_prod-native-mg (branch cr_prod-native-mg = tigress_cr_prod
# + AlexanderCMayer tigris_native_mg_master 5da21d61a + the four mg_coarsest_exact commits
# f0fcb13b7 1fc737e49 2271f33ab 336d0bb22, cherry-picked), so the gravity solver is the
# only difference:
#   athena/tigris_crmhd-blockfft-gcc-mgscale.exe   (BlockFFT, as in production)
#   athena/tigris_crmhd-mg-gcc-mgscale.exe         (native shear-periodic multigrid)
# Same configuration as build_tigress_cr_prod.sh otherwise (CRMHD, HLLD, gcc). Run on a
# login node; the builds share the worktree's obj/, so they run one after the other.
#   ./build.sh                # both
#   ./build.sh mg             # one

set -e
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
WT=$HOME/tigris/.worktrees/cr_prod-native-mg
if [ -n "$(git -C "$WT" status --porcelain --untracked-files=no)" ]; then
    echo "WARNING: $WT has uncommitted changes (recorded as dirty in the .buildinfo)"
fi
for g in ${@:-blockfft mg}; do
    nice ./build_tigress.sh --machine=athena --cc=gcc --physics=crmhd --grav=$g \
        --flux=hll --worktree=cr_prod-native-mg --exe_suffix=mgscale
    grep -E "^(exe|commit|dirty|configure):" athena/tigris_crmhd-$g-gcc-mgscale.buildinfo
done
