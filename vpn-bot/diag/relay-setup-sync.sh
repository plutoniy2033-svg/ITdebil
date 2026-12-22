#!/bin/bash
# dev-2, один раз: API Xray в relay + синхронизация личных ключей из бота. Запуск: sudo bash relay-setup-sync.sh
set -euo pipefail
D=/opt/vpn-relay; CFG=$D/config.json; TS=$(date +%Y%m%d-%H%M%S)
install -d -m 700 $D/sync
[ -f $D/sync/id_ed25519 ] || ssh-keygen -q -t ed25519 -N '' -C 'dev2-relay-sync' -f $D/sync/id_ed25519
ssh-keyscan -T 5 -t ed25519 100.99.203.60 2>/dev/null > $D/sync/known_hosts
install -m 755 /tmp/relay-sync-users.py $D/sync/relay-sync-users.py

cp -a "$CFG" "$CFG.bak-$TS-api"
python3 - "$CFG" <<'EOF'
import json, sys
p = sys.argv[1]; c = json.load(open(p))
c["api"] = {"tag": "api", "listen": "127.0.0.1:10086", "services": ["HandlerService", "StatsService"]}
c["stats"] = {}
c["policy"] = {"levels": {"0": {"statsUserUplink": True, "statsUserDownlink": True, "statsUserOnline": True}}}
json.dump(c, open(p, "w"), indent=2, ensure_ascii=False)
EOF
chmod 640 "$CFG"
if ! XRAY_LOCATION_ASSET=$D $D/xray run -test -c "$CFG" >/tmp/relay-test.log 2>&1; then
  cat /tmp/relay-test.log; cp -a "$CFG.bak-$TS-api" "$CFG"; echo "TEST FAILED, откатил"; exit 1
fi
systemctl restart vpn-relay; sleep 3
if ! systemctl is-active --quiet vpn-relay; then
  cp -a "$CFG.bak-$TS-api" "$CFG"; systemctl restart vpn-relay; echo "не стартовал, откатил"; exit 1
fi

cat > /etc/systemd/system/relay-sync-users.service <<'EOF'
[Unit]
Description=Sync SASVPN personal keys from vpn-bot into vpn-relay
After=vpn-relay.service tailscaled.service

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 /opt/vpn-relay/sync/relay-sync-users.py
EOF
cat > /etc/systemd/system/relay-sync-users.timer <<'EOF'
[Unit]
Description=Sync SASVPN personal keys every 30s

[Timer]
OnBootSec=30s
OnUnitActiveSec=30s
AccuracySec=5s

[Install]
WantedBy=timers.target
EOF
systemctl daemon-reload
cat >> $D/README.md <<EOF

## Изменения $(date +%d.%m.%Y) — личные ключи
- В relay включён API Xray на 127.0.0.1:10086 (HandlerService, StatsService). Бэкап: \`config.json.bak-$TS-api\`.
- \`relay-sync-users.timer\` каждые 30 с забирает список ключей из бота (Германия, /opt/vpn-bot/keys.json) по SSH
  через Tailscale и добавляет/удаляет клиентов \`u-…\` во входе \`in-reality\` без перезапуска. Файлы: \`/opt/vpn-relay/sync/\`.
  Старый общий клиент \`vless-1\` не трогается.
EOF
echo "PUBKEY: $(cat $D/sync/id_ed25519.pub)"
