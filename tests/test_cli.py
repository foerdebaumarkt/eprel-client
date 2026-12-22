"""The command ``eprel``, with EPREL stood in for by a fake client.

The QR commands read the drawn labels under tests/fixtures/ through the real
zxing-cpp (see test_qr.py).
"""

from __future__ import annotations

import io
import json
import runpy
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Self

import pytest
import requests

from eprel_client import (
    EprelAsset,
    EprelAuthenticationError,
    EprelProduct,
    LightSourceProduct,
    cli,
)

FIXTURES = Path(__file__).parent / "fixtures"
LABEL = FIXTURES / "eprel_label_with_qr.png"
LABEL_WITHOUT_NUMBER = FIXTURES / "eprel_label_with_qr_and_ean.png"

LAMP = {
    "eprelRegistrationNumber": "1234567",
    "productGroup": "lightsources",
    "versionId": 42,
    "energyClass": "F",
    "powerOnMode": 15,
    "luminousFlux": 1680,
    "correlatedColourTemperature": 4000,
    "capType": "G5",
}


@dataclass
class FakeEprel:
    """What EPREL answers, and what the command asked of it."""

    products: dict[tuple[str, str], EprelProduct] = field(default_factory=dict)
    label: EprelAsset | None = None
    sheet: EprelAsset | None = None
    refuse_key: bool = False
    fail_with: Exception | None = None
    made: list[dict[str, Any]] = field(default_factory=list)
    asked: list[tuple[str, Any]] = field(default_factory=list)

    def client(self, api_key: str | None, *, base_url: str) -> FakeClient:
        """Stands in for EprelClient's constructor."""
        self.made.append({"api_key": api_key, "base_url": base_url})
        return FakeClient(self)


class FakeClient:
    def __init__(self, eprel: FakeEprel) -> None:
        self.eprel = eprel

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.eprel.asked.append(("closed", None))

    def check_api_key(self) -> None:
        self.eprel.asked.append(("check_api_key", None))
        if self.eprel.refuse_key:
            raise EprelAuthenticationError("EPREL refused the request (403)")

    def fetch_product(self, group: str, number: str) -> EprelProduct | None:
        self.eprel.asked.append(("fetch_product", (group, number)))
        if self.eprel.fail_with is not None:
            raise self.eprel.fail_with
        return self.eprel.products.get((group, number))

    def fetch_label(self, product: EprelProduct, *, format: str) -> EprelAsset | None:
        self.eprel.asked.append(("fetch_label", format))
        return self.eprel.label

    def fetch_datasheet(self, product: EprelProduct, *, language: str) -> EprelAsset | None:
        self.eprel.asked.append(("fetch_datasheet", language))
        return self.eprel.sheet


@pytest.fixture
def eprel(monkeypatch: pytest.MonkeyPatch) -> FakeEprel:
    """A fake EPREL that knows the lamp 1234567; no key in the environment."""
    fake = FakeEprel(
        products={
            ("lightsources", "1234567"): LightSourceProduct(
                LAMP, registration_number="1234567", product_group="lightsources"
            )
        }
    )
    monkeypatch.setattr(cli, "EprelClient", fake.client)
    monkeypatch.delenv("EPREL_API_KEY", raising=False)
    return fake


def _run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    code = cli.main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


# -- qr


def test_qr_prints_the_registration_number(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert _run(capsys, "qr", str(LABEL)) == (0, "1234567\n", "")


def test_qr_as_json(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, _ = _run(capsys, "qr", str(LABEL), "--json")

    assert code == 0
    assert json.loads(out) == {
        "image": str(LABEL),
        "payload": "https://eprel.ec.europa.eu/qr/1234567",
        "registration_number": "1234567",
    }


def test_a_label_without_a_number_is_a_failure(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code, out, err = _run(capsys, "qr", str(LABEL_WITHOUT_NUMBER))

    assert (code, out) == (3, "")
    assert err.startswith("eprel: error: ")
    assert "no EPREL registration number" in err


@pytest.mark.parametrize("module", ["PIL", "zxingcpp"])
def test_without_the_extra_it_names_it(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], module: str
) -> None:
    def missing(image: object) -> None:
        raise ModuleNotFoundError(f"No module named '{module}'", name=module)

    monkeypatch.setattr(cli, "read_registration_number", missing)

    code, _, err = _run(capsys, "qr", str(LABEL))

    assert code == 3
    assert "install the extra [qr]" in err


def test_another_missing_module_is_not_hidden(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(image: object) -> None:
        raise ModuleNotFoundError("No module named 'elsewhere'", name="elsewhere")

    monkeypatch.setattr(cli, "read_registration_number", broken)

    with pytest.raises(ModuleNotFoundError, match="elsewhere"):
        cli.main(["qr", str(LABEL)])


# -- product


def test_product_prints_one_line_per_value(
    eprel: FakeEprel, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, _ = _run(capsys, "product", "lightsources", "1234567")

    assert code == 0
    assert out.splitlines() == [
        "registration_number: 1234567",
        "product_group: lightsources",
        "version_id: 42",
        "energy_class: F",
        "nominal_power_w: 15",
        "luminous_flux_lm: 1680",
        "colour_temperature_k: 4000",
        "beam_angle_degrees: -",
        "cap_type: G5",
        "equivalent_power: -",
        "energy_consumption_kwh_1000h: -",
    ]
    assert eprel.asked[-1] == ("closed", None)


def test_product_as_json_and_raw(eprel: FakeEprel, capsys: pytest.CaptureFixture[str]) -> None:
    _, out, _ = _run(capsys, "product", "lightsources", "1234567", "--json")
    assert json.loads(out)["luminous_flux_lm"] == "1680"
    assert json.loads(out)["beam_angle_degrees"] is None

    _, out, _ = _run(capsys, "product", "lightsources", "1234567", "--raw")
    assert json.loads(out) == LAMP


def test_output_is_utf8_whatever_the_console_uses(
    eprel: FakeEprel, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows writes redirected output in its ANSI code page before Python
    3.15; cp1252 has no Ł."""
    eprel.products[("lightsources", "1234567")] = LightSourceProduct(
        LAMP | {"supplierOrTrademark": "Łódź Lumen"},
        registration_number="1234567",
        product_group="lightsources",
    )
    written = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(written, encoding="cp1252"))

    code = cli.main(["product", "lightsources", "1234567", "--raw"])
    sys.stdout.flush()

    assert code == 0
    assert json.loads(written.getvalue().decode("utf-8"))["supplierOrTrademark"] == "Łódź Lumen"


def test_another_group_shows_what_every_product_has(
    eprel: FakeEprel, capsys: pytest.CaptureFixture[str]
) -> None:
    eprel.products[("refrigeratingappliances2019", "2345678")] = EprelProduct(
        {"versionId": 3, "energyClass": "D"},
        registration_number="2345678",
        product_group="refrigeratingappliances2019",
    )

    _, out, _ = _run(capsys, "product", "refrigeratingappliances2019", "2345678", "--json")

    assert json.loads(out) == {
        "registration_number": "2345678",
        "product_group": "refrigeratingappliances2019",
        "version_id": "3",
        "energy_class": "D",
    }


def test_an_unknown_product_is_not_found(
    eprel: FakeEprel, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(capsys, "product", "lightsources", "7654321") == (
        1,
        "",
        "eprel: EPREL has no lightsources product 7654321\n",
    )


def test_eprel_out_of_reach_is_a_failure(
    eprel: FakeEprel, capsys: pytest.CaptureFixture[str]
) -> None:
    eprel.fail_with = requests.ConnectionError("Read timed out.")

    code, _, err = _run(capsys, "product", "lightsources", "1234567")

    assert code == 3
    assert err == "eprel: error: Read timed out.\n"


# -- label and sheet


def test_label_saves_the_file(
    eprel: FakeEprel, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    eprel.label = EprelAsset(download_url="https://eprel.test/x.pdf", content=b"%PDF")
    target = tmp_path / "label.pdf"

    code, out, _ = _run(
        capsys, "label", "lightsources", "1234567", "--format", "PDF", "-o", str(target)
    )

    assert code == 0
    assert target.read_bytes() == b"%PDF"
    assert out == f"{target}: 4 bytes from https://eprel.test/x.pdf\n"
    assert ("fetch_label", "PDF") in eprel.asked


def test_sheet_saves_the_file_as_json(
    eprel: FakeEprel, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    eprel.sheet = EprelAsset(download_url="https://eprel.test/s.pdf", content=b"%PDF-1")
    target = tmp_path / "sheet.pdf"

    code, out, _ = _run(
        capsys,
        "sheet",
        "lightsources",
        "1234567",
        "--language",
        "DE",
        "-o",
        str(target),
        "--json",
    )

    assert code == 0
    assert json.loads(out) == {
        "download_url": "https://eprel.test/s.pdf",
        "path": str(target),
        "bytes": 6,
    }
    assert ("fetch_datasheet", "DE") in eprel.asked


def test_a_missing_file_is_not_found(
    eprel: FakeEprel, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    target = tmp_path / "label.png"

    code, _, err = _run(capsys, "label", "lightsources", "1234567", "-o", str(target))

    assert code == 1
    assert err == "eprel: EPREL has no label for lightsources product 1234567\n"
    assert not target.exists()


def test_a_file_that_cannot_be_written_is_a_failure(
    eprel: FakeEprel, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    eprel.sheet = EprelAsset(download_url="https://eprel.test/s.pdf", content=b"%PDF")

    code, _, err = _run(
        capsys,
        "sheet",
        "lightsources",
        "1234567",
        "-o",
        str(tmp_path / "missing" / "sheet.pdf"),
    )

    assert code == 3
    assert err.startswith("eprel: error: ")


# -- lookup


def test_lookup_goes_from_the_image_to_the_product(
    eprel: FakeEprel, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out, _ = _run(capsys, "lookup", str(LABEL))

    assert code == 0
    assert out.splitlines()[:3] == [
        "qr_payload: https://eprel.ec.europa.eu/qr/1234567",
        "registration_number: 1234567",
        "product_group: lightsources",
    ]
    assert ("fetch_product", ("lightsources", "1234567")) in eprel.asked


@pytest.mark.parametrize(
    ("flag", "product"),
    [("--json", "fields"), ("--raw", "payload")],
)
def test_lookup_as_json(
    eprel: FakeEprel,
    capsys: pytest.CaptureFixture[str],
    flag: str,
    product: str,
) -> None:
    _, out, _ = _run(capsys, "lookup", str(LABEL), flag)

    printed = json.loads(out)
    assert printed["qr"] == {
        "payload": "https://eprel.ec.europa.eu/qr/1234567",
        "registration_number": "1234567",
    }
    if product == "payload":
        assert printed["product"] == LAMP
    else:
        assert printed["product"]["energy_class"] == "F"


def test_lookup_in_another_group(eprel: FakeEprel, capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = _run(capsys, "lookup", str(LABEL), "--group", "refrigeratingappliances2019")

    assert code == 1
    assert err == "eprel: EPREL has no refrigeratingappliances2019 product 1234567\n"


# -- check-key and the shared options


def test_check_key_with_the_key_from_the_environment(
    eprel: FakeEprel,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EPREL_API_KEY", "from-env")

    assert _run(capsys, "check-key") == (0, "EPREL accepts the API key\n", "")
    assert eprel.made == [{"api_key": "from-env", "base_url": "https://eprel.ec.europa.eu/api"}]


def test_options_follow_the_command_and_win_over_the_environment(
    eprel: FakeEprel,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EPREL_API_KEY", "from-env")

    code, out, _ = _run(
        capsys,
        "check-key",
        "--api-key",
        "given",
        "--base-url",
        "https://eprel.test/api",
        "--json",
    )

    assert code == 0
    assert json.loads(out) == {"accepted": True}
    assert eprel.made == [{"api_key": "given", "base_url": "https://eprel.test/api"}]


def test_check_key_without_a_key_names_the_variable(
    eprel: FakeEprel, capsys: pytest.CaptureFixture[str]
) -> None:
    code, _, err = _run(capsys, "check-key")

    assert code == 3
    assert "EPREL_API_KEY" in err
    assert eprel.asked == []


def test_a_refused_key_is_a_failure(eprel: FakeEprel, capsys: pytest.CaptureFixture[str]) -> None:
    eprel.refuse_key = True

    code, _, err = _run(capsys, "check-key", "--api-key", "wrong")

    assert code == 3
    assert err == "eprel: error: EPREL refused the request (403)\n"


def test_a_wrong_call_exits_with_2(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["product", "lightsources"])

    assert excinfo.value.code == 2
    assert "required" in capsys.readouterr().err


def test_python_m_runs_the_command(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["eprel", "qr", str(LABEL)])

    with pytest.raises(SystemExit) as excinfo:
        runpy.run_module("eprel_client", run_name="__main__")

    assert excinfo.value.code == 0
    assert capsys.readouterr().out == "1234567\n"
