#!/bin/bash
# Bundle the small files of old run directories on NAS Lou into one tar per directory, to stay
# under Lou's file-count quota (250k soft), and delete the originals once the tar is verified.
# Run it ON Lou (ssh lou), from the parent directory of the run directories, under nohup:
#
#   nohup ~/lou_tar_small.sh TIGRESS-NCR/*/ tigress_classic/run_4pc > tar_small.out 2>&1 &
#
# For each DIR: the files under LIMIT bytes (default 1e9; large dumps and restarts stay as they
# are) are recalled from tape in one dmget, written to DIR/$NAME.tar with paths relative to DIR
# (extract with: cd DIR && tar -xf $NAME.tar), compared with the originals (tar --compare) and
# counted, indexed in DIR/$NAME.tar.toc (tar -tv), and only then removed; directories left empty
# are removed too. A DIR that already has $NAME.tar is skipped, so the script can be rerun.
# Log: ~/tar_small.log (one line per step).
set -uo pipefail
LIMIT=${LIMIT:-1000000000}
NAME=${NAME:-small_files}
LOG=${LOG:-$HOME/tar_small.log}
WORK=${WORK:-$HOME/.tar_small}
mkdir -p "$WORK" || exit 1
log() { echo "$(date '+%F %T') $*" | tee -a "$LOG"; }

one() {
    local d=${1%/} lst n bytes tarf
    tarf=$d/$NAME.tar
    [[ -d $d ]] || { log "$d: not a directory"; return 1; }
    if [[ -e $tarf ]]; then log "$d: $NAME.tar exists, skipped"; return 0; fi
    lst=$WORK/$(echo "$d" | tr '/' '_').lst
    # small regular files, NUL-separated, relative to DIR (never an earlier $NAME.tar*)
    (cd "$d" && find . -type f ! -name "$NAME.tar*" -printf '%s\t%P\0') \
        | awk -v RS='\0' -v ORS='\0' -v lim="$LIMIT" -F'\t' '$1 < lim {print substr($0, index($0, "\t") + 1)}' \
        > "$lst"
    n=$(tr -cd '\0' < "$lst" | wc -c)
    if (( n == 0 )); then log "$d: no files under $LIMIT B"; rm -f "$lst"; return 0; fi
    bytes=$(cd "$d" && xargs -0 stat -c %s < "$lst" | awk '{s += $1} END {printf "%.0f", s}')
    log "$d: $n files, $bytes B: recalling"
    (cd "$d" && xargs -0 dmget < "$lst") || { log "$d: dmget failed"; return 1; }
    log "$d: writing $NAME.tar"
    tar --null -C "$d" -cf "$tarf.part" -T "$lst" || { log "$d: tar failed"; rm -f "$tarf.part"; return 1; }
    tar -C "$d" -df "$tarf.part" > "$WORK/compare.out" 2>&1 \
        || { log "$d: tar --compare found differences ($(head -3 "$WORK/compare.out" | tr '\n' ' ')); originals kept"; return 1; }
    local m; m=$(tar -tf "$tarf.part" | wc -l)
    (( m == n )) || { log "$d: tar has $m entries, expected $n; originals kept"; return 1; }
    tar -tvf "$tarf.part" > "$tarf.toc" && mv "$tarf.part" "$tarf" || return 1
    log "$d: $NAME.tar verified ($(stat -c %s "$tarf") B, $m entries): removing the originals"
    (cd "$d" && xargs -0 rm -f < "$lst")
    find "$d" -mindepth 1 -type d -empty -delete
    rm -f "$lst"
    log "$d: done, $(find "$d" -type f | wc -l) files left"
}

rc=0
for d in "$@"; do one "$d" || rc=1; done
log "finished (rc $rc)"
exit $rc
