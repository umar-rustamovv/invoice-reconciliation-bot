"""Чтение счёта-фактуры из PDF (Didox: русский, узбекский кириллицей и латиницей).

PDF текстовый, поэтому цифры берутся точно, без распознавания. Прочитанное проверяется само на себя:
сумма строк должна дать «Итого», иначе InvoiceError — лучше не ответить, чем поставить неверную галочку.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import date

os.environ.setdefault("PYMUPDF_SUGGEST_LAYOUT_ANALYZER", "0")
import pymupdf  # noqa: E402

from src.purchases import Line  # noqa: E402


class InvoiceError(RuntimeError):
    """Это счёт-фактура, но прочитать её надёжно не получилось."""


@dataclass
class Invoice:
    number: str
    date: date
    supplier: str
    supplier_inn: str
    buyer: str
    buyer_inn: str
    lines: list[Line]
    total: float                      # всего с НДС

    @property
    def id(self) -> str:
        return f"{self.supplier_inn}|{self.number}|{self.date:%Y-%m-%d}"


TITLE = re.compile(r"сч[её]т\s*-?\s*фактура|[ҳх]исобвара[қк]\s*-?\s*фактура|hisobvara[qk]\s*-?\s*faktura", re.I)
MONTHS = ("январ", "феврал", "март", "апрел", "ма", "июн", "июл", "август", "сентябр", "октябр", "ноябр", "декабр")
SPACE = r"[\s\u00a0\u202f]"


def num(text: str | None) -> float | None:
    """«- 71 002 125,00», «500 000.00», «2.000000» → число; пусто → None."""
    s = re.sub(rf"{SPACE}|'", "", text or "").replace("−", "-").replace("–", "-")
    m = re.fullmatch(r"(-?)(\d[\d.,]*)%?", s)
    if not m:
        return None
    digits = m[2]
    cut = max(digits.rfind("."), digits.rfind(","))
    if cut >= 0 and digits.count(digits[cut]) == 1:
        digits = re.sub(r"[.,]", "", digits[:cut]) + "." + digits[cut + 1:]
    else:
        digits = re.sub(r"[.,]", "", digits)
    return float(m[1] + digits)


def _number_date(text: str) -> tuple[str, date]:
    m = re.search(r"фактура\s*№\s*([^\n]+?)\s+от\s+[«\"]?(\d{1,2})[»\"]?\s+([а-я]+)\s+(\d{4})", text, re.I)
    if m:
        month = next((i for i, w in enumerate(MONTHS, 1) if m[3].lower().startswith(w)), None)
        if month:
            return m[1].strip(), date(int(m[4]), month, int(m[2]))
    m = (re.search(r"фактура\s*№\s*([^\n]+?)\s+от\s+(\d{1,2})\.(\d{1,2})\.(\d{4})", text, re.I)
         or re.search(r"(?P<d>\d{1,2})\.(?P<m>\d{1,2})\.(?P<y>\d{4})\s+(?:даги|dagi)\s+(?P<n>[^\n]+?)\s*-\s*(?:сонли|sonli)"
                      r"\s+[^\n]*?(?:фактура|faktura)", text, re.I))
    if not m:
        raise InvoiceError("raqami va sanasi topilmadi")
    g = m.groupdict()
    if g:
        return g["n"].strip(), date(int(g["y"]), int(g["m"]), int(g["d"]))
    return m[1].strip(), date(int(m[4]), int(m[3]), int(m[2]))


def _party(text: str, labels: str, inn_labels: str) -> tuple[str, str]:
    name = re.search(rf"(?:^|\n)\s*(?:{labels})\s*:\s*([^\n]+)", text, re.I)
    inn = re.search(rf"(?:{inn_labels})[^:]{{0,40}}:\s*(\d{{9}}|\d{{14}})\b", text, re.I)
    return (name[1].strip() if name else ""), (inn[1] if inn else "")


COLUMNS = {"name": r"примечание|наименование|ма[ҳх]сулот|mahsulot", "qty": r"колич|ми[қк]дор|mi[qk]dor",
           "price": r"^\W*(цена|нар[ҳх]|narx)", "total": r"с\s+уч[её]том|ҳисобга|hisobga"}
DEFAULT_11 = {"name": 1, "qty": 4, "price": 5, "total": 9}


def _columns(header: list[list[str]]) -> dict[str, int] | None:
    width = len(header[0]) if header else 0
    titles = [" ".join(r[i] for r in header if r[i]) for i in range(width)]
    found = {k: next((i for i, t in enumerate(titles) if re.search(rx, t, re.I)), None) for k, rx in COLUMNS.items()}
    return found if None not in found.values() else None


def read_rows(tables: list[list[list[str | None]]]) -> list[Line]:
    """Строки товаров со всех страниц. tables — таблицы по порядку: строки → ячейки."""
    lines, cols, width = [], None, 0
    for table in tables:
        rows = [[re.sub(r"\s+", " ", c or "").strip() for c in r] for r in table]
        first = next((i for i, r in enumerate(rows) if _is_item(r)), None)
        if first is None:
            continue
        cols = _columns(rows[:first]) or (cols if width == len(rows[first]) else None) \
            or (DEFAULT_11 if len(rows[first]) == 11 else None)
        if not cols:
            raise InvoiceError("tovarlar jadvali notanish")
        width = len(rows[first])
        for r in rows:
            if _is_item(r):
                qty, total = num(r[cols["qty"]]), num(r[cols["total"]])
                if qty is None or total is None:
                    raise InvoiceError(f"{r[0]}-qator: soni yoki summasi o'qilmadi")
                lines.append(Line(r[cols["name"]], qty, total))
            elif lines and r[cols["name"]] and not any(c for i, c in enumerate(r) if i not in (cols["name"], cols["name"] + 1)):
                lines[-1].name += " " + r[cols["name"]]      # название перенеслось на другую страницу
    return lines


def _is_item(row: list[str]) -> bool:
    """Строка товара: номер, потом название; строка с номерами колонок (1 2 3 …) — не товар."""
    return len(row) >= 8 and row[0].isdigit() and bool(row[1]) and not row[1].isdigit()


def _grand_total(tables, text: str) -> float | None:
    for table in reversed(tables):
        for r in reversed(table):
            if re.match(r"\s*(итого|жами|jami)\b", r[0] or "", re.I):
                values = [v for v in (num(c) for c in r[1:]) if v is not None]
                if values:
                    return values[-1]
    m = re.search(r"(?:^|\n)(?:Итого|Жами|Jami):?\n((?:[^\n]*\d[.,]\d\d\n|[x×]\n|-\s*\n)+)", text)
    values = [v for v in (num(c) for c in m[1].split("\n")) if v is not None] if m else []
    return values[-1] if values else None


def parse(text: str, tables: list) -> Invoice:
    number, day = _number_date(text)
    supplier, s_inn = _party(text, "Поставщик|Етказиб берувчи|Yetkazib beruvchi",
                             r"поставщика|Етказиб берувчининг|Yetkazib beruvchining")
    buyer, b_inn = _party(text, "Покупатель|Сотиб олувчи|Sotib oluvchi", r"покупателя|Сотиб олувчининг|Sotib oluvchining")
    if not s_inn or not b_inn:
        raise InvoiceError("yetkazib beruvchi yoki xaridor STIR raqami topilmadi")
    lines = read_rows(tables)
    if not lines:
        raise InvoiceError("tovar qatorlari topilmadi")
    total = _grand_total(tables, text)
    if total is None:
        raise InvoiceError("«Jami» topilmadi")
    if abs(sum(x.total for x in lines) - total) > 0.02 * len(lines) + 0.01:
        raise InvoiceError(f"qatorlar yig'indisi {sum(x.total for x in lines):,.2f}, «Jami» esa {total:,.2f}")
    return Invoice(number, day, supplier, s_inn, buyer, b_inn, lines, total)


def read_pdf(data: bytes) -> Invoice | None:
    """Invoice; None — это не счёт-фактура; InvoiceError — счёт-фактура, но не прочиталась."""
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception:  # noqa: BLE001 — битый или чужой файл
        return None
    with doc:
        if doc.needs_pass:
            return None
        text = "\n".join(p.get_text() for p in doc)
        if not TITLE.search(text):
            return None
        tables = [t.extract() for p in doc for t in p.find_tables().tables]
    return parse(text, tables)
