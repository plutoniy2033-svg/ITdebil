#!/usr/bin/env python3
"""dev-2: синхронизирует личные ключи из бота (Германия) в relay.

Забирает /opt/vpn-bot/keys.json по SSH (ключ с принудительной командой, только чтение этого файла),
добавляет/удаляет клиентов входа in-reality с email «u-…» через API Xray (без перезапуска)
и сохраняет их в config.json, чтобы пережили перезапуск. Остальных клиентов (vless-1 и т. п.) не трогает.
Запускается таймером relay-sync-users.timer каждые 30 с.
"""
import json, os, re, subprocess, sys, tempfile

D = "/opt/vpn-relay"
CFG = f"{D}/config.json"
XRAY = f"{D}/xray"
API = "127.0.0.1:10086"
TAG = "in-reality"
SSH = ["ssh", "-i", f"{D}/sync/id_ed25519", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
       "-o", "StrictHostKeyChecking=yes", "-o", f"UserKnownHostsFile={D}/sync/known_hosts",
       "root@100.99.203.60"]


def api(cmd, *args):
    # флаги должны идти до позиционных аргументов, иначе xray берёт сервер по умолчанию 127.0.0.1:8080
    r = subprocess.run([XRAY, "api", cmd, f"--server={API}", *args], capture_output=True, text=True, timeout=15)
    if r.returncode != 0:
        raise RuntimeError((r.stdout + r.stderr).strip()[-300:])
    return r.stdout


def main():
    r = subprocess.run(SSH, capture_output=True, text=True, timeout=20)
    if r.returncode != 0:
        sys.exit(f"fetch failed: {r.stderr.strip()[-200:]}")
    want = {u["email"]: u["uuid"] for u in json.loads(r.stdout or '{"users": []}')["users"]
            if u.get("email", "").startswith("u-")}

    cfg = json.load(open(CFG))
    ib = next(i for i in cfg["inbounds"] if i.get("tag") == TAG)
    clients = ib["settings"]["clients"]
    have = {c["email"]: c["id"] for c in clients if c.get("email", "").startswith("u-")}

    add = {e: u for e, u in want.items() if have.get(e) != u}
    remove = [e for e in have if e not in want or e in add]
    if not add and not remove:
        return

    live_ok = True
    try:
        # xray api возвращает 0 даже при ошибке — проверяем счётчик в выводе
        live = set(re.findall(r'"email":\s*"([^"]+)"', api("inbounduser", f"-tag={TAG}")))
        gone = [e for e in remove if e in live]
        if gone and f"Removed {len(gone)} user" not in api("rmu", f"-tag={TAG}", *gone):
            raise RuntimeError("rmu did not remove users")
        if add:
            new = [{"id": u, "email": e, "flow": "xtls-rprx-vision"} for e, u in add.items()]
            # adu разбирает вход как полноценный inbound, поэтому нужны port/listen (сам вход не создаётся)
            src = next(i for i in cfg["inbounds"] if i.get("tag") == TAG)
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
                json.dump({"inbounds": [{"tag": TAG, "protocol": "vless", "port": src["port"],
                                         "listen": src.get("listen", "0.0.0.0"),
                                         "settings": {"clients": new, "decryption": "none"}}]}, f)
            try:
                if f"Added {len(new)} user" not in api("adu", f.name):
                    raise RuntimeError("adu did not add users")
            finally:
                os.unlink(f.name)
    except Exception as e:
        live_ok = False
        print(f"api failed, will restart relay: {e}", file=sys.stderr)

    ib["settings"]["clients"] = [c for c in clients if c.get("email") not in remove] + \
        [{"id": u, "email": e, "flow": "xtls-rprx-vision"} for e, u in add.items()]
    tmp = CFG + ".tmp"
    with open(tmp, "w") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
    os.chmod(tmp, 0o640)
    os.replace(tmp, CFG)
    if not live_ok:
        subprocess.run(["systemctl", "restart", "vpn-relay"], check=False)
    print(f"synced: +{sorted(add)} -{sorted(set(remove) - set(add))}")


if __name__ == "__main__":
    main()
