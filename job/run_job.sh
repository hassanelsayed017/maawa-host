#!/usr/bin/env bash
# مأوى على GitHub Actions — بيشغّل المشرف جوه الـjob، وبيسلّمه للي بعده قبل ما الوقت يخلص.
set -uo pipefail

PHASE="${1:-run}"
RUN_SECONDS="${RUN_SECONDS:-19800}"      # 5 ساعات و 30 دقيقة (الحد 6 ساعات)
WORKFLOW="maawa.yml"
REPO="${GITHUB_REPOSITORY:-}"

say() { printf '[%s] %s\n' "$(date -u +%H:%M:%S)" "$*"; }

count_runs() {  # $1 = status (in_progress / queued)
  gh api "repos/$REPO/actions/workflows/$WORKFLOW/runs?status=$1&per_page=100" \
     --jq "[.workflow_runs[] | select(.id != ${GITHUB_RUN_ID:-0})] | length" 2>/dev/null || echo 0
}

case "$PHASE" in
guard)
  live=$(count_runs in_progress)
  queued=$(count_runs queued)
  if [ "${live:-0}" -gt 0 ] || [ "${queued:-0}" -gt 0 ]; then
    say "فيه نسخة شغالة ($live) أو مستنية ($queued) — مش هنعمل نسخة تانية"
    echo skip
  else
    say "مفيش نسخة شغالة — نكمل"
    echo go
  fi
  ;;

run)
  if [ "${HANDOFF:-false}" = "true" ]; then
    for _ in $(seq 1 60); do
      live=$(count_runs in_progress)
      [ "${live:-0}" -eq 0 ] && break
      say "مستني النسخة اللي قبلي تقفل ($live شغالة)"
      sleep 10
    done
  fi

  if [ -f state.tar.gz ]; then
    tar -xzf state.tar.gz && say "رجّعت حالة آخر نسخة" || say "الحالة القديمة مش سليمة"
  else
    say "مفيش حالة قديمة — أول تشغيل"
  fi
  mkdir -p data

  if [ -z "${MAAWA_TG_TOKEN:-}" ] || [ -z "${MAAWA_OWNER_ID:-}" ]; then
    say "ناقص MAAWA_TG_TOKEN أو MAAWA_OWNER_ID في Secrets"
    exit 1
  fi
  umask 077
  printf 'MAAWA_TG_TOKEN=%s\nMAAWA_OWNER_ID=%s\n' "$MAAWA_TG_TOKEN" "$MAAWA_OWNER_ID" > .env

  python3 run.py >> maawa.out 2>&1 &
  SUP=$!
  say "المشرف اشتغل — pid $SUP"

  deadline=$(( $(date +%s) + RUN_SECONDS ))
  while [ "$(date +%s)" -lt "$deadline" ]; do
    if ! kill -0 "$SUP" 2>/dev/null; then
      say "المشرف وقع — بعدو من جديد"
      python3 run.py >> maawa.out 2>&1 &
      SUP=$!
    fi
    sleep 15
  done

  say "الوقت خلص — بقفل المشرف"
  kill -TERM "$SUP" 2>/dev/null
  for _ in $(seq 1 30); do kill -0 "$SUP" 2>/dev/null || break; sleep 1; done
  kill -KILL "$SUP" 2>/dev/null

  say "بحفظ الحالة"
  tar -czf state.tar.gz data 2>/dev/null || { say "فشل الحفظ"; exit 1; }
  say "حجم الحالة: $(du -h state.tar.gz | cut -f1)"
  ;;

handoff)
  say "بسلّم للنسخة اللي بعدها"
  if gh workflow run "$WORKFLOW" -f handoff=true; then
    say "اتسلّمت"
  else
    say "التسليم فشل — الـcron هيلقطها في أقرب نص ساعة"
  fi
  ;;
esac
