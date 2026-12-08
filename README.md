# InvoiceSplit Pro — Bilingual PDF E-Invoice & Voucher Splitter, Auto-Renamer & Excel Ledger

> **100% MIT / BSD-3-Clause stack (Zero AGPL/GPL · Read-Only on Source PDFs · CN数电票 + EN Invoice)**
>
> - **Live Zero-Upload Browser WebApp**: https://mrjnliang.github.io/invoicesplit-pro/
> - **Cloud Batch API (Apify Store)**: https://apify.com/linberingo2233/invoicesplit-pro-voucher-renamer
> - **Download Latest ZIP**: https://github.com/MrJNLiang/invoicesplit-pro/archive/refs/heads/main.zip

Split merged multi-voucher PDFs into individually named `.pdf` files (`{date}_{seller}_{amount}_{invoice_no}.pdf`), auto-merge multi-page continuation invoices, catch duplicate reimbursement invoices, flag blank scanned `needs_ocr` pages, and export styled Excel (`.xlsx` with `=SUM(...)` totals), UTF-8-BOM `.csv`, and Markdown financial ledgers.

---

# InvoiceSplit Pro — PDF E-Invoice & Voucher Smart Splitter, Renamer & Excel Ledger

> **100% MIT / BSD-3-Clause open-source stack (Zero AGPL/GPL · 100% Read-Only on Source PDFs · Bilingual CN + EN)**

Split multi-voucher merged PDFs into individual, cleanly named `.pdf` files (`{date}_{seller}_{amount}_{invoice_no}.pdf`), merge multi-page continuation invoices automatically, catch **duplicate reimbursement invoices**, flag **scanned `needs_ocr` pages**, and generate a styled **reimbursement Excel ledger (`.xlsx` with `=SUM(...)` totals) + UTF-8-BOM `.csv` + Markdown report**.

## Multi-Platform Matrix & Pricing
| Adapter | Path | Target Platform | Cold-Start Pricing |
| :--- | :--- | :--- | :--- |
| **Core** | `core/invoicesplit_core/` | Single source of truth (`extractor`, `splitter`, `ledger`) | MIT |
| **WorkBuddy Skill** | `adapters/workbuddy_skill/` | WorkBuddy 开放平台 | 免费冷启动 / Pro `¥9.9` 买断 |
| **Apify Actor** | `apify_actor/ # invoicesplit-pro-actor/` | Apify Store + Paid MCP | PPE `$0.001` start + `$0.0005`/voucher |
| **FastAPI Server** | `adapters/api_server/` | RapidAPI Hub / Docker | Basic `$0` / Pro `$2.99/mo` |
| **Zero-Upload WebApp** | `adapters/vibex_webapp/index.html` | GitHub Pages / Browser | Free online tool |
| **Mini-Programs** | `adapters/miniprogram_{wechat,douyin}/` | 微信 / 抖音小程序 | 免费工具 + 流量主广告 |

## Quickstart
```bash
python adapters/workbuddy_skill/run_invoicesplit.py \
  --file merged_invoices.pdf --out-dir ./split_out --out-xlsx ./reimbursement.xlsx --out-csv ./reimbursement.csv
```
