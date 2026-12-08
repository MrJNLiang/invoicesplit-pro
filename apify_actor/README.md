# InvoiceSplit Pro — Bilingual PDF Invoice Splitter, Auto-Renamer & Expense Ledger API

Split merged multi-invoice PDFs into clean, systematically named single vouchers (`{date}_{seller}_{amount}_{invoice_no}.pdf`), merge multi-page continuation invoices automatically, block duplicate reimbursements, flag scanned `needs_ocr` pages, and export ready-to-use UTF-8-BOM CSV & Markdown expense ledgers — powered by 100% MIT/BSD open-source tooling (`pdfplumber` + `pypdf` + `openpyxl`).

## Why InvoiceSplit Pro?

| Feature | Rossum / Docparser / Nanonets (`$39–$99/mo`) | Generic PDF Splitters | **InvoiceSplit Pro (PPE)** |
| :--- | :---: | :---: | :---: |
| Bilingual CN 数电票 + EN Invoice parsing | Limited / Paid add-on | No | **Yes (20-digit CN + EN)** |
| Multi-page continuation auto-merge (`续页`/`Page 2 of`) | Partial | Splits blindly | **Yes** |
| Safe custom naming (`{date}_{seller}_{amount}_{invoice_no}`) | No | Fixed page numbers | **Yes + collision dedupe** |
| Duplicate invoice reimbursement guard | Enterprise tier | No | **Yes (`duplicate_invoice_no` + SHA-256)** |
| Scanned low-text page detection (`needs_ocr`) | Paid OCR credits | Silently drops | **Explicitly flagged & preserved** |
| Zero GPU / MIT & BSD commercial license | Closed SaaS | Varies | **100% MIT / BSD-3-Clause** |
| Pricing | `$39–$99/month` | `$12–$25/year` | **`$0.001` start + `$0.0005` / voucher** |

## Pay-Per-Event Pricing

- **`apify-actor-start`**: `$0.001` per run
- **`voucher-processed`**: `$0.0005` per logical voucher parsed, deduplicated, and named
- Example: Processing a 20-invoice monthly reimbursement PDF costs just **`$0.011`** (`$0.001 + 20 × $0.0005`).

## Example Input

```json
{
  "inlineDocuments": [
    {
      "filename": "dec_reimbursement.txt",
      "content": "电子发票（普通发票）\n发票号码：26442000000012345678\n开票日期：2026年12月01日\n销售方名称：深圳顺丰泰森控股有限公司\n价税合计（小写）¥128.50\n---PAGE---\nInvoice #INV-2026-009\nDate: 2026-12-03\nVendor: Acme Cloud Inc\nTotal: $49.99\n"
    }
  ],
  "namingTemplate": "{date}_{seller}_{amount}_{invoice_no}",
  "mergeSameInvoice": true,
  "includeSplitPdfBase64": false,
  "includeCsvLedger": true,
  "includeMarkdownReport": true
}
```

You can also pass base64-encoded PDFs (`{"filename": "batch.pdf", "base64": "..."}`) or public HTTP(S) `urls` (strict SSRF protection blocks localhost/private IPs).

## Example Output (Dataset Items)

1. Per-voucher items (`record_type: "voucher"`):
   - `suggested_filename`: `"2026-12-01_深圳顺丰泰森控股有限公司_128.50元_26442000000012345678.pdf"`
   - `voucher_type`, `issue_date`, `seller`, `buyer`, `currency`, `amount`, `tax_amount`, `invoice_no`, `page_numbers`, `page_count`, `is_duplicate`, `needs_ocr`, and optional `split_pdf_base64`.
2. Financial summary item (`record_type: "ledger_summary"`):
   - `total_amount_by_currency`, `unique_amount_by_currency`, `duplicate_warnings`, `needs_ocr_pages`, `csv_ledger` (UTF-8-BOM), and `markdown_report`.

## MCP Ready

InvoiceSplit Pro is natively callable by AI agents via the Apify MCP Server to automate expense audits, bookkeeping prep, and invoice deduplication.
