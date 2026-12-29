"""python -m unittest — без сети; данные выдуманные."""
import io
import json
import tempfile
import unittest
import zipfile
from dataclasses import replace
from datetime import date
from pathlib import Path
from unittest import mock

from openpyxl import load_workbook

import bot
import history
from src import compare, reply
from src.invoice import Invoice, InvoiceError, num, parse
from src.names import conflict, same_company
from src.odata_client import ODataError
from src.purchases import Line, Purchase
from tools import check, send_to_server

DAY = date(2026, 12, 14)
OURS = "300000001"
A = ("111 СМАРТФОН REDMI Note 15 EU 8GB+256GB Black", "Смартфон Xiaomi Redmi Note 15 8/256GB Black (Черный)")
B = ("222 СМАРТФОН REDMI Note 15 EU 8GB+256GB Blue", "Смартфон Xiaomi Redmi Note 15 8/256GB Blue (Синий)")


def invoice(*lines, number="7", supplier='"MI TIMES TECHNOLOGY" MCHJ', inn="301111111", buyer_inn=OURS):
    lines = [Line(n, q, q * p) for n, q, p in lines]
    return Invoice(number, DAY, supplier, inn, "DEMO", buyer_inn, lines, sum(x.total for x in lines))


def purchase(*lines, key="k1", supplier="Mi times", day=DAY, currency="UZS", comment="", posted=True, service=False):
    lines = [Line(n, q, q * p, "item") for n, q, p in lines]
    return Purchase(key, key, day, posted, supplier, "", "123123123123", currency, sum(x.total for x in lines),
                    comment, service, lines)


class Parsing(unittest.TestCase):
    TEXT = ("СЧЁТ-ФАКТУРА\n№ 4637\nот 14 декабря 2026\nПоставщик:\n\"ALFA\" MCHJ\nПокупатель:\n\"DEMO\" MCHJ\n"
            "Идентификационный номер \nпоставщика (ИНН):\n301111111\nИдентификационный номер \nпокупателя (ИНН):\n300000001\n")
    HEAD = [["№", "Примечание к товару", "Код", "Ед.", "Количество", "Цена", "Стоимость\nпоставки", "НДС", "",
             "Стоимость поставки с учётом НДС", "Происх."], ["×", *map(str, range(1, 11))]]

    def row(self, n, name, q, total):
        return [str(n), name, "0851", "dona", q, "1", "1", "12%", "1", total, "Олди-сотди"]

    def test_num(self):
        for text, want in {"- \n71 002 125,00": -71002125, "500 000.00": 500000, "2.000000": 2, "16,000000": 16,
                           "1,234,567.89": 1234567.89, "12%": 12, "x": None, "": None}.items():
            self.assertEqual(num(text), want, text)

    def test_two_pages(self):
        first = [*self.HEAD, self.row(1, "Товар\nA", "2,000000", "1 120,00")]
        second = [["", "хвост названия", "", "", "", "", "", "", "", "", ""], self.row(2, "Товар B", "1", "80,50"),
                  ["Итого:", "", "", "", "", "", "1 000,00", "x", "200,50", "1 200,50", ""]]
        inv = parse(self.TEXT, [first, second])
        self.assertEqual((inv.number, inv.date, inv.supplier, inv.supplier_inn, inv.buyer_inn, inv.total),
                         ("4637", DAY, '"ALFA" MCHJ', "301111111", OURS, 1200.5))
        self.assertEqual([(x.name, x.qty) for x in inv.lines], [("Товар A хвост названия", 2), ("Товар B", 1)])

    def test_lost_row_is_an_error(self):
        table = [*self.HEAD, self.row(1, "Товар", "1", "100,00"), ["Итого:", *[""] * 8, "300,00", ""]]
        with self.assertRaises(InvoiceError):
            parse(self.TEXT, [table])

    def test_uzbek(self):
        text = ("12.03.2026 даги Публичная оферта№1-сонли шартномага\n22.12.2026 даги SF1191/26 -сонли\nҲисобварақ-фактура\n"
                "Етказиб берувчи: \n\"ALFA\" MCHJ\nЕтказиб берувчининг СТИР рақами\n (СТИР): \n301111111\n"
                "Сотиб олувчи:\n\"BETA\" MCHJ\nСотиб олувчининг СТИР рақами\n(СТИР):\n300000001\n")
        inv = parse(text, [[*self.HEAD, self.row(1, "T", "1", "5.00"), ["Жами", *[""] * 8, "5.00", ""]]])
        self.assertEqual((inv.number, inv.date, inv.supplier, inv.buyer), ("SF1191/26", date(2026, 12, 22), '"ALFA" MCHJ', '"BETA" MCHJ'))


class Names(unittest.TestCase):
    def test_same(self):
        for a, b in [A, B, ("6941764467088 СМАРТФОН Realme C71 RMX5303 RU 6GB+128GB Green", "Смартфон Realme С71 6/128GB Green (Зеленый)"),
                     ("Телевизор PREMIER 32PMR 3010 FSV", "Телевизор Premier 32PRM3010FSV Smart Tizen FullHD"),
                     ("Samsung A57 256GB SM- A576BDBFSOZ Navy", "Смартфон Samsung Galaxy A57 5G 8/256GB Navy (Синий)"),
                     ("Samsung Buds Core SM-R410NZWACIS White", "Беспроводные наушники Samsung Buds Core White (Белый)")]:
            self.assertEqual(conflict(a, b), "", a)

    def test_different(self):
        for a, b, why in [("Телевизор PREMIER 50PRM2020 USV", "Телевизор Premier 55PRM2020USV 4K", "modeli"),
                          ("Redmi Note 15 8GB+256GB Black", "Redmi Note 15 6/256GB Black", "modeli"),
                          ("Samsung Galaxy A26 8/256GB", "Samsung Galaxy S26 8/256GB", "modeli"),
                          ("Air Fryer 11L", "Аэрогриль Air Fryer 10L", "modeli"), (A[0], B[1], "rangi"), ("Утюг", "Пылесос", "nomi"),
                          ("REDMI Note 15 Pro+ 8GB+256GB", "Redmi Note 15 Pro 8/256GB", "modeli")]:
            self.assertEqual(conflict(a, b), why, a)

    def test_company(self):
        self.assertTrue(same_company('"MI TIMES TECHNOLOGY" MCHJ', "Mi times"))
        self.assertFalse(same_company('"PREMIER ELECTROTECH" MCHJ', "PREMIER CASH"))


class Answers(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        for target, value in {"src.reply.MATCHED_FILE": Path(self.dir.name) / "d" / "m.json", "src.reply.ids": lambda _: {OURS},
                              "src.reply.supplier_aliases": lambda: self.aliases, "src.reply.purchases.fill_names": lambda *_: None,
                              "src.reply.purchases.usd_rate": lambda *_: 12000.0, "src.reply.purchases.load": lambda *_: self.docs}.items():
            p = mock.patch(target, value)
            p.start()
            self.addCleanup(p.stop)
        self.aliases, self.docs = {}, []

    def ask(self, inv, *docs):
        self.docs = list(docs)
        return reply.check_invoice(inv, None)

    def test_ok(self):
        self.assertIn("✅", self.ask(invoice((A[0], 5, 1000), (B[0], 3, 1000)), purchase((B[1], 3, 1000), (A[1], 5, 1000))))

    def test_split_by_color(self):
        self.assertIn("✅", self.ask(invoice(("REDMI Note 15 8GB+256GB", 8, 1000)), purchase((A[1], 5, 1000), (B[1], 3, 1000))))

    def test_differences(self):
        text = self.ask(invoice((A[0], 5, 1000), (B[0], 3, 1000)), purchase((A[1], 4, 1000), (B[1], 3, 1100)))
        self.assertTrue(text.startswith("❌"))
        self.assertIn("soni 5, 1C da 4", text)
        self.assertIn("narxi 1 000, 1C da 1 100", text)
        self.assertIn("1C da 7 300", text)
        text = self.ask(invoice((A[0], 5, 1000)), purchase((A[1], 4, 1000), (B[1], 3, 1000)))
        self.assertIn("fakturada yo'q", text)

    def test_swapped_colors_with_equal_total(self):
        self.assertNotIn("✅", self.ask(invoice((A[0], 5, 1000), (B[0], 3, 1000)), purchase((A[1], 3, 1000), (B[1], 5, 1000))))

    def test_doubts_give_no_check_mark(self):
        ok = (A[1], 5, 1000)
        for doc, word in [(purchase((B[1], 5, 1000)), "rangi"), (purchase(ok, posted=False), "o'tkazilmagan"),
                          (purchase(ok, supplier="Asbis"), "301111111 = Asbis")]:
            text = self.ask(invoice((A[0], 5, 1000)), doc)
            self.assertTrue(text.startswith("🟡"), text)
            self.assertIn(word, text)
        self.aliases = {"301111111": "Asbis"}
        self.assertIn("✅", self.ask(invoice((A[0], 5, 1000)), purchase(ok, supplier="Asbis")))

    def test_one_purchase_closes_one_invoice(self):
        docs = [purchase((A[1], 5, 1000), key="k1"), purchase((A[1], 5, 1000), key="k2", day=date(2026, 11, 20))]
        self.assertIn("xarid k1", self.ask(invoice((A[0], 5, 1000), number="7"), *docs))
        self.assertIn("xarid k1", self.ask(invoice((A[0], 5, 1000), number="7"), *docs))        # прислали ещё раз
        self.assertIn("xarid k2", self.ask(invoice((A[0], 5, 1000), number="8"), *docs))
        text = self.ask(invoice((A[0], 5, 1000), number="9"), *docs)
        self.assertTrue(text.startswith("🟡"))
        self.assertIn("№ 7 faktura bilan mos kelgan", text)

    def test_two_invoices_for_one_purchase(self):
        doc = purchase((A[1], 5, 1000), (B[1], 3, 2000))
        old = purchase((A[1], 5, 1000), (B[1], 9, 2000), key="old", day=date(2026, 11, 20))
        first, second = invoice((A[0], 5, 1000), number="1"), invoice((B[0], 3, 2000), number="2")
        text = self.ask(first, doc, old)
        self.assertTrue(text.startswith("🟡 <b>Xaridning bir qismi"), text)
        self.assertIn("Blue (Синий) — 3 × 2 000", text)
        text = self.ask(second, doc, old)
        self.assertTrue(text.startswith("✅"), text)
        self.assertIn("№ 1 faktura bilan birga", text)
        self.assertIn("№ 2 faktura bilan birga", self.ask(first, doc, old))             # /check на первую
        self.assertNotIn("✅", self.ask(invoice((B[0], 3, 2000), number="3"), doc, old))   # лишняя
        wrong = purchase((A[1], 5, 1000), (B[1], 4, 2000), key="k9")
        self.assertNotIn("✅", self.ask(second, wrong))

    def test_old_similar_purchase_is_not_a_mismatch(self):
        doc = purchase((A[1], 100, 1000), (B[1], 70, 2000), day=date(2026, 11, 10))
        text = self.ask(invoice((A[0], 5, 1000)), doc)
        self.assertTrue(text.startswith("❓"), text)
        self.assertIn("eng yaqin xaridi: k1", text)

    def test_usd_rounding(self):
        inv = invoice((A[0], 60, 1270 * 12118 - 2))
        self.assertIn("✅", self.ask(inv, purchase((A[1], 60, 1270), currency="USD", comment="12118 курс")))

    def test_usd(self):
        inv = invoice((A[0], 5, 1270 * 12118))
        self.assertIn("✅", self.ask(inv, purchase((A[1], 5, 1270), currency="USD", comment="12118 курс")))
        text = self.ask(inv, purchase((A[1], 5, 1270), currency="USD", key="k2"))
        self.assertTrue(text.startswith("🟡"))
        self.assertIn("kurs 12 118, 1C da 12 000", text)

    def test_usd_one_wrong_line(self):
        inv = invoice((A[0], 5, 1270 * 12118), (B[0], 4, 1300 * 12118), ("REDMI 17 4GB+128GB", 2, 200 * 12118))
        text = self.ask(inv, purchase((A[1], 5, 1270), (B[1], 3, 1300), ("Xiaomi Redmi 17 4/128GB", 2, 200), currency="USD"))
        self.assertTrue(text.startswith("❌"), text)
        self.assertIn("soni 4, 1C da 3", text)
        self.assertNotIn("narxi", text)

    def test_wrong_quantity_is_not_missing(self):
        text = self.ask(invoice((A[0], 2, 1000)), purchase((A[1], 1, 1000)))
        self.assertIn("soni 2, 1C da 1", text)

    def test_services(self):
        inv = invoice(("Услуги связи", 1, 1200000), supplier='"PAYNET" AJ')
        self.assertIn("✅", self.ask(inv, replace(purchase(("Комиссия", 0, 0), service=True, supplier="Paynet "), total=1200000)))
        text = self.ask(inv, purchase(("Интернет", 1, 1200000), service=True, supplier="Sarkor", key="k2"))
        self.assertTrue(text.startswith("❓"))
        self.assertIn("Sarkor", text)

    def test_not_a_purchase(self):
        self.assertIn("sotuv fakturamiz", self.ask(invoice((A[0], 1, 1), inn=OURS)))
        self.assertIn("Xaridor biz emasmiz", self.ask(invoice((A[0], 1, 1), buyer_inn="309999999")))
        self.assertIn("qo'lda tekshiring", self.ask(invoice((A[0], 1, -500))))
        self.assertTrue(self.ask(invoice((A[0], 1, 777))).startswith("❓ <b>1C da xarid yo'q</b>"))


class Bot(unittest.TestCase):
    TAG = "@sverka_bot"

    def setUp(self):
        self.sent = []
        for target, value in {"bot.api": lambda m, **p: self.sent.append((p["reply_parameters"]["message_id"], p["text"]))
                              if m == "sendMessage" else None, "bot.NAME": "sverka_bot",
                              "bot.silent": lambda: False, "bot.ids": lambda _: {"-100"}, "bot.download": lambda _: b"pdf", "bot.OData": lambda: None}.items():
            p = mock.patch(target, value)
            p.start()
            self.addCleanup(p.stop)

    def send(self, text=TAG, read=None, check="✅ ok", chat=-100, name="faktura.pdf", to_file=True):
        """Как в группе: файл пришёл сообщением 5 (переслан от другого бота), на него отвечают сообщением 6."""
        here = {"id": chat, "type": "group"}
        file = {"message_id": 5, "chat": here, "forward_origin": {"type": "user"}, "document": {"file_id": "f", "file_name": name}}
        msg = {"message_id": 6, "chat": here, "text": text, **({"reply_to_message": file} if to_file else {})} if text else file
        self.sent.clear()
        with mock.patch("bot.read_pdf", side_effect=read or (lambda _: invoice((A[0], 1, 1)))), \
                mock.patch("bot.check_invoice", side_effect=check if isinstance(check, Exception) else [check]):
            bot.handle(msg)
        return list(self.sent)

    def test_answers_only_when_tagged(self):
        self.assertEqual(self.send(), [(5, "✅ ok")])                                    # отвечает на сам файл
        self.assertEqual(self.send("@Sverka_bot сверь"), [(5, "✅ ok")])
        self.assertEqual(self.send("/check"), [(5, "✅ ok")])
        for text in (None, "@example_support_bot", "@sverka_bot2", "ок"):
            self.assertEqual(self.send(text), [], text)

    def test_untagged_file_is_still_checked(self):
        with mock.patch("bot.check_file", return_value="✅") as seen:
            self.send(None)
        seen.assert_called_once()

    def test_problems(self):
        self.assertEqual(self.send(chat=-999), [])                                      # чужая группа
        self.assertEqual(self.send(name="photo.jpg"), [(5, bot.HELP)])
        self.assertEqual(self.send(to_file=False), [(6, bot.HELP)])
        self.assertEqual(self.send(read=lambda _: None), [(5, bot.SCAN)])
        self.assertIn("1C hozir javob bermayapti", self.send(check=ODataError("секрет"))[0][1])
        self.assertIn("aniq o'qiy olmadim", self.send(read=InvoiceError("нет итога"))[0][1])
        self.assertIn("Menda xatolik", self.send(read=AttributeError("tables"))[0][1])
        for bad in ({"read": lambda _: None}, {"check": ODataError("x")}, {"read": InvoiceError("x")}):
            self.assertEqual(self.send(None, **bad), [])
        self.assertIn("-999", self.send("/id@sverka_bot", chat=-999)[0][1])

    def test_only_tags_are_logged(self):
        with self.assertLogs("bot", "INFO") as logs:
            self.send("@sverka_bot салом", to_file=False), self.send("просто разговор", to_file=False), self.send()
        self.assertIn("@sverka_bot салом", "\n".join(logs.output))
        self.assertNotIn("просто разговор", "\n".join(logs.output))


class Server(unittest.TestCase):
    def test_second_copy_stops_itself(self):
        busy = mock.Mock(**{"json.return_value": {"ok": False, "error_code": 409, "description": "Conflict"}})
        for main, method, stops in (("", "getUpdates", True), ("1", "getUpdates", False), ("", "sendMessage", False)):
            with mock.patch("bot.requests.post", return_value=busy), \
                    mock.patch("bot.env", side_effect=lambda n, default="": main if n == "MAIN" else default):
                if stops:
                    self.assertRaises(SystemExit, bot.api, method)
                else:
                    self.assertIsNone(bot.api(method))

    def test_revoked_token_stops_the_bot(self):
        dead = mock.Mock(**{"json.return_value": {"ok": False, "error_code": 401, "description": "Unauthorized"}})
        with mock.patch("bot.requests.post", return_value=dead), mock.patch("bot.env", return_value="1"), self.assertLogs("bot") as logs:
            self.assertRaises(SystemExit, bot.api, "getUpdates")
            self.assertIsNone(bot.api("getFile"))
        self.assertIn("Токен больше не действует", "\n".join(logs.output))

    def test_library_reads_tables(self):
        self.assertTrue(check.pdf())
        with mock.patch("pymupdf.Page.find_tables", return_value=None):
            self.assertFalse(check.pdf())

    def test_package_has_no_1c_login(self):
        values = {"TELEGRAM_BOT_TOKEN": "t", "SILENT": "0", "ONEC_ODATA_USER": "ЛОГИН", "ONEC_ODATA_PASSWORD": "ПАРОЛЬ"}
        with mock.patch("tools.send_to_server.env", side_effect=lambda n: values.get(n, "")):
            z = zipfile.ZipFile(io.BytesIO(send_to_server.build()))
        text = z.read("first/.env").decode()
        self.assertEqual(text, "TELEGRAM_BOT_TOKEN=t\nSILENT=0\nMAIN=1\n")
        self.assertNotIn(".env", z.namelist())
        self.assertLessEqual({n.split("/")[0] for n in z.namelist()},
                             {"bot.py", "requirements.txt", "README.md", ".env.example", "src", "tools", "first"})


class Silent(unittest.TestCase):
    """Тихий режим: до Telegram не доходит ни один запрос, адресованный группе."""

    def run_all(self, setting):
        calls = []

        def post(url, json=None, timeout=None):
            calls.append((url.rsplit("/", 1)[1], json))
            return mock.Mock(json=lambda: {"ok": True, "result": {"file_path": "f"}})

        def chat(i):
            return {"id": i, "type": "group" if i < 0 else "private", "title": "G"}

        file = {"document": {"file_id": "f", "file_name": "faktura.pdf"}}
        messages = [{"message_id": 1, "chat": chat(c), **m} for c in (-100, -999, 55) for m in (
            file, {**file, "caption": "@sverka_bot"}, {"text": "@sverka_bot салом"}, {"text": "/id"}, {"text": "/start"}, {"text": "/check"}, {"text": "/check", "reply_to_message": {"message_id": 1, "chat": chat(c), **file}})]
        with mock.patch("bot.requests.post", post), mock.patch("bot.SEEN", set()), mock.patch("bot.NAME", "sverka_bot"), mock.patch("bot.ids", lambda _: {"-100", "55"}), \
                mock.patch("bot.env", lambda *_, default="": default if setting is None else setting), \
                mock.patch("bot.requests.get", lambda *a, **k: mock.Mock(content=b"x")), mock.patch("bot.OData"), \
                self.assertLogs("bot", "INFO") as logs:
            for read in (lambda _: invoice((A[0], 1, 1)), lambda _: None, InvoiceError("x")):
                for result in ("✅ <b>ok</b>", ODataError("x")):
                    with mock.patch("bot.read_pdf", side_effect=read), \
                            mock.patch("bot.check_invoice", side_effect=[result] * 99 if isinstance(result, str) else result):
                        for m in messages:
                            bot.handle(m)
        return [(m, p["chat_id"]) for m, p in calls if "chat_id" in p], "\n".join(logs.output)

    def test_groups_get_nothing(self):
        for setting in ("1", None, "да"):                # не указано или непонятно — тоже молчим
            sent, logs = self.run_all(setting)
            self.assertEqual([c for c in sent if c[1] < 0], [], setting)
            self.assertTrue(any(c[1] == 55 for c in sent))                     # в личке отвечает
            self.assertIn("не отправлено:\n✅ ok", logs)
            self.assertIn("чат не из CHAT_IDS: -999", logs)

    def test_switched_on(self):
        sent, _ = self.run_all("0")
        self.assertIn(("sendMessage", -100), sent)


class History(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)

    def test_export(self):
        (self.dir / "files").mkdir()
        (self.dir / "files" / "a.pdf").write_bytes(b"x")
        pdf = {"type": "message", "date": "2026-12-01T10:00:00", "from": "Бухгалтер", "mime_type": "application/pdf"}
        (self.dir / "result.json").write_text(json.dumps({"name": "Schet faktura", "messages": [
            {**pdf, "file": "files/a.pdf"}, {**pdf, "file": "(File not included. Change data exporting settings to download.)"},
            {"type": "message", "text": "салом"}, {"type": "service", "from": None}]}), encoding="utf-8")
        items, missing = history.collect(self.dir)
        self.assertEqual([(i.path.name, i.group, i.sent, i.sender) for i in items],
                         [("a.pdf", "Schet faktura", "2026-12-01 10:00:00", "Бухгалтер")])
        self.assertEqual(missing, 1)

    def test_plain_folder_takes_only_invoices(self):
        for name in ("Счет_фактура_1.pdf", "Faktura_2.pdf", "паспорт.pdf"):
            (self.dir / name).write_bytes(b"x")
        self.assertEqual(sorted(i.path.name for i in history.collect(self.dir)[0]), ["Faktura_2.pdf", "Счет_фактура_1.pdf"])

    def test_report(self):
        inv = replace(invoice((A[0], 5, 1000)), supplier="=1+1")
        rows = [(history.Item(Path("a.pdf"), "G"), inv, "✅ <b>1C bilan mos keldi</b>\nFaktura № 7\n1C: xarid k1"),
                (history.Item(Path("b.pdf"), "G"), None, "⚠️ Не смог"),
                (history.Item(Path("c.pdf"), "G"), inv, "❌ <b>1C bilan mos kelmadi</b>\nFaktura № 7\n1C: k2\n• цена")]
        history.save(rows, self.dir / "o" / "r.xlsx")
        ws = load_workbook(self.dir / "o" / "r.xlsx").active
        got = list(ws.iter_rows(min_row=2, values_only=True))
        self.assertEqual([r[0] for r in got], ["❌ 1C bilan mos kelmadi", "⚠️ Не смог", "✅ 1C bilan mos keldi"])
        self.assertEqual((got[0][1], got[0][4], ws["E2"].data_type), ("1C: k2\n• цена", "=1+1", "s"))


if __name__ == "__main__":
    unittest.main()
