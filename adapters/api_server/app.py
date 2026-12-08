"""InvoiceSplit Pro HTTP API Server — RapidAPI / Coze / Dify / Alibaba FC / Fly.io adapter.

MIT/BSD License — wraps invoicesplit_core with FastAPI for bilingual invoice parsing,
PDF splitting, duplicate reimbursement checking, and CSV/Markdown ledger generation.
"""

import base64
import io
import os
import sys
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

_HERE = Path(__file__).resolve().parent
if (_HERE / "invoicesplit_core").is_dir():
    sys.path.insert(0, str(_HERE))
else:
    sys.path.insert(0, str(_HERE.parent.parent / "core"))

from invoicesplit_core import (  # noqa: E402
    DEFAULT_NAMING_TEMPLATE,
    __version__,
    export_ledger_csv,
    render_ledger_markdown,
    split_pdf_vouchers,
)

app = FastAPI(
    title="InvoiceSplit Pro — Bilingual PDF Invoice Splitter & Expense Ledger API",
    version=__version__,
    description=(
        "MIT/BSD bilingual PDF & text invoice splitter, auto-renamer "
        "({date}_{seller}_{amount}_{invoice_no}), duplicate invoice detector, "
        "needs_ocr scanner guard, and UTF-8-BOM CSV / Markdown ledger API."
    ),
)

_RAPIDAPI_PROXY_SECRET = os.environ.get("RAPIDAPI_PROXY_SECRET", "").strip()
_MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB


def _check_proxy_secret(request: Request) -> None:
    if _RAPIDAPI_PROXY_SECRET:
        provided = request.headers.get("X-RapidAPI-Proxy-Secret", "").strip()
        if provided != _RAPIDAPI_PROXY_SECRET:
            raise HTTPException(status_code=403, detail="Invalid RapidAPI proxy secret.")


def _parse_bool(raw: Any, default: bool = True) -> bool:
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    s = str(raw).strip().lower()
    if s in {"1", "true", "yes", "on"}:
        return True
    if s in {"0", "false", "no", "off"}:
        return False
    return default


def _split_pdf_bytes_base64(pdf_bytes: bytes, page_numbers: list[int]) -> str | None:
    try:
        import pypdf  # type: ignore[import-not-found]
    except ImportError:
        return None
    reader = pypdf.PdfReader(io.BytesIO(pdf_bytes))
    writer = pypdf.PdfWriter()
    for pnum in page_numbers:
        writer.add_page(reader.pages[pnum - 1])
    buf = io.BytesIO()
    writer.write(buf)
    return base64.b64encode(buf.getvalue()).decode("ascii")


class ParseTextRequest(BaseModel):
    filename: str = Field(default="vouchers.txt")
    content: str = Field(..., min_length=1)
    naming_template: str = Field(default=DEFAULT_NAMING_TEMPLATE)
    merge_same_invoice: bool = Field(default=True)
    include_csv: bool = Field(default=True)
    include_markdown: bool = Field(default=True)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "invoicesplit-pro", "version": __version__}


@app.post("/v1/vouchers/parse-text")
def api_parse_text(payload: ParseTextRequest, request: Request) -> dict[str, Any]:
    _check_proxy_secret(request)
    try:
        batch = split_pdf_vouchers(
            [(payload.filename, payload.content)],
            naming_template=payload.naming_template,
            merge_same_invoice=payload.merge_same_invoice,
            dry_run=True,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    resp: dict[str, Any] = {
        "status": "ok",
        **batch.to_dict(),
        "split_filenames": [v.suggested_filename for v in batch.vouchers],
    }
    if payload.include_csv:
        resp["csv_ledger"] = export_ledger_csv(batch)
    if payload.include_markdown:
        resp["markdown_report"] = render_ledger_markdown(batch)
    return resp


@app.post("/v1/vouchers/split-pdf")
async def api_split_pdf(request: Request) -> dict[str, Any]:
    """Split a PDF voucher batch supplied via multipart/form-data OR application/json (pdf_base64)."""
    _check_proxy_secret(request)
    content_type = (request.headers.get("content-type") or "").lower()

    filename = "batch.pdf"
    pdf_bytes: bytes | None = None
    naming_template = DEFAULT_NAMING_TEMPLATE
    merge_same_invoice = True
    include_split_pdf_base64 = False
    include_csv = True
    include_markdown = True

    if "multipart/form-data" in content_type:
        form = await request.form()
        upload = form.get("file")
        if upload is None or not hasattr(upload, "read"):
            raise HTTPException(status_code=400, detail="Multipart request requires a 'file' upload field.")
        filename = getattr(upload, "filename", None) or "batch.pdf"
        pdf_bytes = await upload.read()
        if form.get("naming_template"):
            naming_template = str(form.get("naming_template"))
        merge_same_invoice = _parse_bool(form.get("merge_same_invoice"), default=True)
        include_split_pdf_base64 = _parse_bool(form.get("include_split_pdf_base64"), default=False)
        include_csv = _parse_bool(form.get("include_csv"), default=True)
        include_markdown = _parse_bool(form.get("include_markdown"), default=True)
    else:
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(
                status_code=400,
                detail="Provide multipart/form-data ('file') or JSON body with 'pdf_base64'.",
            ) from exc
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="JSON body must be an object.")
        filename = str(body.get("filename") or "batch.pdf")
        raw_b64 = body.get("pdf_base64") or body.get("base64")
        if not raw_b64:
            raise HTTPException(status_code=400, detail="JSON body requires 'pdf_base64'.")
        try:
            pdf_bytes = base64.b64decode(str(raw_b64))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid base64 payload: {exc}") from exc
        naming_template = str(body.get("naming_template") or DEFAULT_NAMING_TEMPLATE)
        merge_same_invoice = _parse_bool(body.get("merge_same_invoice"), default=True)
        include_split_pdf_base64 = _parse_bool(body.get("include_split_pdf_base64"), default=False)
        include_csv = _parse_bool(body.get("include_csv"), default=True)
        include_markdown = _parse_bool(body.get("include_markdown"), default=True)

    if not pdf_bytes:
        raise HTTPException(status_code=400, detail="Uploaded PDF is empty.")
    if len(pdf_bytes) > _MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail=f"PDF exceeds max size of {_MAX_UPLOAD_BYTES} bytes.")

    try:
        batch = split_pdf_vouchers(
            [(filename, pdf_bytes)],
            naming_template=naming_template,
            merge_same_invoice=merge_same_invoice,
            dry_run=True,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    vouchers_out: list[dict[str, Any]] = []
    for v in batch.vouchers:
        v_dict = v.to_dict()
        if include_split_pdf_base64 and pdf_bytes.lstrip().startswith(b"%PDF"):
            b64_chunk = _split_pdf_bytes_base64(pdf_bytes, v.page_numbers)
            if b64_chunk:
                v_dict["split_pdf_base64"] = b64_chunk
        vouchers_out.append(v_dict)

    resp: dict[str, Any] = {
        "status": "ok",
        "source_files": batch.source_files,
        "total_pages": batch.total_pages,
        "voucher_count": batch.voucher_count,
        "split_filenames": [v.suggested_filename for v in batch.vouchers],
        "total_amount_by_currency": batch.total_amount_by_currency,
        "unique_amount_by_currency": batch.unique_amount_by_currency,
        "duplicate_count": len(batch.duplicate_warnings),
        "duplicate_warnings": batch.duplicate_warnings,
        "needs_ocr_count": len(batch.needs_ocr_pages),
        "needs_ocr_pages": batch.needs_ocr_pages,
        "vouchers": vouchers_out,
    }
    if include_csv:
        resp["csv_ledger"] = export_ledger_csv(batch)
    if include_markdown:
        resp["markdown_report"] = render_ledger_markdown(batch)
    return resp
