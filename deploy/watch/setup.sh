#!/usr/bin/env bash
# 속보 감시 서버 설치 — 우분투 22.04/24.04 (오라클 클라우드 무료 등급 기준). 여러 번 돌려도 된다.
#
#   sudo bash setup.sh        (보통은 GitHub Actions 'watch-deploy' 가 SSH 로 돌린다)
#
# 하는 일: 패키지 → 전용 계정 → 코드(pipeline·deploy 만) → 가상환경 → systemd
#          (감시 상시 실행 + 10분마다 새 코드 확인). 키 파일은 비어 있으면 틀만 만든다.
set -euo pipefail

REPO="${REPO:-https://github.com/RuuNee/stock-pulse.git}"
APP_DIR=/opt/stock-pulse
APP_USER=stockpulse
STATE_DIR=/var/lib/stock-pulse
ENV_FILE=/etc/stock-pulse-watch.env

if [ "$(id -u)" -ne 0 ]; then
  echo "sudo 로 실행하세요" >&2
  exit 1
fi

export DEBIAN_FRONTEND=noninteractive
# 새 서버는 첫 부팅 때 자동 업데이트가 apt 잠금을 쥐고 있다 — 풀릴 때까지 기다린다(최대 10분).
APT="apt-get -o DPkg::Lock::Timeout=600"
$APT update -y -q
$APT install -y -q --no-install-recommends git python3 python3-venv ca-certificates tzdata

id -u "$APP_USER" >/dev/null 2>&1 || \
  useradd --system --home-dir "$STATE_DIR" --shell /usr/sbin/nologin "$APP_USER"
install -d -o "$APP_USER" -g "$APP_USER" -m 750 "$STATE_DIR" "$STATE_DIR/watch" "$STATE_DIR/cache"

# 저장소가 커서(data/ 커밋이 하루 수십 MB) 코드 폴더만 받는다. 루트 파일은 늘 따라온다.
if [ ! -d "$APP_DIR/.git" ]; then
  git clone -q --depth 1 --filter=blob:none --sparse "$REPO" "$APP_DIR"
fi
# cone 모드를 따로 켠다 — git 2.37 전(우분투 22.04 의 2.34)은 기본이 패턴 모드라 루트 파일
# (requirements-watch.txt)이 빠진다. init --cone 은 새 git 에서도 그대로 동작한다.
git -C "$APP_DIR" sparse-checkout init --cone
git -C "$APP_DIR" sparse-checkout set pipeline deploy
git -C "$APP_DIR" fetch -q --depth 1 origin main
git -C "$APP_DIR" reset -q --hard FETCH_HEAD

python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install -q --upgrade pip
"$APP_DIR/.venv/bin/pip" install -q -r "$APP_DIR/requirements-watch.txt"

if [ ! -f "$ENV_FILE" ]; then
  install -m 640 -o root -g "$APP_USER" /dev/null "$ENV_FILE"
  cat > "$ENV_FILE" <<'EOT'
# 속보 감시 서버 키 — GitHub Actions 'watch-deploy' 가 저장소 시크릿으로 채운다.
ANTHROPIC_API_KEY=
TELEGRAM_BOT_TOKEN=
TELEGRAM_CHAT_ID=
EOT
fi

install -m 644 "$APP_DIR/deploy/watch/stock-pulse-watch.service" /etc/systemd/system/
install -m 644 "$APP_DIR/deploy/watch/stock-pulse-watch-update.service" /etc/systemd/system/
install -m 644 "$APP_DIR/deploy/watch/stock-pulse-watch-update.timer" /etc/systemd/system/
install -m 755 "$APP_DIR/deploy/watch/update.sh" /usr/local/sbin/stock-pulse-watch-update

# journald 는 건드리지 않는다 — 다른 서비스와 같이 쓰는 서버(지금은 family-remote 서버)의 로그까지
# 지우게 된다. 기본값(디스크의 10%, 최대 4GB)이면 오라클 부트 볼륨(47GB)이 찰 일은 없다.
# 예전 설치가 남긴 전역 설정은 걷어 낸다.
if [ -f /etc/systemd/journald.conf.d/stock-pulse.conf ]; then
  rm -f /etc/systemd/journald.conf.d/stock-pulse.conf
  systemctl restart systemd-journald
fi

systemctl daemon-reload
systemctl enable --now stock-pulse-watch-update.timer
systemctl enable stock-pulse-watch.service
systemctl restart stock-pulse-watch.service
sleep 3
systemctl --no-pager --lines=15 status stock-pulse-watch.service || true
