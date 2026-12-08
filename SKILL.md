---
name: invoicesplit-pro-voucher-renamer
display_name: "InvoiceSplit Pro 发票智能拆分命名与报销台账"
display_name_en: "InvoiceSplit Pro PDF Invoice Splitter & Ledger"
description: "100% 本地只读的 PDF 电子发票与报销凭证按页智能拆分、自动按「日期_销售方_金额_发票号」规范重命名、重复报销预警及 Excel/CSV/Markdown 财务汇总台账生成工具。"
description_zh: "面向财务与报销人员的 100% 本地零上传、MIT/BSD 许可 PDF 凭证整理技能。支持中英双语电子发票/行程单/银行回单自动识别，同发票号多页续页智能合并，自定义命名模板拆分单张 PDF，拦截重复发票号与完全相同文件，标记低文本扫描件 needs_ocr，并一键生成带合计公式的 Excel (.xlsx) / UTF-8-BOM CSV / Markdown 报销汇总台账。"
description_en: "100% local, read-only MIT/BSD PDF invoice & voucher splitter, auto-renamer, and reimbursement ledger generator. Parses Chinese e-invoices and English invoices, merges multi-page continuation invoices, flags duplicate invoice numbers and scanned pages (needs_ocr), and exports formatted Excel (.xlsx with SUM formulas), UTF-8-BOM CSV, and Markdown financial reports."
version: 1.0.0
author: "Liang Studio"
license: MIT
examples_zh:
  - "把这个合并了多张电子发票的 PDF 按凭证拆分成单张，按「日期_销售方_金额_发票号」重命名并生成带合计公式的 Excel 报销台账"
  - "批量整理这个报销文件夹里的所有 PDF 发票，检查有没有重复报销的发票号，并列出无法识别文本的扫描件"
  - "先用 dry-run 预览下面粘贴的几张中英文发票文本的命名结果，核对总金额和重复预警"
examples_en:
  - "Split this merged multi-invoice PDF into individual renamed PDFs ({date}_{seller}_{amount}_{invoice_no}) and export an Excel reimbursement ledger"
  - "Audit all PDF invoices in this folder for duplicate invoice numbers and scanned pages needing OCR, then generate a CSV and Markdown summary"
  - "Dry-run parse these pasted bilingual invoice texts to preview filenames, currency totals, and duplicate reimbursement alerts"
tags:
  - invoice
  - pdf-split
  - finance
  - reimbursement
  - excel
  - accounting
  - voucher
---

# InvoiceSplit Pro · PDF 电子发票智能拆分、规范重命名与财务报销台账

100% 本地只读、零云端上传、MIT/BSD 许可的财务报销凭证整理技能。支持 **中国数电票（20 位发票号码）/ 增值税电子发票 / 航空高铁打车行程单 / 银行回单** 与 **英文 Invoice（USD/EUR/GBP）**，同时兼容无 `pip` 依赖沙箱中的纯文本（`---PAGE---` 分页）与 JSON 凭证清单模式。

## 核心能力
1. **中英双语精准提取**：自动提取 `发票号码`（20 位数电票 / 8–20 位传统发票 / 英文 `Invoice #`）、`发票代码`、`开票日期`、`价税合计`、`税额`、`币种`、`销售方名称`、`购买方名称`、`凭证类型`。
2. **多页续页智能合并 + 单页精准拆分**：连续多页拥有相同发票号码，或出现 `续页` / `销货清单` / `Page 2 of` 标记时自动合并为 **同一张多页 PDF**；低文本扫描页（`<15` 非空白字符）自动标记 `needs_ocr=True` 并原样保留，绝不静默丢页。
3. **防重复报销拦截 + 规范安全命名**：检测跨凭证重复出现的 `duplicate_invoice_no` 与文件级 SHA-256 重复；按 `{date}_{seller}_{amount}_{invoice_no}` 等自定义模板清洗非法路径字符并自动处理重名冲突（`_2`, `_3`）。
4. **财务级多格式交付**：输出拆分后的单张 `.pdf`（绝不修改源目录）、带样式与 `=SUM(...)` 合计公式的 `.xlsx`（`openpyxl` 不可用时优雅跳过）、Excel 双击不乱码的 UTF-8-BOM `.csv`、Markdown 财务总结与结构化 JSON。

## 执行工作流（Agent 必须严格遵循 4 步 SOP）

当用户要求拆分发票 PDF、按规则重命名凭证、查重报销单或生成报销 Excel 台账时，**必须直接调用本技能目录下的 `run_invoicesplit.py`**，严禁手工心算金额或捏造发票号码：

1. **第一步：准确识别输入来源与参数**
   - 单个合并 PDF / 文本 / JSON 文件：`--file "<文件路径>"`
   - 整个月的发票目录：`--dir "<目录路径>"`
   - 用户直接在对话中粘贴的发票文本或 JSON：`--text "<文本>"` 或 `--stdin --filename "pasted.txt"`（多张凭证可用 `---PAGE---` 分隔）
   - 若用户要求按特定命名规则（如 `{date}_{amount}_{seller}`），通过 `--template` 传入；若用户明确不要合并同号多页，加上 `--no-merge`。
2. **第二步：严格遵守只读源目录与防覆写红线**
   - **严禁修改、删除或覆盖原始发票文件，且所有输出路径（`--out-dir`、`--out-xlsx`、`--out-csv`、`--out-json`、`--out-md-report`）必须位于源目录之外**（例如源目录为 `./invoices_raw`，输出统一放到 `./invoices_output/`）；脚本内置强制安全校验。
   - 当用户只想先核对拆分边界、命名效果和查重结果时，务必加上 `--dry-run`。
3. **第三步：按需选择输出交付形态**
   - 未指定任何 `--out-*` 参数时，脚本会直接把完整 **Markdown 财务报销台账**打印到 stdout，适合对话内快速预览与核对；
   - 指定了 `--out-dir` / `--out-xlsx` / `--out-csv` / `--out-json` / `--out-md-report` 任意输出参数时，脚本落盘并向 stdout 输出结构化 JSON 摘要（含 `written`、`totals`、`unique_totals`、`duplicates`、`needs_ocr_pages`、`vouchers`）。
4. **第四步：基于脚本实际输出做完整财务汇报**
   - 最终答复必须严格依据脚本返回值，清晰列明：
     1. **总页数与拆出凭证数**，以及各币种**原始总金额与去重后净报销金额**；
     2. **重复报销预警列表**（`duplicate_invoice_no` / `duplicate_file_hash`，若为 0 则明确说明无重复）；
     3. **待 OCR 扫描页清单**（`needs_ocr_pages`，提醒人工核对，确认未丢页）；
     4. **输出产物路径**（拆分 PDF 目录、`.xlsx` / `.csv` / `.md` / `.json` 路径；若处于 `--dry-run` 或对话文本模式，则展示命名预览与台账明细表）。

## 常用命令示例

```bash
# 1. 对话粘贴的多张发票文本：直接预览拆分命名、查重预警与 Markdown 财务台账
python run_invoicesplit.py --stdin --filename "dec_vouchers.txt" <<'EOF'
电子发票（普通发票）
发票号码：26442000000012345678
开票日期：2026年12月01日
销售方名称：深圳顺丰泰森控股有限公司
价税合计（小写）¥128.50
---PAGE---
Invoice #INV-2026-009
Date: 2026-12-03
Vendor: Acme Cloud Inc
Total: $49.99
EOF

# 2. 单个合并 PDF 先做 dry-run 预览（不写磁盘，直接输出 Markdown 汇总）
python run_invoicesplit.py --file "./raw_invoices/2026_12_merged.pdf" --dry-run

# 3. 单个合并 PDF 正式拆分 + 自定义命名模板 + 生成 Excel(.xlsx) + UTF-8-BOM CSV + Markdown 报告
python run_invoicesplit.py \
  --file "./raw_invoices/2026_12_merged.pdf" \
  --template "{date}_{seller}_{amount}_{invoice_no}" \
  --out-dir "./reimbursement_out/pdfs" \
  --out-xlsx "./reimbursement_out/reimbursement_ledger.xlsx" \
  --out-csv "./reimbursement_out/reimbursement_ledger.csv" \
  --out-md-report "./reimbursement_out/reimbursement_summary.md" \
  --out-json "./reimbursement_out/reimbursement_ledger.json"

# 4. 整目录批量整理 + 重复报销查重（输出目录严格与源目录隔离）
python run_invoicesplit.py \
  --dir "./raw_invoices" \
  --out-dir "./reimbursement_out/pdfs" \
  --out-xlsx "./reimbursement_out/monthly_ledger.xlsx" \
  --out-csv "./reimbursement_out/monthly_ledger.csv"
```
