# TIGRESS-classic CR production runs: branch `tigress_cr_prod`

How to build and run the 8 pc TIGRESS-classic production runs (LGR4, R8, R16; CRMHD or
MHD) with the branch `tigress_cr_prod` on stellarai-amd.

## The branch

Repository `~/tigris`, worktree `~/tigris/.worktrees/tigress_cr_prod`. It is built from:

| Part | What it adds |
|---|---|
| `tigris-master` @ `6a868d99b` (2026-12-10) | mortar split shear face (#394, #407), FOFC tested with the field of the CT update (#396), CT-consistent energy flux (#397), CR multi-bin (#392), CR losses (#401), particle AMR fixes (#384), ... |
| `prod-extra-fixes` | sink merge across the shear boundary (`973466b68`), restart of a build without dual energy from a dual-energy restart (`551910f97`), 1 MB restart header (`d0403411b`), particles received in a fixed neighbor order (particle part of `62ece165f`) |
| `bdb61b10f` (only on this branch) | CR loss rate and nonlinear Landau damping as in the mortarprod runs (see below) |
| `bound-face-momentum` (`3cbbb7af9`, `9d79f9f89`) | `<time>/bound_face_momentum`: PLM/PPM face momenta kept monotone in the cell momenta, i.e. between the momenta of the cell and its neighbor across each face, and equal to the cell's at a local extremum (#416) |
| `5f5274607` (PR #451, cherry-picked from `979f87a01`) | the dark-matter force of `ext_grav = force` with its factor R0: `ExternalGravity` used z/R0 where KO17 Eq. 6 has z, so the force was 1/R0 (R0 in pc) of the intended one |

### What differs from the mortarprod runs

The mortarprod runs were built from `c949d0632` (CRMHD) and `1ea410118` (MHD).

- **Gravity:** the dark-matter gravity is on. The mortarprod runs and the original runs they restart from used `ext_grav = force` without the factor R0 and had almost none (the external gravity was 1.1-1.4x too weak below 1 kpc and up to 1.4x, 2.2x and 6.1x too weak at the top of the LGR4, R8 and R16 boxes). Runs started from their checkpoints first adjust to the stronger gravity; discard the first ~100-200 code time units.
- **The same as the mortarprod runs:** the CR loss rate, the nonlinear Landau damping, the sink merge across the shear boundary, and restarts from dual-energy checkpoints.
- **Switched on by the input** (`athinput.new_options`):
  - FOFC tests the field of the CT update (`fofc_ct_predict`);
  - the CT-consistent energy flux (`ct_energy_flux`).
- **Off by the input, as in the mortarprod runs:** the bounded face momentum (`bound_face_momentum = false`, the build default; set explicitly in `athinput.new_options`).
- **Master's code, which no option controls:**
  - the outer-face mortar EMFs, interpolated differently;
  - the piece solve on the rows beyond each MeshBlock on the inner shear face;
  - the eV constant (1.7e-6 relative);
  - the CR energy is reset instead of going negative under the adiabatic term (rare);
  - exact restarts of the CR shear ghosts;
  - the SN tracer is diluted by mass return.
- **Removed:** `shear_split_emf`, `shear_split_cr` and `shear_mortar_project`. The mortar, the split CR flux and the B1 projection at a restart are always on. Setting one of these to another value stops the run.
- **Ignored:** `shear_flux_limiter`.

### CR loss rate and Landau damping

`bdb61b10f` keeps the rates of the runs this branch continues. Master has newer rates; keep the old ones only on this branch.

- **Loss rate:** the fitted ionization losses, independent of the ionization state and without Coulomb losses, plus the pion losses:

      1.21 * 1.27e-15 (E_kin / MeV)^-0.82 v_p / E   per H

  Master uses x_n times the Bethe ionization losses, plus Coulomb losses with x_e.
- **Nonlinear Landau damping:**

      sigma_nll = sqrt(3 pi / 16 X)

  Master uses Linzer et al. 2025 eq. 24, (pi / 8) sqrt(3 X), which is sqrt(pi)/2 = 0.886 times this value.

## Build

On the visualization node (stellarai-vis1), not on a compute node:

    cd ~/tigris_scripts/tigress_classic/stellarai-amd
    ./build_tigress_cr_prod.sh          # CRMHD and MHD
    ./build_tigress_cr_prod.sh crmhd    # one

It writes `tigris_{crmhd,mhd}-blockfft-gcc-tigress_cr_prod.exe`, each with a `.buildinfo`
recording the commit, modules and flags. The configuration is:

    --prob=tigress_classic --nghost=4 -fft -fb --grav=blockfft -mpi -hdf5 -b --flux=hlld
    [--cr=mg]

The compiler flags are those of `env.sh` for the gcc toolchain.

## Inputs at the restart

The slurm script joins two files of this directory into `athinput.restart_add` and passes it
with `-i` at every start and continuation.

1. `athinput.<MODEL>_<PHYSICS>`: options the original run has, set to another value.
   - **LGR4 CRMHD:** the real `<mesh>`. Its checkpoints carry the 16 pc input block, and pyathena reads the domain from `athinput.runtime`.
   - **LGR4, R8:** rst every 10.
   - **R16:**
     - floors `dfloor` = `pfloor` = 1e-8;
     - `r_return` 200;
     - prim and parbin every 5, rst every 50, uov every 20.
2. `athinput.new_options`: options the original runs do not have, plus `ct_method = ctc` (originally `uct_hlld`).

   | Option | Value | Build default |
   |---|---|---|
   | `<orbital_advection>` `shear_scheme` | `split` | `remap` |
   | `<cr>` `hll_speeds` | `zhao` | `symmetric` |
   | `<hydro>` `ct_method` | `ctc` | (original: `uct_hlld`) |
   | `<hydro>` `fofc_ct_predict` | `true` | `true` |
   | `<field>` `ct_energy_flux` | `true` | `false` |
   | `<time>` `bound_face_momentum` | `false` | `false` |

Some options are left out because their defaults are those of the mortarprod runs:
- `shear_split_recon` = 2, the default because it follows `xorder`;
- `<cr>` `photchem_flag` = 0;
- the spiral-arm terms (`Omega_p`, `R0`, `sini`, `particle_spiral_eom`);
- the particle integrator and `feedback_rad`;
- the ray-tracing cadence.

Other options are read but have no effect here:
- `<cr>` `inj_efficiency` (only the CR post-processing problem generators use it);
- `<cr>` `bin_size`, `pmin_spectrum`, `ini_spectrum_slope` (read only with more than one CR group).

## Run

`tigress_classic_8pc_cr_prod.slurm` in `stellarai-amd/`:

    cd ~/tigris_scripts/tigress_classic/stellarai-amd
    MODEL=LGR4 PHYSICS=crmhd TLIM=750 sbatch -J LGR4-cr8cp tigress_classic_8pc_cr_prod.slurm
    MODEL=R8   PHYSICS=mhd   TLIM=750 sbatch -J R8-mhd8cp  tigress_classic_8pc_cr_prod.slurm
    MODEL=R16  PHYSICS=mhd   TLIM=1650 sbatch -J R16-mhd8cp -N 6 -n 512   tigress_classic_8pc_cr_prod.slurm
    MODEL=R16  PHYSICS=crmhd TLIM=1650 sbatch -J R16-cr8cp  -N 22 -n 2048 tigress_classic_8pc_cr_prod.slurm

| Variable | Meaning |
|---|---|
| `MODEL` | `LGR4`, `R8` or `R16` (required) |
| `PHYSICS` | `crmhd` or `mhd` (required) |
| `TLIM` | end time (required) |
| `SRC` | `orig` (default) or `final`, see below |
| `SRC_RST` | any restart file; the start time is read from its header |
| `SRC_NBLOCKS` | its number of meshblocks, if not the model's |
| `SUFFIX`, `CC` | executable suffix (`tigress_cr_prod`) and toolchain (`gcc`) |
| `RST_LAST` | with `-r`: set `output4/next_time` once |

- **Ranks:** BlockFFT needs one meshblock per rank. The script stops if `-n` does not match the restart file.

  | Model | Meshblocks = ranks | sbatch |
  |---|---|---|
  | LGR4, R8 | 768 | the default `-N 8` |
  | R16 MHD | 512 | `-N 6 -n 512` |
  | R16 CRMHD | 2048 | `-N 22 -n 2048` |

- **Run directory:** `/scratch/gpfs/EOST/changgoo/tigress_classic/<MODEL>-<PHYSICS>-8pc-crprod-t<T0>`. History files start fresh there.
- **Continuing:** at the wall-time limit (exit code 3) the job resubmits itself with `-r`, on the same nodes and ranks and under the same job name. To continue by hand, submit again with `-r` and the same variables.
- **Post-processing:** after every segment the job submits `tigress_classic_postproc.slurm` (`pp-<run directory>`), which makes frames and movies.

### Source restart

`/projects` is not mounted on compute nodes. Copy the restart to
`/scratch/gpfs/EOST/changgoo/tigress_classic_sync/rst/` first.

- **`SRC=orig` (default):** the checkpoint the mortarprod reruns started from.
  - LGR4 CRMHD `LGR4_crmhd.00006.rst`; LGR4 MHD `LGR4_mhd.00005.rst`; R8 `R8_{crmhd,mhd}.00005.rst` (t = 250).
  - R16 CRMHD `R16_crmhd-mb64x32x32.00050.rst`, 2048 blocks (1024 and 4096 with `-n 1024` / `-n 4096`); R16 MHD `R16_mhd.00022.rst` (t = 1150).
- **`SRC_RST=<file>`:** any other restart, for example the original run's own files:

      P=/projects/EOSTRIKE/TIGRESSPP-CR/6kpc_R8_crmhd-8pc-b1-mhdbc_diode-crbc_lngrad_out-fgas_0.90-r200-t2.5-icpx
      cp $P/TIGRESS.00000.rst /scratch/gpfs/EOST/changgoo/tigress_classic_sync/rst/R8_crmhd.00000.rst
      MODEL=R8 PHYSICS=crmhd SRC_RST=/scratch/gpfs/EOST/changgoo/tigress_classic_sync/rst/R8_crmhd.00000.rst \
          TLIM=750 sbatch -J R8-cr8cp tigress_classic_8pc_cr_prod.slurm

  That run has `TIGRESS.00000`, `00002`, `00005`, `00010`, `00012` and `final` (t = 0, 100, 250, 550, 650, 750). All of them store the same options, so the same input files apply.
- **`SRC=final`:** a mortarprod run's `TIGRESS.final.rst` (LGR4/R8 t = 750, R16 t = 1650), copied to `tigress_classic_sync/rst/<MODEL>_<PHYSICS>_mortarprod.final.rst`. Its outputs and their numbering continue.

### Outputs at the first start

- **LGR4, R8:** the outputs of the restart file are kept (hst and phase_hst every 0.01; prim, parbin and zprof every 1; uov every 10). A restart file is written every 10 from T0.
- **R16 from an original checkpoint:**
  - prim and parbin every 5, with dump N at t = 5 (N + 1);
  - uov every 20, restart every 50.
  - At t = 1150 the numbering is exactly that of the mortarprod reruns. For other start times it is set from T0 and has not been tested.
- **From a mortarprod `final.rst`:** nothing is reset.

## Before the first production run

- **Not yet tested:** a start from each source with these input files. Run a short start-up job first, for example `TLIM` = T0 + 0.1 with `sbatch -t 00:30:00`, and check:
  - that `out.txt` shows the `restart_add` values;
  - that there is no FATAL error;
  - the zone-cycles per cpu-second against the mortarprod runs.
- **Restart header limit:** this branch reads restart headers up to 1 MB. Master stops at 40 KB, and the R16 CRMHD checkpoint header is 38 KB.
