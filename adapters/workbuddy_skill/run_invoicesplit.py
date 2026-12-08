#!/usr/bin/env python3
"""WorkBuddy Skill & Offline CLI entrypoint for InvoiceSplit Pro (v1.0.0).

100% local, read-only bilingual PDF/text/JSON invoice splitter, renamer,
duplicate reimbursement detector, and Excel/CSV/Markdown ledger generator.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
for _p in (_HERE, _HERE.parent.parent / "core"):
    if (_p / "invoicesplit_core").is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from invoicesplit_core import (  # noqa: E402
    DEFAULT_NAMING_TEMPLATE,
    export_ledger_csv,
    export_ledger_json,
    export_ledger_xlsx,
    render_ledger_markdown,
    split_pdf_vouchers,
    validate_output_not_in_source,
)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="invoicesplit-pro-skill",
        description="InvoiceSplit Pro — Bilingual PDF Invoice Splitter, Auto-Renamer & Reimbursement Ledger",
    )
    ap.add_argument("--file", help="Single PDF, plain-text, or JSON voucher file")
    ap.add_argument("--dir", help="Directory containing PDF invoices for batch processing")
    ap.add_argument("--text", help="Inline invoice text (use ---PAGE--- between pages) or JSON voucher list")
    ap.add_argument("--stdin", action="store_true", help="Read invoice text or JSON voucher list from stdin")
    ap.add_argument("--filename", default="inline_vouchers.txt", help="Filename hint for --text or --stdin")
    ap.add_argument(
        "--template",
        default=DEFAULT_NAMING_TEMPLATE,
        help=f"Safe output filename template (default: {DEFAULT_NAMING_TEMPLATE})",
    )
    ap.add_argument(
        "--no-merge",
        action="store_true",
        help="Disable merging consecutive pages with same invoice_no or continuation markers",
    )
    ap.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview grouping, renamed filenames, totals, and warnings without writing split PDFs",
    )
    ap.add_argument("--out-dir", help="Output directory for split PDFs (MUST be outside source directory)")
    ap.add_argument("--out-xlsx", help="Output path for formatted Excel ledger (.xlsx)")
    ap.add_argument("--out-csv", help="Output path for Excel-safe UTF-8-BOM CSV ledger (.csv)")
    ap.add_argument("--out-json", help="Output path for structured JSON ledger (.json)")
    ap.add_argument("--out-md-report", help="Output path for Markdown financial summary report (.md)")
    ap.add_argument(
        "--stdout-format",
        choices=["auto", "markdown", "json"],
        default="auto",
        help="Stdout format: auto (markdown if no output files written, else JSON summary)",
    )
    args = ap.parse_args(argv)

    if not any([args.file, args.dir, args.text is not None, args.stdin]):
        ap.error("Provide at least one of --file, --dir, --text, or --stdin")

    sources: list[Path | str | tuple[str, bytes | str]] = []
    protected_paths: list[Path] = []

    if args.file:
        p = Path(args.file)
        if not p.is_file():
            ap.error(f"Input file not found: {p}")
        sources.append(p)
        protected_paths.append(p)

    if args.dir:
        d = Path(args.dir)
        if not d.is_dir():
            ap.error(f"Input directory not found: {d}")
        pdf_files = sorted(c for c in d.rglob("*.pdf") if c.is_file())
        if not pdf_files:
            ap.error(f"No .pdf files found in directory: {d}")
        sources.append(d)
        protected_paths.append(d)

    if args.text is not None:
        if not args.text.strip():
            ap.error("--text received empty content")
        sources.append((args.filename, args.text))

    if args.stdin:
        stdin_text = sys.stdin.read()
        if not stdin_text.strip():
            ap.error("--stdin received empty input")
        sources.append((args.filename, stdin_text))

    # Enforce strict read-only protection on source directory for ALL output flags
    output_targets = [
        ("out-dir", args.out_dir),
        ("out-xlsx", args.out_xlsx),
        ("out-csv", args.out_csv),
        ("out-json", args.out_json),
        ("out-md-report", args.out_md_report),
    ]
    if protected_paths:
        for flag_name, raw_out in output_targets:
            if raw_out:
                try:
                    validate_output_not_in_source(Path(raw_out), protected_paths)
                except ValueError as exc:
                    ap.error(f"--{flag_name}: {exc}")

    try:
        result = split_pdf_vouchers(
            sources,
            naming_template=args.template,
            merge_same_invoice=not args.no_merge,
            out_dir=args.out_dir if (args.out_dir and not args.dry_run) else None,
            dry_run=bool(args.dry_run),
            protected_source_paths=protected_paths,
        )
    except Exception as exc:
        ap.error(str(exc))

    written: dict[str, Any] = {}
    if args.out_dir and not args.dry_run:
        written["out_dir"] = str(Path(args.out_dir))
        written["pdfs"] = list(result.written_pdfs)

    if args.out_xlsx:
        xlsx_info = export_ledger_xlsx(result, args.out_xlsx)
        written["out_xlsx"] = xlsx_info

    if args.out_csv:
        export_ledger_csv(result, args.out_csv)
        written["out_csv"] = str(Path(args.out_csv))

    if args.out_json:
        export_ledger_json(result, args.out_json)
        written["out_json"] = str(Path(args.out_json))

    md_report = render_ledger_markdown(result)
    if args.out_md_report:
        mp = Path(args.out_md_report)
        mp.parent.mkdir(parents=True, exist_ok=True)
        mp.write_text(md_report, encoding="utf-8")
        written["out_md_report"] = str(mp)

    use_markdown_stdout = (
        args.stdout_format == "markdown"
        or (args.stdout_format == "auto" and not written)
    )

    if use_markdown_stdout:
        print(md_report, end="")
    else:
        summary = {
            "status": "ok",
            "dry_run": result.dry_run,
            "source_files": result.source_files,
            "total_pages": result.total_pages,
            "voucher_count": result.voucher_count,
            "totals": result.total_amount_by_currency,
            "unique_totals": result.unique_amount_by_currency,
            "duplicates": result.duplicate_warnings,
            "needs_ocr_pages": result.needs_ocr_pages,
            "written": written,
            "vouchers": [v.to_dict() for v in result.vouchers],
        }
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
