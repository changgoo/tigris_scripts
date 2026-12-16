#!/bin/bash
# Pull archived TIGRESS dumps from NAS Lou to another cluster (run it there, e.g. on stellar)
# with rsync through NAS's sup proxy. One rsync per dump (its .athdf and .athdf.xdmf), JOBS of
# them at a time. Safe to rerun: rsync skips files already complete and resumes partial ones
# (--partial). Files on Lou in state OFL (tape only) are recalled first by Lou, which can take
# a while; check with "dmls -l" on lfe.
#
#   pull_from_lou.sh [-j JOBS] [-n] FIRST LAST
#     FIRST LAST  dump numbers, inclusive (e.g. 551 599)
#     -j JOBS     parallel rsyncs [4]
#     -n          dry run: list what would be copied
#   Environment:
#     DEST     local target directory [.]
#     LOU_DIR  directory on Lou [tigress_classic/LGR4-crmhd-4pc-crprod-t550/out2]
#     PREFIX   dump name before the number [TIGRESS.out2]
#     HOST     NAS host [lfe]
#     SUP      proxy command [sup]; SUP= for a direct rsync (e.g. from a NAS host)
#
# Example:
#   cd /projects/EOSTRIKE/TIGRESSPP-CR/DiverseEnv/LGR4-crmhd-4pc-crprod-t550
#   tmux new -s lou            # keeps the transfer alive after logout
#   ~/tigris_scripts/tigress_classic/athena/lgr4_4pc_progress/pull_from_lou.sh -j 4 551 599
# Logs: $DEST/.pull_logs/<dump>.log; a summary line per dump on stdout.

set -uo pipefail
usage() { sed -n '2,25p' "$0"; exit 1; }
JOBS=4 DRY=0
while getopts "j:nh" o; do
    case $o in j) JOBS=$OPTARG ;; n) DRY=1 ;; *) usage ;; esac
done
shift $((OPTIND - 1))
(( $# == 2 )) || usage
FIRST=$1 LAST=$2

export DEST=${DEST:-.}
export LOU_DIR=${LOU_DIR:-tigress_classic/LGR4-crmhd-4pc-crprod-t550/out2}
export PREFIX=${PREFIX:-TIGRESS.out2}
export HOST=${HOST:-lfe}
export SUP=${SUP-sup}
export DRY
mkdir -p "$DEST/.pull_logs" || exit 1

pull_one() {
    local n log rc
    n=$(printf '%05d' "$1")
    log=$DEST/.pull_logs/$n.log
    # the remote shell expands the wildcard; quoting keeps the local shell from trying
    $SUP rsync -a --partial --timeout=600 $([[ $DRY == 1 ]] && echo "-n -v") \
        "$HOST:$LOU_DIR/$PREFIX.$n.*" "$DEST/" > "$log" 2>&1
    rc=$?
    if (( rc == 0 )); then
        echo "$(date '+%F %T') $n ok"
    elif grep -q 'No such file' "$log"; then
        echo "$(date '+%F %T') $n not on Lou"
    else
        echo "$(date '+%F %T') $n FAILED rc=$rc ($log)"
    fi
    return $rc
}
export -f pull_one

echo "$(date '+%F %T') $HOST:$LOU_DIR/$PREFIX.{$(printf '%05d' "$FIRST")..$(printf '%05d' "$LAST")}.* -> $DEST ($JOBS at a time${SUP:+, via $SUP})"
seq "$FIRST" "$LAST" | xargs -P "$JOBS" -I{} bash -c 'pull_one {}'
rc=$?
echo "$(date '+%F %T') finished; $( ((rc == 0)) && echo 'all ok' || echo 'some dumps failed or are missing: rerun to retry')"
exit $rc
