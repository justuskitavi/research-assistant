"""OCR for scanned PDFs via OCRmyPDF (Tesseract). Installed in the worker image.

Proposal (implemented): OCR on by default, capped at OCR_MAX_PAGES. Many older Kenyan
theses in DSpace are scanned images, and failing on them would make a large share of
local content unusable. Set OCR_ENABLED=false to fail such papers with a clear status
instead.
"""

from __future__ import annotations

import asyncio
import shutil
import tempfile
from pathlib import Path


class OcrError(Exception):
    pass


def ocr_available() -> bool:
    return shutil.which("ocrmypdf") is not None


async def run_ocr(data: bytes, *, languages: str, timeout: int) -> bytes:
    if not ocr_available():
        raise OcrError("OCR tool (ocrmypdf) is not installed on this worker")
    with tempfile.TemporaryDirectory() as tmp:
        src, dst = Path(tmp) / "in.pdf", Path(tmp) / "out.pdf"
        src.write_bytes(data)
        proc = await asyncio.create_subprocess_exec(
            "ocrmypdf",
            "--skip-text",
            "--language",
            languages,
            "--output-type",
            "pdf",
            "--optimize",
            "0",
            "--quiet",
            str(src),
            str(dst),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            _, stderr = await asyncio.wait_for(proc.communicate(), timeout)
        except TimeoutError as exc:
            proc.kill()
            raise OcrError(f"OCR timed out after {timeout}s") from exc
        if proc.returncode != 0 or not dst.exists():
            raise OcrError(f"OCR failed: {stderr.decode(errors='replace')[-300:]}")
        return dst.read_bytes()
