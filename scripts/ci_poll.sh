#!/usr/bin/env bash
# Kjør polleren i $1 minutter og push logger til grenen "data" hver 30. minutt.
# Sjekker main hvert minutt: ny commit (f.eks. dry_run=false i ci-config.json) tas i bruk med en gang.
# Krasjer polleren, startes den på nytt, men jobben avsluttes med feil så det synes i Actions.
set -u
# Kjør fra en kopi: skriptet selv oppdateres når main endres underveis.
if [ -z "${CI_POLL_COPY:-}" ]; then cp "$0" /tmp/ci_poll_run.sh; CI_POLL_COPY=1 exec bash /tmp/ci_poll_run.sh "$@"; fi
MINUTES=${1:-340}
END=$(( $(date +%s) + MINUTES * 60 ))
git config user.name "helikopter-ntfy bot"
git config user.email "actions@users.noreply.github.com"
if [ -d /tmp/data/.git ] || [ -f /tmp/data/.git ]; then
  :  # startet på nytt med ny versjon av skriptet, data-worktree finnes allerede
elif git fetch -q origin data:data 2>/dev/null; then
  git worktree add -q /tmp/data data
else
  git worktree add -q --orphan -b data /tmp/data
fi
mkdir -p /tmp/data/logs
CRASHES=0
PID=""

start() {
  local left=$(( (END - $(date +%s)) / 60 ))
  [ "$left" -lt 1 ] && return 1
  echo "start poller $(git rev-parse --short HEAD), $left min igjen, dry_run=$(python -c 'import json;print(json.load(open("ci-config.json"))["dry_run"])'), ntfy_topic satt=$([ -n "${NTFY_TOPIC:-}" ] && echo ja || echo NEI)"
  touch /tmp/heli_alive
  HELI_ALIVE_FILE=/tmp/heli_alive python -m heli.poller --config ci-config.json --max-runtime-min "$left" --log-dir /tmp/data/logs &
  PID=$!
}
push() {
  ( cd /tmp/data
    git add -A logs && git commit -qm "logg $(date -u +%FT%TZ)" || exit 0
    for i in 1 2 3; do timeout 120 git push -q origin HEAD:data && break; timeout 120 git pull -q --rebase origin data || git rebase --abort 2>/dev/null; done )
}

start
LAST_PUSH=$(date +%s)
while [ "$(date +%s)" -lt "$END" ]; do
  sleep 60
  if ! kill -0 "$PID" 2>/dev/null; then
    wait "$PID"; RC=$?
    if [ "$RC" -eq 3 ]; then
      echo "::warning::adsb.lol avviser denne maskinen (429), avslutter så neste jobb får ny IP"
      [ -z "${QUEUED:-}" ] && gh workflow run poll.yml --ref main && QUEUED=1
      break
    fi
    if [ "$RC" -ne 0 ]; then
      CRASHES=$((CRASHES + 1)); echo "::error::polleren krasjet (exit $RC), starter på nytt"
    fi
    start || break
  fi
  if kill -0 "$PID" 2>/dev/null && [ $(( $(date +%s) - $(stat -c %Y /tmp/heli_alive) )) -gt 600 ]; then
    echo "::warning::polleren har hengt i over 10 min, starter på nytt"
    echo "{\"ts\": $(date +%s), \"kind\": \"status\", \"event\": \"hung_restart\"}" >> "/tmp/data/logs/status-$(date -u +%F).jsonl"
    kill -9 "$PID" 2>/dev/null; wait "$PID" 2>/dev/null
    start || break
  fi
  if timeout 60 git fetch -q origin main && [ "$(git rev-parse HEAD)" != "$(git rev-parse origin/main)" ]; then
    echo "ny kode på main, bytter til $(git rev-parse --short origin/main)"
    kill "$PID" 2>/dev/null; wait "$PID" 2>/dev/null
    git reset -q --hard origin/main
    if ! cmp -s scripts/ci_poll.sh /tmp/ci_poll_run.sh; then
      echo "ci_poll.sh er endret, starter skriptet på nytt"
      push
      LEFT=$(( (END - $(date +%s)) / 60 ))
      [ "$LEFT" -lt 1 ] && break
      cp scripts/ci_poll.sh /tmp/ci_poll_run.sh
      exec env QUEUED="${QUEUED:-}" bash /tmp/ci_poll_run.sh "$LEFT"
    fi
    start || break
  fi
  if [ $(( $(date +%s) - LAST_PUSH )) -ge 1800 ]; then push; LAST_PUSH=$(date +%s); fi
  # Sett neste jobb i kø 10 min før slutt, så den tar over uten opphold (concurrency holder den igjen)
  if [ -z "${QUEUED:-}" ] && [ $(( END - $(date +%s) )) -le 600 ]; then
    gh workflow run poll.yml --ref main && QUEUED=1 && echo "neste poll-jobb satt i kø"
  fi
done
kill "$PID" 2>/dev/null; wait "$PID" 2>/dev/null
push
if [ "$CRASHES" -gt 0 ]; then echo "::error::polleren krasjet $CRASHES gang(er)"; exit 1; fi
