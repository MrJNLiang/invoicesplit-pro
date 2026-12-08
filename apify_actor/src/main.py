"""Apify Actor + MCP entrypoint for InvoiceSplit Pro with Pay-Per-Event (PPE) billing."""

from __future__ import annotations

import base64
import io
import ipaddress
import json
import os
import socket
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

# Ensure bundled invoicesplit_core is importable both in Apify cloud container and local workspace
_HERE = Path(__file__).resolve().parent
for _candidate in (
    _HERE,
    _HERE.parent.parent.parent / "products/invoicesplit-pro/core",
):
    if (_candidate / "invoicesplit_core").is_dir() and str(_candidate) not in sys.path:
        sys.path.insert(0, str(_candidate))

from invoicesplit_core import (  # noqa: E402
    DEFAULT_NAMING_TEMPLATE,
    export_ledger_csv,
    render_ledger_markdown,
    split_pdf_vouchers,
)

PPE_RATES_USD = {
    "apify-actor-start": 0.001,
    "voucher-processed": 0.0005,
}

_MAX_URL_BYTES = 25 * 1024 * 1024  # 25 MB per invoice PDF


class _LocalBillingTracker:
    def __init__(self) -> None:
        self.events: dict[str, int] = {}

    async def charge(self, event_name: str, count: int = 1, *, actor_cls: Any = None) -> None:
        if count <= 0:
            return
        self.events[event_name] = self.events.get(event_name, 0) + count
        if actor_cls is not None and hasattr(actor_cls, "charge"):
            try:
                await actor_cls.charge(event_name=event_name, count=count)
            except Exception:
                pass

    def summary(self) -> dict[str, Any]:
        total = sum(self.events.get(k, 0) * v for k, v in PPE_RATES_USD.items())
        return {"events": dict(self.events), "total_estimated_usd": round(total, 6)}


def _validate_public_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError(f"Only http(s) URLs are allowed, got scheme {parsed.scheme!r}")
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise ValueError("URL missing hostname")
    if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
        raise ValueError(f"Blocked non-public host: {host}")

    def _check_ip(ip_str: str) -> None:
        ip_obj = ipaddress.ip_address(ip_str)
        if (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
        ):
            raise ValueError(f"Blocked non-public IP address: {ip_str}")

    try:
        _check_ip(host)
    except ValueError as exc:
        if "Blocked non-public" in str(exc):
            raise
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
        for info in infos:
            _check_ip(info[4][0])
    return url


def _fetch_url_bytes(url: str, *, timeout: float = 20.0) -> bytes:
    safe_url = _validate_public_url(url)
    req = urllib.request.Request(
        safe_url,
        headers={"User-Agent": "InvoiceSplit-Pro-Actor/1.0 (+https://apify.com)"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read(_MAX_URL_BYTES + 1)
        if len(data) > _MAX_URL_BYTES:
            raise ValueError(f"Document exceeds maximum size of {_MAX_URL_BYTES} bytes")
        return data


def _extract_split_pdf_base64(pdf_bytes: bytes, page_numbers: list[int]) -> str | None:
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


async def process_input(
    actor_input: dict[str, Any], *, actor_cls: Any = None
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    billing = _LocalBillingTracker()
    await billing.charge("apify-actor-start", 1, actor_cls=actor_cls)

    urls = [str(u).strip() for u in (actor_input.get("urls") or []) if str(u).strip()]
    inline_docs = actor_input.get("inlineDocuments") or []
    naming_template = str(actor_input.get("namingTemplate") or DEFAULT_NAMING_TEMPLATE).strip()
    merge_same_invoice = bool(actor_input.get("mergeSameInvoice", True))
    include_split_pdf_b64 = bool(actor_input.get("includeSplitPdfBase64", False))
    include_csv = bool(actor_input.get("includeCsvLedger", True))
    include_md = bool(actor_input.get("includeMarkdownReport", True))

    valid_sources: list[tuple[str, bytes | str]] = []
    pdf_bytes_map: dict[str, bytes] = {}
    results: list[dict[str, Any]] = []

    for url in urls:
        fname = Path(urllib.parse.urlparse(url).path).name or "remote_invoice.pdf"
        try:
            raw_bytes = _fetch_url_bytes(url)
            valid_sources.append((fname, raw_bytes))
            if raw_bytes.lstrip().startswith(b"%PDF") or fname.lower().endswith(".pdf"):
                pdf_bytes_map[fname] = raw_bytes
        except Exception as exc:
            results.append(
                {
                    "record_type": "error",
                    "status": "error",
                    "source_file": fname,
                    "source": url,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )

    for idx, entry in enumerate(inline_docs, start=1):
        if not isinstance(entry, dict):
            continue
        fname = str(entry.get("filename") or f"inline_{idx}.txt")
        try:
            if entry.get("base64"):
                raw_bytes = base64.b64decode(entry["base64"])
                valid_sources.append((fname, raw_bytes))
                if raw_bytes.lstrip().startswith(b"%PDF") or fname.lower().endswith(".pdf"):
                    pdf_bytes_map[fname] = raw_bytes
            elif entry.get("content") is not None:
                valid_sources.append((fname, str(entry["content"])))
            else:
                raise ValueError("Inline document entry requires 'base64' or 'content'")
        except Exception as exc:
            results.append(
                {
                    "record_type": "error",
                    "status": "error",
                    "source_file": fname,
                    "source": f"inline://{fname}",
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )

    if valid_sources:
        batch = split_pdf_vouchers(
            valid_sources,
            naming_template=naming_template,
            merge_same_invoice=merge_same_invoice,
            dry_run=True,
        )
        await billing.charge("voucher-processed", len(batch.vouchers), actor_cls=actor_cls)

        for v in batch.vouchers:
            item: dict[str, Any] = {
                "record_type": "voucher",
                "status": "ok",
                **v.to_dict(),
            }
            if include_split_pdf_b64 and v.source_file in pdf_bytes_map:
                b64_pdf = _extract_split_pdf_base64(pdf_bytes_map[v.source_file], v.page_numbers)
                if b64_pdf:
                    item["split_pdf_base64"] = b64_pdf
            results.append(item)

        summary_item: dict[str, Any] = {
            "record_type": "ledger_summary",
            "status": "ok",
            "source_files": batch.source_files,
            "total_pages": batch.total_pages,
            "voucher_count": batch.voucher_count,
            "total_amount_by_currency": batch.total_amount_by_currency,
            "unique_amount_by_currency": batch.unique_amount_by_currency,
            "duplicate_count": len(batch.duplicate_warnings),
            "duplicate_warnings": batch.duplicate_warnings,
            "needs_ocr_count": len(batch.needs_ocr_pages),
            "needs_ocr_pages": batch.needs_ocr_pages,
        }
        if include_csv:
            summary_item["csv_ledger"] = export_ledger_csv(batch)
        if include_md:
            summary_item["markdown_report"] = render_ledger_markdown(batch)
        results.append(summary_item)

    return results, billing.summary()


async def main() -> None:
    local_input = os.environ.get("LOCAL_INPUT_JSON")
    if local_input:
        actor_input = json.loads(local_input)
        results, billing = await process_input(actor_input)
        out_path = os.environ.get("LOCAL_OUTPUT_PATH")
        if out_path:
            Path(out_path).write_text(
                "\n".join(json.dumps(r, ensure_ascii=False) for r in results)
                + ("\n" if results else ""),
                encoding="utf-8",
            )
        print(json.dumps({"items": len(results), "billing": billing}, ensure_ascii=False))
        return

    from apify import Actor

    async with Actor:
        actor_input = await Actor.get_input() or {}
        results, billing = await process_input(actor_input, actor_cls=Actor)
        for item in results:
            await Actor.push_data(item)
        await Actor.set_value("BILLING_SUMMARY", billing)
