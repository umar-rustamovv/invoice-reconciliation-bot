"""Закупки из 1С: «Закупки → Документы закупки (все)».
Товары — «Приобретение товаров и услуг», услуги — «Приобретение услуг и прочих активов»."""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime

from src.odata_client import OData


@dataclass
class Line:
    name: str
    qty: float
    total: float                      # сумма строки с НДС
    key: str = ""                     # ссылка на номенклатуру 1С

    @property
    def price(self) -> float:         # цена за штуку с НДС
        return self.total / self.qty if self.qty else 0.0


@dataclass
class Purchase:
    key: str
    number: str
    date: date
    posted: bool
    supplier: str
    supplier_full: str
    supplier_inn: str
    currency: str
    total: float
    comment: str = ""
    service: bool = False             # «Приобретение услуг»: текст строк произвольный, количество бывает 0
    lines: list[Line] = field(default_factory=list)

    @property
    def comment_rate(self) -> float | None:
        """Курс, который пишут в комментарии: «12118 курс», «kurs 12273.32»."""
        n = r"(\d{2}\s?\d{3}(?:[.,]\d+)?)"
        m = re.search(rf"(?:курс|kurs)\D{{0,3}}{n}|{n}\s*(?:курс|kurs)", self.comment, re.I)
        return float(re.sub(r"\s", "", m[1] or m[2]).replace(",", ".")) if m else None


def _dt(d: date, end: bool = False) -> str:
    return f"datetime'{d:%Y-%m-%d}T{'23:59:59' if end else '00:00:00'}'"


GOODS, SERVICES = "Document_ПриобретениеТоваровУслуг", "Document_ПриобретениеУслугПрочихАктивов"
HEAD = "Ref_Key,Number,Date,Posted,DeletionMark,Контрагент_Key,Валюта_Key,СуммаДокумента,Комментарий"


def load(od: OData, start: date, end: date) -> list[Purchase]:
    """Закупки за период (и непроведённые, без помеченных на удаление).
    Названия товаров не заполнены: их тысячи, берём fill_names() только для подходящих документов."""
    period = f"Date ge {_dt(start)} and Date le {_dt(end, True)}"
    with ThreadPoolExecutor(3) as pool:
        goods = pool.submit(od.get, GOODS, orderby="Ref_Key", select=f"{HEAD},Товары", filter=period)
        services = pool.submit(od.get, SERVICES, orderby="Ref_Key", select=f"{HEAD},Расходы", filter=period)
        currencies = pool.submit(od.get, "Catalog_Валюты", select="Ref_Key,Description")
        docs = [(d, "Товары") for d in goods.result()] + [(d, "Расходы") for d in services.result()]
        currency = {c["Ref_Key"]: (c["Description"] or "").strip().upper() for c in currencies.result()}
    docs = [(d, t) for d, t in docs if not d["DeletionMark"]]
    partners = od.by_keys("Catalog_Контрагенты", [d["Контрагент_Key"] for d, _ in docs], "Description,НаименованиеПолное,ИНН")
    out = []
    for d, table in docs:
        p = partners.get(d["Контрагент_Key"], {})
        out.append(Purchase(
            key=d["Ref_Key"], number=d["Number"], date=datetime.fromisoformat(d["Date"]).date(), posted=d["Posted"],
            supplier=(p.get("Description") or "").strip(), supplier_full=(p.get("НаименованиеПолное") or "").strip(),
            supplier_inn=(p.get("ИНН") or "").strip(), currency=currency.get(d["Валюта_Key"], ""),
            total=float(d["СуммаДокумента"] or 0), comment=d["Комментарий"] or "", service=table == "Расходы",
            # СуммаСНДС = Сумма, когда НДС не выделен; если выделен сверху — уже с ним.
            lines=[Line((t.get("Содержание") or "").strip(), float(t["Количество"] or 0),
                        float(t["СуммаСНДС"] or t["Сумма"] or 0), t.get("Номенклатура_Key") or "")
                   for t in sorted(d[table], key=lambda t: int(t["LineNumber"]))]))
    return out


def fill_names(od: OData, docs: list[Purchase]) -> None:
    lines = [x for d in docs for x in d.lines if x.key and not x.name]
    names = od.by_keys("Catalog_Номенклатура", [x.key for x in lines], "Description")
    for x in lines:
        x.name = (names.get(x.key, {}).get("Description") or "").strip()


def usd_rate(od: OData, day: date) -> float | None:
    """Курс USD из 1С: последний на дату."""
    usd = [c["Ref_Key"] for c in od.get("Catalog_Валюты", select="Ref_Key,Description")
           if (c["Description"] or "").strip().upper() == "USD"]
    if not usd:
        return None
    rows = od.get("InformationRegister_КурсыВалют", top=1, orderby="Period desc",
                  filter=f"Валюта_Key eq guid'{usd[0]}' and Period le {_dt(day, True)}")
    return float(rows[0]["Курс"]) if rows else None
