import hashlib
import io
import os
import re
import uuid
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from fastapi import HTTPException, status
from PIL import Image, ImageOps
import pypdf
import pypdfium2 as pdfium

from backend.app.core.config import settings

# Guard against decompression bomb attacks
Image.MAX_IMAGE_PIXELS = 36_000_000

JPEG_MAGIC = b"\xff\xd8\xff"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
PDF_MAGIC = b"%PDF-"

ALLOWED_MIMES = {"image/jpeg", "image/png", "application/pdf"}


@dataclass
class PreparedPageAsset:
    original_filename: str
    mime_type: str
    storage_key: str
    preview_storage_key: str
    file_size_bytes: int
    width_px: int
    height_px: int
    sha256_hash: str
    original_bytes: Optional[bytes] = None
    preview_bytes: Optional[bytes] = None


def get_storage_dir() -> str:
    root = os.path.abspath(settings.DOCUMENT_STORAGE_DIR)
    os.makedirs(root, exist_ok=True)
    return root


def resolve_storage_path(storage_key: str) -> str:
    """
    Safely resolves an internal storage key inside DOCUMENT_STORAGE_DIR,
    preventing any path traversal or arbitrary file read.
    """
    if not storage_key or "/" in storage_key or "\\" in storage_key or ".." in storage_key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid storage key",
        )
    root = get_storage_dir()
    candidate = os.path.abspath(os.path.join(root, storage_key))
    if os.path.commonpath([root, candidate]) != root:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Storage path violation blocked",
        )
    return candidate


def sanitize_filename(filename: Optional[str]) -> str:
    if not filename:
        return "document"
    base = os.path.basename(filename.replace("\\", "/"))
    cleaned = re.sub(r"[^A-Za-z0-9._\- ()]", "_", base).strip(" ._")
    if not cleaned:
        return "document"
    return cleaned[:120]


def detect_mime_from_magic_bytes(data: bytes) -> str:
    """
    Inspects binary magic header bytes rather than trusting client filename or Content-Type.
    Supports JPG/JPEG, PNG, and PDF only.
    """
    if not data or len(data) < 8:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty or too small to be a valid image or PDF.",
        )

    if data.startswith(JPEG_MAGIC):
        return "image/jpeg"
    if data.startswith(PNG_MAGIC):
        return "image/png"
    # PDF header must start at offset 0
    if data.startswith(PDF_MAGIC):
        return "application/pdf"

    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="Unsupported or invalid file format. Only valid JPG, JPEG, PNG images and PDF documents are accepted.",
    )


def _save_bytes_atomically(storage_key: str, payload: bytes) -> str:
    dest = resolve_storage_path(storage_key)
    tmp = f"{dest}.tmp.{uuid.uuid4().hex}"
    with open(tmp, "wb") as f:
        f.write(payload)
    os.replace(tmp, dest)
    return dest


def ensure_file_cached(storage_key: str, fallback_bytes: Optional[bytes]) -> str:
    """
    Returns the local path for `storage_key`. If the file is absent (e.g. after a
    cloud container restart on an ephemeral filesystem) and `fallback_bytes` exists
    in PostgreSQL, transparently re-hydrates the local cache file.
    """
    path = resolve_storage_path(storage_key)
    if not os.path.exists(path) and fallback_bytes:
        _save_bytes_atomically(storage_key, fallback_bytes)
    return path


def delete_stored_file_quietly(storage_key: Optional[str]) -> None:
    if not storage_key:
        return
    try:
        path = resolve_storage_path(storage_key)
        if os.path.exists(path):
            os.remove(path)
    except Exception:
        pass


def ingest_uploaded_file(
    raw_bytes: bytes,
    original_filename: Optional[str],
    max_file_size_mb: int,
    remaining_page_budget: int,
) -> List[PreparedPageAsset]:
    """
    Validates file size, binary signature, image/PDF structural integrity, and page limits.
    Splits multi-page PDFs into normalized page assets with high-DPI PNG previews.
    """
    max_bytes = max_file_size_mb * 1024 * 1024
    if len(raw_bytes) > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File exceeds the maximum allowed size of {max_file_size_mb} MB.",
        )

    if remaining_page_budget <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Maximum page limit reached for this document.",
        )

    mime_type = detect_mime_from_magic_bytes(raw_bytes)
    safe_name = sanitize_filename(original_filename)
    file_hash = hashlib.sha256(raw_bytes).hexdigest()

    if mime_type in ("image/jpeg", "image/png"):
        return [
            _ingest_single_image(
                raw_bytes=raw_bytes,
                safe_name=safe_name,
                mime_type=mime_type,
                file_hash=file_hash,
            )
        ]

    # PDF handling
    return _ingest_pdf_pages(
        raw_bytes=raw_bytes,
        safe_name=safe_name,
        remaining_page_budget=remaining_page_budget,
    )


def _ingest_single_image(
    raw_bytes: bytes,
    safe_name: str,
    mime_type: str,
    file_hash: str,
) -> PreparedPageAsset:
    try:
        with Image.open(io.BytesIO(raw_bytes)) as img_verify:
            img_verify.verify()
        with Image.open(io.BytesIO(raw_bytes)) as img:
            img = ImageOps.exif_transpose(img)
            rgb_img = img.convert("RGB")
            width_px, height_px = rgb_img.size
            if width_px < 32 or height_px < 32:
                raise ValueError("Image dimensions are too small to scan.")

            # Limit overly huge mobile photos (> 1600px) for fast OCR & low memory on cloud tiers
            max_dim = 1600
            if max(width_px, height_px) > max_dim:
                scale = max_dim / float(max(width_px, height_px))
                width_px = int(width_px * scale)
                height_px = int(height_px * scale)
                rgb_img = rgb_img.resize((width_px, height_px), Image.Resampling.LANCZOS)

            preview_buf = io.BytesIO()
            rgb_img.save(preview_buf, format="PNG", optimize=True)
            preview_bytes = preview_buf.getvalue()
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Corrupted or unreadable image file: {str(exc)}",
        )

    ext = ".jpg" if mime_type == "image/jpeg" else ".png"
    orig_key = f"{uuid.uuid4().hex}_orig{ext}"
    prev_key = f"{uuid.uuid4().hex}_prev.png"

    _save_bytes_atomically(orig_key, raw_bytes)
    _save_bytes_atomically(prev_key, preview_bytes)

    return PreparedPageAsset(
        original_filename=safe_name,
        mime_type=mime_type,
        storage_key=orig_key,
        preview_storage_key=prev_key,
        file_size_bytes=len(raw_bytes),
        width_px=width_px,
        height_px=height_px,
        sha256_hash=file_hash,
        original_bytes=raw_bytes,
        preview_bytes=preview_bytes,
    )


def _ingest_pdf_pages(
    raw_bytes: bytes,
    safe_name: str,
    remaining_page_budget: int,
) -> List[PreparedPageAsset]:
    try:
        reader = pypdf.PdfReader(io.BytesIO(raw_bytes))
        if reader.is_encrypted:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Password-protected or encrypted PDF documents cannot be processed. Please upload an unlocked PDF.",
            )
        num_pages = len(reader.pages)
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Corrupted or unreadable PDF document.",
        )

    if num_pages <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The uploaded PDF contains zero pages.",
        )

    if num_pages > remaining_page_budget:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"PDF has {num_pages} pages, which exceeds the remaining allowed limit of {remaining_page_budget} page(s).",
        )

    prepared_pages: List[PreparedPageAsset] = []
    pdf_doc = None
    try:
        pdf_doc = pdfium.PdfDocument(raw_bytes)
        for idx in range(num_pages):
            # Extract single-page PDF slice so each page has its own standalone original + PNG preview
            writer = pypdf.PdfWriter()
            writer.add_page(reader.pages[idx])
            page_pdf_buf = io.BytesIO()
            writer.write(page_pdf_buf)
            page_pdf_bytes = page_pdf_buf.getvalue()
            page_hash = hashlib.sha256(page_pdf_bytes).hexdigest()

            # Render crisp PNG (~160 DPI: scale=2.2) balanced for speed and low memory
            pdf_page = pdf_doc[idx]
            bitmap = pdf_page.render(scale=2.2)
            pil_image = bitmap.to_pil().convert("RGB")
            width_px, height_px = pil_image.size

            max_dim = 1600
            if max(width_px, height_px) > max_dim:
                scale = max_dim / float(max(width_px, height_px))
                width_px = int(width_px * scale)
                height_px = int(height_px * scale)
                pil_image = pil_image.resize((width_px, height_px), Image.Resampling.LANCZOS)

            prev_buf = io.BytesIO()
            pil_image.save(prev_buf, format="PNG", optimize=True)
            prev_bytes = prev_buf.getvalue()

            orig_key = f"{uuid.uuid4().hex}_p{idx + 1}.pdf"
            prev_key = f"{uuid.uuid4().hex}_p{idx + 1}_prev.png"
            _save_bytes_atomically(orig_key, page_pdf_bytes)
            _save_bytes_atomically(prev_key, prev_bytes)

            page_label = safe_name if num_pages == 1 else f"{safe_name} (Page {idx + 1})"
            prepared_pages.append(
                PreparedPageAsset(
                    original_filename=page_label[:255],
                    mime_type="application/pdf",
                    storage_key=orig_key,
                    preview_storage_key=prev_key,
                    file_size_bytes=len(page_pdf_bytes),
                    width_px=width_px,
                    height_px=height_px,
                    sha256_hash=page_hash,
                    original_bytes=page_pdf_bytes,
                    preview_bytes=prev_bytes,
                )
            )
    except HTTPException:
        raise
    except Exception as exc:
        for asset in prepared_pages:
            delete_stored_file_quietly(asset.storage_key)
            delete_stored_file_quietly(asset.preview_storage_key)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Failed to render PDF pages: {str(exc)}",
        )
    finally:
        if pdf_doc is not None:
            try:
                pdf_doc.close()
            except Exception:
                pass

    return prepared_pages


def transform_page_preview(
    preview_storage_key: str,
    rotate_degrees: Optional[int] = None,
    crop_box: Optional[Dict[str, float]] = None,
    fallback_bytes: Optional[bytes] = None,
) -> Tuple[int, int, int, bytes]:
    """
    Applies clockwise rotation (90, 180, 270, -90) and/or normalized crop {x, y, width, height}
    to an existing page preview PNG. Returns (new_width, new_height, applied_rotation_delta, new_bytes).
    """
    path = ensure_file_cached(preview_storage_key, fallback_bytes)
    if not os.path.exists(path):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document page preview image not found",
        )

    applied_rot = 0
    with Image.open(path) as img:
        work = img.convert("RGB")

        if rotate_degrees is not None:
            norm_rot = rotate_degrees % 360
            if norm_rot not in (0, 90, 180, 270):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Rotation must be a multiple of 90 degrees (90, 180, 270).",
                )
            if norm_rot == 90:
                work = work.transpose(Image.Transpose.ROTATE_270)
            elif norm_rot == 180:
                work = work.transpose(Image.Transpose.ROTATE_180)
            elif norm_rot == 270:
                work = work.transpose(Image.Transpose.ROTATE_90)
            applied_rot = norm_rot

        if crop_box is not None:
            w, h = work.size
            cx = max(0.0, min(0.95, float(crop_box.get("x", 0.0))))
            cy = max(0.0, min(0.95, float(crop_box.get("y", 0.0))))
            cw = max(0.05, min(1.0 - cx, float(crop_box.get("width", 1.0))))
            ch = max(0.05, min(1.0 - cy, float(crop_box.get("height", 1.0))))

            left = int(round(cx * w))
            top = int(round(cy * h))
            right = max(left + 32, min(w, int(round((cx + cw) * w))))
            bottom = max(top + 32, min(h, int(round((cy + ch) * h))))
            if right - left < 32 or bottom - top < 32:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Selected crop area is too small.",
                )
            work = work.crop((left, top, right, bottom))

        new_w, new_h = work.size
        buf = io.BytesIO()
        work.save(buf, format="PNG", optimize=True)
        new_bytes = buf.getvalue()

    _save_bytes_atomically(preview_storage_key, new_bytes)
    return new_w, new_h, applied_rot, new_bytes
