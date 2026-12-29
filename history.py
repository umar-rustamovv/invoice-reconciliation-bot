"""
Прошлые счета-фактуры. Telegram не отдаёт боту сообщения, которые были до его добавления в группу,
поэтому историю читаем из выгрузки Telegram Desktop (группа → ⋮ → «Экспорт истории чата», файлы, формат JSON).

    python history.py                    # все выгрузки ChatExport_* из «Загрузок»
    python history.py "папка" ["папка"]  # выгрузка или любая папка с PDF

Результат — Excel в папке «отчёты». В Telegram ничего не отправляется. Сошедшиеся закупки запоминаются
(data/matched.json), и бот потом не поставит вторую ✅ на ту же закупку.
"""
from __future__ import annotations

import html
import json
import re
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

from src import purchases, reply
from src.config import ROOT
from src.invoice import Invoice, InvoiceError, read_pdf
from src.odata_client import OData
from src.reply import check_invoice, not_a_purchase
from src.store import Store

DOWNLOADS = Path.home() / "Downloads" / "Telegram Desktop"
ORDER = "❌🟡❓⚠✅ℹ"                                  # сначала то, что требует внимания


@dataclass
class Item:
    path: Path
    group: str = ""
    sent: str = ""
    sender: str = ""


def collect(folder: Path) -> tuple[list[Item], int]:
    """PDF из папки; второе число — сколько файлов есть в переписке, но не скачано при выгрузке."""
    exports = sorted(folder.rglob("result.json"))
    if not exports:
        everything = "ChatExport" in str(folder)       # в обычной папке берём только похожее по имени
        return [Item(p, folder.name) for p in sorted(folder.rglob("*.pdf"))
                if everything or re.search(r"фактур|fa[ck]tura", p.name, re.I)], 0
    items, missing = [], 0
    for file in exports:
        chat = json.loads(file.read_text(encoding="utf-8"))
        for m in chat.get("messages", []):
            name = m.get("file") or ""
            if m.get("mime_type") != "application/pdf" and not name.lower().endswith(".pdf"):
                continue
            path = file.parent / name
            if path.is_file():
                items.append(Item(path, chat.get("name") or "", (m.get("date") or "").replace("T", " "), m.get("from") or ""))
            else:
                missing += 1
    return items, missing


def _read(path: Path) -> Invoice | str | None:
    try:
        return read_pdf(path.read_bytes())
    except InvoiceError as e:
        return f"⚠️ Не смог надёжно прочитать ({e}). Сверьте вручную."
    except Exception as e:  # noqa: BLE001 — один плохой файл не должен остановить всю историю
        return f"⚠️ Файл не прочитан: {type(e).__name__}"


def check_all(items: list[Item], od: OData) -> list[tuple[Item, Invoice | None, str]]:
    """[(файл, фактура, ответ)]; повторно присланные фактуры и не-фактуры пропускаются."""
    with ProcessPoolExecutor(4) as pool:
        read = list(pool.map(_read, [i.path for i in items], chunksize=4))
    out, seen = [], {}
    for item, inv in zip(items, read):
        if isinstance(inv, str):
            out.append((item, None, inv))
        elif inv is not None:
            seen.setdefault(inv.id, (item, inv))
    todo = sorted(seen.values(), key=lambda x: x[1].date)
    days = sorted({inv.date for _, inv in todo if not not_a_purchase(inv)})
    found = _fetch_all(od, days)
    rows = [(item, inv, check_invoice(inv, od, found.get(inv.date))) for item, inv in todo]
    # Первая из двух фактур на одну закупку сходится, только когда прочитана вторая.
    store = Store(reply.MATCHED_FILE)
    return out + [(item, inv, check_invoice(inv, od, found.get(inv.date)) if store.is_closed(inv) and not text.startswith("✅") else text)
                  for item, inv, text in rows]


def _fetch_all(od: OData, days: list[date]) -> dict[date, tuple]:
    """fetch() на каждую дату, но соседние даты — одним запросом: окна по ±45 дней почти целиком перекрываются."""
    periods: list[list[date]] = []
    for day in days:
        if periods and (day - periods[-1][0]).days <= 90:
            periods[-1].append(day)
        else:
            periods.append([day])
    with ThreadPoolExecutor(3) as pool:
        loaded = list(pool.map(lambda p: purchases.load(od, p[0] - reply.WINDOW, p[-1] + reply.WINDOW), periods))
        rates = dict(zip(days, pool.map(lambda d: purchases.usd_rate(od, d), days)))
    return {day: ([d for d in docs if abs(d.date - day) <= reply.WINDOW], rates[day])
            for period, docs in zip(periods, loaded) for day in period}


def save(rows: list[tuple[Item, Invoice | None, str]], target: Path) -> None:
    book = Workbook()
    ws = book.active
    ws.title = "Сверка"
    columns = {"Результат": 32, "Пояснение": 80, "№ фактуры": 18, "Дата": 12, "Поставщик": 34, "Покупатель": 30,
               "Сумма с НДС": 18, "Группа": 20, "Отправлено": 19, "Кто отправил": 22, "Файл": 44}
    ws.append(list(columns))
    for item, inv, text in sorted(rows, key=lambda r: (ORDER.find(r[2][0]), r[1].date if r[1] else datetime.min.date())):
        lines = html.unescape(re.sub(r"<[^>]+>", "", text)).split("\n")
        skipped = lines[0].startswith("ℹ")
        note = "\n".join(x for x in lines[1:] if not x.startswith((reply.HEAD, reply.LATER)))
        ws.append(["ℹ️ Не закупка" if skipped else lines[0], note, *([inv.number, inv.date, inv.supplier, inv.buyer, inv.total] if inv else [None] * 5),
                   item.group, item.sent, item.sender, item.path.name])
        for cell in ws[ws.max_row]:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
            if isinstance(cell.value, str):
                cell.data_type = "s"                   # текст из чужого файла не должен стать формулой
        ws.cell(ws.max_row, 4).number_format, ws.cell(ws.max_row, 7).number_format = "DD.MM.YYYY", "#,##0.00"
    for i, width in enumerate(columns.values(), 1):
        ws.column_dimensions[get_column_letter(i)].width = width
        ws.cell(1, i).font = Font(bold=True)
    ws.freeze_panes, ws.auto_filter.ref = "A2", ws.dimensions
    target.parent.mkdir(exist_ok=True)
    book.save(target)


def main() -> None:
    if sys.stdout is not None:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    folders = [Path(a) for a in sys.argv[1:]] or sorted(DOWNLOADS.glob("ChatExport_*"))
    if not folders:
        sys.exit(f"Нет выгрузок ChatExport_* в {DOWNLOADS}. Сделайте экспорт группы в Telegram Desktop (файлы, JSON).")
    items, missing = [], 0
    for folder in folders:
        if not folder.is_dir():
            sys.exit(f"Нет папки: {folder}")
        found, lost = collect(folder)
        items, missing = items + found, missing + lost
    print(f"PDF: {len(items)}. Читаю и сверяю с 1С…", flush=True)
    rows = check_all(items, OData())
    target = ROOT / "отчёты" / f"сверка_{datetime.now():%Y-%m-%d_%H%M%S}.xlsx"
    save(rows, target)
    by_group = defaultdict(Counter)
    for item, inv, text in rows:
        by_group[item.group]["продажи" if text.startswith("ℹ") and "исходящая" in text else text.split("\n")[0][:1]] += 1
    for group, counts in by_group.items():
        print(f"«{group}»: " + ", ".join(f"{k} {v}" for k, v in counts.most_common()))
    print(f"Разных счетов-фактур: {len(rows)}. Отчёт: {target}")
    if missing:
        print(f"⚠ Не скачано при выгрузке: {missing} PDF. Повторите экспорт с галочкой «Файлы» и большим лимитом размера.")


if __name__ == "__main__":
    main()
