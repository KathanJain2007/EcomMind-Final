"""Small uploads kept in the database: product images and dispute evidence.

A file's type is read from its first bytes, never from its name, and only the types below are accepted."""
from __future__ import annotations

from typing import Optional

from sqlalchemy.orm import Session

from ..errors import ApiError
from ..models import StoredFile
from ..security import new_id

IMAGES = ("image/jpeg", "image/png", "image/webp")
EVIDENCE = (*IMAGES, "application/pdf")
MAX_IMAGE = 1024 * 1024
MAX_EVIDENCE = 3 * 1024 * 1024  # Vercel refuses request bodies above 4.5 MB


def sniff(data: bytes) -> Optional[str]:
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    return None


def save(db: Session, business_id: int, *, kind: str, ref: str, file_name: str, data: bytes) -> StoredFile:
    allowed, limit = (IMAGES, MAX_IMAGE) if kind == "product_image" else (EVIDENCE, MAX_EVIDENCE)
    if not data:
        raise ApiError(422, "empty_file", "The file is empty.", field="file")
    if len(data) > limit:
        raise ApiError(413, "file_too_large", f"Files can be at most {limit // (1024 * 1024)} MB.", field="file")
    ctype = sniff(data)
    if ctype not in allowed:
        raise ApiError(415, "unsupported_format", "Upload a JPG, PNG or WebP image" + (" or a PDF." if kind == "evidence" else "."), field="file")
    f = StoredFile(id=new_id("FIL"), business_id=business_id, kind=kind, ref=ref, file_name=(file_name or "file").replace("\\", "/").split("/")[-1][:200],
                   content_type=ctype, size=len(data), data=data)
    db.add(f)
    db.flush()
    return f


def get_owned(db: Session, business_id: int, file_id: str) -> StoredFile:
    f = db.get(StoredFile, file_id)
    if not f or f.business_id != business_id:
        raise ApiError(404, "file_not_found", "File not found.")
    return f


def out(f: StoredFile) -> dict:
    return {"id": f.id, "fileName": f.file_name, "contentType": f.content_type, "size": f.size, "url": f"/api/files/{f.id}",
            "createdAt": f.created_at.isoformat()}
