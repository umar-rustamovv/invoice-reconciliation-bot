"""Сверка счёта-фактуры с закупками 1С.

✅ ставится, только если сошлось всё: поставщик, каждая позиция (товар, количество, цена с НДС), общая сумма
и закупка проведена. Если цифры сошлись, но есть вопрос (модель, курс, поставщик), — 🟡 с пояснением.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from itertools import combinations

from src.invoice import Invoice
from src.names import conflict, same_company, similarity
from src.purchases import Line, Purchase

EXTRA = "fakturada yo'q: "
RATE_TOLERANCE = 0.001              # закупка в USD: курс может отличаться от курса 1С не больше чем на 0,1 %


@dataclass
class Check:
    doc: Purchase
    supplier: bool = False          # поставщик тот же
    full: bool = False              # все позиции и сумма сошлись
    part: bool = False              # все позиции фактуры есть в закупке, но в закупке есть и другие
    near: bool = False              # похоже на ту же закупку: стоит показать различия
    others: list[Invoice] = field(default_factory=list)      # фактуры, вместе с которыми закупка закрыта
    share: float = 0.0              # доля позиций счёта-фактуры, которые нашлись
    diffs: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def money(x: float) -> str:
    s = f"{x:,.2f}".replace(",", " ")
    return s[:-3] if s.endswith(".00") else s.replace(".", ",")


def qty(x: float) -> str:
    return f"{x:,.3f}".replace(",", " ").rstrip("0").rstrip(".").replace(".", ",")


def is_supplier(inv: Invoice, doc: Purchase, aliases: dict[str, str]) -> bool:
    alias = aliases.get(inv.supplier_inn)
    if alias:
        return alias.casefold() == doc.supplier.casefold()
    # ИНН в 1С часто заглушка («123123123123»), поэтому совпадение доказывает, а несовпадение — нет.
    return inv.supplier_inn == doc.supplier_inn or any(
        same_company(inv.supplier, name) for name in (doc.supplier, doc.supplier_full) if name)


def _pairs(inv: list[Line], doc: list[Line], same) -> tuple[list, list[Line], list[Line]]:
    """Позиции с одинаковыми количеством и ценой; среди равных — самые похожие по названию."""
    options = [(bool(conflict(a.name, b.name)) if b.name else False, -similarity(a.name, b.name), i, j)
               for i, a in enumerate(inv) for j, b in enumerate(doc) if abs(a.qty - b.qty) < 0.0005 and same(a, b)]
    left, right, pairs = set(range(len(inv))), set(range(len(doc))), []
    for _, _, i, j in sorted(options):
        if i in left and j in right:
            left.discard(i), right.discard(j)
            pairs.append((inv[i], [doc[j]]))
    rest_inv, rest_doc = [inv[i] for i in sorted(left)], [doc[j] for j in sorted(right)]
    # В счёте-фактуре одна строка, а в 1С разбито по цветам (или наоборот).
    for a in list(rest_inv):
        parts = [b for b in rest_doc if same(a, b) and not (b.name and conflict(a.name, b.name, color=False))]
        if len(parts) > 1 and abs(sum(b.qty for b in parts) - a.qty) < 0.0005:
            pairs.append((a, parts))
            rest_inv.remove(a)
            rest_doc = [b for b in rest_doc if not any(b is p for p in parts)]
    for b in list(rest_doc):
        parts = [a for a in rest_inv if same(a, b) and not (b.name and conflict(a.name, b.name, color=False))]
        if len(parts) > 1 and abs(sum(a.qty for a in parts) - b.qty) < 0.0005:
            pairs += [(a, [b]) for a in parts]
            rest_doc.remove(b)
            rest_inv = [a for a in rest_inv if not any(a is p for p in parts)]
    return pairs, rest_inv, rest_doc


def _same_price(rate: float):
    def same(a: Line, b: Line) -> bool:            # цена за штуку: до 1 сума — округление НДС
        price = b.price * rate
        return abs(a.price - price) <= max(1.0, price * RATE_TOLERANCE if rate != 1 else 0)
    return same


def _rate(inv: Invoice, doc: Purchase, reference: float) -> float:
    """Курс, по которому выписана фактура на закупку в USD: при котором сходится больше всего позиций.
    Одного «итого / итого» мало — его сбивает единственная ошибочная строка."""
    options = [inv.total / doc.total, reference]
    options += [a.price / b.price for a in inv.lines for b in doc.lines if b.price and abs(a.qty - b.qty) < 0.0005][:60]
    options = [r for r in options if abs(r / reference - 1) <= 0.05]
    return max(options, key=lambda r: len(_pairs(inv.lines, doc.lines, _same_price(r))[0]), default=reference)


def check(inv: Invoice, doc: Purchase, aliases: dict[str, str], usd: float | None) -> Check:
    out = Check(doc, supplier=is_supplier(inv, doc, aliases))
    rate, reference = 1.0, None
    if doc.currency != "UZS":
        reference = doc.comment_rate or (usd if doc.currency == "USD" else None)
        if not reference or not doc.total:
            return out
        rate = _rate(inv, doc, reference)
    if doc.service:
        out.full = abs(inv.total - doc.total * rate) <= 1 and rate > 0
        out.share, out.near = float(out.full), abs(inv.total - doc.total * rate) <= 0.1 * inv.total
        if not out.full:
            out.diffs.append(f"summa {money(inv.total)}, 1C da {money(doc.total * rate)}")
    else:
        same = _same_price(rate)
        pairs, rest_inv, rest_doc = _pairs(inv.lines, doc.lines, same)
        out.share = len(pairs) / len(inv.lines)
        out.near = out.share >= 0.5 or abs(doc.total * rate - inv.total) <= 0.1 * abs(inv.total) \
            or (abs((doc.date - inv.date).days) <= 10 and any(same(a, b) for a in inv.lines for b in doc.lines))
        out.part = out.supplier and not rest_inv and bool(rest_doc)
        total_ok = abs(inv.total - doc.total * rate) <= max(1.0, sum(x.qty for x in inv.lines))
        out.full = not rest_inv and not rest_doc and total_ok
        out.diffs = _differences(rest_inv, rest_doc, rate)
        if not total_ok:
            out.diffs.append(f"jami {money(inv.total)}, 1C da {money(doc.total * rate)} "
                             f"(farqi {money(inv.total - doc.total * rate)})")
        for a, parts in pairs:
            for b in parts:
                why = conflict(a.name, b.name, color=len(parts) == 1) if b.name else ""
                if why:
                    out.warnings.append(f"{why} farq qiladi: fakturada «{a.name}», 1C da «{b.name}»")
    if reference and abs(rate / reference - 1) > RATE_TOLERANCE:
        out.warnings.append(f"xarid {doc.currency} da: faktura bo'yicha kurs {money(rate)}, "
                            f"1C da {money(reference)}")
    if not out.supplier:
        out.warnings.append(f"1C da yetkazib beruvchi — «{doc.supplier}»")
    if not doc.posted:
        out.warnings.append("xarid 1C da o'tkazilmagan")
    return out


def with_others(inv: Invoice, doc: Purchase, waiting: list[Invoice], aliases: dict[str, str], usd: float | None) -> Check | None:
    """Закупка целиком из нескольких фактур: эта + ранее присланные того же поставщика."""
    waiting = [o for o in waiting if check(o, doc, aliases, usd).part][:8]
    need = sum(x.qty for x in doc.lines) - sum(x.qty for x in inv.lines)
    for n in range(1, len(waiting) + 1):
        for others in combinations(waiting, n):
            if abs(sum(x.qty for o in others for x in o.lines) - need) > 0.0005:
                continue
            both = replace(inv, lines=[x for o in (inv, *others) for x in o.lines], total=inv.total + sum(o.total for o in others))
            result = check(both, doc, aliases, usd)
            if result.full:
                result.others = list(others)
                return result
    return None


def _differences(rest_inv: list[Line], rest_doc: list[Line], rate: float) -> list[str]:
    out, rest_doc = [], list(rest_doc)
    for a in rest_inv:
        found = [b for b in rest_doc if b.name and not conflict(a.name, b.name)]
        b = max(found, key=lambda b: similarity(a.name, b.name), default=None)
        if b is None:
            out.append(f"1C da yo'q: {a.name} — {qty(a.qty)} × {money(a.price)}")
            continue
        rest_doc = [x for x in rest_doc if x is not b]
        parts = []
        if abs(a.qty - b.qty) >= 0.0005:
            parts.append(f"soni {qty(a.qty)}, 1C da {qty(b.qty)}")
        if abs(a.price - b.price * rate) > 1:
            parts.append(f"narxi {money(a.price)}, 1C da {money(b.price * rate)}")
        out.append(f"{a.name}: {'; '.join(parts)}")
    return out + [f"{EXTRA}{b.name} — {qty(b.qty)} × {money(b.price * rate)}" for b in rest_doc]


def rank(inv: Invoice, c: Check, taken: set[str]):
    """Чем меньше, тем лучше: сошлось всё → тот же поставщик → сошлась часть → закупка свободна → больше позиций → ближе дата.
    taken — закупки, уже закрытые другими фактурами."""
    return (not (c.full and c.supplier), not c.full, not c.supplier, not c.part, c.doc.key in taken,
            len(c.warnings), -c.share, abs(c.doc.total - inv.total) if not c.full else 0, abs((c.doc.date - inv.date).days))


def shortlist(inv: Invoice, docs: list[Purchase], aliases: dict[str, str], usd: float | None,
              taken: set[str], limit: int = 6) -> list[Purchase]:
    """Кандидаты по цифрам и поставщику, без названий. Чужой поставщик — только если сошлись все товары;
    у услуг одна сумма ничего не доказывает (две разные фирмы на 1 200 000)."""
    checks = [check(inv, d, aliases, usd) for d in docs]
    checks = [c for c in checks if (c.full and not (c.doc.service and not c.supplier)) or (c.supplier and c.near)]
    return [c.doc for c in sorted(checks, key=lambda c: rank(inv, c, taken))[:limit]]
