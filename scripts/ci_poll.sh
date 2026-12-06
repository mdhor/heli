#!/usr/bin/env bash
# Kjør polleren i $1 minutter og push logger til grenen "data" hver 30. minutt.
set -u
MINUTES=${1:-340}
git config user.name "helikopter-ntfy bot"
git config user.email "actions@users.noreply.github.com"
if git fetch -q origin data:data 2>/dev/null; then
  git worktree add -q /tmp/data data
else
  git worktree add -q --orphan -b data /tmp/data
fi
mkdir -p /tmp/data/logs
ARGS="--config none --max-runtime-min $MINUTES --log-dir /tmp/data/logs"
[ "${DRY_RUN:-true}" = "true" ] && ARGS="$ARGS --dry-run"
python -m heli.poller $ARGS &
PID=$!
push() {
  ( cd /tmp/data
    git add -A logs && git commit -qm "logg $(date -u +%FT%TZ)" || exit 0
    for i in 1 2 3; do git push -q origin HEAD:data && break; git pull -q --rebase origin data; done )
}
while kill -0 $PID 2>/dev/null; do
  for i in $(seq 1 60); do kill -0 $PID 2>/dev/null || break; sleep 30; done
  push
done
push
