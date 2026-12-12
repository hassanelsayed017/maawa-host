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

# الخدمة الوحيدة اللي بتقوم هنا هي المشرف. البوتات اللي في bots/ بيقوموا جواه
# وبيتحسبوا في عدّاد /host، وكل واحد بيتابع لوحده.
SERVICES=(supervisor)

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


# ---------- القفل ----------
# قفل حقيقي على السيرفر: إنشاء ref في الريبو عملية ذرّية، نسخة واحدة بس تنجح.
# مفيش نسختين بيقروا نفس التوكن في نفس الوقت، حتى لو اتنين اتبعتوا ورا بعض.
LOCK_REF="refs/heads/maawa-lock"
API="https://api.github.com/repos/$REPO"

api() {  # method path [body]
  local method="$1" path="$2" body="${3:-}"
  if [ -n "$body" ]; then
    curl -sS -X "$method" -H "Authorization: Bearer $GH_TOKEN" \
      -H "Accept: application/vnd.github+json" -d "$body" "$API$path" -w '\n%{http_code}'
  else
    curl -sS -X "$method" -H "Authorization: Bearer $GH_TOKEN" \
      -H "Accept: application/vnd.github+json" "$API$path" -w '\n%{http_code}'
  fi
}

try_lock() {
  local out code
  out=$(api POST /git/refs "{\"ref\":\"$LOCK_REF\",\"sha\":\"$GITHUB_SHA\"}")
  code=$(printf '%s' "$out" | tail -n1)
  [ "$code" = "201" ]
}

lock_holder_running() {
  local out
  out=$(api GET "/actions/runs?status=in_progress&per_page=100")
  printf '%s' "$out" | head -n -1 | \
    python3 -c 'import json,sys; d=json.load(sys.stdin); print(len([r for r in d.get("workflow_runs",[]) if r["id"]!=int(sys.argv[1])]))' "${GITHUB_RUN_ID:-0}" 2>/dev/null || echo 1
}

take_lock() {
  if try_lock; then echo locked; return; fi
  # القفل موجود: لو مفيش نسخة شغالة، يبقى قفل قديم من نسخة اتقتلت — نمسحه وناخده
  local live
  live=$(lock_holder_running)
  if [ "${live:-1}" -eq 0 ]; then
    say "لقيت قفل قديم ومفيش نسخة شغالة — بمسحه وباخده"
    api DELETE "/git/refs/heads/maawa-lock" > /dev/null
    sleep 2
    if try_lock; then echo locked; return; fi
  fi
  echo busy
}

release_lock() { api DELETE "/git/refs/heads/maawa-lock" > /dev/null; }

case "$PHASE" in
lock)
  res=$(take_lock)
  if [ "$res" = "locked" ]; then
    say "خدت القفل (نسخة $GITHUB_RUN_ID)"
  else
    say "نسخة تانية ماسكة القفل — بقف فورًا ومش بشغّل حاجة"
  fi
  echo "$res"
  ;;

unlock)
  release_lock
  say "سيبت القفل"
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
  {
    printf 'MAAWA_TG_TOKEN=%s\n' "$MAAWA_TG_TOKEN"
    printf 'MAAWA_OWNER_ID=%s\n' "$MAAWA_OWNER_ID"
    # البوتات هنا بتحتاج مساحة أكتر من 384 ميجا (ffmpeg بيشتغل جوه العملية)
    printf 'MAAWA_MEM_LIMIT_MB=1024\nMAAWA_FILE_LIMIT_MB=256\n'
  } > "$ROOT/.env"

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

  # البوتات اللي جوه bots/ بتكتب في data/bots/<slug>/bot.log — نطلّع آخر سطورها في اللوج كمان
  for d in "$ROOT"/data/bots/*/; do
    [ -f "$d/bot.log" ] || continue
    say "--- ${d#"$ROOT"/}bot.log"
    tail -n 6 "$d/bot.log" 2>/dev/null || true
  done

  for name in "${SERVICES[@]}"; do
    say "--- آخر سطور $name.out"
    tail -n 15 "$ROOT/$name.out" 2>/dev/null || true
  done

  say "بحفظ الحالة"
  tar -czf "$ROOT/state.tar.gz" -C "$ROOT" \
      --exclude='data/tmp' --exclude='*/work' --exclude='*/tmp' \
      data 2>/dev/null \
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
