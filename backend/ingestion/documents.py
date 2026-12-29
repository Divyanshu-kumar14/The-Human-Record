"""Safe, bounded text extraction for permitted plain-text and PDF documents."""

import os
import subprocess
import tempfile
from shutil import which

from .feed import IngestionError

MAX_PDF_BYTES = 5 * 1024 * 1024
MAX_PDF_PAGES = 50
MAX_EXTRACTED_BYTES = 1024 * 1024
PDF_TIMEOUT_SECONDS = 15
PERMITTED_TYPES = frozenset({"text/plain", "application/pdf"})


def extract_pdf_text(body: bytes, *, max_bytes: int = MAX_PDF_BYTES,
                     max_pages: int = MAX_PDF_PAGES) -> tuple[bytes, str]:
    if not body:
        raise IngestionError("pdf_empty")
    if len(body) > min(max_bytes, MAX_PDF_BYTES):
        raise IngestionError("body_too_large")
    if not body.startswith(b"%PDF-"):
        raise IngestionError("invalid_pdf")
    pdftotext = which("pdftotext")
    if pdftotext is None:
        raise IngestionError("pdf_tool_unavailable")
    if not 1 <= max_pages <= MAX_PDF_PAGES:
        raise IngestionError("invalid_pdf_limits")

    fd, tmp_path = tempfile.mkstemp(prefix="thr-pdf-", suffix=".pdf")
    try:
        os.write(fd, body)
        os.close(fd)
        fd = -1
        os.chmod(tmp_path, 0o600)
        result = subprocess.run(
            [
                pdftotext,
                "-enc", "UTF-8",
                "-nopgbrk",
                "-f", "1",
                "-l", str(max_pages),
                tmp_path,
                "-",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={},
            timeout=PDF_TIMEOUT_SECONDS,
            shell=False,
        )
    except subprocess.TimeoutExpired:
        raise IngestionError("pdf_timeout") from None
    except OSError:
        raise IngestionError("pdf_extraction_failed") from None
    finally:
        if fd >= 0:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            os.unlink(tmp_path)
        except OSError:
            pass

    if result.returncode != 0:
        raise IngestionError("pdf_extraction_failed")
    if len(result.stdout) > MAX_EXTRACTED_BYTES:
        raise IngestionError("pdf_output_too_large")
    text = result.stdout.strip()
    if not text:
        raise IngestionError("pdf_empty")
    return text, "pdf-pdftotext-1"


def extract_document(body: bytes, content_type: str, *, max_bytes: int = MAX_PDF_BYTES) -> tuple[bytes, str]:
    normalized = (content_type or "").split(";", 1)[0].strip().lower()
    if normalized == "text/plain":
        if len(body) > max_bytes:
            raise IngestionError("body_too_large")
        return body, "plain-text-1"
    if normalized == "application/pdf":
        return extract_pdf_text(body, max_bytes=max_bytes)
    raise IngestionError("unsupported_document_type")
