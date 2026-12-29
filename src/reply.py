"""Счёт-фактура из группы → сверка → текст ответа (HTML для Telegram)."""
from __future__ import annotations

from datetime import date, timedelta
from html import escape

from src import compare, purchases
from src.compare import money, qty
from src.config import ROOT, ids, supplier_aliases
from src.invoice import Invoice
from src.odata_client import OData
from src.store import Store

MATCHED_FILE = ROOT / "data" / "matched.json"
MAX_NOTES = 12
WINDOW = timedelta(days=45)                          # насколько закупка в 1С может отстоять от даты фактуры
HEAD = "Faktura №"
LATER = "Xarid 1C ga kiritilgach yoki tuzatilgach, shu faylga javob yozib, meni yana belgilang"


def _notes(items: list[str]) -> str:
    more = [f"… va yana {len(items) - MAX_NOTES} ta"] if len(items) > MAX_NOTES else []
    return "\n".join("• " + escape(x, quote=False) for x in items[:MAX_NOTES] + more)


def fetch(od: OData, day: date) -> tuple[list[purchases.Purchase], float | None]:
    """Закупки вокруг даты фактуры и курс USD на неё."""
    docs = purchases.load(od, day - WINDOW, day + WINDOW)
    return docs, purchases.usd_rate(od, day) if any(d.currency == "USD" for d in docs) else None


def not_a_purchase(inv: Invoice) -> str:
    """Почему фактуру не надо сверять с закупками; пусто — надо."""
    ours = ids("OUR_INNS")
    if inv.supplier_inn in ours:
        return "Bu o'zimizning sotuv fakturamiz, xaridlar bilan solishtirmayman."
    if inv.buyer_inn not in ours:
        return f"Xaridor biz emasmiz: {escape(inv.buyer, quote=False)}, STIR {inv.buyer_inn}."
    if inv.total <= 0:
        return f"Qaytarish yoki chegirma: {money(inv.total)} so'm, qo'lda tekshiring."
    return ""


def check_invoice(inv: Invoice, od: OData, found: tuple | None = None) -> str:
    """found — готовый результат fetch(), чтобы не спрашивать 1С на каждую фактуру истории."""
    head = f"{HEAD} {escape(inv.number, quote=False)} ({inv.date:%d.%m.%Y}), {escape(inv.supplier, quote=False)}"
    skip = not_a_purchase(inv)
    if skip:
        return f"ℹ️ {head}\n{skip}"

    aliases, store = supplier_aliases(), Store(MATCHED_FILE)
    docs, usd = found or fetch(od, inv.date)
    taken = {d.key for d in docs if store.closed_by_others(d.key, inv)}
    short = compare.shortlist(inv, docs, aliases, usd, taken)
    if not short:
        store.remember(inv)
        return f"❓ <b>1C da xarid yo'q</b>\n{head}\nSumma: {money(inv.total)} so'm.{_hint(inv, docs, aliases)}\n{LATER}"
    purchases.fill_names(od, short)
    checks = [compare.check(inv, d, aliases, usd) for d in short]
    for k, c in enumerate(checks):
        if c.part and c.doc.key not in taken:
            checks[k] = compare.with_others(inv, c.doc, store.partners(inv, c.doc.key), aliases, usd) or c
    best = min(checks, key=lambda c: compare.rank(inv, c, taken))
    doc = best.doc
    if best.full and doc.key in taken:
        numbers = ", ".join(x.split("|")[1] for x in store.closed_by_others(doc.key, inv))
        best.warnings.append(f"bu xarid allaqachon № {numbers} faktura bilan mos kelgan, 1C da bunday ikkinchi xarid yo'q")

    onec = (f"1C: {'xizmat' if doc.service else 'xarid'} {doc.number} ({doc.date:%d.%m.%Y}), "
            f"{escape(doc.supplier, quote=False)}")
    if best.full and not best.warnings:
        store.close(doc.key, [inv, *best.others])
        count = "xizmat" if doc.service else f"{len(inv.lines)} xil tovar, {qty(sum(x.qty for x in inv.lines))} dona"
        together = "".join(f"\n№ {escape(o.number, quote=False)} faktura bilan birga ({o.date:%d.%m.%Y}, {money(o.total)} so'm)"
                           for o in best.others)
        return f"✅ <b>1C bilan mos keldi</b>\n{head}\n{onec}\n{count}, {money(inv.total)} so'm{together}"
    store.remember(inv)
    if best.full:
        hint = ""
        if not best.supplier:
            hint = (f"\nAgar bu o'sha yetkazib beruvchi bo'lsa, suppliers.txt ga shu qatorni qo'shing:\n"
                    f"<code>{inv.supplier_inn} = {escape(doc.supplier, quote=False)}</code>")
        return f"🟡 <b>Summalar mos, lekin tekshiring</b>\n{head}\n{onec}\n{_notes(best.warnings)}{hint}"
    if best.part and doc.key not in taken:
        rest = [x.removeprefix(compare.EXTRA) for x in best.diffs if x.startswith(compare.EXTRA)]
        return (f"🟡 <b>Xaridning bir qismi mos keldi</b>\n{head}\n{onec}\nFakturadagi hamma tovar xaridda bor "
                f"(xariddagi {len(doc.lines)} xil tovardan {len(inv.lines)} tasi). Qolganiga faktura kutyapman:\n{_notes(rest + best.warnings)}")
    return f"❌ <b>1C bilan mos kelmadi</b>\n{head}\n{onec}\n{_notes(best.diffs + best.warnings)}\n{LATER}"


def _hint(inv: Invoice, docs: list[purchases.Purchase], aliases: dict[str, str]) -> str:
    """Что ближе всего к ненайденной фактуре: другой поставщик на ту же сумму или последняя закупка этого же."""
    for d in docs:
        if d.currency == "UZS" and abs(d.total - inv.total) <= 1:
            name = escape(d.supplier, quote=False)
            return (f"\nXuddi shu summaga {d.number} ({d.date:%d.%m.%Y}), {name} bor. Agar bu o'sha yetkazib beruvchi bo'lsa, "
                    f"suppliers.txt ga qo'shing: <code>{inv.supplier_inn} = {name}</code>")
    own = [d for d in docs if compare.is_supplier(inv, d, aliases)]
    if not own:
        return "\nBu yetkazib beruvchidan shu sanaga yaqin boshqa xarid ham yo'q."
    d = min(own, key=lambda d: abs((d.date - inv.date).days))
    return f"\nShu yetkazib beruvchining eng yaqin xaridi: {d.number} ({d.date:%d.%m.%Y}), {money(d.total)} {escape(d.currency)}."
