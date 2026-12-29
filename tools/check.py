"""Проверка перед запуском на сервере (вызывает install.ps1): Telegram, группы, 1С.
Если 1С не приняла логин, спрашивает его и записывает в .env. Пароль на экране не виден. В группы ничего не пишет."""
from __future__ import annotations

import getpass
import sys
from datetime import date, timedelta
from pathlib import Path

import pymupdf
import requests
from dotenv import set_key

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from bot import API, TOKEN, clean, silent  # noqa: E402
from src import purchases  # noqa: E402
from src.config import ROOT, env, ids  # noqa: E402
from src.odata_client import OData, ODataError  # noqa: E402


def telegram(method: str, **params) -> dict:
    try:
        data = requests.post(f"{API}/bot{TOKEN}/{method}", json=params, timeout=20).json()
    except (requests.RequestException, ValueError) as e:
        sys.exit(f"Нет связи с Telegram: {clean(e)}")
    return data.get("result") or {"error": data.get("description")}


def pdf() -> bool:
    """Другая версия библиотеки может читать таблицы иначе, и бот тогда не прочтёт ни одной фактуры."""
    page = pymupdf.open().new_page()
    for x in range(3):
        for y in range(3):
            page.draw_rect(pymupdf.Rect(50 + 60 * x, 50 + 30 * y, 110 + 60 * x, 80 + 30 * y))
            page.insert_text((55 + 60 * x, 70 + 30 * y), f"{x}{y}")
    found = page.find_tables()
    return bool(found) and [t.extract() for t in found.tables] == [[[f"{x}{y}" for x in range(3)] for y in range(3)]]


def onec() -> str:
    """Тот же путь, что у бота: документы, поставщики, товары, курс."""
    od, today = OData(), date.today()
    found = purchases.load(od, today - timedelta(days=30), today)
    purchases.fill_names(od, found[:3])
    purchases.usd_rate(od, today)
    return f"закупок за 30 дней: {len(found)}"


def ask_login() -> None:
    for key, value in (("ONEC_ODATA_USER", input("Логин 1С: ").strip()),
                       ("ONEC_ODATA_PASSWORD", getpass.getpass("Пароль 1С (при вводе не виден): ").strip())):
        set_key(ROOT / ".env", key, value, encoding="utf-8")
        if env(key) != value:
            sys.exit(f"{key} не записался как надо, впишите его в .env вручную")


def main() -> None:
    if not pdf():
        sys.exit(f"Библиотека pymupdf {pymupdf.__version__} не читает таблицы, нужна версия из requirements.txt")
    print(f"   PDF: читаются, pymupdf {pymupdf.__version__}")
    me = telegram("getMe")
    if "username" not in me:
        sys.exit(f"Telegram не принял токен: {me['error']}")
    print(f"   Telegram: @{me['username']}, ответы в группах {'ВЫКЛЮЧЕНЫ (SILENT=1)' if silent() else 'включены'}")
    for chat in sorted(ids("CHAT_IDS")):
        info = telegram("getChat", chat_id=chat)
        print(f"   группа {chat}: {info.get('title') or 'НЕТ ДОСТУПА, ' + str(info.get('error'))}")
    for attempt in range(4):
        try:
            print("   1С:", onec())
            return
        except ODataError as e:
            print("   1С:", e)
            if attempt == 3 or not ("401" in str(e) or "Нет логина" in str(e)):
                sys.exit(1)
            ask_login()


if __name__ == "__main__":
    main()
