#!/bin/bash
# Установка сбора логов VPN. Запускать от root на VPN-сервере из папки с файлами.
set -euo pipefail
cd "$(dirname "$0")"
CFG=/usr/local/etc/xray/config.json
TS=$(date +%Y%m%d-%H%M%S)

# 1. Xray: access-лог с email пользователя + статистика трафика по пользователям
cp -a "$CFG" "$CFG.bak-$TS-logging"
python3 - "$CFG" <<'EOF'
import json, sys
p = sys.argv[1]
c = json.load(open(p))
c["log"] = {"loglevel": "warning", "access": "/var/log/xray/access.log",
            "error": "/var/log/xray/error.log", "dnsLog": False}
# email нужен, чтобы в логе было видно, какой это пользователь
# (имя совпадает с тем, что бот уже пишет в названии ключа: vless-N)
for ib in c["inbounds"]:
    if not ib.get("tag"):
        ib["tag"] = f"vless-{(ib.get('streamSettings') or {}).get('network', 'tcp')}-{ib.get('port')}"
    for i, cl in enumerate(ib.get("settings", {}).get("clients", []), 1):
        if not cl.get("email"):
            cl["email"] = f"vless-{i}"
c["stats"] = {}
c["api"] = {"tag": "api", "listen": "127.0.0.1:10085", "services": ["StatsService"]}
c["policy"] = {"levels": {"0": {"statsUserUplink": True, "statsUserDownlink": True}},
               "system": {"statsInboundUplink": True, "statsInboundDownlink": True}}
json.dump(c, open(p, "w"), indent=2, ensure_ascii=False)
EOF
install -d -o nobody -g nogroup -m 750 /var/log/xray
touch /var/log/xray/access.log /var/log/xray/error.log
chown nobody:nogroup /var/log/xray/*.log
if ! /usr/local/bin/xray run -test -config "$CFG" >/tmp/xray-test.log 2>&1; then
  cat /tmp/xray-test.log; cp -a "$CFG.bak-$TS-logging" "$CFG"; echo "xray config test FAILED, откатил"; exit 1
fi
systemctl restart xray
sleep 2
if ! systemctl is-active --quiet xray; then
  cp -a "$CFG.bak-$TS-logging" "$CFG"; systemctl restart xray; echo "xray не стартовал, откатил"; exit 1
fi

# 2. Ротация логов Xray: 7 дней, сжатие
cat > /etc/logrotate.d/xray <<'EOF'
/var/log/xray/*.log {
    daily
    rotate 7
    compress
    delaycompress
    missingok
    notifempty
    copytruncate
    su nobody nogroup
}
EOF

# 3. Журнал systemd: не больше 1.5 ГБ, хранение 30 дней
install -d /etc/systemd/journald.conf.d
cat > /etc/systemd/journald.conf.d/vpn.conf <<'EOF'
[Journal]
Storage=persistent
SystemMaxUse=1500M
MaxRetentionSec=30day
EOF
systemctl restart systemd-journald

# 4. vpn-diag + ежечасный отчёт
install -m 755 vpn-diag /usr/local/bin/vpn-diag
cat > /etc/systemd/system/vpn-diag.service <<'EOF'
[Unit]
Description=VPN diagnostics hourly report

[Service]
Type=oneshot
ExecStart=/usr/local/bin/vpn-diag hourly
Nice=10
EOF
cat > /etc/systemd/system/vpn-diag.timer <<'EOF'
[Unit]
Description=Run vpn-diag every hour

[Timer]
OnCalendar=hourly
Persistent=true

[Install]
WantedBy=timers.target
EOF
systemctl daemon-reload
systemctl enable --now vpn-diag.timer
install -d -m 750 /var/log/vpn-diag
echo "OK: logging installed (backup: $CFG.bak-$TS-logging)"
