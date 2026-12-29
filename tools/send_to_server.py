"""Установка и обновление бота на сервере через Telegram, как в «Хафталик отчёте».

    python tools/send_to_server.py 123456789

Бот присылает в личный чат архив и команду PowerShell. Логина и пароля 1С в архиве нет, их спросит установщик.
Токен бота в архиве и в ссылке есть, поэтому чат только личный. .env, suppliers.txt и память бота,
которые уже есть на сервере, обновление не трогает.
"""
from __future__ import annotations

import html
import io
import sys
import zipfile
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from bot import API, TOKEN, clean  # noqa: E402
from src.config import ROOT, env  # noqa: E402

CODE = ("bot.py", "requirements.txt", "README.md", ".env.example", "src/*.py", "tools/check.py", "tools/install.ps1")
FIRST = ("suppliers.txt", "data/matched.json")          # только для первой установки
COMMAND = r"""& { $ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue';
[Net.ServicePointManager]::SecurityProtocol='Tls12'; $z="$env:TEMP\sklad_bot.zip";
$d="$env:USERPROFILE\Desktop\sklad_bot"; New-Item -ItemType Directory -Force $d | Out-Null; Set-Location $d;
Invoke-WebRequest 'ZIPURL' -OutFile $z -UseBasicParsing; Expand-Archive $z -DestinationPath . -Force; Remove-Item $z;
powershell -ExecutionPolicy Bypass -File tools\install.ps1 }""".replace("\n", " ")


def server_env() -> str:
    keep = {k: env(k) for k in ("TELEGRAM_BOT_TOKEN", "CHAT_IDS", "ONEC_ODATA_URL", "OUR_INNS", "SILENT")}
    return "".join(f"{k}={v}\n" for k, v in {**keep, "MAIN": "1"}.items() if v)


def build() -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for pattern in CODE:
            for path in sorted(ROOT.glob(pattern)):
                z.write(path, path.relative_to(ROOT).as_posix())
        for name in FIRST:
            if (ROOT / name).exists():
                z.write(ROOT / name, f"first/{name}")
        z.writestr("first/.env", server_env())
    return out.getvalue()


def call(method: str, files=None, **params):
    try:
        data = requests.post(f"{API}/bot{TOKEN}/{method}", data=params, files=files, timeout=60).json()
    except (requests.RequestException, ValueError) as e:
        sys.exit(f"Telegram {method}: {clean(e)}")
    if not data.get("ok"):
        sys.exit(f"Telegram {method}: {data.get('description')}")
    return data["result"]


def main() -> None:
    if len(sys.argv) != 2 or not sys.argv[1].isdigit():          # у групп id отрицательный: токен туда нельзя
        sys.exit("Укажите id личного чата: python tools/send_to_server.py 123456789")
    chat, data = sys.argv[1], build()
    doc = call("sendDocument", files={"document": ("sklad_bot.zip", data)}, chat_id=chat,
               caption="📦 Бот сверки счетов-фактур с 1С. Команда для сервера в следующем сообщении.")
    path = call("getFile", file_id=doc["document"]["file_id"])["file_path"]
    command = COMMAND.replace("ZIPURL", f"{API}/file/bot{TOKEN}/{path}")
    call("sendMessage", chat_id=chat, parse_mode="HTML",
         text="🖥 <b>Установка на сервер.</b> Откройте PowerShell <b>от администратора</b> и вставьте команду целиком. "
              "Она спросит логин и пароль 1С, в конце напишет <b>BOT OK</b>. Ссылка живёт около часа.\n"
              "Никому не пересылайте: внутри токен бота.\n\n" + f"<pre>{html.escape(command)}</pre>")
    print(f"Отправлено: архив {len(data) // 1024} КБ и команда")


if __name__ == "__main__":
    main()
