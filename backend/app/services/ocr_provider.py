import abc
import csv
import gc
import io
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import numpy as np
from PIL import Image, ImageFilter, ImageOps
import pypdf

from backend.app.core.config import settings
from backend.app.core.logging import logger


class OCRProcessingError(Exception):
    """Raised when an OCR engine fails to process a document page."""


@dataclass
class OCRRegion:
    page_number: int
    text: str
    confidence: float
    x: float
    y: float
    width: float
    height: float


@dataclass
class OCRPageResult:
    page_number: int
    regions: List[OCRRegion] = field(default_factory=list)
    average_confidence: float = 0.0
    detected_rotation: int = 0
    provider_used: str = "rapidocr"


class BaseOCRProvider(abc.ABC):
    """Modular abstract interface for pluggable OCR engines."""

    provider_name: str = "base"

    @abc.abstractmethod
    def recognize_image(self, image: Image.Image, page_number: int = 1) -> OCRPageResult:
        """Runs OCR on a PIL RGB Image and returns normalized bounding boxes and confidence scores."""
        raise NotImplementedError


_RAPID_OCR_INSTANCE = None


def _get_rapid_ocr_engine():
    global _RAPID_OCR_INSTANCE
    if _RAPID_OCR_INSTANCE is None:
        if os.getenv("VERCEL") and not os.path.isdir("/opt/rapidocr_cache"):
            os.environ["HOME"] = "/tmp"
            os.environ["XDG_CACHE_HOME"] = "/tmp/.cache"
            os.makedirs("/tmp/.cache", exist_ok=True)
        try:
            try:
                from rapidocr import RapidOCR as RapidOCRV3

                try:
                    _RAPID_OCR_INSTANCE = RapidOCRV3(
                        params={
                            "Global.use_cls": False,
                            "Rec.rec_batch_num": 1,
                            "Det.limit_side_len": 736,
                            "EngineConfig.onnxruntime.intra_op_num_threads": 1,
                            "EngineConfig.onnxruntime.inter_op_num_threads": 1,
                        }
                    )
                except Exception:
                    _RAPID_OCR_INSTANCE = RapidOCRV3()
            except ImportError:
                from rapidocr_onnxruntime import RapidOCR

                # Tuned for low-memory / single-vCPU cloud instances (e.g., Render 512MB tier):
                # - use_cls=False saves ~40MB (rotation recovery handled cleanly in recognize_image)
                # - rec_batch_num=1 cuts recognition peak RAM by 6x
                # - det_limit_side_len=736 + single-threaded ONNX keeps total RSS < 200MB
                _RAPID_OCR_INSTANCE = RapidOCR(
                    use_cls=False,
                    rec_batch_num=1,
                    det_limit_side_len=736,
                    intra_op_num_threads=1,
                    inter_op_num_threads=1,
                )
        except Exception as exc:
            raise OCRProcessingError(
                f"RapidOCR engine is unavailable on this server: {type(exc).__name__}: {exc}"
            ) from exc
    return _RAPID_OCR_INSTANCE


def _enhance_low_quality_image(image: Image.Image) -> Image.Image:
    """
    Enhances blurry, low-contrast, or low-resolution document scans
    using adaptive upscaling, autocontrast, and unsharp masking.
    """
    work = image.convert("RGB")
    w, h = work.size
    if max(w, h) < 1100:
        scale = 1400.0 / float(max(w, h))
        work = work.resize(
            (int(round(w * scale)), int(round(h * scale))),
            Image.Resampling.LANCZOS,
        )
    gray = ImageOps.grayscale(work)
    contrasted = ImageOps.autocontrast(gray, cutoff=1)
    sharpened = contrasted.filter(
        ImageFilter.UnsharpMask(radius=1.6, percent=175, threshold=2)
    )
    return sharpened.convert("RGB")


def _score_ocr_quality(regions: List[OCRRegion]) -> float:
    """
    Computes a composite legibility score combining confidence, token count,
    and presence of recognizable invoice/receipt vocabulary.
    """
    if not regions:
        return 0.0
    alnum_chars = sum(sum(1 for c in r.text if c.isalnum()) for r in regions)
    if alnum_chars == 0:
        return 0.0
    avg_conf = sum(r.confidence for r in regions) / len(regions)
    joined_lower = " ".join(r.text.lower() for r in regions)
    keywords = (
        "delgone",
        "tin",
        "fs",
        "total",
        "subtotal",
        "vat",
        "date",
        "qty",
        "quantity",
        "price",
        "description",
        "bill",
        "cash",
        "credit",
        "receipt",
        "invoice",
        "birr",
        "etb",
    )
    kw_hits = sum(1 for kw in keywords if kw in joined_lower)
    density_bonus = min(0.25, alnum_chars / 400.0)
    kw_bonus = min(0.45, kw_hits * 0.06)
    return avg_conf + density_bonus + kw_bonus


class RapidOCRProvider(BaseOCRProvider):
    """
    Self-contained PaddleOCR v4 ONNX runtime provider.
    Supports normalized bounding boxes, per-line confidence scores,
    blurry scan enhancement, and automatic 90/180/270 rotation recovery.
    """

    provider_name = "rapidocr"

    def _run_single_pass(
        self, image: Image.Image, page_number: int
    ) -> Tuple[List[OCRRegion], float]:
        engine = _get_rapid_ocr_engine()
        rgb = image.convert("RGB")
        w, h = rgb.size
        if w <= 0 or h <= 0:
            return [], 0.0

        # Cap inference dimension to 1280px to keep RAM low and speed high (bboxes are normalized 0..1)
        max_ocr_side = 1280
        if max(w, h) > max_ocr_side:
            scale = max_ocr_side / float(max(w, h))
            rgb = rgb.resize(
                (int(round(w * scale)), int(round(h * scale))),
                Image.Resampling.LANCZOS,
            )
            w, h = rgb.size

        arr = np.array(rgb)
        try:
            engine_out = engine(arr)
        except Exception as exc:
            raise OCRProcessingError(f"OCR execution failed: {type(exc).__name__}: {exc}") from exc

        # Normalize outputs from both rapidocr v3 (RapidOCROutput) and rapidocr_onnxruntime v1 (tuple)
        raw_entries = []
        if hasattr(engine_out, "boxes") and hasattr(engine_out, "txts"):
            boxes = engine_out.boxes
            txts = engine_out.txts
            scores = getattr(engine_out, "scores", None)
            if boxes is not None and txts is not None:
                score_list = scores if scores is not None else [1.0] * len(txts)
                for box, txt, sc in zip(boxes, txts, score_list):
                    raw_entries.append((box, txt, sc))
        elif isinstance(engine_out, tuple) and len(engine_out) >= 1:
            raw_entries = engine_out[0] or []

        if not raw_entries:
            return [], 0.0

        regions: List[OCRRegion] = []
        for entry in raw_entries:
            if not entry or len(entry) < 3:
                continue
            box, text, score = entry[0], str(entry[1] or "").strip(), float(entry[2] or 0.0)
            if not text:
                continue
            xs = [float(pt[0]) for pt in box]
            ys = [float(pt[1]) for pt in box]
            min_x = max(0.0, min(xs) / w)
            min_y = max(0.0, min(ys) / h)
            max_x = min(1.0, max(xs) / w)
            max_y = min(1.0, max(ys) / h)
            regions.append(
                OCRRegion(
                    page_number=page_number,
                    text=text,
                    confidence=max(0.0, min(1.0, score)),
                    x=round(min_x, 4),
                    y=round(min_y, 4),
                    width=round(max(0.005, max_x - min_x), 4),
                    height=round(max(0.005, max_y - min_y), 4),
                )
            )

        # Sort top-to-bottom, left-to-right using row tolerance
        regions.sort(key=lambda r: (round(r.y / 0.015), r.x))
        avg_conf = (
            sum(r.confidence for r in regions) / len(regions) if regions else 0.0
        )
        return regions, round(avg_conf, 4)

    def recognize_image(self, image: Image.Image, page_number: int = 1) -> OCRPageResult:
        base_regions, base_conf = self._run_single_pass(image, page_number)
        best_regions = base_regions
        best_conf = base_conf
        best_score = _score_ocr_quality(base_regions)
        best_rotation = 0

        # 1. If scan looks blurry or low-confidence, run contrast/sharpen enhancement pass
        if best_conf < 0.68 or len(best_regions) < 3:
            enhanced = _enhance_low_quality_image(image)
            enh_regions, enh_conf = self._run_single_pass(enhanced, page_number)
            enh_score = _score_ocr_quality(enh_regions)
            if enh_score > best_score + 0.04:
                best_regions = enh_regions
                best_conf = enh_conf
                best_score = enh_score

        # 2. Detect 180° upside-down layout (RapidOCR's internal angle classifier reads inverted lines
        #    with high confidence, but header regions appear near the bottom and totals near the top)
        header_ys = [
            r.y
            for r in best_regions
            if any(
                k in r.text.lower()
                for k in ("delgone", "bill to", "billto", "cash sales", "credit sales", "sales invoice", "sales receipt")
            )
        ]
        footer_ys = [
            r.y
            for r in best_regions
            if any(k in r.text.lower() for k in ("grand total", "subtotal", "amount in words"))
        ]
        is_inverted_180 = bool(header_ys and footer_ys and min(header_ys) > max(footer_ys))

        # 3. If upright recognition is poor, lacks keywords, or is inverted 180°, test candidate rotations
        joined = " ".join(r.text.lower() for r in best_regions)
        has_anchor_kw = any(
            kw in joined
            for kw in ("delgone", "total", "subtotal", "tin", "fs", "date", "description", "price")
        )
        if is_inverted_180:
            rot180_img = image.convert("RGB").transpose(Image.Transpose.ROTATE_180)
            rot_regions, rot_conf = self._run_single_pass(rot180_img, page_number)
            if rot_regions:
                best_regions = rot_regions
                best_conf = rot_conf
                best_score = _score_ocr_quality(rot_regions)
                best_rotation = 180
        elif not has_anchor_kw or best_conf < 0.65 or len(best_regions) < 3:
            for cw_deg, transpose_op in (
                (90, Image.Transpose.ROTATE_270),
                (180, Image.Transpose.ROTATE_180),
                (270, Image.Transpose.ROTATE_90),
            ):
                rotated_img = image.convert("RGB").transpose(transpose_op)
                rot_regions, rot_conf = self._run_single_pass(rotated_img, page_number)
                rot_score = _score_ocr_quality(rot_regions)
                if rot_score > best_score + 0.12:
                    best_regions = rot_regions
                    best_conf = rot_conf
                    best_score = rot_score
                    best_rotation = cw_deg

        gc.collect()
        return OCRPageResult(
            page_number=page_number,
            regions=best_regions,
            average_confidence=best_conf,
            detected_rotation=best_rotation,
            provider_used=self.provider_name,
        )


class TesseractOCRProvider(BaseOCRProvider):
    """
    Optional Tesseract CLI OCR provider (requires system `tesseract` executable).
    """

    provider_name = "tesseract"

    def recognize_image(self, image: Image.Image, page_number: int = 1) -> OCRPageResult:
        tesseract_bin = shutil.which("tesseract")
        if not tesseract_bin:
            raise OCRProcessingError(
                "Tesseract OCR binary is not installed on this server. Switch active OCR provider to 'rapidocr'."
            )

        rgb = image.convert("RGB")
        w, h = rgb.size
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            tmp_path = tmp.name
            rgb.save(tmp_path, format="PNG")

        try:
            proc = subprocess.run(
                [tesseract_bin, tmp_path, "stdout", "--oem", "1", "tsv"],
                capture_output=True,
                text=True,
                timeout=45,
                check=False,
            )
            if proc.returncode != 0:
                raise OCRProcessingError("Tesseract OCR process returned a non-zero exit status.")

            reader = csv.DictReader(io.StringIO(proc.stdout), delimiter="\t")
            line_groups: Dict[Tuple[str, str, str], List[Dict[str, str]]] = {}
            for row in reader:
                txt = (row.get("text") or "").strip()
                conf_raw = float(row.get("conf") or -1)
                if not txt or conf_raw < 0:
                    continue
                key = (
                    row.get("block_num", "0"),
                    row.get("par_num", "0"),
                    row.get("line_num", "0"),
                )
                line_groups.setdefault(key, []).append(row)

            regions: List[OCRRegion] = []
            for words in line_groups.values():
                text_line = " ".join((wd.get("text") or "").strip() for wd in words).strip()
                if not text_line:
                    continue
                confs = [max(0.0, min(100.0, float(wd.get("conf") or 0))) / 100.0 for wd in words]
                lefts = [int(wd.get("left") or 0) for wd in words]
                tops = [int(wd.get("top") or 0) for wd in words]
                rights = [int(wd.get("left") or 0) + int(wd.get("width") or 0) for wd in words]
                bottoms = [int(wd.get("top") or 0) + int(wd.get("height") or 0) for wd in words]

                min_x = max(0.0, min(lefts) / max(1, w))
                min_y = max(0.0, min(tops) / max(1, h))
                max_x = min(1.0, max(rights) / max(1, w))
                max_y = min(1.0, max(bottoms) / max(1, h))
                regions.append(
                    OCRRegion(
                        page_number=page_number,
                        text=text_line,
                        confidence=round(sum(confs) / len(confs), 4),
                        x=round(min_x, 4),
                        y=round(min_y, 4),
                        width=round(max(0.005, max_x - min_x), 4),
                        height=round(max(0.005, max_y - min_y), 4),
                    )
                )

            avg_conf = sum(r.confidence for r in regions) / len(regions) if regions else 0.0
            return OCRPageResult(
                page_number=page_number,
                regions=regions,
                average_confidence=round(avg_conf, 4),
                detected_rotation=0,
                provider_used=self.provider_name,
            )
        finally:
            try:
                os.remove(tmp_path)
            except Exception:
                pass


def extract_embedded_pdf_regions(pdf_path: str, page_number: int) -> List[OCRRegion]:
    """
    Fallback extractor for digitally generated PDFs when visual OCR returns no regions.
    """
    try:
        reader = pypdf.PdfReader(pdf_path)
        if not reader.pages:
            return []
        raw_text = reader.pages[0].extract_text() or ""
        lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
        total = max(1, len(lines))
        regions: List[OCRRegion] = []
        for idx, ln in enumerate(lines):
            regions.append(
                OCRRegion(
                    page_number=page_number,
                    text=ln,
                    confidence=0.98,
                    x=0.05,
                    y=round(min(0.95, 0.04 + (idx / total) * 0.9), 4),
                    width=0.90,
                    height=round(min(0.08, 0.85 / total), 4),
                )
            )
        return regions
    except Exception:
        return []


_PROVIDER_REGISTRY: Dict[str, type] = {
    "rapidocr": RapidOCRProvider,
    "tesseract": TesseractOCRProvider,
}


def register_ocr_provider(name: str, provider_cls: type) -> None:
    _PROVIDER_REGISTRY[name.strip().lower()] = provider_cls


def get_ocr_provider(provider_name: Optional[str] = None) -> BaseOCRProvider:
    chosen = (provider_name or settings.OCR_PROVIDER or "rapidocr").strip().lower()
    cls = _PROVIDER_REGISTRY.get(chosen)
    if not cls:
        logger.warning("Unknown OCR provider '%s', falling back to 'rapidocr'", chosen)
        cls = RapidOCRProvider
    return cls()
