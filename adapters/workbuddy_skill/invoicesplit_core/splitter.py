"""Smart voucher boundary grouping, safe filename templating, duplicate detection & PDF splitting.

Strictly read-only on source files and directories. Uses BSD-3-Clause ``pypdf.PdfWriter``
for lossless page splitting when writing physical ``.pdf`` vouchers.
"""

from __future__ import annotations

import io
import re
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .extractor import PageExtraction, extract_source

DEFAULT_NAMING_TEMPLATE = "{date}_{seller}_{amount}_{invoice_no}"

_ILLEGAL_FILENAME_CHARS_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_WHITESPACE_RE = re.compile(r"\s+")
_MULTI_UNDERSCORE_RE = re.compile(r"_+")


@dataclass
class VoucherGroup:
    """One logical reimbursement voucher composed of one or more consecutive pages."""

    voucher_id: int
    source_file: str
    page_numbers: list[int]
    page_count: int
    invoice_no: str = ""
    invoice_code: str = ""
    issue_date: str = ""
    amount: float | None = None
    tax_amount: float | None = None
    currency: str = "CNY"
    seller: str = ""
    buyer: str = ""
    voucher_type: str = "报销凭证"
    needs_ocr: bool = False
    is_duplicate: bool = False
    duplicate_reason: str = ""
    duplicate_of_voucher_id: int | None = None
    suggested_filename: str = ""
    output_path: str = ""
    source_sha256: str = ""
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class BatchSplitResult:
    """Aggregated batch result across one or more PDF/text voucher sources."""

    source_files: list[str]
    total_pages: int
    voucher_count: int
    vouchers: list[VoucherGroup]
    total_amount_by_currency: dict[str, float]
    unique_amount_by_currency: dict[str, float]
    duplicate_warnings: list[dict[str, Any]]
    needs_ocr_pages: list[dict[str, Any]]
    dry_run: bool = False
    written_pdfs: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_files": list(self.source_files),
            "total_pages": self.total_pages,
            "voucher_count": self.voucher_count,
            "total_amount_by_currency": dict(self.total_amount_by_currency),
            "unique_amount_by_currency": dict(self.unique_amount_by_currency),
            "duplicate_count": len(self.duplicate_warnings),
            "duplicate_warnings": list(self.duplicate_warnings),
            "needs_ocr_count": len(self.needs_ocr_pages),
            "needs_ocr_pages": list(self.needs_ocr_pages),
            "dry_run": self.dry_run,
            "written_pdfs": list(self.written_pdfs),
            "vouchers": [v.to_dict() for v in self.vouchers],
        }


class _SafeFormatDict(dict):
    def __missing__(self, key: str) -> str:
        return "unknown"


def sanitize_filename_segment(value: str, *, max_len: int = 36, fallback: str = "unknown") -> str:
    """Strip illegal OS path characters, normalize whitespace, and safely truncate."""
    cleaned = _ILLEGAL_FILENAME_CHARS_RE.sub("", str(value or ""))
    cleaned = cleaned.replace("..", "")
    cleaned = _WHITESPACE_RE.sub("_", cleaned.strip())
    cleaned = _MULTI_UNDERSCORE_RE.sub("_", cleaned)
    cleaned = cleaned.strip("._- ")
    if not cleaned:
        return fallback
    if max_len > 0 and len(cleaned) > max_len:
        cleaned = cleaned[:max_len].rstrip("._- ")
    return cleaned or fallback


def format_amount_token(amount: float | None, currency: str = "CNY") -> str:
    """Render a filesystem-safe amount token for invoice filenames."""
    if amount is None:
        return "待核金额"
    cur = (currency or "CNY").upper()
    if cur == "CNY":
        return f"{amount:.2f}元"
    return f"{cur}{amount:.2f}"


def render_voucher_filename(
    voucher: VoucherGroup,
    *,
    template: str = DEFAULT_NAMING_TEMPLATE,
    used_names: set[str] | None = None,
    ext: str = ".pdf",
) -> str:
    """Render a collision-free, cross-platform safe filename from a naming template."""
    page_tag = (
        f"P{voucher.page_numbers[0]}"
        if len(voucher.page_numbers) == 1
        else f"P{voucher.page_numbers[0]}-P{voucher.page_numbers[-1]}"
    )

    date_val = voucher.issue_date or "未知日期"
    if voucher.needs_ocr:
        seller_val = voucher.seller or "待OCR扫描件"
        inv_val = voucher.invoice_no or page_tag
    else:
        seller_val = voucher.seller or voucher.voucher_type or "未知销售方"
        inv_val = voucher.invoice_no or f"V{voucher.voucher_id:03d}_{page_tag}"

    ctx = _SafeFormatDict(
        date=sanitize_filename_segment(date_val, max_len=16, fallback="未知日期"),
        seller=sanitize_filename_segment(seller_val, max_len=24, fallback="未知销售方"),
        buyer=sanitize_filename_segment(voucher.buyer or "未知购买方", max_len=24, fallback="未知购买方"),
        amount=sanitize_filename_segment(
            format_amount_token(voucher.amount, voucher.currency),
            max_len=24,
            fallback="待核金额",
        ),
        amount_raw=f"{voucher.amount:.2f}" if voucher.amount is not None else "0.00",
        currency=sanitize_filename_segment(voucher.currency or "CNY", max_len=8, fallback="CNY"),
        invoice_no=sanitize_filename_segment(inv_val, max_len=32, fallback=page_tag),
        invoice_code=sanitize_filename_segment(voucher.invoice_code or "无代码", max_len=20, fallback="无代码"),
        voucher_type=sanitize_filename_segment(voucher.voucher_type or "报销凭证", max_len=20, fallback="报销凭证"),
        voucher_id=f"{voucher.voucher_id:03d}",
        pages=page_tag,
        source_stem=sanitize_filename_segment(Path(voucher.source_file).stem, max_len=24, fallback="source"),
    )

    tpl = (template or DEFAULT_NAMING_TEMPLATE).strip()
    if tpl.lower().endswith(ext.lower()):
        tpl = tpl[: -len(ext)]

    try:
        rendered = tpl.format_map(ctx)
    except Exception:
        rendered = DEFAULT_NAMING_TEMPLATE.format_map(ctx)

    base = sanitize_filename_segment(rendered, max_len=120, fallback=f"voucher_{voucher.voucher_id:03d}")
    candidate = f"{base}{ext}"

    if used_names is not None:
        key = candidate.lower()
        if key in used_names:
            suffix = 2
            while f"{base}_{suffix}{ext}".lower() in used_names:
                suffix += 1
            candidate = f"{base}_{suffix}{ext}"
        used_names.add(candidate.lower())

    return candidate


def _should_merge_with_current(current: VoucherGroup, page: PageExtraction) -> bool:
    if current.needs_ocr or page.needs_ocr:
        return False
    # Case 1: Consecutive pages carry the exact same non-empty invoice number
    if current.invoice_no and page.invoice_no:
        return current.invoice_no.strip().lower() == page.invoice_no.strip().lower()
    # Case 2: Explicit continuation page (续页 / 销货清单 / Page 2 of N)
    if page.is_continuation and (not page.invoice_no or not current.invoice_no):
        return True
    return False


def group_pages_into_vouchers(
    pages: list[PageExtraction],
    *,
    merge_same_invoice: bool = True,
    source_sha256: str = "",
    start_voucher_id: int = 1,
) -> list[VoucherGroup]:
    """Group extracted pages into logical VoucherGroup objects."""
    groups: list[VoucherGroup] = []
    next_id = start_voucher_id

    for page in pages:
        if merge_same_invoice and groups and _should_merge_with_current(groups[-1], page):
            grp = groups[-1]
            grp.page_numbers.append(page.page_index)
            grp.page_count = len(grp.page_numbers)
            if not grp.invoice_no and page.invoice_no:
                grp.invoice_no = page.invoice_no
            if not grp.invoice_code and page.invoice_code:
                grp.invoice_code = page.invoice_code
            if not grp.issue_date and page.issue_date:
                grp.issue_date = page.issue_date
            if grp.amount is None and page.amount is not None:
                grp.amount = page.amount
                grp.currency = page.currency
            if grp.tax_amount is None and page.tax_amount is not None:
                grp.tax_amount = page.tax_amount
            if not grp.seller and page.seller:
                grp.seller = page.seller
            if not grp.buyer and page.buyer:
                grp.buyer = page.buyer
            if page.is_continuation and "多页续页自动合并" not in grp.notes:
                grp.notes.append("多页续页自动合并")
            elif "同发票号多页自动合并" not in grp.notes:
                grp.notes.append("同发票号多页自动合并")
        else:
            notes: list[str] = []
            if page.needs_ocr:
                notes.append("低文本扫描页(needs_ocr)，已原样保留供人工/OCR复核")
            grp = VoucherGroup(
                voucher_id=next_id,
                source_file=page.source_file,
                page_numbers=[page.page_index],
                page_count=1,
                invoice_no=page.invoice_no,
                invoice_code=page.invoice_code,
                issue_date=page.issue_date,
                amount=page.amount,
                tax_amount=page.tax_amount,
                currency=page.currency,
                seller=page.seller,
                buyer=page.buyer,
                voucher_type=page.voucher_type,
                needs_ocr=page.needs_ocr,
                source_sha256=source_sha256,
                notes=notes,
            )
            groups.append(grp)
            next_id += 1

    return groups


def detect_duplicates(
    vouchers: list[VoucherGroup],
    *,
    file_hashes: dict[str, list[str]] | None = None,
) -> list[dict[str, Any]]:
    """Flag duplicate invoice numbers across separate vouchers AND exact SHA-256 duplicate files."""
    warnings: list[dict[str, Any]] = []

    # 1. Exact duplicate source files by SHA-256
    duplicate_files: dict[str, str] = {}
    if file_hashes:
        for sha, names in file_hashes.items():
            if len(names) > 1:
                first_name = names[0]
                for dup_name in names[1:]:
                    duplicate_files[dup_name] = first_name
                    warnings.append(
                        {
                            "type": "duplicate_file_hash",
                            "sha256": sha,
                            "source_file": dup_name,
                            "duplicate_of_file": first_name,
                            "invoice_no": "",
                            "voucher_id": None,
                            "duplicate_of_voucher_id": None,
                            "page_numbers": [],
                            "message": f"检测到完全相同的重复文件：{dup_name} 与 {first_name} SHA-256 一致 ({sha[:12]}...)",
                        }
                    )

    # 2. Duplicate invoice numbers across separate vouchers
    seen_invoice_no: dict[str, VoucherGroup] = {}
    for v in vouchers:
        reasons: list[str] = []
        if v.source_file in duplicate_files:
            reasons.append("duplicate_file_hash")
            note = f"来源文件与 {duplicate_files[v.source_file]} 哈希完全一致"
            if note not in v.notes:
                v.notes.append(note)

        norm_no = v.invoice_no.strip().lower()
        if norm_no:
            if norm_no in seen_invoice_no:
                first = seen_invoice_no[norm_no]
                reasons.append("duplicate_invoice_no")
                v.duplicate_of_voucher_id = first.voucher_id
                note = f"疑似重复报销：发票号码 {v.invoice_no} 与凭证 #{first.voucher_id} ({first.source_file} P{first.page_numbers[0]}) 重复"
                if note not in v.notes:
                    v.notes.append(note)
                warnings.append(
                    {
                        "type": "duplicate_invoice_no",
                        "voucher_id": v.voucher_id,
                        "duplicate_of_voucher_id": first.voucher_id,
                        "invoice_no": v.invoice_no,
                        "source_file": v.source_file,
                        "page_numbers": list(v.page_numbers),
                        "amount": v.amount,
                        "currency": v.currency,
                        "message": note,
                    }
                )
            else:
                seen_invoice_no[norm_no] = v

        if reasons:
            v.is_duplicate = True
            v.duplicate_reason = "+".join(reasons)

    return warnings


def validate_output_not_in_source(output_path: Path, source_paths: list[Path]) -> None:
    """Refuse writing outputs into or overwriting any source file or source directory."""
    resolved_out = output_path.resolve()
    for src in source_paths:
        resolved_src = src.resolve()
        if resolved_out == resolved_src:
            raise ValueError(
                f"Safety guard: output path ({output_path}) cannot equal source path ({src}). "
                f"Use a dedicated output directory outside the source folder."
            )
        src_dir = resolved_src if resolved_src.is_dir() else resolved_src.parent
        if resolved_out == src_dir or src_dir in resolved_out.parents:
            raise ValueError(
                f"Safety guard: output path ({output_path}) must NOT be inside source directory ({src_dir}). "
                f"Choose a separate output directory to keep source invoices strictly read-only."
            )


def _write_split_pdf(pdf_bytes: bytes, page_numbers: list[int], dest_path: Path) -> None:
    try:
        import pypdf  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "Writing split PDF files requires 'pypdf' (BSD-3-Clause). Install with `pip install pypdf`."
        ) from exc

    reader = pypdf.PdfReader(io.BytesIO(pdf_bytes))
    writer = pypdf.PdfWriter()
    for page_num in page_numbers:
        writer.add_page(reader.pages[page_num - 1])
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    with dest_path.open("wb") as fh:
        writer.write(fh)


def split_pdf_vouchers(
    sources: list[Path | str | tuple[str, bytes | str]],
    *,
    naming_template: str = DEFAULT_NAMING_TEMPLATE,
    merge_same_invoice: bool = True,
    out_dir: Path | str | None = None,
    dry_run: bool = False,
    protected_source_paths: list[Path] | None = None,
) -> BatchSplitResult:
    """Extract, group, deduplicate, rename, and optionally split one or more PDF/text voucher sources."""
    source_paths_to_protect: list[Path] = list(protected_source_paths or [])
    resolved_inputs: list[tuple[str, bytes | str, Path | None]] = []

    for item in sources:
        if isinstance(item, tuple):
            fname, payload = item
            resolved_inputs.append((str(fname), payload, None))
        else:
            p = Path(item)
            if p.is_file():
                source_paths_to_protect.append(p)
                resolved_inputs.append((p.name, p.read_bytes(), p))
            elif p.is_dir():
                source_paths_to_protect.append(p)
                for child in sorted(p.rglob("*.pdf")):
                    if child.is_file():
                        rel_name = str(child.relative_to(p))
                        resolved_inputs.append((rel_name, child.read_bytes(), child))
            else:
                # Inline text string
                resolved_inputs.append(("inline.txt", str(item), None))

    out_dir_path = Path(out_dir) if out_dir is not None else None
    if out_dir_path is not None and not dry_run and source_paths_to_protect:
        validate_output_not_in_source(out_dir_path, source_paths_to_protect)

    all_vouchers: list[VoucherGroup] = []
    source_files: list[str] = []
    file_hashes: dict[str, list[str]] = defaultdict(list)
    pdf_bytes_by_voucher_id: dict[int, bytes] = {}
    total_pages = 0
    next_voucher_id = 1

    for fname, payload, _path in resolved_inputs:
        pages, sha256, pdf_bytes = extract_source(payload, filename=fname)
        source_files.append(fname)
        file_hashes[sha256].append(fname)
        total_pages += len(pages)

        groups = group_pages_into_vouchers(
            pages,
            merge_same_invoice=merge_same_invoice,
            source_sha256=sha256,
            start_voucher_id=next_voucher_id,
        )
        if pdf_bytes is not None:
            for g in groups:
                pdf_bytes_by_voucher_id[g.voucher_id] = pdf_bytes
        all_vouchers.extend(groups)
        next_voucher_id += len(groups)

    duplicate_warnings = detect_duplicates(all_vouchers, file_hashes=dict(file_hashes))

    used_names: set[str] = set()
    written_pdfs: list[str] = []
    needs_ocr_pages: list[dict[str, Any]] = []
    total_by_currency: dict[str, float] = defaultdict(float)
    unique_by_currency: dict[str, float] = defaultdict(float)

    if out_dir_path is not None and not dry_run:
        out_dir_path.mkdir(parents=True, exist_ok=True)

    for v in all_vouchers:
        v.suggested_filename = render_voucher_filename(
            v,
            template=naming_template,
            used_names=used_names,
            ext=".pdf",
        )
        if v.amount is not None:
            cur = (v.currency or "CNY").upper()
            total_by_currency[cur] = round(total_by_currency[cur] + v.amount, 2)
            if not v.is_duplicate:
                unique_by_currency[cur] = round(unique_by_currency[cur] + v.amount, 2)

        if v.needs_ocr:
            for pnum in v.page_numbers:
                needs_ocr_pages.append(
                    {
                        "voucher_id": v.voucher_id,
                        "source_file": v.source_file,
                        "page_index": pnum,
                        "suggested_filename": v.suggested_filename,
                    }
                )

        if out_dir_path is not None and not dry_run:
            pdf_bytes = pdf_bytes_by_voucher_id.get(v.voucher_id)
            if pdf_bytes is not None:
                dest = out_dir_path / v.suggested_filename
                _write_split_pdf(pdf_bytes, v.page_numbers, dest)
                v.output_path = str(dest)
                written_pdfs.append(str(dest))

    return BatchSplitResult(
        source_files=source_files,
        total_pages=total_pages,
        voucher_count=len(all_vouchers),
        vouchers=all_vouchers,
        total_amount_by_currency=dict(sorted(total_by_currency.items())),
        unique_amount_by_currency=dict(sorted(unique_by_currency.items())),
        duplicate_warnings=duplicate_warnings,
        needs_ocr_pages=needs_ocr_pages,
        dry_run=dry_run,
        written_pdfs=written_pdfs,
    )
