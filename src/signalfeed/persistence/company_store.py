"""Store downloaded company documents under data/screener/company/<Stock_Name>/."""

from __future__ import annotations

import hashlib
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

STATUS_DOWNLOADED = "downloaded"
STATUS_EXISTING = "existing"


@dataclass(frozen=True, slots=True)
class SaveResult:
    status: str
    path: Path


def sanitize_stock_name(name: str) -> str:
    cleaned = "".join(
        ch if ch.isalnum() else "_" for ch in name.strip()
    )
    while "__" in cleaned:
        cleaned = cleaned.replace("__", "_")
    return cleaned.strip("_") or "company"


def sanitize_file_part(value: str) -> str:
    cleaned = "".join(
        ch if ch.isalnum() or ch in "._-" else "_" for ch in value
    )
    while "__" in cleaned:
        cleaned = cleaned.replace("__", "_")
    return cleaned.strip("._") or "document"


def _split_name(name: str) -> tuple[str, str]:
    base = Path(name.replace("\\", "/")).name.strip()
    stem = Path(base).stem if base else ""
    suffix = Path(base).suffix if base else ""
    safe_stem = sanitize_file_part(stem)
    safe_suffix = "." + sanitize_file_part(suffix.lstrip(".")) if suffix else ""
    if safe_suffix == ".document":
        safe_suffix = ""
    return safe_stem, safe_suffix


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(
        dir=path.parent, prefix=".tmp-", suffix=".part"
    )
    try:
        with os.fdopen(handle, "wb") as fh:
            fh.write(data)
        os.replace(temp_name, path)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


class CompanyDocumentStore:
    """Write company documents with stable names and no silent overwrite."""

    def __init__(self, base_dir: Path | str) -> None:
        self.base_dir = Path(base_dir)

    def company_dir(self, stock_name: str) -> Path:
        return self.base_dir / sanitize_stock_name(stock_name)

    def build_file_name(
        self, stock_name: str, download_type: str, original_name: str
    ) -> str:
        stock_part = sanitize_stock_name(stock_name)
        type_part = sanitize_file_part(download_type)
        original_stem, extension = _split_name(original_name)
        return f"{stock_part}_{type_part}_{original_stem}{extension}"

    def save(
        self,
        stock_name: str,
        download_type: str,
        original_name: str,
        data: bytes,
        *,
        source_url: str = "",
    ) -> SaveResult:
        if not data:
            raise ValueError(f"empty file from {source_url or original_name}")
        folder = self.company_dir(stock_name)
        target = folder / self.build_file_name(
            stock_name, download_type, original_name
        )
        if target.exists():
            if target.read_bytes() == data:
                return SaveResult(STATUS_EXISTING, target)
            digest = hashlib.sha256(data).hexdigest()[:8]
            stem = target.stem
            suffix = target.suffix
            candidate = folder / f"{stem}__{digest}{suffix}"
            counter = 2
            while candidate.exists():
                if candidate.read_bytes() == data:
                    return SaveResult(STATUS_EXISTING, candidate)
                candidate = folder / f"{stem}__{digest}_{counter}{suffix}"
                counter += 1
            _write_atomic(candidate, data)
            return SaveResult(STATUS_DOWNLOADED, candidate)
        _write_atomic(target, data)
        return SaveResult(STATUS_DOWNLOADED, target)
