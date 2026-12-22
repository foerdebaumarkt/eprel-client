"""Reading the registration number from a label image, through the real
zxing-cpp.

Both labels under tests/fixtures/ are drawn, 300 x 600 pixels, no supplier's.

- ``eprel_label_with_qr.png``: a head, seven bars and, bottom right, a QR code
  holding ``https://eprel.ec.europa.eu/qr/1234567``.
- ``eprel_label_with_qr_and_ean.png``: a head, the EAN-13 barcode
  2000000123455 and a QR code whose content has a zero byte in it and no
  number.
"""

from __future__ import annotations

import re
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from eprel_client import (
    QrError,
    extract_registration_number,
    read_registration_number,
)
from eprel_client import (
    qr as eprel_qr,
)

FIXTURES = Path(__file__).parent / "fixtures"
LABEL = FIXTURES / "eprel_label_with_qr.png"
LABEL_WITH_EAN = FIXTURES / "eprel_label_with_qr_and_ean.png"
CONTENT = b"https://eprel.ec.europa.eu/qr/1234567"
CONTENT_WITH_ZERO_BYTE = b"https://example.test/label\x00after-the-zero-byte"


def _png(width: int = 20, height: int = 20) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (width, height), color="white").save(buffer, format="PNG")
    return buffer.getvalue()


def test_extract_registration_number_from_plain_digits() -> None:
    assert extract_registration_number("1234567890") == "1234567890"


def test_extract_registration_number_from_eprel_qr_url() -> None:
    payload = "https://eprel.ec.europa.eu/qr/1234567890"
    assert extract_registration_number(payload) == "1234567890"


def test_extract_registration_number_from_eprel_screen_url() -> None:
    payload = "https://eprel.ec.europa.eu/screen/product/lightsources/1234567890"
    assert extract_registration_number(payload) == "1234567890"


def test_extract_registration_number_from_query_parameter() -> None:
    payload = "https://example.test/lookup?registrationNumber=00123456"
    assert extract_registration_number(payload) == "00123456"


def test_the_first_payload_with_a_number_is_the_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        eprel_qr,
        "_decode_qr_payloads",
        lambda image: [
            "not-an-eprel-payload",
            "https://eprel.ec.europa.eu/qr/1234567890",
        ],
    )

    result = read_registration_number(b"placeholder")

    assert result.payload == "https://eprel.ec.europa.eu/qr/1234567890"
    assert result.registration_number == "1234567890"


def test_an_image_without_a_qr_code_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(eprel_qr, "_decode_qr_payloads", lambda image: [])

    with pytest.raises(QrError, match="No QR code found"):
        read_registration_number(b"placeholder")


def test_a_qr_code_without_a_number_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        eprel_qr,
        "_decode_qr_payloads",
        lambda image: ["https://example.test/no-registration-here"],
    )

    with pytest.raises(QrError, match="no EPREL registration number"):
        read_registration_number(b"placeholder")


def test_later_candidates_are_tried(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []

    def read_at_the_fourth(candidate: object) -> list[bytes]:
        calls.append(1)
        if len(calls) < 4:
            return []
        return [b"https://eprel.ec.europa.eu/qr/123456"]

    monkeypatch.setattr(eprel_qr, "_read_qr_codes", read_at_the_fourth)

    assert read_registration_number(_png()).registration_number == "123456"
    assert len(calls) >= 4


@pytest.mark.parametrize("mode", ["1", "L", "P", "RGB", "RGBA", "LA", "CMYK"])
def test_reads_the_qr_code_of_an_image_of_any_mode(mode: str) -> None:
    with Image.open(LABEL) as label:
        assert eprel_qr._read_qr_codes(label.convert(mode)) == [CONTENT]


def test_reads_every_qr_code_of_an_image() -> None:
    with Image.open(LABEL) as label, Image.open(LABEL_WITH_EAN) as other:
        both = Image.new("L", (label.width * 2, label.height), 255)
        both.paste(label, (0, 0))
        both.paste(other, (label.width, 0))

    assert sorted(eprel_qr._read_qr_codes(both)) == sorted([CONTENT, CONTENT_WITH_ZERO_BYTE])


def test_reads_qr_codes_and_no_other_kind_of_code() -> None:
    """The barcode beside the QR code is a number, and is left alone."""
    with Image.open(LABEL_WITH_EAN) as label:
        assert eprel_qr._read_qr_codes(label) == [CONTENT_WITH_ZERO_BYTE]


def test_a_zero_byte_does_not_end_the_content() -> None:
    with Image.open(LABEL_WITH_EAN) as label:
        (content,) = eprel_qr._read_qr_codes(label)

    assert content.endswith(b"\x00after-the-zero-byte")


def test_an_image_without_a_code_gives_nothing() -> None:
    assert eprel_qr._read_qr_codes(Image.new("RGB", (300, 600), "white")) == []


@pytest.mark.parametrize(
    ("image", "message"),
    [
        (b"", "The image is empty"),
        (b"not an image", "The image cannot be read as an image"),
    ],
    ids=["empty", "not-an-image"],
)
def test_bytes_that_are_no_image_raise(image: bytes, message: str) -> None:
    with pytest.raises(QrError, match=message):
        read_registration_number(image)


def test_a_missing_file_raises(tmp_path: Path) -> None:
    missing = tmp_path / "label.png"

    with pytest.raises(QrError, match="Image not found"):
        read_registration_number(missing)


def test_a_file_that_is_no_image_raises(tmp_path: Path) -> None:
    text = tmp_path / "label.png"
    text.write_text("not an image", encoding="utf-8")

    with pytest.raises(QrError, match=re.escape(f"The image {text} cannot be read")):
        read_registration_number(str(text))


def test_reads_the_registration_number_of_a_label_file() -> None:
    """Through the real library; the label is described at the top."""
    result = read_registration_number(LABEL)

    assert result.payload == "https://eprel.ec.europa.eu/qr/1234567"
    assert result.registration_number == "1234567"


def test_reads_the_registration_number_of_label_bytes() -> None:
    assert read_registration_number(LABEL.read_bytes()).registration_number == ("1234567")


def test_a_barcode_on_the_label_is_not_the_registration_number() -> None:
    """Any number of six digits counts as a registration number, so an EAN
    would: the label's QR code holds none, the barcode beside it thirteen."""
    with pytest.raises(QrError, match="no EPREL registration number"):
        read_registration_number(LABEL_WITH_EAN)


def test_a_label_without_a_code_has_no_registration_number() -> None:
    with pytest.raises(QrError, match="No QR code found"):
        read_registration_number(_png(300, 600))
