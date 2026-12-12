#!/usr/bin/env bash
# تثبيت اللغات اللي مأوى بيشغّلها (Ubuntu/Debian)
set -u
echo "== تحديث الحزم =="
sudo apt-get update -y
echo "== اللغات =="
sudo apt-get install -y python3 python3-venv python3-pip nodejs npm php-cli php-mbstring \
  golang-go ruby ruby-bundler default-jdk-headless composer zip unzip
echo
echo "== اللي اتسطب =="
for c in python3 node npm php go ruby java javac bash; do
  printf '%-8s ' "$c"
  if command -v "$c" >/dev/null 2>&1; then "$c" --version 2>&1 | head -1; else echo "مش موجود"; fi
done
