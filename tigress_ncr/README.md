# Build and run TIGRESS-NCR (with cosmic rays)

This directory builds the TIGRESS-NCR problem generator (`src/pgen/tigress_ncr.cpp` of
[tigris](https://github.com/PrincetonUniversity/tigris)) and runs it on the Princeton
clusters. Every machine has a directory `<machine>/` with:

- `env.sh`: the module stack of each toolchain and its complete compiler flags. The
  default toolchain (`DEFAULT_TOOLCHAIN`) is the one that benchmarked fastest on that machine.
- the production Slurm scripts, which source `env.sh`, so a job always loads the modules its
  executable was built with;
- the executables `tigris_ncr_<physics>-fft-<toolchain>.exe`, each with a `.buildinfo`
  (commit, modules, flags);
- `README.md`: hardware, benchmark results and machine-specific notes.

## Machines

The best toolchain is chosen by `bench/` (see [Benchmarks](#9-benchmarks-and-new-machines)).
Times are seconds per cycle for the 8 pc runs (128x128x768, 384 meshblocks of 32^3, one MPI
rank per block, 4 nodes).

| machine | CPU (cores/node) | default `--cc` | stack | MHD | CRMHD | jobs | notes |
|---|---|---|---|---|---|---|---|
| stellarai-amd | 2x AMD EPYC 9475F, Zen 5 (96) | `gcc` | GCC 14 + Open MPI 5.0.10, `-march=znver5`, fast math with NaN checks, LTO, 512-bit vectors | 0.276 | 0.186 | `tigress_ncr_{mhd,crmhd}_8pc.slurm` | [README](stellarai-amd/README.md) |
| stellar | 4x Intel Xeon Platinum 8268, Cascade Lake (96) | `icpx` | oneAPI 2024.2 icpx + Open MPI 4.1.6, `-xCASCADELAKE -ipo -fp-model=fast` | 0.749* | 0.431* | `tigress_ncr_{mhd,crmhd}_8pc_tc.slurm` | [README](stellar/README.md) |
| tiger | 2x Intel Xeon Platinum 8480+, Sapphire Rapids (112; 96 used) | `icpx-impi` | oneAPI 2024.2 icpx + Intel MPI 2021.13, `-xSAPPHIRERAPIDS -ipo -fp-model=fast` | 0.529 | 0.343 | `tigress_ncr_{mhd,crmhd}_8pc.slurm` | [README](tiger/README.md) |
| athena (NASA) | 2x AMD EPYC 9745, Zen 5c (256; 384 ranks as 2 x 192) | `gcc` | GCC 14.2 + cray-mpich 8.1.33, `-march=znver5`, fast math with NaN checks, LTO; `FI_MR_CACHE_MONITOR=memhooks` | 0.400 | 0.278 | `tigress_ncr_{mhd,crmhd}_8pc.pbs` | [README](athena/README.md) |
| anvil | | (legacy) | fixed modules in `build_tigress.sh` | | | | no `env.sh` yet |

\* Stellar times are of the October benchmark build, icpx + Intel MPI with the RMA ray-tracing
termination counter. Since 2026-12-08 the Stellar default is Open MPI (`icpx`): with the
production `<ray_tracing>/termination = iallreduce` it is 5-12% faster than Intel MPI on the
8 pc MHD run at the same simulation time, and the 4-node MHD run hung three times in collectives
with Intel MPI but not with Open MPI ([stellar/README.md](stellar/README.md)).

An 8 pc run costs 2.3-2.7x fewer node-hours on stellarai-amd than on Stellar (newer cores,
and ray tracing is 3x faster there). MHD cycles are dominated by ray tracing, which is limited
by MPI point-to-point latency. With the old rma termination test (a rank-0 `MPI_Fetch_and_op`
counter), Open MPI was 4x slower than Intel MPI on stellarai-amd and 1.25x on Stellar. Since
`<ray_tracing>/termination = iallreduce` became the default (`ncr-cr-coupling` PR #348), the gap
is gone on stellarai-amd ([report](bench/reports/rayt-termination-stellarai-amd.md)), and on
Stellar Open MPI is now the faster of the two (footnote above); tiger has not been
re-measured. The best compiler differs: GCC on Zen 5, icpx on Cascade Lake, where GCC 13 is 2x
slower in NCR photochemistry.

Per node-hour, Athena on 2 nodes is now the cheapest machine: 2.22 (MHD) and 1.54 (CRMHD)
node-h per 10^4 cycles, against 3.07 and 2.07 on stellarai-amd. That needs
`FI_MR_CACHE_MONITOR=memhooks`, which `athena/env.sh` sets: libfabric's default monitor capped
Athena's NICs at ~230K medium messages/s and made the FFT-gravity remaps 4x slower
([athena/README.md](athena/README.md)).

All four machines side by side: https://claude.ai/artifact/28UKFCgYPf9bFjSzwRyksr
(source: `bench/reports/toolchains-all-machines.html`)

### Floating-point model: no finite-math flags in production

The production flags keep the compiler from assuming that NaNs never occur. icpx
`-fp-model=fast=2`, and GCC/Clang `-ffast-math` without `-fno-finite-math-only`, let the
compiler assume finite math. Every NaN test in the solver then compiles to `false`, and `x/x`
folds to 1 (checked with icpx 2024.2 and GCC 13 using `bench/nan_check.cpp`).

These tests are the solver's safety nets for bad cells:
- the C2P density and pressure floors, which also catch NaN;
- the CR-FOFC and CRAverage flags;
- the revert of the implicit CR update;
- the NCR solver's bail-out on a NaN temperature;
- NaN guards in the accretion reset.

With finite-math flags, a NaN that should be floored or repaired passes silently into the
fluxes and spreads.

The flag-sweep correctness check compares history files over 200-cycle restarts. It cannot
catch this, because these branches only matter in rare bad cells. On Stellar, `fast2` was
3.5% (CRMHD) and 1% (MHD) faster than `fp-model=fast`. That is not worth losing the safety nets.

- **Production:** icpx `-fp-model=fast`, and `-ffast-math -fno-finite-math-only` for GCC/AOCC.
- **Enforcement:** `build_tigress.sh` builds and runs `bench/nan_check.cpp` with each build's
  final flags. It refuses flags that remove NaN checks unless `ALLOW_FINITE_MATH=1`, which only
  `bench/flag_sweep.sh` sets for timing-only variants. The result is recorded as `nan_checks:`
  in the `.buildinfo` file.
- **Benchmarks:** stellarai-amd was re-measured with these flags on 2026-10-04 (GCC: no
  measurable cost; AOCC: 15-20% slower photochemistry; icpx: loses the 14% CRMHD gain of `fast=2`).

## 1. Shell and modules

Use Bash. If `module` is not already a shell function, initialize Environment Modules:

```bash
source /usr/share/Modules/init/bash
type module sbatch squeue
```

## 2. Repositories

The build and job scripts assume these paths (home directories are not shared between
clusters, so set them up on each one):

```text
$HOME/tigris                                  # source
$HOME/tigris/.worktrees/ncr-cr-coupling       # the branch that is built and run
$HOME/tigris_scripts/tigress_ncr              # this directory
```

```bash
git clone git@github.com:PrincetonUniversity/tigris.git "$HOME/tigris"
git -C "$HOME/tigris" fetch origin ncr-cr-coupling
git -C "$HOME/tigris" worktree add "$HOME/tigris/.worktrees/ncr-cr-coupling" ncr-cr-coupling
```

For an existing worktree, check that it is clean and fast-forward it:

```bash
git -C "$HOME/tigris/.worktrees/ncr-cr-coupling" status --short --branch
git -C "$HOME/tigris/.worktrees/ncr-cr-coupling" merge --ff-only origin/ncr-cr-coupling
```

The jobs copy two data tables from the worktree, so both must exist:

```bash
ls "$HOME/tigris/.worktrees/ncr-cr-coupling/inputs/tables/"{tigress_coolftn_ncr.txt,Z014_GenevaV00.txt}
```

## 3. The coupled CR + NCR configuration

A coupled run has all three of these settings:

- the executable is configured with `--cr=mg` and `-ncr` (`--physics=crmhd`);
- `athinput.tigress_ncr` sets `<photchem>/mode = ncr` and `<cr>/self_consistent_flag = 1`;
- the job passes the runtime override `cr/photchem_flag=1`.

Together they let the CR energy density set the local NCR cosmic-ray ionization rate, and the
NCR ion/neutral abundances set the CR scattering coefficient. The MHD build
(`--physics=mhd`) runs NCR photochemistry and ray tracing without cosmic rays.

## 4. Build

Run from anywhere; the executable goes to `<machine>/`. Without `--cc`, the build uses the
machine's default toolchain and its benchmarked flags:

```bash
cd "$HOME/tigris_scripts/tigress_ncr"
bash ./build_tigress.sh --machine=<machine> --physics=crmhd --worktree=ncr-cr-coupling
bash ./build_tigress.sh --machine=<machine> --physics=mhd   --worktree=ncr-cr-coupling
```

For example, on Stellar this produces `stellar/tigris_ncr_crmhd-fft-icpx.exe` and
`stellar/tigris_ncr_mhd-fft-icpx.exe`. Other options:

| option | meaning |
|---|---|
| `--cc=<toolchain>` | another stack from `TOOLCHAINS` in `env.sh`; `--cc=all` builds each in turn |
| `--physics=` | `mhd`, `crmhd`, or `*_duale`/`*_duals` (dual energy) |
| `--exe_suffix=<tag>` | appends `-<tag>` to the name, to keep the production executable intact |
| `--cxxflags='...'` | replaces the toolchain's complete compiler flags (flag tests) |
| `--srcdir=<path>` | builds another source tree instead of `--worktree` |

`build_tigress.sh` loads the modules with `load_toolchain` from `env.sh`, runs `configure.py`,
then writes the toolchain's complete flags (`TC_CXXFLAGS`) into the Makefile in place of
configure's preset flags. The flags use `-std=c++17` since 2026-12-17 (the configure default
since tigris-master #437). Check the result:

```bash
cat stellar/tigris_ncr_crmhd-fft-icpx.buildinfo    # commit, dirty files, CXXFLAGS, modules
```

Builds of one source tree share its `obj/` directory, so run them one at a time.

## 5. Run the 8 pc production jobs

The jobs run the production input `athinput.tigress_ncr` with the mesh refined to 8 pc
(`mesh/nx1=128 nx2=128 nx3=768`), on 4 full nodes with 384 ranks.

```bash
cd "$HOME/tigris_scripts/tigress_ncr/<machine>"
sbatch tigress_ncr_crmhd_8pc<_tc>.slurm          # fresh start
sbatch tigress_ncr_crmhd_8pc<_tc>.slurm -r       # restart
sbatch tigress_ncr_crmhd_8pc<_tc>.slurm -r TAG   # run directory crmhd-ncr-8pc<TAG>
CC=icpx-impi sbatch tigress_ncr_mhd_8pc<_tc>.slurm -r  # another toolchain (built first)
```

The script names are in the [machine table](#machines). The run directory is
`$RUNBASE/<physics>-ncr-8pc<TAG>`; `RUNBASE` defaults to `<scratch>/tigress_ncr`
(`/scratch/gpfs/$USER/tigress_ncr` on Stellar, `/scratch/gpfs/EOST/$USER/tigress_ncr` on
stellarai-amd and tiger).

- With `-r`, the job restarts from `TIGRESS_NCR.final.rst`, or from the newest
  `TIGRESS_NCR.NNNNN.rst` when there is no final file. To continue a run from another
  cluster, copy its checkpoint into the run directory first.
- A fresh start refuses to clean a run directory that contains restart files.
- Each segment copies the executable and tables again, so `CC=...` with `-r` switches a running
  campaign to another build.
- Athena stops on a 23.5 h soft limit (exit code 3) and the job resubmits itself with the same
  `CC`, `RUNBASE` and `TAG`.
- Parameters that are missing from a restart file go in `athinput.restart_add` in the run
  directory.
- `-r` always prefers `TIGRESS_NCR.final.rst`, which only a clean exit writes. After a crash
  or a hang, the newest checkpoint is a numbered `.rst`: move the stale `final.rst` aside
  before restarting.
- Stellar `tigress_ncr_{mhd,crmhd}_8pc_tc.slurm` only:
  - They run the `ncr-prod` build by default: `WORKTREE=ncr-prod EXE_SUFFIX=prod`, i.e.
    `tigris_ncr_<physics>-fft-<CC>-prod.exe` from
    `build_tigress.sh --machine=stellar --physics=<physics> --worktree=ncr-prod --exe_suffix=prod`.
    `WORKTREE=<name> EXE_SUFFIX=<tag>` runs another build (`EXE_SUFFIX=` for none).
    Resubmitted segments keep both settings.
  - A stall watchdog runs alongside Athena. If its stdout stops growing for `STALL_MIN`
    minutes (default 30; 0 turns it off), it writes every rank's `gstack` to
    `stall_stacks.<jobid>/` in the run directory and kills the step, which is not resubmitted.
  - `RESUBMIT=0` runs a single segment. `ATH_WALL` sets Athena's `-t` (default 23:30:00) and
    `EXTRA_PARAMS` adds runtime parameters on a fresh start. Debug test (<= 30 min goes to
    `stellar-debug`): `RESUBMIT=0 ATH_WALL=00:15:00 sbatch --time=00:30:00 <script> "" -dbg`.
  - After the snapshots, an executable `post_segment.sh` in the run directory runs with its
    output appended to `post_segment.log`.
- `ncr-prod` (tigris worktree `~/tigris/.worktrees/ncr-prod`, local branch) is
  `origin/tigris-master` (7cbff3943) with `fofc-ct-predict` and `ct-energy-fan` merged in
  temporarily, until they land in tigris-master. The December 2026 production runs
  `mhd-ncr-8pc` and `crmhd-ncr-8pc` start from scratch with it:
  `sbatch tigress_ncr_mhd_8pc_tc.slurm` and `sbatch tigress_ncr_crmhd_8pc_tc.slurm`.
  MHD: 128x128x768 over |z| <= 3072 pc, 4 nodes. CRMHD: a box twice as tall,
  128x128x1536 over |z| <= 6144 pc, 768 ranks on 8 nodes. Both read `athinput.tigress_ncr`:
  `ct_method = ctc`, `fofc_ct_predict = true`, `prolonged_fofc = false`,
  `<field>/ct_energy_flux = true`, and `shear_scheme = split` with
  `shear_split_emf = mortar` and `shear_split_cr = true`.
  - MHD was resubmitted from scratch on 2026-12-03 with `EXTRA_PARAMS="output4/dt=5"`
    (a restart file every 5 code units) after a hang at t = 30 (logs kept in
    `$RUNBASE/stall_logs/mhd-ncr-8pc-3041149`).
  - CRMHD at 8 pc from the start fell into widespread first-order fluxes and floors in
    the upper halo (|z| > 3 kpc) by t = 8, so it now starts at 16 pc:
    `sbatch tigress_ncr_crmhd_16pc_tc.slurm` (64x64x768, 1 node, tlim = 100, a restart
    file every 10). The t = 100 restart file is refined uniformly to 8 pc with
    `~/tigris_tools`, put in `crmhd-ncr-8pc`, and continued with
    `tigress_ncr_crmhd_8pc_tc.slurm -r` (raise `time/tlim` to 500 for that restart).
- The earlier `crmhd-ncr-8pc` campaign and its v2/v3 reruns were deleted from scratch on
  2026-12-02; their reports stay in `/tigress/changgoo/public_html/claude/`.

Monitor with:

```bash
squeue --user "$USER"
tail -f "$RUNBASE/crmhd-ncr-8pc/out.r0.txt"   # Athena stdout (out.txt for a fresh start)
```

## 6. Other job scripts on Stellar

`stellar/` also has the older scripts, which load oneAPI 2024.2 + Open MPI 4.1.6 directly and
run `stellar/tigris_ncr_<physics>-fft.exe` (no toolchain in the name):
`tigress_ncr_{mhd,crmhd}_8pc.slurm`, the one-node 16 pc tests
`tigress_ncr_crmhd_16pc_test_{coupled,uniform}.slurm` and `tigress_ncr_mhd_16pc_test.slurm`,
`tigress_ncr_mhd_8pc_diag.slurm`, and `tigress_ncr_slices.slurm`.

Since `stellar/env.sh` exists, `build_tigress.sh --machine=stellar` names executables after
their toolchain. To rebuild the executable for an old script, build the `icpx` toolchain
(the same modules) and copy it:

```bash
bash ./build_tigress.sh --machine=stellar --cc=icpx --physics=crmhd --worktree=ncr-cr-coupling
cp stellar/tigris_ncr_crmhd-fft-icpx.exe stellar/tigris_ncr_crmhd-fft.exe
```

The old and new 8 pc scripts use the same run directories, so `sbatch
tigress_ncr_crmhd_8pc_tc.slurm -r` continues a run that the old script started.

## 7. Snapshot postprocessing

After Athena exits, the jobs make slice plots with `$HOME/TIGRESS-CR/python/plot_slices_ncr.py`
in the `pyathena` conda env (`$HOME/.conda/envs/pyathena`, `$HOME/pyathena_master`). The
env.sh-based scripts skip this step when those are missing. A failed plot does not affect
the simulation; check `out*.txt`/`err*.txt` in the run directory.

## 8. Troubleshooting

- `executable not found`: build it for the toolchain in `CC` (section 4).
- `can only be run on Intel(R) processors`: an icpx `-x...`/`-xhost` build on AMD. The env.sh
  flags use `-march=<arch>` there.
- GCC 13 fails to link with `undefined reference to Accretion::rctrl`: a source bug in
  tigris (an odr-used `static constexpr` member without a definition, which C++11 requires).
  The `-std=c++17` flags of env.sh (since 2026-12-17) avoid it: C++17 makes the member inline.
  See [stellar/README.md](stellar/README.md#gcc-13-and-accretionrctrl).

## 9. Benchmarks and new machines

[`bench/BENCHMARK_SPEC.md`](bench/BENCHMARK_SPEC.md) describes how a machine's `env.sh`,
default toolchain and flags are chosen: two production checkpoints restarted for 200 cycles,
every toolchain, then a compiler-flag sweep. Follow it to port to a new cluster. Raw results
are in `bench/results/<machine>.txt`:

```bash
python3 bench/summarize.py bench/results/stellar.txt
```
