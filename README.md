# Invoice Reconciliation Bot

**A Telegram bot that reads supplier invoices in PDF, finds the matching purchase in 1C:Enterprise and says whether products, quantities, prices and totals agree.**

![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![PyMuPDF](https://img.shields.io/badge/PyMuPDF-PDF%20parsing-B31B1B)
![Telegram](https://img.shields.io/badge/Telegram-Bot%20API-26A5E4?logo=telegram&logoColor=white)
![1C:Enterprise](https://img.shields.io/badge/1C:Enterprise-OData%20read--only-FFCC00)

> **中文简介：** 发票核对机器人：在 Telegram 中读取供应商 PDF 发票，在 1C:Enterprise（ERP 系统）中找到对应采购单，并核对商品、数量、价格与总额。

## Overview

Warehouse staff post supplier invoices to a group chat, and somebody has to check each one against the ERP. The bot does it in seconds: mention it in a reply to the PDF and it answers with a verdict.

| Reply | Meaning |
|---|---|
| ✅ | Supplier, products, quantities, prices with VAT and total all match, and the purchase is posted |
| 🟡 | Numbers match, but something needs a look: another model or colour, exchange rate, supplier, not posted |
| ❌ | Mismatch, with a list of what differs |
| ❓ | No such purchase in the ERP yet |
| ℹ️ | Not a purchase: outgoing invoice, return, or another buyer |

## Features

- Parses Russian and Uzbek invoice layouts.
- Fuzzy product-name matching that still treats a different model or colour as a difference.
- Handles one purchase that is split over several invoices.
- **Silent mode** reads and checks everything but writes nothing to the chat, which is useful for a trial period.
- Read-only access to the ERP.

## Getting started

```powershell
pip install -r requirements.txt
copy .env.example .env      # bot token, chat id, OData login, your own tax ids
python bot.py
```

## Tests

```powershell
$env:PYTHONPATH = "."; python tests\test_all.py
```

## Note

Server addresses, logins, ids and names in this repository are examples. Real settings live in `.env`, which is not published.
