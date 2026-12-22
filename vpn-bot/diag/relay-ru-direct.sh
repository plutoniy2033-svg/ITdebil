#!/bin/bash
# dev-2: российские сайты от клиентов ключа «Через Россию» — напрямую из Москвы, остальное — в Германию.
# Запуск: sudo bash relay-ru-direct.sh   (geoip.dat/geosite.dat заранее положить в /tmp)
set -euo pipefail
D=/opt/vpn-relay; CFG=$D/config.json; TS=$(date +%Y%m%d-%H%M%S)
install -m 644 /tmp/geoip.dat /tmp/geosite.dat "$D/"
cp -a "$CFG" "$CFG.bak-$TS-rudirect"
python3 - "$CFG" <<'EOF'
import json, sys
p = sys.argv[1]; c = json.load(open(p))
for ib in c["inbounds"]:
    if ib.get("tag") == "in-reality":
        ib["sniffing"] = {"enabled": True, "destOverride": ["http", "tls", "quic"], "routeOnly": True}
if not any(o.get("tag") == "direct-ru" for o in c["outbounds"]):
    c["outbounds"].append({"tag": "direct-ru", "protocol": "freedom", "settings": {"domainStrategy": "UseIPv4"}})
r = c.setdefault("routing", {}); r["domainStrategy"] = "IPIfNonMatch"
rules = [x for x in r.get("rules", []) if x.get("outboundTag") != "direct-ru"]
ru = [
    {"type": "field", "inboundTag": ["in-reality"], "outboundTag": "direct-ru",
     "domain": ["domain:ru", "domain:su", "domain:xn--p1ai", "geosite:category-ru"]},
    {"type": "field", "inboundTag": ["in-reality"], "outboundTag": "direct-ru", "ip": ["geoip:ru"]},
]
# блокировка локальных сетей остаётся первой
r["rules"] = rules[:1] + ru + rules[1:] if rules and rules[0].get("outboundTag") == "block" else ru + rules
json.dump(c, open(p, "w"), indent=2, ensure_ascii=False)
EOF
chmod 640 "$CFG"
if ! XRAY_LOCATION_ASSET=$D "$D/xray" run -test -c "$CFG" >/tmp/relay-test.log 2>&1; then
  cat /tmp/relay-test.log; cp -a "$CFG.bak-$TS-rudirect" "$CFG"; echo "TEST FAILED, откатил"; exit 1
fi
systemctl restart vpn-relay; sleep 3
if ! systemctl is-active --quiet vpn-relay; then
  cp -a "$CFG.bak-$TS-rudirect" "$CFG"; systemctl restart vpn-relay; echo "не стартовал, откатил"; exit 1
fi
cat >> $D/README.md <<EOF

## Изменения $(date +%d.%m.%Y)
- Для входа \`in-reality\` (ключ «Через Россию») российские сайты (.ru/.su/.рф, geosite:category-ru, geoip:ru)
  идут напрямую из Москвы (outbound \`direct-ru\`), остальное — как раньше в Германию. Бэкап: \`config.json.bak-$TS-rudirect\`.
  Локальные прокси 8080/1080 и egress-lan не затронуты. geoip.dat/geosite.dat лежат в /opt/vpn-relay.
EOF
echo "OK backup=$CFG.bak-$TS-rudirect"
