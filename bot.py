"""
Бот сверки счетов-фактур. В группу приходит PDF из Didox, на него отвечают и отмечают бота @именем,
бот находит закупку в 1С и пишет: ✅ сходится, 🟡 проверьте, ❌ не сходится, ❓ в 1С нет.
Без отметки бот файл читает и запоминает (одна закупка бывает на несколько фактур), но не отвечает.

  /check — ответом на файл: то же, что отметка
  /id    — id этого чата, его надо вписать в CHAT_IDS

Тихий режим (SILENT=1 в .env, он же по умолчанию): в группах бот читает и сверяет, но не пишет ничего,
ответы только в logs/bot.log. Включить ответы: SILENT=0, перезапуск не нужен.

    python bot.py
"""
from __future__ import annotations

import html
import logging
import re
import sys
import time
from logging.handlers import RotatingFileHandler

import requests

from src.config import ROOT, env, ids
from src.invoice import InvoiceError, read_pdf
from src.odata_client import OData, ODataError
from src.reply import check_invoice

TOKEN = env("TELEGRAM_BOT_TOKEN")
API = "https://api.telegram.org"
log = logging.getLogger("bot")

SEEN: set[str] = set()              # чужие чаты, о которых уже написали в лог
NAME = ""                           # @имя бота, узнаём при запуске
HELP = "Men fakturalarni 1C dagi xaridlar bilan solishtiraman. Didox'dan olingan PDF faylga javob yozib, meni belgilang, natijasini yozaman."
SCAN = "⚠️ Faylda faktura topilmadi. Didox'dan yuklab olingan PDF kerak: skan va rasmlarni o'qiy olmayman."


def silent() -> bool:
    return env("SILENT", default="1") != "0"


def clean(error) -> str:
    """Адрес запроса содержит токен — в лог его не пишем."""
    return f"{type(error).__name__}: {error}".replace(TOKEN or "\0", "<token>")


def api(method: str, http_timeout: float = 30, **params):
    """Ответ Telegram или None (ошибка уже в логе)."""
    # Единственный выход к Telegram, поэтому запрет здесь: в тихом режиме в группу (id < 0) не уходит ничего.
    if "chat_id" in params and int(params["chat_id"]) < 0 and silent():
        if method == "sendMessage":
            log.info("ТИХО, в группу %s не отправлено:\n%s", params["chat_id"], html.unescape(re.sub(r"<[^>]+>", "", params["text"])))
        return None
    for _ in range(3):
        try:
            data = requests.post(f"{API}/bot{TOKEN}/{method}", json=params, timeout=http_timeout).json()
        except (requests.RequestException, ValueError) as e:
            log.warning("Telegram %s: %s", method, clean(e))
            time.sleep(3)
            continue
        if data.get("ok"):
            return data["result"]
        log.warning("Telegram %s: %s %s", method, data.get("error_code"), data.get("description"))
        if method == "getUpdates" and data.get("error_code") == 401:      # на сервере задача поднимет бота уже с новым токеном
            log.error("Токен больше не действует. Впишите новый в .env")
            sys.exit(1)
        if method == "getUpdates" and data.get("error_code") == 409 and env("MAIN") != "1":
            sys.exit("Бот уже запущен в другом месте (сервер). Токен один, поэтому эта копия выключается.")
        wait = data.get("parameters", {}).get("retry_after")
        if not wait:
            return None
        time.sleep(wait + 1)
    return None


def answer(msg: dict, text: str) -> None:
    api("sendMessage", chat_id=msg["chat"]["id"], text=text[:4000], parse_mode="HTML",
        reply_parameters={"message_id": msg["message_id"], "allow_sending_without_reply": True})


def download(file_id: str) -> bytes | None:
    info = api("getFile", file_id=file_id)
    if not info:
        return None
    try:
        resp = requests.get(f"{API}/file/bot{TOKEN}/{info['file_path']}", timeout=60)
        resp.raise_for_status()
        return resp.content
    except requests.RequestException as e:
        log.warning("файл: %s", clean(e))
        return None


def handle(msg: dict) -> None:
    chat = str(msg["chat"]["id"])
    words = (msg.get("text") or "").split()
    command = words[0].split("@")[0].lower() if words and words[0].startswith("/") else ""
    if command == "/id" or (command == "/start" and msg["chat"]["type"] == "private"):
        return answer(msg, f"Bu chatning id raqami: <code>{chat}</code>")
    if chat not in ids("CHAT_IDS"):         # чужим чатам данные 1С не показываем
        if chat not in SEEN:                 # id нужен, чтобы вписать группу в CHAT_IDS
            SEEN.add(chat)
            log.info("чат не из CHAT_IDS: %s «%s»", chat, msg["chat"].get("title", ""))
        return None
    text = msg.get("text") or msg.get("caption") or ""
    mentioned = bool(NAME) and re.search(rf"@{re.escape(NAME)}\b", text, re.I) is not None
    if mentioned:
        log.info("отметили в %s «%s», %s: %s", chat, msg["chat"].get("title", ""),
                 (msg.get("from") or {}).get("first_name", ""), text[:500])
    asked = command == "/check" or (mentioned and not command)
    if asked:
        msg = msg.get("reply_to_message") or msg
    file = msg.get("document") or {}
    name = file.get("file_name") or ""
    if not (name.lower().endswith(".pdf") or file.get("mime_type") == "application/pdf"):
        return answer(msg, HELP) if asked else None

    if asked:
        api("sendChatAction", chat_id=msg["chat"]["id"], action="typing")
    text = check_file(file["file_id"], name)
    if asked:
        return answer(msg, text or SCAN)
    log.info("%s: %s, без отметки, не отвечаю%s", chat, name, "" if text else " (не счёт-фактура)")
    return None


def check_file(file_id: str, name: str) -> str:
    """Текст ответа; пусто — в PDF не нашлось счёта-фактуры."""
    data = download(file_id)
    if data is None:
        return "⚠️ Faylni Telegram'dan yuklab ololmadim. Shu faylga javob yozib, meni yana belgilang."
    try:
        inv = read_pdf(data)
        if inv is None:
            return ""
        text = check_invoice(inv, OData())
        log.info("%s | %s", inv.id, text.split("\n")[0])
    except InvoiceError as e:
        log.warning("%s: %s", name, e)
        text = f"⚠️ Fakturani aniq o'qiy olmadim ({e}). Qo'lda tekshiring."
    except ODataError as e:
        log.error("%s", e)
        text = "⚠️ 1C hozir javob bermayapti. Meni keyinroq yana belgilang."
    except Exception as e:  # noqa: BLE001 — на отметку нельзя отвечать молчанием
        log.exception("%s: %s", name, clean(e))
        text = "⚠️ Menda xatolik yuz berdi, fakturani tekshira olmadim. Qo'lda tekshiring."
    return text


def main() -> None:
    global NAME
    (ROOT / "logs").mkdir(exist_ok=True)
    handlers = [RotatingFileHandler(ROOT / "logs" / "bot.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8")]
    if sys.stdout is not None:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        handlers.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=handlers)
    if not TOKEN:
        sys.exit("Впишите TELEGRAM_BOT_TOKEN в .env (создать бота: @BotFather)")
    me = api("getMe")
    if not me:
        sys.exit("Telegram не принял токен или нет связи, подробности выше")
    NAME = me["username"]
    log.info("Бот @%s запущен, чаты: %s", me["username"], ", ".join(ids("CHAT_IDS")) or "не заданы, напишите /id в группе")
    log.info("Тихий режим: %s", "ВКЛЮЧЁН, в группы бот не пишет" if silent() else "выключен, бот отвечает в группах")
    if not me.get("can_read_all_group_messages"):
        log.warning("Режим приватности включён: файлы в группе бот увидит, только если он администратор "
                    "или в @BotFather сделано /setprivacy → Disable")
    offset = 0
    while True:
        updates = api("getUpdates", http_timeout=70, timeout=50, offset=offset,
                      allowed_updates=["message", "my_chat_member"])
        if updates is None:                  # ошибка (например, тот же токен занят другим ботом) — не долбим
            time.sleep(10)
        for update in updates or []:
            offset = update["update_id"] + 1
            try:
                if "message" in update:
                    handle(update["message"])
                elif "my_chat_member" in update:
                    m = update["my_chat_member"]
                    log.info("бот в чате %s «%s»: %s", m["chat"]["id"], m["chat"].get("title", ""), m["new_chat_member"]["status"])
            except Exception as e:  # noqa: BLE001 — одно плохое сообщение не должно остановить бота
                log.exception("сообщение не обработано: %s", clean(e))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
