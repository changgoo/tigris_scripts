#!/bin/bash
# Archive the post-processed prim dumps of a run to Lou, then remove them from /nobackup.
#
# A dump TIGRESS.out2.NNNNN.athdf (and its .xdmf) is archived once plot_slices.py has made
# everything from it: the cr_slices and snapshot PNGs, nP/nT, windpdf and, for CR runs, the
# joint PDFs of get_crpdf (nH-pok_mag is its last). The files go to Lou with shiftc --wait
# (checksums verified by default); they are removed only if that transfer ends in state
# "done". Nothing else in the run directory is touched (restarts, uov, history, products).
# Called at the end of postproc.pbs, after make_progress.py --render (sprites need the dumps).
#
#   archive_dumps.sh RUNDIR
#   DRY=1   : list what would be archived, copy and remove nothing
#   KEEP=n  : keep the n newest finished dumps on disk [0]
#   LOU     : destination [lou:tigress_classic/<run name>/out2]
# Log: RUNDIR/archive.log
set -uo pipefail
RUNDIR=${1:?usage: archive_dumps.sh RUNDIR}
NAME=$(basename "$RUNDIR")
LOU=${LOU:-lou:tigress_classic/$NAME/out2}
KEEP=${KEEP:-0}
cd "$RUNDIR" || exit 1
LOG=$RUNDIR/archive.log
log() { echo "$(date '+%F %T') $*" | tee -a "$LOG"; }

CR=$(grep -qiE '^\s*cosmic_ray|<cr>' athinput.runtime 2>/dev/null && echo 1 || echo 0)
products() {   # $1 = NNNNN
    local N=$1 n4
    n4=$(printf %04d $((10#$N)))
    echo "snapshot/snapshot_$N.png cr_slices/${NAME}_$n4.png pdf/nP.$N.nc pdf/nT.$N.nc" \
         "windpdf/windpdf.$N.nc"
    if [[ $CR == 1 ]]; then
        for p in T-velocity3 T-0-Vs3 T-0-Vd3 T-0-Veff3 T-Vtotz T-kappa_para T-sigma_para \
                 nH-kappa_para nH-sigma_para nH-pok_cr nH-pok_mag; do
            echo "pdf/$p.$N.nc"
        done
    fi
}

ready=()
for f in TIGRESS.out2.[0-9][0-9][0-9][0-9][0-9].athdf; do
    [ -e "$f" ] || continue
    N=${f:13:5}
    ok=1
    for p in $(products "$N"); do [ -s "$p" ] || { ok=0; break; }; done
    [[ $ok == 1 ]] && ready+=("$N")
done
(( KEEP > 0 )) && ready=("${ready[@]:0:$(( ${#ready[@]} > KEEP ? ${#ready[@]} - KEEP : 0 ))}")
if (( ${#ready[@]} == 0 )); then log "archive: no finished dumps to archive"; exit 0; fi
files=()
for N in "${ready[@]}"; do
    files+=("TIGRESS.out2.$N.athdf")
    [ -e "TIGRESS.out2.$N.athdf.xdmf" ] && files+=("TIGRESS.out2.$N.athdf.xdmf")
done
log "archive: ${#ready[@]} dumps (${ready[0]}..${ready[-1]}), ${#files[@]} files -> $LOU"
if [[ ${DRY:-0} == 1 ]]; then log "archive: DRY=1, nothing copied or removed"; exit 0; fi

# copy SRC... DEST: one shiftc --wait transfer; true only if it exits 0 and ends "done"
copy() {
    local out rc id state
    out=$(shiftc --wait -d "$@" 2>&1)
    rc=$?
    id=$(echo "$out" | sed -n 's/.*Shift id is \([0-9]*\).*/\1/p' | head -1)
    echo "$out" | grep -v -E '^\s*$' | tail -5 >> "$LOG"
    # the summary row of this transfer in the status table (shiftc --id lists per file)
    state=$( [ -n "$id" ] && shiftc --status 2>/dev/null \
             | awk -F'|' -v id="$id" '$1+0 == id {gsub(/ /, "", $2); print $2; exit}')
    log "archive: shiftc id ${id:-?} ($# args) exit $rc state ${state:-?}"
    [[ $rc == 0 && $state == done ]]
}
# the first file to an explicit path, so that -d creates the directory if needed; the rest
# into it as one transfer
if ! copy "${files[0]}" "$LOU/${files[0]}" \
        || { (( ${#files[@]} > 1 )) && ! copy "${files[@]:1}" "$LOU/"; }; then
    log "archive: transfer not done, nothing removed"; exit 1
fi
rm -f -- "${files[@]}"
log "archive: removed ${#files[@]} files (${ready[0]}..${ready[-1]})"
