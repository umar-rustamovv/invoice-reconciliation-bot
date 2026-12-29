"""Память бота (data/matched.json): какие закупки 1С уже закрыты какими фактурами и какие фактуры ещё ждут пары.

Одна закупка бывает на несколько фактур (Samsung присылает две), поэтому незакрытые фактуры хранятся целиком."""
from __future__ import annotations

import json
from dataclasses import asdict
from datetime import date, timedelta
from pathlib import Path

from src.invoice import Invoice
from src.purchases import Line


class Store:
    def __init__(self, path: Path):
        self.path = path
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        self.closed: dict[str, list[str]] = data.get("closed", {})         # {закупка: [фактуры]}
        self.invoices: dict[str, Invoice] = {}
        for x in data.get("invoices", []):
            inv = Invoice(**{**x, "date": date.fromisoformat(x["date"]), "lines": [Line(**y) for y in x["lines"]]})
            self.invoices[inv.id] = inv

    def closed_by_others(self, key: str, inv: Invoice) -> list[str]:
        ids = self.closed.get(key, [])
        return [] if inv.id in ids else ids

    def is_closed(self, inv: Invoice) -> bool:
        return any(inv.id in ids for ids in self.closed.values())

    def partners(self, inv: Invoice, key: str) -> list[Invoice]:
        """Другие фактуры того же поставщика, которые могут дополнить эту до закупки key."""
        busy = {i for k, ids in self.closed.items() if k != key for i in ids}
        near = [o for o in self.invoices.values() if o.supplier_inn == inv.supplier_inn and o.id not in busy and o.id != inv.id
                and abs((o.date - inv.date).days) <= 45]
        return sorted(near, key=lambda o: abs((o.date - inv.date).days))

    def close(self, key: str, invoices: list[Invoice]) -> None:
        self.closed[key] = [x.id for x in invoices]
        if len(invoices) > 1:                            # нужны целиком, если фактуру пришлют или проверят ещё раз
            self.invoices.update({x.id: x for x in invoices})
        else:
            self.invoices.pop(invoices[0].id, None)
        self._save()

    def remember(self, inv: Invoice) -> None:
        self.invoices[inv.id] = inv
        self._save()

    def _save(self) -> None:
        newest = max((x.date for x in self.invoices.values()), default=date.min)
        keep = [x for x in self.invoices.values() if newest - x.date <= timedelta(days=400)]
        data = {"closed": self.closed, "invoices": [{**asdict(x), "date": x.date.isoformat()} for x in keep]}
        self.path.parent.mkdir(exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=0), encoding="utf-8")
        tmp.replace(self.path)
