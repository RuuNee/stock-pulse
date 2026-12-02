#!/usr/bin/env bash
# 속보 감시 서버에 API 키를 직접 넣는다 — GitHub 시크릿을 거치지 않는 방법.
# 입력한 값은 화면·채팅·저장소 어디에도 남지 않고 서버의 /etc/stock-pulse-watch.env 에만 들어간다.
#
#   bash deploy/watch/set-keys.sh                       (Git Bash 창에서, 저장소 폴더에서)
#   bash deploy/watch/set-keys.sh ubuntu@<IP> <접속 키>  (서버를 옮겼을 때)
set -euo pipefail

HOST="${1:-ubuntu@161.33.218.236}"
KEY="${2:-$HOME/.ssh/family-remote.key}"

echo "속보 감시 서버($HOST)에 키를 넣습니다. 입력해도 글자가 안 보이는 게 정상입니다."
echo "붙여넣기: 마우스 오른쪽 클릭 또는 Shift+Insert"
echo
read -rsp "1) Anthropic API 키 (sk-ant-…): " ANTHROPIC; echo
read -rsp "2) 텔레그램 봇 토큰 (123456:ABC…): " TG_TOKEN; echo
read -rp  "3) 텔레그램 채팅 ID (모르면 그냥 Enter): " TG_CHAT

[ -n "$ANTHROPIC" ] || { echo "Anthropic 키가 비었습니다"; exit 1; }
[ -n "$TG_TOKEN" ] || { echo "봇 토큰이 비었습니다"; exit 1; }

if [ -z "$TG_CHAT" ]; then
  # 봇에게 최근 메시지를 보낸 대화방 ID 를 찾는다(브리핑 봇과 같은 봇이면 받는 사람들이 나온다).
  ids=$(curl -fsS "https://api.telegram.org/bot${TG_TOKEN}/getUpdates" \
        | grep -o '"chat":{"id":-\?[0-9]*' | grep -o -- '-\?[0-9]*$' | sort -u | paste -sd, - || true)
  if [ -z "$ids" ]; then
    echo "채팅 ID 를 못 찾았습니다. 텔레그램에서 봇에게 /start 를 보낸 뒤 다시 실행하세요."
    exit 1
  fi
  read -rp "찾은 채팅 ID: $ids — 이대로 쓸까요? [Y/n] " ok
  case "$ok" in n|N) echo "중단했습니다"; exit 1 ;; esac
  TG_CHAT="$ids"
fi

printf 'ANTHROPIC_API_KEY=%s\nTELEGRAM_BOT_TOKEN=%s\nTELEGRAM_CHAT_ID=%s\nWATCH_TELEGRAM_CHAT_ID=\n' \
  "$ANTHROPIC" "$TG_TOKEN" "$TG_CHAT" |
  ssh -i "$KEY" -o ConnectTimeout=15 "$HOST" \
    'sudo tee /etc/stock-pulse-watch.env >/dev/null &&
     sudo chown root:stockpulse /etc/stock-pulse-watch.env &&
     sudo chmod 640 /etc/stock-pulse-watch.env &&
     sudo systemctl stop stock-pulse-watch &&
     sudo sed -i "s/\"targetsAt\": *\"[^\"]*\"/\"targetsAt\":null/" /var/lib/stock-pulse/watch/state.json 2>/dev/null;
     sudo systemctl start stock-pulse-watch &&
     sleep 10 &&
     sudo journalctl -u stock-pulse-watch -n 40 --no-pager -o cat | grep -E "Claude:|감시 대상|telegram|Error|오류" | tail -n 6'
# 감시 대상 선정 시각을 지워 두면 다시 뜨자마자 AI 가 대상을 새로 고른다(목록은 봇에게 /watch 로 본다).
unset ANTHROPIC TG_TOKEN

echo
echo "끝. 위에 'Claude: 켜짐'과 '텔레그램 수신자 N명'(N은 1 이상)이 보이면 성공입니다."
echo "1~2분 뒤 텔레그램에서 봇에게 /watch 를 보내면 '👀 속보 감시 대상 N개 · AI 선정' 답이 옵니다."
