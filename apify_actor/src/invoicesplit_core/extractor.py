"""Bilingual (Chinese + English) PDF / text / JSON invoice & reimbursement voucher extractor.

Uses MIT-licensed ``pdfplumber`` when available, falls back to BSD-3-Clause ``pypdf``,
and supports zero-dependency plain text (``---PAGE---`` / ``\\f``) and JSON voucher lists.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

LOW_TEXT_CHAR_THRESHOLD = 15

_MONTH_MAP = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}

_CURRENCY_SYMBOL_MAP = {
    "¥": "CNY",
    "￥": "CNY",
    "rmb": "CNY",
    "cny": "CNY",
    "元": "CNY",
    "$": "USD",
    "us$": "USD",
    "usd": "USD",
    "€": "EUR",
    "eur": "EUR",
    "£": "GBP",
    "gbp": "GBP",
    "hk$": "HKD",
    "hkd": "HKD",
    "jpy": "JPY",
}

_CONTINUATION_RE = re.compile(
    r"(?:"
    r"续\s*页"
    r"|销货清单"
    r"|详见销货清单"
    r"|清单续页"
    r"|Page\s+(?:[2-9]|[1-9]\d+)\s*(?:of|/)\s*\d+"
    r"|第\s*(?:[2-9]|[1-9]\d+)\s*页\s*(?:/|共)"
    r"|\(Continued\)"
    r"|Continued\s+from"
    r")",
    re.IGNORECASE,
)

_FIELD_STOP_RE = re.compile(
    r"\s*(?:"
    r"纳税人识别号|统一社会信用代码|税\s*号|购买方|购方|销售方|销方"
    r"|地址[、,，]?电话|开户行|发票号码|发票代码|开票日期|价税合计"
    r"|Tax\s*ID|VAT\s*ID|Invoice\s*(?:No|Number|#)|Date\s*:|Bill\s*To\s*:|Total\s*:"
    r").*$",
    re.IGNORECASE,
)

_PAGE_DELIMITER_RE = re.compile(r"(?:\r?\n\s*---\s*PAGE\s*---\s*\r?\n|\f)", re.IGNORECASE)


@dataclass
class PageExtraction:
    """Extracted metadata and text metrics for a single page or text voucher."""

    page_index: int
    source_file: str
    raw_text: str
    char_count: int
    needs_ocr: bool
    invoice_no: str = ""
    invoice_code: str = ""
    issue_date: str = ""
    amount: float | None = None
    tax_amount: float | None = None
    currency: str = "CNY"
    seller: str = ""
    buyer: str = ""
    voucher_type: str = "报销凭证"
    is_continuation: bool = False
    extraction_engine: str = "text"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _normalize_date(year: int, month: int, day: int) -> str:
    try:
        return datetime(year, month, day).strftime("%Y-%m-%d")
    except ValueError:
        return ""


def _parse_number(raw: str) -> float | None:
    cleaned = raw.replace(",", "").replace("，", "").strip()
    if not cleaned:
        return None
    try:
        val = float(cleaned)
    except ValueError:
        return None
    if val < 0 or val > 1e12:
        return None
    return round(val, 2)


def _detect_currency(token: str | None, full_text: str) -> str:
    if token:
        key = token.strip().lower()
        if key in _CURRENCY_SYMBOL_MAP:
            return _CURRENCY_SYMBOL_MAP[key]
    if re.search(r"(?:\bUSD\b|US\$|\$\s*\d)", full_text, re.IGNORECASE):
        return "USD"
    if re.search(r"(?:\bEUR\b|€\s*\d)", full_text, re.IGNORECASE):
        return "EUR"
    if re.search(r"(?:\bGBP\b|£\s*\d)", full_text, re.IGNORECASE):
        return "GBP"
    if re.search(r"(?:¥|￥|\bCNY\b|\bRMB\b|人民币|价税合计|发票号码)", full_text, re.IGNORECASE):
        return "CNY"
    return "CNY"


def _extract_invoice_no(text: str) -> str:
    # 1. Chinese explicit label (20-digit 数电票 or 8-20 digit traditional invoice)
    m = re.search(r"发票号码\s*[:：]?\s*([0-9]{8,20})\b", text)
    if m:
        return m.group(1)

    # 2. Chinese itinerary / receipt / bank slip ID
    m = re.search(r"(?:电子客票号码|印刷序号|回单编号|流水号|单据编号|凭证号)\s*[:：]?\s*([A-Za-z0-9\-]{6,26})\b", text)
    if m:
        return m.group(1)

    # 3. English Invoice # / No / Number
    m = re.search(
        r"(?:Invoice\s*(?:No\.?|Number|#)|Inv\.?\s*(?:No\.?|#)|Receipt\s*(?:No\.?|#)|Voucher\s*(?:No\.?|#))"
        r"\s*[:：#]?\s*([A-Za-z0-9][A-Za-z0-9\-_/]{2,31})\b",
        text,
        re.IGNORECASE,
    )
    if m:
        cand = m.group(1).strip()
        if cand.lower() not in {"date", "total", "amount", "vendor", "from", "to"}:
            return cand

    # 4. Standalone 20-digit China 数电票 number (commonly starts with 2-digit year 20-29)
    m = re.search(r"(?<!\d)(2[0-9]{19})(?!\d)", text)
    if m:
        return m.group(1)

    return ""


def _extract_invoice_code(text: str) -> str:
    m = re.search(r"发票代码\s*[:：]?\s*([0-9]{10,12})\b", text)
    return m.group(1) if m else ""


def _parse_date_string(fragment: str) -> str:
    # YYYY年MM月DD日
    m = re.search(r"(20\d{2}|19\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日", fragment)
    if m:
        return _normalize_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))

    # YYYY-MM-DD or YYYY/MM/DD or YYYY.MM.DD
    m = re.search(r"\b(20\d{2}|19\d{2})[-/.](\d{1,2})[-/.](\d{1,2})\b", fragment)
    if m:
        return _normalize_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))

    # Month DD, YYYY (e.g. Dec 03, 2026)
    m = re.search(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2}),?\s+(20\d{2}|19\d{2})\b", fragment)
    if m and m.group(1).lower() in _MONTH_MAP:
        return _normalize_date(int(m.group(3)), _MONTH_MAP[m.group(1).lower()], int(m.group(2)))

    # DD Month YYYY (e.g. 03 Dec 2026)
    m = re.search(r"\b(\d{1,2})\s+([A-Za-z]{3,9})\.?,?\s+(20\d{2}|19\d{2})\b", fragment)
    if m and m.group(2).lower() in _MONTH_MAP:
        return _normalize_date(int(m.group(3)), _MONTH_MAP[m.group(2).lower()], int(m.group(1)))

    # MM/DD/YYYY
    m = re.search(r"\b(\d{1,2})/(\d{1,2})/(20\d{2}|19\d{2})\b", fragment)
    if m:
        return _normalize_date(int(m.group(3)), int(m.group(1)), int(m.group(2)))

    return ""


def _extract_issue_date(text: str) -> str:
    # Priority 1: explicitly labeled date
    label_patterns = [
        r"(?:开票日期|填开日期|交易日期|乘车日期|行程日期|记账日期)\s*[:：]?\s*([^\n]{6,32})",
        r"(?:Invoice\s*Date|Issue\s*Date|Billing\s*Date|Date\s*of\s*Issue|Date)\s*[:：]?\s*([^\n]{6,32})",
    ]
    for pat in label_patterns:
        for m in re.finditer(pat, text, re.IGNORECASE):
            dt = _parse_date_string(m.group(1))
            if dt:
                return dt

    # Priority 2: any date in text
    return _parse_date_string(text)


def _extract_amount_and_currency(text: str) -> tuple[float | None, str]:
    # Priority 1: Chinese 价税合计 / 小写
    cn_patterns = [
        r"价税合计[^\n0-9¥￥$€£]{0,24}(¥|￥|RMB|CNY)?\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)\s*(元)?",
        r"[（(]\s*小写\s*[)）]\s*[:：]?\s*(¥|￥|RMB|CNY)?\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)\s*(元)?",
        r"(?:合计金额|实付金额|总金额|总计|票价|金额合计)\s*[:：]?\s*(¥|￥|RMB|CNY|\$|USD|€|EUR|£|GBP)?\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)\s*(元|CNY|USD|EUR|GBP)?",
    ]
    for pat in cn_patterns:
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            val = _parse_number(m.group(2))
            if val is not None:
                cur_tok = m.group(1) or m.group(3)
                return val, _detect_currency(cur_tok, text)

    # Priority 2: English Total / Amount Due / Grand Total
    en_pat = re.compile(
        r"(?:Grand\s*Total|Invoice\s*Total|Total\s*Amount|Amount\s*Due|Balance\s*Due|Total\s*Due|Total)"
        r"\s*[:：]?\s*(US\$|HK\$|USD|EUR|GBP|CNY|RMB|HKD|JPY|\$|€|£|¥|￥)?\s*"
        r"([0-9][0-9,]*(?:\.[0-9]{1,2})?)\s*(USD|EUR|GBP|CNY|RMB|HKD|JPY)?",
        re.IGNORECASE,
    )
    en_matches = list(en_pat.finditer(text))
    if en_matches:
        # Prefer the last Total line (often Grand Total after Subtotal)
        m = en_matches[-1]
        val = _parse_number(m.group(2))
        if val is not None:
            cur_tok = m.group(1) or m.group(3)
            return val, _detect_currency(cur_tok, text)

    # Priority 3: Currency-prefixed amounts anywhere in page (pick largest plausible amount)
    fallback_pat = re.compile(
        r"(US\$|HK\$|USD|EUR|GBP|CNY|RMB|¥|￥|\$|€|£)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)",
        re.IGNORECASE,
    )
    candidates: list[tuple[float, str]] = []
    for m in fallback_pat.finditer(text):
        val = _parse_number(m.group(2))
        if val is not None:
            candidates.append((val, _detect_currency(m.group(1), text)))
    if candidates:
        candidates.sort(key=lambda x: x[0], reverse=True)
        return candidates[0]

    return None, _detect_currency(None, text)


def _extract_tax_amount(text: str) -> float | None:
    patterns = [
        r"(?<!价)税\s*额\s*[:：]?\s*(?:¥|￥|RMB|CNY)?\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)",
        r"\b(?:VAT|Sales\s*Tax|Tax\s*Amount|Tax)\s*[:：]\s*(?:US\$|USD|EUR|GBP|\$|€|£)?\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)",
    ]
    for pat in patterns:
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            val = _parse_number(m.group(1))
            if val is not None:
                return val
    return None


def _clean_party_name(raw: str) -> str:
    val = raw.strip()
    val = _FIELD_STOP_RE.sub("", val).strip()
    val = re.sub(r"\s+", " ", val)
    val = val.strip("：:;,，。|[]()（）")
    return val


def _extract_seller(text: str) -> str:
    direct_patterns = [
        r"(?:销售方名称|销方名称|销售方单位|开票方名称|开票单位|收款方名称|收款单位|收款人名称|商户名称)\s*[:：]\s*([^\n]+)",
        r"销售方(?:信息)?\s*[:：]?\s*名称\s*[:：]\s*([^\n]+)",
        r"(?:Vendor|Seller|Supplier|Billed\s*By|Merchant|Issued\s*By|From)\s*[:：]\s*([^\n]+)",
    ]
    for pat in direct_patterns:
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            cleaned = _clean_party_name(m.group(1))
            if cleaned:
                return cleaned

    # Multi-line layout: "销售方" followed within 60 chars by "名称：..."
    m = re.search(r"销售方[^\n]{0,20}\n[^\n]{0,20}名\s*称\s*[:：]\s*([^\n]+)", text)
    if m:
        cleaned = _clean_party_name(m.group(1))
        if cleaned:
            return cleaned

    # Direct "销售方：xxx"
    m = re.search(r"(?:销售方|销方)\s*[:：]\s*([^\n]+)", text)
    if m:
        cleaned = _clean_party_name(m.group(1))
        if cleaned:
            return cleaned

    return ""


def _extract_buyer(text: str) -> str:
    direct_patterns = [
        r"(?:购买方名称|购方名称|购买方单位|付款方名称|付款单位|发票抬头|抬头)\s*[:：]\s*([^\n]+)",
        r"购买方(?:信息)?\s*[:：]?\s*名称\s*[:：]\s*([^\n]+)",
        r"(?:Bill\s*To|Billed\s*To|Buyer|Customer|Client)\s*[:：]\s*([^\n]+)",
    ]
    for pat in direct_patterns:
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            cleaned = _clean_party_name(m.group(1))
            if cleaned:
                return cleaned

    m = re.search(r"购买方[^\n]{0,20}\n[^\n]{0,20}名\s*称\s*[:：]\s*([^\n]+)", text)
    if m:
        cleaned = _clean_party_name(m.group(1))
        if cleaned:
            return cleaned

    m = re.search(r"(?:购买方|购方)\s*[:：]\s*([^\n]+)", text)
    if m:
        cleaned = _clean_party_name(m.group(1))
        if cleaned:
            return cleaned

    return ""


def _classify_voucher_type(text: str, needs_ocr: bool) -> str:
    if needs_ocr:
        return "待OCR扫描件"
    if re.search(r"增值税专用发票|专用发票", text):
        return "增值税专用发票"
    if re.search(r"电子发票|增值税电子普通发票|普通发票|数电票", text):
        return "电子发票"
    if re.search(r"航空运输电子客票行程单|机票行程单|电子客票行程单", text):
        return "航空行程单"
    if re.search(r"铁路电子客票|高铁|动车|12306", text):
        return "铁路电子客票"
    if re.search(r"行程报销单|打车行程单|网约车|滴滴出行|高德打车", text):
        return "打车行程单"
    if re.search(r"银行回单|电子回单|回单编号|付款回单|收款回单", text):
        return "银行回单"
    if re.search(r"\bInvoice\b|\bTax\s*Invoice\b|\bReceipt\b", text, re.IGNORECASE):
        return "英文发票 (Invoice)"
    return "报销凭证"


def parse_voucher_fields(
    text: str,
    *,
    page_index: int = 1,
    source_file: str = "",
    extraction_engine: str = "text",
) -> PageExtraction:
    """Parse structured Chinese/English invoice & voucher fields from a single page of text."""
    normalized = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    compact_len = len(re.sub(r"\s+", "", normalized))
    needs_ocr = compact_len < LOW_TEXT_CHAR_THRESHOLD

    if needs_ocr:
        return PageExtraction(
            page_index=page_index,
            source_file=source_file,
            raw_text=normalized,
            char_count=compact_len,
            needs_ocr=True,
            currency="CNY",
            voucher_type="待OCR扫描件",
            is_continuation=False,
            extraction_engine=extraction_engine,
        )

    invoice_no = _extract_invoice_no(normalized)
    invoice_code = _extract_invoice_code(normalized)
    issue_date = _extract_issue_date(normalized)
    amount, currency = _extract_amount_and_currency(normalized)
    tax_amount = _extract_tax_amount(normalized)
    seller = _extract_seller(normalized)
    buyer = _extract_buyer(normalized)
    voucher_type = _classify_voucher_type(normalized, needs_ocr=False)
    is_continuation = bool(_CONTINUATION_RE.search(normalized))

    return PageExtraction(
        page_index=page_index,
        source_file=source_file,
        raw_text=normalized,
        char_count=compact_len,
        needs_ocr=False,
        invoice_no=invoice_no,
        invoice_code=invoice_code,
        issue_date=issue_date,
        amount=amount,
        tax_amount=tax_amount,
        currency=currency,
        seller=seller,
        buyer=buyer,
        voucher_type=voucher_type,
        is_continuation=is_continuation,
        extraction_engine=extraction_engine,
    )


def extract_pages_from_pdf(
    source: Path | str | bytes,
    *,
    source_name: str | None = None,
) -> tuple[list[PageExtraction], str]:
    """Extract text page-by-page from a PDF using pdfplumber (MIT) with pypdf (BSD-3-Clause) fallback."""
    if isinstance(source, (bytes, bytearray)):
        pdf_bytes = bytes(source)
        label = source_name or "inline.pdf"
    else:
        p = Path(source)
        pdf_bytes = p.read_bytes()
        label = source_name or p.name

    sha256 = hashlib.sha256(pdf_bytes).hexdigest()
    raw_pages: list[str] = []
    engine = ""

    # Engine 1: pdfplumber (MIT)
    try:
        import pdfplumber  # type: ignore[import-not-found]

        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            for page in pdf.pages:
                raw_pages.append(page.extract_text() or "")
        engine = "pdfplumber"
    except ImportError:
        pass

    # Engine 2: pypdf (BSD-3-Clause) fallback
    if not engine:
        try:
            import pypdf  # type: ignore[import-not-found]

            reader = pypdf.PdfReader(io.BytesIO(pdf_bytes))
            for page in reader.pages:
                raw_pages.append(page.extract_text() or "")
            engine = "pypdf"
        except ImportError as exc:
            raise RuntimeError(
                "PDF extraction requires 'pdfplumber' (MIT) or 'pypdf' (BSD-3-Clause). "
                "Install them with `pip install pypdf pdfplumber`, or pass plain text / JSON vouchers."
            ) from exc

    extractions = [
        parse_voucher_fields(txt, page_index=idx, source_file=label, extraction_engine=engine)
        for idx, txt in enumerate(raw_pages, start=1)
    ]
    return extractions, sha256


def extract_pages_from_json_vouchers(
    items: list[dict[str, Any]],
    *,
    source_name: str = "inline.json",
) -> tuple[list[PageExtraction], str]:
    """Build PageExtraction objects from structured JSON voucher objects or text items."""
    raw_blob = json.dumps(items, ensure_ascii=False, sort_keys=True).encode("utf-8")
    sha256 = hashlib.sha256(raw_blob).hexdigest()
    pages: list[PageExtraction] = []

    for idx, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            pages.append(
                parse_voucher_fields(str(item), page_index=idx, source_file=source_name, extraction_engine="json")
            )
            continue

        text = str(item.get("text") or item.get("content") or item.get("raw_text") or "")
        if text.strip():
            parsed = parse_voucher_fields(
                text,
                page_index=int(item.get("page_index") or idx),
                source_file=str(item.get("source_file") or source_name),
                extraction_engine="json",
            )
            # Overlay any explicit structured fields
            if item.get("invoice_no"):
                parsed.invoice_no = str(item["invoice_no"]).strip()
            if item.get("invoice_code"):
                parsed.invoice_code = str(item["invoice_code"]).strip()
            if item.get("issue_date") or item.get("date"):
                raw_dt = str(item.get("issue_date") or item.get("date")).strip()
                parsed.issue_date = _parse_date_string(raw_dt) or raw_dt
            if item.get("amount") is not None:
                parsed.amount = _parse_number(str(item["amount"]))
            if item.get("tax_amount") is not None:
                parsed.tax_amount = _parse_number(str(item["tax_amount"]))
            if item.get("currency"):
                parsed.currency = str(item["currency"]).strip().upper()
            if item.get("seller") or item.get("vendor"):
                parsed.seller = str(item.get("seller") or item.get("vendor")).strip()
            if item.get("buyer"):
                parsed.buyer = str(item["buyer"]).strip()
            if item.get("voucher_type"):
                parsed.voucher_type = str(item["voucher_type"]).strip()
            if "is_continuation" in item:
                parsed.is_continuation = bool(item["is_continuation"])
            if "needs_ocr" in item:
                parsed.needs_ocr = bool(item["needs_ocr"])
            pages.append(parsed)
        else:
            amt = _parse_number(str(item["amount"])) if item.get("amount") is not None else None
            tax = _parse_number(str(item["tax_amount"])) if item.get("tax_amount") is not None else None
            raw_dt = str(item.get("issue_date") or item.get("date") or "").strip()
            dt = _parse_date_string(raw_dt) or raw_dt
            needs_ocr = bool(item.get("needs_ocr", False))
            summary_line = json.dumps(item, ensure_ascii=False)
            pages.append(
                PageExtraction(
                    page_index=int(item.get("page_index") or idx),
                    source_file=str(item.get("source_file") or source_name),
                    raw_text=summary_line,
                    char_count=0 if needs_ocr else len(summary_line),
                    needs_ocr=needs_ocr,
                    invoice_no=str(item.get("invoice_no") or "").strip(),
                    invoice_code=str(item.get("invoice_code") or "").strip(),
                    issue_date=dt,
                    amount=amt,
                    tax_amount=tax,
                    currency=str(item.get("currency") or "CNY").strip().upper(),
                    seller=str(item.get("seller") or item.get("vendor") or "").strip(),
                    buyer=str(item.get("buyer") or "").strip(),
                    voucher_type=str(
                        item.get("voucher_type") or ("待OCR扫描件" if needs_ocr else "电子发票")
                    ).strip(),
                    is_continuation=bool(item.get("is_continuation", False)),
                    extraction_engine="json",
                )
            )
    return pages, sha256


def extract_pages_from_text(
    text: str,
    *,
    source_name: str = "inline.txt",
) -> tuple[list[PageExtraction], str]:
    """Extract vouchers from plain text (---PAGE--- / \\f delimited) or JSON voucher list."""
    raw = text or ""
    stripped = raw.strip()
    if stripped.startswith("[") or stripped.startswith("{"):
        try:
            loaded = json.loads(stripped)
            if isinstance(loaded, list):
                return extract_pages_from_json_vouchers(loaded, source_name=source_name)
            if isinstance(loaded, dict):
                if isinstance(loaded.get("vouchers"), list):
                    return extract_pages_from_json_vouchers(loaded["vouchers"], source_name=source_name)
                if isinstance(loaded.get("pages"), list):
                    return extract_pages_from_json_vouchers(loaded["pages"], source_name=source_name)
                return extract_pages_from_json_vouchers([loaded], source_name=source_name)
        except json.JSONDecodeError:
            pass

    sha256 = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    chunks = _PAGE_DELIMITER_RE.split(raw)
    if not chunks:
        chunks = [raw]
    pages = [
        parse_voucher_fields(chunk, page_index=idx, source_file=source_name, extraction_engine="text")
        for idx, chunk in enumerate(chunks, start=1)
    ]
    return pages, sha256


def extract_source(
    source: Path | str | bytes,
    *,
    filename: str | None = None,
) -> tuple[list[PageExtraction], str, bytes | None]:
    """Auto-detect PDF vs text/JSON input and return (pages, sha256, pdf_bytes_or_none)."""
    if isinstance(source, (bytes, bytearray)):
        raw_bytes = bytes(source)
        name = filename or "inline.pdf"
        if raw_bytes.lstrip().startswith(b"%PDF") or name.lower().endswith(".pdf"):
            pages, sha = extract_pages_from_pdf(raw_bytes, source_name=name)
            return pages, sha, raw_bytes
        text = raw_bytes.decode("utf-8-sig", errors="replace")
        pages, sha = extract_pages_from_text(text, source_name=name)
        return pages, sha, None

    p = Path(source)
    if p.is_file():
        name = filename or p.name
        raw_bytes = p.read_bytes()
        if raw_bytes.lstrip().startswith(b"%PDF") or p.suffix.lower() == ".pdf":
            pages, sha = extract_pages_from_pdf(raw_bytes, source_name=name)
            return pages, sha, raw_bytes
        text = raw_bytes.decode("utf-8-sig", errors="replace")
        pages, sha = extract_pages_from_text(text, source_name=name)
        return pages, sha, None

    # Treat string as inline text
    name = filename or "inline.txt"
    pages, sha = extract_pages_from_text(str(source), source_name=name)
    return pages, sha, None
