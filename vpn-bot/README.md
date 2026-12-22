# VPN Monitor Bot — установка на Ubuntu VPS

Бот [@VPNsasoring_bot](https://t.me/VPNsasoring_bot): кнопки «📊 Статус», «🔑 Ключи» и «🔄 Перезапуск» (и те же команды `/status`, `/keys`, `/reboot`) для VLESS (Xray) и Hysteria.

## Перед установкой (Telegram)

1. Добавьте @VPNsasoring_bot в группу.
2. В [@BotFather](https://t.me/BotFather) → `/mybots` → VPNsasoring → **Group Privacy** → **Turn off**.

## Шаг 0. Проверить имена сервисов на VPS

```bash
systemctl list-units --type=service --state=running | grep -iE 'xray|hysteria|v2ray'
```

Если hysteria называется `hysteria-server` — поменяйте `HYSTERIA_SERVICE` в `.env`.

## Шаг 1. Скопировать файлы на сервер

С вашего ПК (PowerShell), из папки `ITdebil`:

```powershell
scp -r vpn-bot/* user@YOUR_VPS_IP:/opt/vpn-bot/
```

Или вручную через Termius: создайте `/opt/vpn-bot` и вставьте содержимое файлов.

## Шаг 2. Установка на VPS (Termius)

```bash
sudo apt update
sudo apt install -y python3 python3-pip python3-venv

sudo mkdir -p /opt/vpn-bot
sudo chown $USER:$USER /opt/vpn-bot
cd /opt/vpn-bot

python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
nano .env   # вставьте BOT_TOKEN, проверьте ID и имена сервисов
chmod 600 .env
```

Пример `.env`:

```
BOT_TOKEN=ваш_токен
ALLOWED_USER_IDS=812589199,965588433
ALLOWED_CHAT_IDS=812589199,965588433,-1003810414955
XRAY_SERVICE=xray
HYSTERIA_SERVICE=hysteria
```

## Шаг 3. Sudo для перезапуска VPN

```bash
# Замените YOUR_LINUX_USER на результат команды whoami
sudo sed "s/YOUR_LINUX_USER/$(whoami)/" sudoers.vpn-bot | sudo tee /etc/sudoers.d/vpn-bot
sudo chmod 440 /etc/sudoers.d/vpn-bot
```

## Шаг 4. Systemd-сервис

```bash
sudo sed "s/YOUR_LINUX_USER/$(whoami)/" vpn-bot.service | sudo tee /etc/systemd/system/vpn-bot.service
sudo systemctl daemon-reload
sudo systemctl enable vpn-bot
sudo systemctl start vpn-bot
sudo systemctl status vpn-bot --no-pager
```

## Шаг 5. Проверка

В Telegram (личка или группа): `/start` — появятся кнопки. Перезапуск спрашивает подтверждение.

Логи при ошибках:

```bash
journalctl -u vpn-bot -f
```

## Файлы

| Файл | Назначение |
|------|------------|
| `bot.py` | Код бота |
| `.env.example` | Шаблон настроек (токен не коммитить) |
| `requirements.txt` | Python-зависимости |
| `vpn-bot.service` | Unit systemd |
| `sudoers.vpn-bot` | Права на systemctl для VPN |

## VLESS REALITY (для мобильного интернета)

На мобильных сетях МТС и T2 ТСПУ режет TLS-соединения к зарубежным IP, если SNI нет в белом списке.
Поэтому в Xray есть второй вход `vless-reality`: порт **8443**, XTLS-Vision, **Self SNI** — маскировка под собственный сайт `sasvpn.2.26.71.148.sslip.io` (nginx на `127.0.0.1:8001` с настоящим сертификатом), так что имя сайта и IP сервера совпадают.

- У каждого пользователя один и тот же UUID и в старом WS-входе, и в REALITY-входе.
- Новому пользователю добавьте `{"id": "<uuid>", "flow": "xtls-rprx-vision", "email": "<имя>-reality"}`
  в `clients` входа `vless-reality` в `/usr/local/etc/xray/config.json`, затем `systemctl restart xray`.
- Кнопка «🔑 Ключи» показывает REALITY-ссылки первыми. Публичный ключ бот вычисляет из приватного ключа (`xray x25519 -i`).

## Доступ к боту

- `ALLOWED_USER_IDS` — Telegram ID тех, кому можно пользоваться ботом (через запятую).
- `ALLOWED_CHAT_IDS` — чаты, где бот отвечает: личные чаты этих людей и группа.
- Чтобы узнать ID нового человека, попросите его нажать любую кнопку: бот ответит «Доступ запрещён» и покажет ID
  (он же есть в `journalctl -u vpn-bot | grep unauthorized`). Добавьте ID в `.env` и выполните `systemctl restart vpn-bot`.

## Промежуточный узел в России (dev-2)

На мобильном интернете МТС/T2 действует белый список по IP: прямые подключения к серверу в Германии обрываются
после первого пакета при любом протоколе. Поэтому трафик идёт через VM dev-2 в Москве:
телефон → `92.118.11.108:2053` (NAT) → dev-2 `10.15.20.12:2053` (VLESS REALITY, SNI `vk.com`) → Германия `2.26.71.148:8443` → интернет.

- На dev-2: сервис `vpn-relay`, папка `/opt/vpn-relay`, правило UFW для `2053/tcp`. Пометки «не трогать» оставлены
  в `/opt/vpn-relay/README.md`, в motd и в `~/.claude/CLAUDE.md`.
- В Германии relay подключается как клиент `relay-dev2` входа `vless-reality`.
- Бот показывает ключ «🇷🇺 Через Россию», если в `.env` заданы `RELAY_HOST`, `RELAY_PORT`, `RELAY_SNI`, `RELAY_PBK`, `RELAY_SID`
  (UUID берётся из `KEYS_CLIENT_ID`; этот же UUID должен быть в `clients` relay на dev-2).

## Смена IP сервера (как это делалось 15.11.2026: 2.26.109.0 → 2.26.71.148)

1. Сертификат на новый домен: `acme.sh --issue -d sasvpn.<IP>.sslip.io --standalone --server zerossl --keylength ec-256`,
   затем `--install-cert` с той же reloadcmd (копирует ключ в Xray/Hysteria и перезапускает xray, hysteria-server, hysteria-obfs, nginx).
2. Self SNI: в `/etc/nginx/sites-available/selfsni` поменять `server_name`, в Xray — `serverNames` входа `vless-reality`.
3. В `/opt/vpn-bot/.env` — `VPN_HOST` и `VPN_IP`, затем `systemctl restart vpn-bot`.
4. На dev-2 в `/opt/vpn-relay/config.json` — `address` и `serverName` выхода `to-germany`, затем `systemctl restart vpn-relay`.

## Логи и диагностика (установлено 22.12.2026, `diag/`)

Ставится `bash /opt/vpn-bot/diag/install.sh` (бэкап конфига Xray: `config.json.bak-<дата>-logging`).

- Xray пишет `/var/log/xray/access.log` (каждое подключение с `email` пользователя) и `error.log`; ротация 7 дней (`/etc/logrotate.d/xray`).
  Клиентам WS-входа без имени выданы email `vless-N` — как в названиях ключей бота.
- Статистика трафика по пользователям: `xray api statsquery --server=127.0.0.1:10085`.
- journald: максимум 1.5 ГБ, 30 дней (`/etc/systemd/journald.conf.d/vpn.conf`).
- `vpn-diag [часы]` — сводка: сервисы, порты, подключения по пользователям, таймауты Hysteria по IP, куда не достучались.
- `vpn-diag bundle` — архив за 24 ч в `/var/log/vpn-diag/` (скачать: `scp root@2.26.71.148:/var/log/vpn-diag/<файл> .`).
- Таймер `vpn-diag.timer` каждый час кладёт отчёт в `/var/log/vpn-diag/hourly/` (хранится 14 дней).
- Пользователи, идущие через dev-2, видны в Германии одним клиентом `relay-dev2`; разбирать их по отдельности — по логам на dev-2.

## VPN только для России (с 22.12.2026)

- Бот выдаёт **один ключ** — «🇷🇺 SASVPN (Россия)» через dev-2. Прямые ключи на Германию (Hysteria, REALITY, WS) из бота убраны:
  IP сервера заблокирован из РФ, по логам такие сессии обрывались через ~30 с без трафика.
- Входы на сервере в Германии **не отключены**: через REALITY (8443) к Германии подключается сам relay (`relay-dev2`),
  Hysteria используют внутренние сервисы (`egress-telegram` с app-prod).
- На dev-2 российские адреса (.ru/.su/.рф, geosite:category-ru, geoip:ru) идут **напрямую из Москвы** (outbound `direct-ru`),
  остальное — в Германию. Скрипт: `diag/relay-ru-direct.sh`, бэкап на dev-2: `/opt/vpn-relay/config.json.bak-20261222-063517-rudirect`.
- fail2ban на сервере в Германии: jail `sshd`, 5 попыток за 10 мин → бан от 1 ч до недели (`/etc/fail2ban/jail.d/sshd.local`).

## Личные ключи (с 22.12.2026)

- «🔑 Ключи» — бот спрашивает имя и присылает ключ прямо в чат (не в личку: у кого VPN сломан, тот и в Telegram не зайдёт — ключ пересылают другим способом). То же имя — тот же ключ.
- `/newkey Имя` — то же без вопроса (`u-<имя>`), `/listkeys` — список, `/revoke u-…` — отключить.
- Ключи хранятся в `/opt/vpn-bot/keys.json` (Германия). На dev-2 `relay-sync-users.timer` каждые 30 с забирает файл
  по SSH через Tailscale (ключ в `/root/.ssh/authorized_keys` ограничен: только с 100.65.82.73 и только `cat keys.json`)
  и через API Xray (127.0.0.1:10086) добавляет/удаляет клиентов во входе `in-reality` без перезапуска relay.
  Скрипты: `diag/relay-setup-sync.sh` (установка), `diag/relay-sync-users.py` (синхронизация).
- В логах relay (`sudo journalctl -u vpn-relay`) теперь видно email каждого пользователя.
- Старый общий ключ `vless-1` пока работает; когда все перейдут на личные — удалить его из `clients` relay на dev-2.
