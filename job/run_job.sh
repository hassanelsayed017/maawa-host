#!/usr/bin/env bash
# مأوى على GitHub Actions — بيشغّل الخدمات (المشرف + أي بوت تاني في الريبو)،
# بيفضل يراقبها ويرجّعها لو وقعت، وبيسلّم النسخة اللي بعدها قبل ما الـ6 ساعات يخلصوا.
set -uo pipefail

PHASE="${1:-run}"
RUN_SECONDS="${RUN_SECONDS:-19800}"      # 5 ساعات و 30 دقيقة (الحد 6 ساعات)
WORKFLOW="maawa.yml"
REPO="${GITHUB_REPOSITORY:-}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"

say() { printf '[%s] %s\n' "$(date -u +%H:%M:%S)" "$*"; }

count_runs() {  # $1 = status (in_progress / queued)
  gh api "repos/$REPO/actions/workflows/$WORKFLOW/runs?status=$1&per_page=100" \
     --jq "[.workflow_runs[] | select(.id != ${GITHUB_RUN_ID:-0})] | length" 2>/dev/null || echo 0
}

# الخدمات: اسم -> دالة التشغيل
declare -A PIDS=()

svc_supervisor() { cd "$ROOT" && exec python3 run.py; }
svc_montage()    { cd "$ROOT/montage" && exec bash start.sh; }

SERVICES=(supervisor)
[ -f "$ROOT/montage/start.sh" ] && SERVICES+=(montage)

start_service() {
  local name="$1"
  ( "svc_$name" ) >> "$ROOT/$name.out" 2>&1 &
  PIDS[$name]=$!
  say "$name اشتغل — pid ${PIDS[$name]}"
}

stop_services() {
  local name
  for name in "${!PIDS[@]}"; do
    kill -TERM "${PIDS[$name]}" 2>/dev/null
  done
  for _ in $(seq 1 30); do
    local alive=0
    for name in "${!PIDS[@]}"; do kill -0 "${PIDS[$name]}" 2>/dev/null && alive=1; done
    [ "$alive" -eq 0 ] && break
    sleep 1
  done
  for name in "${!PIDS[@]}"; do kill -KILL "${PIDS[$name]}" 2>/dev/null; done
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

  if [ -f "$ROOT/state.tar.gz" ]; then
    tar -xzf "$ROOT/state.tar.gz" -C "$ROOT" && say "رجّعت حالة آخر نسخة" || say "الحالة القديمة مش سليمة"
  else
    say "مفيش حالة قديمة — أول تشغيل"
  fi
  mkdir -p "$ROOT/data"

  if [ -z "${MAAWA_TG_TOKEN:-}" ] || [ -z "${MAAWA_OWNER_ID:-}" ]; then
    say "ناقص MAAWA_TG_TOKEN أو MAAWA_OWNER_ID في Secrets"
    exit 1
  fi
  umask 077
  printf 'MAAWA_TG_TOKEN=%s\nMAAWA_OWNER_ID=%s\n' "$MAAWA_TG_TOKEN" "$MAAWA_OWNER_ID" > "$ROOT/.env"

  if [ -f "$ROOT/montage/requirements.txt" ]; then
    say "بتثبيت متطلبات مونتاج"
    python3 -m pip install --quiet --disable-pip-version-check -r "$ROOT/montage/requirements.txt" \
      || say "تحذير: تثبيت المتطلبات فشل — مونتاج ممكن ما يقدرش يقوم"
  fi

  for name in "${SERVICES[@]}"; do start_service "$name"; done

  # فحص بداية: نستنى شوية ونتأكد إن كل خدمة طلعت فعلًا ووصلت لتيليجرام
  sleep 25
  for name in "${SERVICES[@]}"; do
    say "--- أول سطور $name.out"
    tail -n 6 "$ROOT/$name.out" 2>/dev/null || say "(مفيش مخرجات)"
    if grep -qiE 'bot up|polling' "$ROOT/$name.out" 2>/dev/null; then
      say "$name وصل لتيليجرام ✅"
    else
      say "$name لسه ما وصلش — شوف السطور فوق ⚠️"
    fi
  done

  deadline=$(( $(date +%s) + RUN_SECONDS ))
  while [ "$(date +%s)" -lt "$deadline" ]; do
    for name in "${SERVICES[@]}"; do
      if ! kill -0 "${PIDS[$name]}" 2>/dev/null; then
        say "$name وقع — بعدو من جديد"
        start_service "$name"
      fi
    done
    sleep 15
  done

  say "الوقت خلص — بقفل الخدمات"
  stop_services

  for name in "${SERVICES[@]}"; do
    say "--- آخر سطور $name.out"
    tail -n 15 "$ROOT/$name.out" 2>/dev/null || true
  done

  say "بحفظ الحالة"
  tar -czf "$ROOT/state.tar.gz" -C "$ROOT" \
      --exclude='montage/work' --exclude='data/tmp' \
      data montage/state.json montage/logs 2>/dev/null \
    || tar -czf "$ROOT/state.tar.gz" -C "$ROOT" data
  say "حجم الحالة: $(du -h "$ROOT/state.tar.gz" | cut -f1)"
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
