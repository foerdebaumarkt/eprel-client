"""Read an EPREL registration number from the QR code of an energy label.

Since 2021 every EU energy label carries a QR code that leads to the
product's entry in EPREL; the number at its end is the registration number.
Reading it needs the extra ``[qr]``: Pillow opens the image, zxing-cpp reads
the code.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .errors import QrError

_REGISTRATION_NUMBER_RE = re.compile(r"(?<!\d)(\d{6,})(?!\d)")
_EPREL_HOST_SUFFIX = "eprel.ec.europa.eu"


@dataclass(frozen=True, slots=True)
class QrResult:
    """The QR code that held a registration number, and the number."""

    payload: str
    registration_number: str


def _first_registration(payloads: list[str]) -> QrResult:
    if not payloads:
        raise QrError("No QR code found in the image")

    for payload in payloads:
        registration_number = extract_registration_number(payload)
        if registration_number:
            return QrResult(payload=payload, registration_number=registration_number)

    joined_payloads = ", ".join(repr(payload) for payload in payloads)
    raise QrError(
        "QR code decoded successfully, but no EPREL registration number was found "
        f"in these payloads: {joined_payloads}"
    )


def extract_registration_number(payload: str) -> str | None:
    """Extract the EPREL registration number from a QR payload."""

    normalized = payload.strip()
    if not normalized:
        return None

    if normalized.isdigit():
        return normalized

    parsed = urlparse(normalized)
    query = parse_qs(parsed.query)
    for key in ("registrationNumber", "registrationnumber", "id"):
        for value in query.get(key, []):
            match = _REGISTRATION_NUMBER_RE.search(value)
            if match:
                return match.group(1)

    if parsed.netloc.lower().endswith(_EPREL_HOST_SUFFIX):
        path_segments = [segment for segment in parsed.path.split("/") if segment]
        for segment in reversed(path_segments):
            if segment.isdigit():
                return segment

    match = _REGISTRATION_NUMBER_RE.search(normalized)
    if match:
        return match.group(1)
    return None


def _resize_candidate(image: Any, *, scale: int) -> Any:
    from PIL import Image

    if scale <= 1:
        return image.copy()

    resample = (
        Image.Resampling.NEAREST
        if getattr(image, "mode", None) == "1"
        else Image.Resampling.LANCZOS
    )
    return image.resize((image.width * scale, image.height * scale), resample=resample)


def _threshold_candidate(image: Any, *, cutoff: int) -> Any:
    return image.point(lambda value: 255 if value > cutoff else 0, mode="L")


def _build_decode_candidates(image: Any) -> list[Any]:
    from PIL import ImageFilter, ImageOps

    normalized = ImageOps.exif_transpose(image)
    grayscale = ImageOps.grayscale(normalized)
    autocontrast = ImageOps.autocontrast(grayscale)
    threshold = _threshold_candidate(autocontrast, cutoff=180)

    candidates: list[Any] = [
        normalized.copy(),
        grayscale,
        autocontrast,
        _resize_candidate(grayscale, scale=3),
        _resize_candidate(threshold, scale=3),
    ]

    crop_left = int(normalized.width * 0.55)
    crop_top = int(normalized.height * 0.68)
    if crop_left < normalized.width and crop_top < normalized.height:
        qr_crop = normalized.crop((crop_left, crop_top, normalized.width, normalized.height))
        qr_crop_gray = ImageOps.autocontrast(ImageOps.grayscale(qr_crop))
        qr_crop_threshold = _threshold_candidate(qr_crop_gray, cutoff=170)
        candidates.append(_resize_candidate(qr_crop_gray, scale=4).filter(ImageFilter.SHARPEN))
        candidates.append(_resize_candidate(qr_crop_threshold, scale=4).filter(ImageFilter.SHARPEN))

    return candidates


def _read_qr_codes(image: Any) -> list[bytes]:
    """What each QR code in the image holds, as its bytes.

    QR codes only: a label's barcode is a number too, and would pass for a
    registration number.
    """
    import zxingcpp

    only_qr = zxingcpp.BarcodeFormats(zxingcpp.BarcodeFormat.QRCode)
    found = zxingcpp.read_barcodes(image, formats=only_qr)
    return [barcode.bytes for barcode in found]


def _decode_qr_payloads_from_image(image: Any) -> list[str]:
    payloads: list[str] = []
    seen_payloads: set[str] = set()

    for candidate in _build_decode_candidates(image):
        for content in _read_qr_codes(candidate):
            payload = content.decode("utf-8", errors="replace").strip()
            if payload and payload not in seen_payloads:
                seen_payloads.add(payload)
                payloads.append(payload)

    return payloads


def _decode_qr_payloads(image: bytes | os.PathLike[str] | str) -> list[str]:
    from PIL import Image

    if isinstance(image, bytes):
        if not image:
            raise QrError("The image is empty")
        source: BytesIO | Path = BytesIO(image)
        name = "The image"
    else:
        source = Path(image)
        if not source.is_file():
            raise QrError(f"Image not found: {source}")
        name = f"The image {source}"

    try:
        with Image.open(source) as opened:
            return _decode_qr_payloads_from_image(opened)
    except OSError as exc:
        raise QrError(f"{name} cannot be read as an image: {exc}") from exc


def read_registration_number(image: bytes | os.PathLike[str] | str) -> QrResult:
    """The first EPREL registration number held by a QR code in the image.

    ``image`` is the file's content or its path. Raises ``QrError`` when the
    image cannot be read, holds no QR code, or none of its QR codes holds a
    registration number.
    """
    return _first_registration(_decode_qr_payloads(image))
