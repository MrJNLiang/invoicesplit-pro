"""InvoiceSplit Pro Core — MIT/BSD bilingual PDF invoice splitter, renamer, duplicate detector & ledger exporter."""

from .extractor import (
    PageExtraction,
    extract_pages_from_json_vouchers,
    extract_pages_from_pdf,
    extract_pages_from_text,
    extract_source,
    parse_voucher_fields,
)
from .ledger import (
    export_ledger_csv,
    export_ledger_json,
    export_ledger_xlsx,
    export_ledger_xlsx_bytes,
    render_ledger_markdown,
)
from .splitter import (
    DEFAULT_NAMING_TEMPLATE,
    BatchSplitResult,
    VoucherGroup,
    detect_duplicates,
    format_amount_token,
    group_pages_into_vouchers,
    render_voucher_filename,
    sanitize_filename_segment,
    split_pdf_vouchers,
    validate_output_not_in_source,
)

__version__ = "1.0.0"

__all__ = [
    "__version__",
    "DEFAULT_NAMING_TEMPLATE",
    "PageExtraction",
    "VoucherGroup",
    "BatchSplitResult",
    "parse_voucher_fields",
    "extract_pages_from_pdf",
    "extract_pages_from_text",
    "extract_pages_from_json_vouchers",
    "extract_source",
    "sanitize_filename_segment",
    "format_amount_token",
    "render_voucher_filename",
    "group_pages_into_vouchers",
    "detect_duplicates",
    "validate_output_not_in_source",
    "split_pdf_vouchers",
    "export_ledger_xlsx",
    "export_ledger_xlsx_bytes",
    "export_ledger_csv",
    "export_ledger_json",
    "render_ledger_markdown",
]
