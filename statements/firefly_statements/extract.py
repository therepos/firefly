"""Turn a statement file into text for readers to inspect."""
import csv
import io
import shutil
import subprocess
from pathlib import Path

TEXT_TYPES = {".csv", ".txt", ".tsv"}
PDF_TYPES = {".pdf"}
SHEET_TYPES = {".xls", ".xlsx"}


class ExtractError(Exception):
    pass


def read_text(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in TEXT_TYPES:
        raw = path.read_bytes()
        for enc in ("utf-8-sig", "cp1252", "latin-1"):
            try:
                return raw.decode(enc)
            except UnicodeDecodeError:
                continue
        raise ExtractError(f"{path.name}: unreadable text encoding")
    if ext in PDF_TYPES:
        try:
            return _pdf_text(path)
        except ExtractError:
            raise
        except Exception as e:  # broken or unusual PDF
            raise ExtractError(f"{path.name}: the PDF couldn't be read ({type(e).__name__})") from None
    if ext in SHEET_TYPES:
        return _sheet_text(path)
    raise ExtractError(f"{path.name}: unsupported file type {ext or '(none)'}")


def _pdf_text(path: Path) -> str:
    # Layout-preserving text keeps statement columns lined up, which readers rely on.
    exe = shutil.which("pdftotext")
    if exe:
        r = subprocess.run([exe, "-layout", str(path), "-"], capture_output=True, timeout=120)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.decode("utf-8", "replace")
    try:
        import pdfplumber  # type: ignore
        with pdfplumber.open(str(path)) as pdf:
            return "\n".join((p.extract_text(layout=True) or "") for p in pdf.pages)
    except ImportError:
        pass
    try:
        from pypdf import PdfReader  # type: ignore
        rd = PdfReader(str(path))
        if rd.is_encrypted:
            raise ExtractError(f"{path.name}: the PDF is password-protected")
        return "\n".join((p.extract_text(extraction_mode="layout") or "") for p in rd.pages)
    except ImportError:
        pass
    raise ExtractError("no PDF reader available (needs pdftotext, pdfplumber or pypdf)")


def _sheet_text(path: Path) -> str:
    try:
        import openpyxl  # type: ignore
    except ImportError as e:
        raise ExtractError("Excel statements need openpyxl; save the statement as CSV instead") from e
    wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    out = io.StringIO()
    w = csv.writer(out)
    for row in wb.worksheets[0].iter_rows(values_only=True):
        w.writerow(["" if v is None else v for v in row])
    return out.getvalue()
