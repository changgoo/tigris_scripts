#!/bin/bash
# Append one line of storage use for the R16-gfix and R8-gfix runs to the report cache and print the last
# lines with the growth since the previous entry:
#   time | EOST scratch fileset used (all users, TiB) | free (TiB) | scratch run dirs (GiB) |
#   their /projects backups (GiB)
#   bash storage_log.sh
LOG=/scratch/gpfs/EOST/changgoo/tigress_classic/mortar_prod_report_slices/storage_r16gfix.log
TC=/scratch/gpfs/EOST/changgoo/tigress_classic
BK=/projects/EOSTRIKE/TIGRESSPP-CR/DiverseEnv
RUNS="R16-crmhd-8pc-crprod-t1150 R16-mhd-8pc-crprod-t1150 R8-crmhd-8pc-crprod-t250 R8-mhd-8pc-crprod-t250"

gib() { [ -d "$1" ] && du -s --block-size=1G "$1" 2>/dev/null | cut -f1 || echo 0; }
read -r used free < <(df -B1 --output=used,avail /scratch/gpfs/EOST | tail -1 |
                      awk '{printf "%.2f %.2f\n", $1 / 2^40, $2 / 2^40}')
line="$(date '+%Y-%m-%d %H:%M') used_TiB=$used free_TiB=$free"
for r in $RUNS; do
    line="$line ${r%%-8pc*}: scratch_GiB=$(gib $TC/$r) projects_GiB=$(gib $BK/$r)"
done
[ -f "$LOG" ] || echo "# time  EOST scratch used/free (TiB)  per run: GiB on /scratch, GiB backed up on /projects" > "$LOG"
echo "$line" >> "$LOG"
tail -n 4 "$LOG"
