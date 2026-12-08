"""Reimbursement ledger exporters: formatted Excel (.xlsx), UTF-8-BOM CSV, Markdown & JSON.

Uses MIT-licensed ``openpyxl`` when installed; gracefully skips ``.xlsx`` with a clear message
in zero-pip environments while always emitting Excel-safe UTF-8-BOM ``.csv``, Markdown, and JSON.
"""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from typing import Any

from .splitter import BatchSplitResult, VoucherGroup

LEDGER_HEADERS = [
    "序号",
    "拆分文件名",
    "凭证类型",
    "开票日期",
    "销售方名称",
    "购买方名称",
    "币种",
    "价税合计",
    "税额",
    "发票号码",
    "发票代码",
    "来源文件",
    "页码范围",
    "页数",
    "状态/预警",
]


def _page_range_label(page_numbers: list[int]) -> str:
    if not page_numbers:
        return ""
    if len(page_numbers) == 1:
        return f"P{page_numbers[0]}"
    return f"P{page_numbers[0]}-P{page_numbers[-1]}"


def _status_label(v: VoucherGroup) -> str:
    flags: list[str] = []
    if v.is_duplicate:
        flags.append(f"DUPLICATE({v.duplicate_reason})")
    if v.needs_ocr:
        flags.append("NEEDS_OCR")
    if not flags:
        return "OK"
    return " | ".join(flags)


def _display_width(value: Any) -> int:
    text = str(value or "")
    width = 0
    for ch in text:
        width += 2 if ord(ch) > 127 else 1
    return width


def _build_workbook(result: BatchSplitResult):
    import openpyxl  # type: ignore[import-not-found]
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side  # type: ignore[import-not-found]
    from openpyxl.utils import get_column_letter  # type: ignore[import-not-found]

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "报销凭证明细"

    header_fill = PatternFill(fill_type="solid", fgColor="1F4E78")
    header_font = Font(bold=True, color="FFFFFF", size=11)
    total_fill = PatternFill(fill_type="solid", fgColor="D9E1F2")
    total_font = Font(bold=True, color="1F4E78", size=11)
    dup_fill = PatternFill(fill_type="solid", fgColor="FCE4D6")
    ocr_fill = PatternFill(fill_type="solid", fgColor="FFF2CC")
    thin_side = Side(style="thin", color="D9D9D9")
    cell_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    ws.append(LEDGER_HEADERS)
    for col_idx in range(1, len(LEDGER_HEADERS) + 1):
        c = ws.cell(row=1, column=col_idx)
        c.fill = header_fill
        c.font = header_font
        c.alignment = Alignment(horizontal="center", vertical="center")
        c.border = cell_border
    ws.row_dimensions[1].height = 24
    ws.freeze_panes = "A2"

    for v in result.vouchers:
        row_values = [
            v.voucher_id,
            v.suggested_filename,
            v.voucher_type,
            v.issue_date or "",
            v.seller or "",
            v.buyer or "",
            v.currency or "CNY",
            v.amount if v.amount is not None else None,
            v.tax_amount if v.tax_amount is not None else None,
            v.invoice_no or "",
            v.invoice_code or "",
            v.source_file,
            _page_range_label(v.page_numbers),
            v.page_count,
            _status_label(v),
        ]
        ws.append(row_values)
        r_idx = ws.max_row
        row_fill = dup_fill if v.is_duplicate else (ocr_fill if v.needs_ocr else None)
        for col_idx in range(1, len(LEDGER_HEADERS) + 1):
            c = ws.cell(row=r_idx, column=col_idx)
            c.border = cell_border
            if row_fill is not None:
                c.fill = row_fill
            if col_idx in {8, 9} and c.value is not None:
                c.number_format = "#,##0.00"
                c.alignment = Alignment(horizontal="right", vertical="center")
            elif col_idx in {1, 4, 7, 13, 14}:
                c.alignment = Alignment(horizontal="center", vertical="center")
            else:
                c.alignment = Alignment(horizontal="left", vertical="center")

    last_data_row = ws.max_row
    total_row_idx = last_data_row + 1
    if result.vouchers:
        amt_formula = f"=SUM(H2:H{last_data_row})"
        tax_formula = f"=SUM(I2:I{last_data_row})"
        page_formula = f"=SUM(N2:N{last_data_row})"
    else:
        amt_formula = "=SUM(H2:H2)"
        tax_formula = "=SUM(I2:I2)"
        page_formula = "=SUM(N2:N2)"

    ws.append(
        [
            "合计",
            f"共 {result.voucher_count} 张凭证",
            "",
            "",
            "",
            "",
            "/".join(result.total_amount_by_currency.keys()) or "CNY",
            amt_formula,
            tax_formula,
            "",
            "",
            "",
            "",
            page_formula,
            f"重复:{len(result.duplicate_warnings)} | 待OCR:{len(result.needs_ocr_pages)}",
        ]
    )
    for col_idx in range(1, len(LEDGER_HEADERS) + 1):
        c = ws.cell(row=total_row_idx, column=col_idx)
        c.fill = total_fill
        c.font = total_font
        c.border = cell_border
        if col_idx in {8, 9}:
            c.number_format = "#,##0.00"
            c.alignment = Alignment(horizontal="right", vertical="center")

    # Auto-fit column widths
    for col_idx in range(1, len(LEDGER_HEADERS) + 1):
        col_letter = get_column_letter(col_idx)
        max_w = _display_width(LEDGER_HEADERS[col_idx - 1])
        for row_idx in range(2, ws.max_row + 1):
            val = ws.cell(row=row_idx, column=col_idx).value
            if isinstance(val, str) and val.startswith("="):
                w = 14
            else:
                w = _display_width(val)
            if w > max_w:
                max_w = w
        ws.column_dimensions[col_letter].width = min(max(max_w + 4, 10), 48)

    # Sheet 2: Currency & Risk Summary
    ws_sum = wb.create_sheet(title="币种与风控汇总")
    ws_sum.append(["币种", "凭证数量", "原始总金额（含重复）", "去重后净金额"])
    for col_idx in range(1, 5):
        c = ws_sum.cell(row=1, column=col_idx)
        c.fill = header_fill
        c.font = header_font
        c.alignment = Alignment(horizontal="center", vertical="center")

    currencies = sorted(
        set(result.total_amount_by_currency.keys()) | set(result.unique_amount_by_currency.keys())
    )
    for cur in currencies:
        cnt = sum(1 for v in result.vouchers if (v.currency or "CNY").upper() == cur and v.amount is not None)
        ws_sum.append(
            [
                cur,
                cnt,
                result.total_amount_by_currency.get(cur, 0.0),
                result.unique_amount_by_currency.get(cur, 0.0),
            ]
        )
        r = ws_sum.max_row
        ws_sum.cell(row=r, column=3).number_format = "#,##0.00"
        ws_sum.cell(row=r, column=4).number_format = "#,##0.00"

    ws_sum.append([])
    ws_sum.append(["风险类别", "凭证ID", "发票号码", "来源文件与说明"])
    risk_header_row = ws_sum.max_row
    for col_idx in range(1, 5):
        c = ws_sum.cell(row=risk_header_row, column=col_idx)
        c.fill = header_fill
        c.font = header_font

    for w in result.duplicate_warnings:
        ws_sum.append([w.get("type", "duplicate"), w.get("voucher_id") or "", w.get("invoice_no") or "", w.get("message", "")])
        for col_idx in range(1, 5):
            ws_sum.cell(row=ws_sum.max_row, column=col_idx).fill = dup_fill

    for item in result.needs_ocr_pages:
        ws_sum.append(
            [
                "needs_ocr",
                item.get("voucher_id"),
                "",
                f"{item.get('source_file')} P{item.get('page_index')} ({item.get('suggested_filename')}) 低文本扫描页",
            ]
        )
        for col_idx in range(1, 5):
            ws_sum.cell(row=ws_sum.max_row, column=col_idx).fill = ocr_fill

    for col_idx in range(1, 5):
        col_letter = get_column_letter(col_idx)
        max_w = max(
            (_display_width(ws_sum.cell(row=r, column=col_idx).value) for r in range(1, ws_sum.max_row + 1)),
            default=12,
        )
        ws_sum.column_dimensions[col_letter].width = min(max(max_w + 4, 14), 60)

    return wb


def export_ledger_xlsx_bytes(result: BatchSplitResult) -> bytes | None:
    """Return formatted .xlsx bytes via openpyxl, or None if openpyxl is not installed."""
    try:
        wb = _build_workbook(result)
    except ImportError:
        return None
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_ledger_xlsx(result: BatchSplitResult, out_path: Path | str) -> dict[str, Any]:
    """Write a formatted .xlsx reimbursement ledger; gracefully skip if openpyxl is unavailable."""
    dest = Path(out_path)
    try:
        wb = _build_workbook(result)
    except ImportError:
        return {
            "written": False,
            "skipped": True,
            "path": str(dest),
            "reason": "openpyxl (MIT) is not installed in this environment; fell back to UTF-8-BOM CSV / Markdown ledger.",
        }

    dest.parent.mkdir(parents=True, exist_ok=True)
    wb.save(dest)
    return {
        "written": True,
        "skipped": False,
        "path": str(dest),
        "rows": len(result.vouchers),
    }


def export_ledger_csv(result: BatchSplitResult, out_path: Path | str | None = None) -> str:
    """Render an Excel-safe UTF-8-BOM CSV reimbursement ledger (optionally writing to disk)."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(LEDGER_HEADERS)

    for v in result.vouchers:
        writer.writerow(
            [
                v.voucher_id,
                v.suggested_filename,
                v.voucher_type,
                v.issue_date,
                v.seller,
                v.buyer,
                v.currency,
                f"{v.amount:.2f}" if v.amount is not None else "",
                f"{v.tax_amount:.2f}" if v.tax_amount is not None else "",
                v.invoice_no,
                v.invoice_code,
                v.source_file,
                _page_range_label(v.page_numbers),
                v.page_count,
                _status_label(v),
            ]
        )

    # Summary row per currency
    for cur, amt in result.total_amount_by_currency.items():
        uniq = result.unique_amount_by_currency.get(cur, 0.0)
        writer.writerow(
            [
                "合计",
                f"币种汇总({cur})",
                "",
                "",
                "",
                "",
                cur,
                f"{amt:.2f}",
                "",
                "",
                "",
                "",
                "",
                result.total_pages,
                f"去重净额:{uniq:.2f} | 重复预警:{len(result.duplicate_warnings)} | 待OCR:{len(result.needs_ocr_pages)}",
            ]
        )

    csv_with_bom = "\ufeff" + buf.getvalue()
    if out_path is not None:
        dest = Path(out_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(csv_with_bom.encode("utf-8"))
    return csv_with_bom


def export_ledger_json(result: BatchSplitResult, out_path: Path | str | None = None) -> str:
    """Serialize BatchSplitResult to formatted JSON (optionally writing to disk)."""
    text = json.dumps(result.to_dict(), ensure_ascii=False, indent=2)
    if out_path is not None:
        dest = Path(out_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text + "\n", encoding="utf-8")
    return text


def render_ledger_markdown(result: BatchSplitResult) -> str:
    """Render a comprehensive Markdown reimbursement ledger & risk report."""
    lines: list[str] = [
        "# InvoiceSplit Pro — 报销凭证拆分与财务台账汇总",
        "",
        f"- **来源文件数**：`{len(result.source_files)}` ({', '.join(result.source_files) or '无'})",
        f"- **总页数 / 拆分凭证数**：`{result.total_pages}` 页 → **`{result.voucher_count}`** 张独立凭证",
        f"- **重复发票预警**：`{len(result.duplicate_warnings)}` 项",
        f"- **待 OCR 扫描页 (`needs_ocr`)**：`{len(result.needs_ocr_pages)}` 页",
        f"- **运行模式**：`{'DRY-RUN 预览（未写出 PDF）' if result.dry_run else '标准拆分模式'}`",
        "",
        "## 币种金额汇总",
        "",
    ]

    if result.total_amount_by_currency:
        lines.extend(
            [
                "| 币种 | 原始总金额（含重复） | 去重后净报销金额 |",
                "| :--- | ---: | ---: |",
            ]
        )
        for cur, total_amt in result.total_amount_by_currency.items():
            uniq_amt = result.unique_amount_by_currency.get(cur, 0.0)
            lines.append(f"| `{cur}` | `{total_amt:,.2f}` | **`{uniq_amt:,.2f}`** |")
    else:
        lines.append("_未识别到有效数值金额（请检查是否全为扫描件 `needs_ocr`）。_")

    if result.duplicate_warnings:
        lines.extend(["", "## ⚠️ 重复报销预警（Duplicate Reimbursement Alerts）", ""])
        for w in result.duplicate_warnings:
            lines.append(f"- **`{w['type']}`**：{w['message']}")

    if result.needs_ocr_pages:
        lines.extend(["", "## 🔍 待 OCR 扫描页清单（`needs_ocr=True`）", ""])
        for item in result.needs_ocr_pages:
            lines.append(
                f"- 凭证 `#{item['voucher_id']}` | `{item['source_file']}` 第 `{item['page_index']}` 页 "
                f"→ `{item['suggested_filename']}`（文本字符 `<15`，已原样保留，请人工/OCR 复核）"
            )

    lines.extend(
        [
            "",
            "## 报销凭证明细表",
            "",
            "| # | 拆分文件名 | 凭证类型 | 开票日期 | 销售方 | 币种 | 价税合计 | 发票号码 | 页码 | 状态 |",
            "| :---: | :--- | :--- | :---: | :--- | :---: | ---: | :--- | :---: | :--- |",
        ]
    )
    for v in result.vouchers:
        amt_str = f"{v.amount:,.2f}" if v.amount is not None else "待核"
        seller_safe = (v.seller or "—").replace("|", "/")
        fname_safe = v.suggested_filename.replace("|", "/")
        lines.append(
            f"| {v.voucher_id} | `{fname_safe}` | {v.voucher_type} | {v.issue_date or '—'} | "
            f"{seller_safe} | {v.currency} | {amt_str} | `{v.invoice_no or '—'}` | "
            f"{_page_range_label(v.page_numbers)} ({v.page_count}p) | `{_status_label(v)}` |"
        )

    return "\n".join(lines) + "\n"
