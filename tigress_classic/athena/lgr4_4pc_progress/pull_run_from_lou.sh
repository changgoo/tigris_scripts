#!/bin/bash
# Pull the whole LGR4 4 pc run from NAS Lou to another cluster (run it there, e.g. on stellar)
# with rsync through NAS's sup proxy, and rebuild the run directory as it was on Athena:
#   Lou out2/, rst/, out7/  -> one file at a time into DEST (JOBS rsyncs at a time)
#   Lou bundles/*.tar       -> DEST/.lou_bundles/, then extracted into DEST: every
#                              dumps-*.tar, and only the newest run-*.tar (each sync makes a
#                              new one with the history files as they were then; the newest has
#                              every file of the older ones). tar --keep-newer-files: a local
#                              file newer than its copy in a tar (e.g. a longer history) is kept
# Then the group gets rw on every file and rwx on every directory you own under DEST.
# Safe to rerun: rsync skips complete files and resumes partial ones (--partial), and a tar is
# extracted again only if it changed. Lou layout: see sync_to_lou.pbs. Files on Lou that are
# on tape only (OFL) are recalled first, which can take a while ("dmls -l" on lfe shows it).
#
#   pull_run_from_lou.sh [-j JOBS] [-n] [-s PARTS] [FIRST LAST]
#     FIRST LAST  prim dump numbers to pull from out2/, inclusive [all]
#     -j JOBS     parallel rsyncs [4]
#     -n          dry run: list what would be copied
#     -s PARTS    skip these parts, comma-separated: out2,rst,out7,bundles
#   Environment:
#     DEST     local run directory [.]
#     LOU_DIR  run directory on Lou [tigress_classic/LGR4-crmhd-4pc-crprod-t550]
#     HOST     NAS host [lfe]
#     SUP      proxy command [sup]; SUP= for a direct rsync (e.g. from a NAS host)
#     KEEP_TARS 0 = remove each bundle tar after extracting it (a rerun then fetches it again) [1]
#
# Example:
#   cd /projects/EOSTRIKE/TIGRESSPP-CR/DiverseEnv/LGR4-crmhd-4pc-crprod-t550
#   tmux new -s lou            # keeps the transfer alive after logout
#   ~/tigris_scripts/tigress_classic/athena/lgr4_4pc_progress/pull_run_from_lou.sh -j 4
# Logs: $DEST/.pull_logs/; a summary line per file or tar on stdout.

set -uo pipefail
usage() { sed -n '2,29p' "$0"; exit 1; }
JOBS=4 DRY=0 SKIP=
while getopts "j:ns:h" o; do
    case $o in j) JOBS=$OPTARG ;; n) DRY=1 ;; s) SKIP=$OPTARG ;; *) usage ;; esac
done
shift $((OPTIND - 1))
(( $# == 0 || $# == 2 )) || usage
FIRST=${1:-0} LAST=${2:-99999}

export DEST=${DEST:-.}
export LOU_DIR=${LOU_DIR:-tigress_classic/LGR4-crmhd-4pc-crprod-t550}
export HOST=${HOST:-lfe}
export SUP=${SUP-sup}
export DRY
KEEP_TARS=${KEEP_TARS:-1}
skip() { [[ ,$SKIP, == *,$1,* ]]; }
mkdir -p "$DEST/.pull_logs" "$DEST/.lou_bundles" || exit 1
DEST=$(cd "$DEST" && pwd)
# group rw on files and rwx on directories as they arrive (also fixed for all at the end)
export RSYNC_OPTS="-a --partial --timeout=600 --chmod=Dg+rwx,Fg+rw"

# files in a Lou directory (names only), from rsync's listing
lou_ls() {
    $SUP rsync --list-only "$HOST:$LOU_DIR/$1/" 2>/dev/null | awk '$1 ~ /^-/ {print $NF}'
}

# pull_one SUBDIR FILE TARGETDIR
pull_one() {
    local log=$DEST/.pull_logs/$2.log rc
    $SUP rsync $RSYNC_OPTS $([[ $DRY == 1 ]] && echo "-n -v") \
        "$HOST:$LOU_DIR/$1/$2" "$3/" > "$log" 2>&1
    rc=$?
    if (( rc == 0 )); then echo "$(date '+%F %T') $1/$2 ok"
    else echo "$(date '+%F %T') $1/$2 FAILED rc=$rc ($log)"; fi
    return $rc
}
export -f pull_one

echo "$(date '+%F %T') $HOST:$LOU_DIR -> $DEST ($JOBS at a time${SUP:+, via $SUP})"
rc=0
work=$(mktemp)
for part in rst out7 out2 bundles; do
    skip $part && continue
    files=$(lou_ls $part)
    if [[ -z $files ]]; then echo "$(date '+%F %T') $part: nothing listed on Lou"; continue; fi
    if [[ $part == out2 ]]; then
        files=$(echo "$files" | awk -v a="$FIRST" -v b="$LAST" \
                '{n = $0; sub(/^TIGRESS\.out2\./, "", n); n = substr(n, 1, 5) + 0} n >= a && n <= b')
    fi
    tgt=$DEST; [[ $part == bundles ]] && tgt=$DEST/.lou_bundles
    echo "$(date '+%F %T') $part: $(echo "$files" | grep -c .) files"
    echo "$files" | awk -v p="$part" -v t="$tgt" 'NF {print p, $0, t}' >> "$work"
done
xargs -P "$JOBS" -L 1 bash -c 'pull_one "$0" "$1" "$2"' < "$work" || rc=1
rm -f "$work"

# extract the bundles that are new or changed since their last extraction
if ! skip bundles && [[ $DRY == 0 ]]; then
    for t in $(ls "$DEST"/.lou_bundles/dumps-*.tar 2>/dev/null | sort) \
             $(ls "$DEST"/.lou_bundles/run-*.tar 2>/dev/null | sort | tail -1); do
        stamp=$t.extracted
        if [[ -e $stamp && $stamp -nt $t ]]; then continue; fi
        if tar -xf "$t" -C "$DEST" --no-same-owner --keep-newer-files; then
            touch "$stamp"; echo "$(date '+%F %T') extracted $(basename "$t")"
            [[ $KEEP_TARS == 0 ]] && rm -f "$t"
        else
            echo "$(date '+%F %T') extracting $(basename "$t") FAILED"; rc=1
        fi
    done
fi

# group permissions on everything of yours under DEST
if [[ $DRY == 0 ]]; then
    find "$DEST" -user "$USER" -type d ! -perm -g+rwx -exec chmod g+rwx {} +
    find "$DEST" -user "$USER" -type f ! -perm -g+rw -exec chmod g+rw {} +
    echo "$(date '+%F %T') group rw on files and rwx on directories under $DEST"
fi
echo "$(date '+%F %T') finished; $( ((rc == 0)) && echo 'all ok' || echo 'something failed: rerun to retry')"
exit $rc
