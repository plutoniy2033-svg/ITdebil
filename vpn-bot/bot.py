#!/usr/bin/env python3
import html
import json
import os
import re
import subprocess
import time
from datetime import datetime, timedelta
from urllib.parse import quote, unquote, urlencode
from uuid import uuid4

import psutil
from telegram import (
    BotCommand,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    Update,
)
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

BOT_TOKEN = os.environ["BOT_TOKEN"]
# Через запятую: ALLOWED_USER_IDS=111,222. Старое ALLOWED_USER_ID тоже понимаем.
ALLOWED_USER_IDS = {
    int(user_id.strip())
    for user_id in (
        os.environ.get("ALLOWED_USER_IDS") or os.environ.get("ALLOWED_USER_ID", "")
    ).split(",")
    if user_id.strip()
}
ALLOWED_CHAT_IDS = {
    int(chat_id.strip())
    for chat_id in os.environ.get("ALLOWED_CHAT_IDS", "").split(",")
    if chat_id.strip()
}
XRAY_SERVICE = os.environ.get("XRAY_SERVICE", "xray")
HYSTERIA_SERVICE = os.environ.get("HYSTERIA_SERVICE", "hysteria")
# Личные ключи (email/uuid/имя); dev-2 синхронизирует их в relay. Старый общий ключ vless-1 на dev-2 остаётся.
KEYS_DB = os.environ.get("KEYS_DB", "/opt/vpn-bot/keys.json")
# Промежуточный узел в РФ (dev-2): телефон → РФ → Германия. Обходит белые списки по IP.
RELAY_HOST = os.environ.get("RELAY_HOST", "").strip()
RELAY_PORT = os.environ.get("RELAY_PORT", "2053").strip()
RELAY_SNI = os.environ.get("RELAY_SNI", "vk.com").strip()
RELAY_PBK = os.environ.get("RELAY_PBK", "").strip()
RELAY_SID = os.environ.get("RELAY_SID", "").strip()


def is_authorized(update: Update) -> bool:
    user = update.effective_user
    chat = update.effective_chat
    if user is None or chat is None:
        return False
    if user.id not in ALLOWED_USER_IDS:
        return False
    if ALLOWED_CHAT_IDS and chat.id not in ALLOWED_CHAT_IDS:
        return False
    return True


def run_systemctl(*args: str) -> tuple[bool, str]:
    cmd = ["sudo", "systemctl", *args]
    result = subprocess.run(cmd, capture_output=True, text=True)
    output = (result.stdout or result.stderr or "").strip()
    return result.returncode == 0, output


def service_status(service: str) -> str:
    ok, output = run_systemctl("is-active", service)
    return output if output else ("active" if ok else "inactive")


def format_uptime() -> str:
    uptime = timedelta(seconds=int(time.time() - psutil.boot_time()))
    days = uptime.days
    hours, remainder = divmod(uptime.seconds, 3600)
    minutes, _ = divmod(remainder, 60)
    return f"{days}d {hours}h {minutes}m"


def collect_status() -> str:
    cpu_percent = psutil.cpu_percent(interval=1)
    memory = psutil.virtual_memory()
    disk = psutil.disk_usage("/")
    load1, load5, load15 = os.getloadavg()

    xray = service_status(XRAY_SERVICE)
    hysteria = service_status(HYSTERIA_SERVICE)

    return (
        "📊 <b>Статус сервера</b>\n\n"
        f"CPU: {cpu_percent:.1f}%\n"
        f"Load: {load1:.2f} / {load5:.2f} / {load15:.2f}\n"
        f"RAM: {memory.percent:.1f}% "
        f"({memory.used // (1024 ** 3)}G / {memory.total // (1024 ** 3)}G)\n"
        f"Disk: {disk.percent:.1f}% "
        f"({disk.used // (1024 ** 3)}G / {disk.total // (1024 ** 3)}G)\n"
        f"Uptime: {format_uptime()}\n\n"
        f"🔐 <b>VPN</b>\n"
        f"Xray ({XRAY_SERVICE}): <b>{xray}</b>\n"
        f"Hysteria ({HYSTERIA_SERVICE}): <b>{hysteria}</b>"
    )


def key_message(kind: str, link: str) -> str:
    # Имя ключа берём из подписи после «#» в ссылке.
    name = html.escape(unquote(link.rsplit("#", 1)[-1]).removeprefix("SASVPN "))
    return f"{kind} · <b>{name}</b>\n<code>{html.escape(link)}</code>"


def relay_link(uuid: str, label: str) -> str | None:
    """Ключ через узел в Москве (dev-2). Прямые ключи на Германию из РФ не работают и не выдаются."""
    if not (RELAY_HOST and RELAY_PBK):
        return None
    params = {
        "encryption": "none", "security": "reality", "type": "tcp", "sni": RELAY_SNI,
        "fp": "chrome", "pbk": RELAY_PBK, "sid": RELAY_SID, "flow": "xtls-rprx-vision",
    }
    query = urlencode(params, quote_via=quote, safe="")
    return f"vless://{uuid}@{RELAY_HOST}:{RELAY_PORT}?{query}#{quote('SASVPN ' + label)}"


# --- Личные ключи -------------------------------------------------------------------------
# Список хранится в KEYS_DB. dev-2 каждые 30 с забирает его (по SSH-ключу с принудительной
# командой «cat KEYS_DB») и добавляет/удаляет пользователей в relay без перезапуска.

def load_keys() -> list[dict]:
    try:
        with open(KEYS_DB, encoding="utf-8") as f:
            return json.load(f).get("users", [])
    except FileNotFoundError:
        return []


def save_keys(users: list[dict]) -> None:
    tmp = KEYS_DB + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"users": users}, f, ensure_ascii=False, indent=1)
    os.chmod(tmp, 0o600)
    os.replace(tmp, KEYS_DB)


def slugify(name: str) -> str:
    table = str.maketrans({
        "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh", "з": "z",
        "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r",
        "с": "s", "т": "t", "у": "u", "ф": "f", "х": "h", "ц": "c", "ч": "ch", "ш": "sh", "щ": "sch",
        "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
    })
    slug = re.sub(r"[^a-z0-9_-]+", "-", name.lower().translate(table)).strip("-")
    return slug[:24] or "key"


def get_or_create_key(email: str, name: str, owner: int) -> tuple[dict, bool]:
    users = load_keys()
    for u in users:
        if u["email"] == email:
            return u, False
    user = {"email": email, "uuid": str(uuid4()), "name": name, "owner": owner,
            "created": datetime.now().strftime("%Y-%m-%d %H:%M")}
    users.append(user)
    save_keys(users)
    return user, True


def personal_email(tg_id: int) -> str:
    return f"u-tg{tg_id}"


def key_text(user: dict, new: bool) -> str:
    link = relay_link(user["uuid"], user["name"])
    if not link:
        return "❌ Узел в России не настроен: задайте RELAY_* в .env"
    note = "\n\n⏳ Новый ключ заработает в течение минуты." if new else ""
    return key_message("🇷🇺 SASVPN", link) + note


BTN_STATUS = "📊 Статус"
BTN_KEYS = "🔑 Ключи"
BTN_REBOOT = "🔄 Перезапуск"

MAIN_KEYBOARD = ReplyKeyboardMarkup(
    [[KeyboardButton(BTN_STATUS), KeyboardButton(BTN_KEYS)], [KeyboardButton(BTN_REBOOT)]],
    resize_keyboard=True,
    is_persistent=True,
)

REBOOT_CONFIRM = InlineKeyboardMarkup(
    [[
        InlineKeyboardButton("✅ Да, перезапустить", callback_data="reboot:yes"),
        InlineKeyboardButton("✖️ Отмена", callback_data="reboot:no"),
    ]]
)


async def unauthorized(update: Update) -> None:
    user = update.effective_user
    user_id = user.id if user else "?"
    print(f"unauthorized: user_id={user_id} chat_id={update.effective_chat.id}", flush=True)
    if update.callback_query:
        await update.callback_query.answer("⛔ Доступ запрещён", show_alert=True)
    elif update.message:
        await update.message.reply_text(
            f"⛔ Доступ запрещён.\nВаш Telegram ID: <code>{user_id}</code>",
            parse_mode="HTML",
        )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_authorized(update):
        await unauthorized(update)
        return
    # Переход по кнопке из группы: t.me/<бот>?start=key (свой ключ) или start=k_<email> (ключ друга).
    arg = context.args[0] if context.args else ""
    if arg == "key":
        await keys(update, context)
        return
    if arg.startswith("k_"):
        user = next((u for u in load_keys() if u["email"] == arg[2:]), None)
        if user:
            await send_key(update, context, key_text(user, False))
            return
    await update.message.reply_text(
        "🤖 <b>VPN Monitor</b>\n\n"
        f"{BTN_STATUS} — нагрузка и состояние VPN\n"
        f"{BTN_KEYS} — ваш личный ключ\n"
        "/newkey Имя — ключ для друга, /listkeys — все ключи, /revoke — отключить\n"
        f"{BTN_REBOOT} — перезапуск Xray и Hysteria",
        parse_mode="HTML",
        reply_markup=MAIN_KEYBOARD,
    )


async def keys(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_authorized(update):
        await unauthorized(update)
        return
    tg = update.effective_user
    name = tg.first_name or tg.username or str(tg.id)
    user, new = get_or_create_key(personal_email(tg.id), name, tg.id)
    await send_key(update, context, key_text(user, new))


async def send_key(update: Update, context: ContextTypes.DEFAULT_TYPE, text: str,
                   email: str | None = None) -> None:
    """Ключ — личная вещь: в группе отправляем его в личку, а не всем участникам."""
    text += "\n\nНажмите на ключ, чтобы скопировать, и вставьте в Happ / v2RayTun / Hiddify."
    if update.effective_chat.type == "private":
        await update.message.reply_text(text, parse_mode="HTML", reply_markup=MAIN_KEYBOARD)
        return
    try:
        await context.bot.send_message(update.effective_user.id, text, parse_mode="HTML")
        await update.message.reply_text("🔑 Отправил ключ вам в личные сообщения.")
    except Exception as e:
        # Обычно «Forbidden: bot can't initiate conversation» — человек ещё не открывал личку с ботом.
        print(f"send_key dm failed: user_id={update.effective_user.id}: {e}", flush=True)
        payload = f"k_{email}" if email else "key"
        url = f"https://t.me/{context.bot.username}?start={payload}"
        await update.message.reply_text(
            "🔑 Telegram не даёт боту написать первым. Нажмите кнопку — откроется личный чат, "
            "нажмите «Запустить», и ключ придёт сразу.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔑 Получить ключ в личке", url=url)]]),
        )


async def newkey(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/newkey Имя — отдельный ключ для друга (у кого нет доступа к боту)."""
    if not is_authorized(update):
        await unauthorized(update)
        return
    name = " ".join(context.args).strip()[:40]
    if not name:
        await update.message.reply_text("Использование: /newkey Имя\nНапример: /newkey Маша телефон")
        return
    email = f"u-{slugify(name)}"
    existing = {u["email"] for u in load_keys()}
    base, n = email, 2
    while email in existing:
        email, n = f"{base}-{n}", n + 1
    user, new = get_or_create_key(email, name, update.effective_user.id)
    await send_key(update, context, key_text(user, new), email=user["email"])


async def listkeys(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_authorized(update):
        await unauthorized(update)
        return
    users = load_keys()
    if not users:
        await update.message.reply_text("Ключей пока нет. Нажмите «🔑 Ключи» или /newkey Имя.")
        return
    lines = [f"• <b>{html.escape(u['name'])}</b> — <code>{u['email']}</code>, {u['created']}" for u in users]
    await update.message.reply_text(
        f"🔑 Личных ключей: {len(users)}\n\n" + "\n".join(lines)
        + "\n\nОтключить: /revoke код (например /revoke u-masha)",
        parse_mode="HTML",
    )


async def revoke(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_authorized(update):
        await unauthorized(update)
        return
    if not context.args:
        await update.message.reply_text("Использование: /revoke код (список — /listkeys)")
        return
    email = context.args[0].strip()
    users = load_keys()
    left = [u for u in users if u["email"] != email]
    if len(left) == len(users):
        await update.message.reply_text("Такого ключа нет. Список — /listkeys")
        return
    save_keys(left)
    await update.message.reply_text(f"🗑 Ключ {email} отключится в течение минуты.")


async def status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_authorized(update):
        await unauthorized(update)
        return
    await update.message.reply_text(
        collect_status(), parse_mode="HTML", reply_markup=MAIN_KEYBOARD
    )


async def reboot(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_authorized(update):
        await unauthorized(update)
        return
    await update.message.reply_text(
        "Перезапустить Xray и Hysteria? Подключения на пару секунд оборвутся.",
        reply_markup=REBOOT_CONFIRM,
    )


async def reboot_answer(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not is_authorized(update):
        await unauthorized(update)
        return
    await query.answer()
    if query.data != "reboot:yes":
        await query.edit_message_text("Перезапуск отменён.")
        return

    await query.edit_message_text("🔄 Перезапускаю VPN...")
    errors = []
    for service in (XRAY_SERVICE, HYSTERIA_SERVICE):
        ok, output = run_systemctl("restart", service)
        if not ok:
            errors.append(f"{service}: {html.escape(output or 'ошибка')}")

    if errors:
        await query.edit_message_text(
            "❌ Ошибка перезапуска:\n" + "\n".join(errors), parse_mode="HTML"
        )
        return
    await query.edit_message_text(
        "✅ VPN перезапущен.\n\n" + collect_status(), parse_mode="HTML"
    )


async def post_init(app: Application) -> None:
    # Команды в меню «/» на случай, если клавиатура скрыта.
    await app.bot.set_my_commands([
        BotCommand("start", "показать кнопки"),
        BotCommand("status", "состояние сервера и VPN"),
        BotCommand("keys", "мой личный ключ"),
        BotCommand("newkey", "ключ для друга: /newkey Имя"),
        BotCommand("listkeys", "все личные ключи"),
        BotCommand("revoke", "отключить ключ"),
        BotCommand("reboot", "перезапуск VPN"),
    ])


def main() -> None:
    app = Application.builder().token(BOT_TOKEN).post_init(post_init).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("status", status))
    app.add_handler(CommandHandler("reboot", reboot))
    app.add_handler(CommandHandler("keys", keys))
    app.add_handler(CommandHandler("newkey", newkey))
    app.add_handler(CommandHandler("listkeys", listkeys))
    app.add_handler(CommandHandler("revoke", revoke))
    app.add_handler(MessageHandler(filters.Text([BTN_STATUS]), status))
    app.add_handler(MessageHandler(filters.Text([BTN_KEYS]), keys))
    app.add_handler(MessageHandler(filters.Text([BTN_REBOOT]), reboot))
    app.add_handler(CallbackQueryHandler(reboot_answer, pattern=r"^reboot:"))
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
