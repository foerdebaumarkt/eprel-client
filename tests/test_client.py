from __future__ import annotations

import json
import socket
import threading
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
import requests

from eprel_client import (
    EprelAuthenticationError,
    EprelClient,
    EprelProduct,
    EprelResponseError,
    LightSourceProduct,
)


class DummyResponse(requests.Response):
    def __init__(
        self,
        status_code: int,
        data: Any = None,
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__()
        self.status_code = status_code
        if isinstance(data, (bytes, bytearray)):
            self._content = bytes(data)
            self.headers["Content-Type"] = "application/octet-stream"
        else:
            self._data = data
            self._content = json.dumps(data).encode("utf-8") if data is not None else b""
            self.headers["Content-Type"] = "application/json"
        if headers:
            self.headers.update(headers)

    def json(self, **kwargs: Any) -> Any:
        return getattr(self, "_data", None)

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")


PRODUCT_PAYLOAD = {
    "eprelRegistrationNumber": "123456",
    "productGroup": "lightsources",
    "versionId": 7654321,
}


def test_fetch_product_401_raises_authentication_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        requests.Session,
        "request",
        lambda self, method, url, **kwargs: DummyResponse(401, {}),
    )

    client = EprelClient("secret", base_url="https://eprel.test/api")

    with pytest.raises(EprelAuthenticationError):
        client.fetch_product("lightsources", "123456")


def test_check_api_key_uses_grouped_search_probe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_request(self: Any, method: str, url: str, **kwargs: Any) -> DummyResponse:
        assert method == "GET"
        assert url == "https://eprel.test/api/products/lightsources"
        assert kwargs["params"] == {"modelIdentifier": "test"}
        assert kwargs["headers"]["x-api-key"] == "secret"
        return DummyResponse(200, [])

    monkeypatch.setattr(requests.Session, "request", fake_request)

    client = EprelClient("secret", base_url="https://eprel.test/api")

    client.check_api_key()


def test_check_api_key_403_raises_authentication_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        requests.Session,
        "request",
        lambda self, method, url, **kwargs: DummyResponse(403, {}),
    )

    client = EprelClient("secret", base_url="https://eprel.test/api")

    with pytest.raises(EprelAuthenticationError, match="403"):
        client.check_api_key()


# -- Retries go through urllib3, so they are tested against a real socket. ----
# Patching Session.request, as the tests above do, would skip the adapter that
# does the retrying.


class _ScriptedServer(ThreadingHTTPServer):
    """Answers each request with the next scripted (status, headers, delay)."""

    def __init__(self, script: list[tuple[int, dict[str, str], float]]) -> None:
        super().__init__(("127.0.0.1", 0), _ScriptedHandler)
        self.script = script
        self.paths: list[str] = []


class _ScriptedHandler(BaseHTTPRequestHandler):
    server: _ScriptedServer

    def do_GET(self) -> None:
        self.server.paths.append(self.path)
        status, headers, delay = self.server.script.pop(0)
        if delay:
            # Not time.sleep: the tests stub that out to skip urllib3's backoff.
            threading.Event().wait(delay)
        body = json.dumps(PRODUCT_PAYLOAD if status == 200 else {}).encode()
        # A client that gave up on a slow answer has hung up; that is the test.
        with suppress(BrokenPipeError, ConnectionResetError):
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        return None


@contextmanager
def _eprel_server(
    *script: tuple[int, dict[str, str], float],
) -> Iterator[_ScriptedServer]:
    server = _ScriptedServer(list(script))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.fixture
def slept(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """What urllib3 waited between attempts, without waiting."""
    waits: list[float] = []
    monkeypatch.setattr("urllib3.util.retry.time.sleep", waits.append)
    return waits


def _client(server: _ScriptedServer, **kwargs: Any) -> EprelClient:
    host, port = server.server_address[:2]
    return EprelClient(base_url=f"http://{host!s}:{port}/api", **kwargs)


def test_a_5xx_is_retried_with_backoff(slept: list[float]) -> None:
    with (
        _eprel_server((503, {}, 0), (502, {}, 0), (200, {}, 0)) as server,
        _client(server) as client,
    ):
        details = client.fetch_product("lightsources", "123456")

    assert details is not None
    assert details.version_id == "7654321"
    assert server.paths == ["/api/products/lightsources/123456"] * 3
    # urllib3 asks again at once the first time, then backs off: 2 s * 2,
    # plus up to 0.5 s of jitter.
    assert len(slept) == 1
    assert 4.0 <= slept[0] <= 4.5


def test_a_429_waits_as_long_as_retry_after_says(slept: list[float]) -> None:
    with (
        _eprel_server((429, {"Retry-After": "7"}, 0), (200, {}, 0)) as server,
        _client(server) as client,
    ):
        assert client.fetch_product("lightsources", "123456") is not None

    assert slept == [7]


def test_a_long_retry_after_is_cut_to_a_minute(slept: list[float]) -> None:
    with (
        _eprel_server((429, {"Retry-After": "3600"}, 0), (200, {}, 0)) as server,
        _client(server) as client,
    ):
        assert client.fetch_product("lightsources", "123456") is not None

    assert slept == [60]


def test_retries_are_bounded_and_the_last_answer_is_raised(
    slept: list[float],
) -> None:
    with (
        _eprel_server(*[(503, {}, 0)] * 3) as server,
        _client(server, max_retries=2) as client,
        pytest.raises(requests.HTTPError),
    ):
        client.fetch_product("lightsources", "123456")

    assert len(server.paths) == 3


@pytest.mark.parametrize(
    ("status", "outcome"),
    [(404, "none"), (403, "auth")],
    ids=["unknown-registration", "refused-key"],
)
def test_an_answer_about_the_request_is_not_retried(
    slept: list[float], status: int, outcome: str
) -> None:
    with _eprel_server((status, {}, 0)) as server, _client(server) as client:
        if outcome == "none":
            assert client.fetch_product("lightsources", "123456") is None
        else:
            with pytest.raises(EprelAuthenticationError):
                client.fetch_product("lightsources", "123456")

    assert len(server.paths) == 1
    assert slept == []


def test_a_read_timeout_is_retried(slept: list[float]) -> None:
    # The handler threads are daemons, so the slow first answer costs the
    # test the 1 s timeout, not the 3 s delay.
    with (
        _eprel_server((200, {}, 3.0), (200, {}, 0)) as server,
        _client(server, read_timeout=1.0) as client,
    ):
        assert client.fetch_product("lightsources", "123456") is not None

    assert len(server.paths) == 2


def test_a_refused_connection_is_retried_then_raised(slept: list[float]) -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    # Nothing listens on the port any more.

    with (
        EprelClient(base_url=f"http://127.0.0.1:{port}/api", max_retries=2) as client,
        pytest.raises(requests.ConnectionError),
    ):
        client.fetch_product("lightsources", "123456")

    # Two retries: the first at once, the second after a backoff.
    assert len(slept) == 1


def test_fetch_product_parses_live_lightsource_contract(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requested: list[str] = []

    def fake_request(self: Any, method: str, url: str, **kwargs: Any) -> DummyResponse:
        requested.append(url)
        return DummyResponse(
            200,
            {
                "eprelRegistrationNumber": "123456",
                "productGroup": "lightsources",
                "versionId": 7654321,
                "energyClass": "F",
                "powerOnMode": 15,
                "luminousFlux": 1680,
                "correlatedColourTemp": [
                    {"correlatedColourTemperature": 4000, "id": 1, "orderNumber": 1}
                ],
                "beamAngle": None,
                "beamAngleCorrespondence": "SPHERE_360",
                "capType": "G5",
                "equivalentPower": None,
                "energyConsOnMode": 15,
            },
        )

    monkeypatch.setattr(requests.Session, "request", fake_request)

    client = EprelClient()
    details = client.fetch_product("lightsources", "123456")

    # One request: the label and the fiche are only asked for when needed.
    assert requested == ["https://eprel.ec.europa.eu/api/products/lightsources/123456"]
    assert isinstance(details, LightSourceProduct)
    assert details.registration_number == "123456"
    assert details.product_group == "lightsources"
    assert details.version_id == "7654321"
    assert details.energy_class == "F"
    assert details.nominal_power_w == "15"
    assert details.luminous_flux_lm == "1680"
    assert details.colour_temperature_k == "4000"
    assert details.beam_angle_degrees == "360"
    assert details.cap_type == "G5"
    assert details.equivalent_power is None
    assert details.energy_consumption_kwh_1000h == "15"


def _details() -> LightSourceProduct:
    return LightSourceProduct(
        PRODUCT_PAYLOAD | {"energyClass": "F"},
        registration_number="123456",
        product_group="lightsources",
    )


def test_fetch_label_resolves_the_address_and_downloads_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requested: list[tuple[str, dict[str, str] | None]] = []
    responses = [
        DummyResponse(200, {"address": "/labels/lightsources/Label_123456_big_color.svg"}),
        DummyResponse(200, b"<svg />"),
    ]

    def fake_request(self: Any, method: str, url: str, **kwargs: Any) -> DummyResponse:
        requested.append((url, kwargs.get("params")))
        return responses.pop(0)

    monkeypatch.setattr(requests.Session, "request", fake_request)

    client = EprelClient()
    asset = client.fetch_label(_details())

    assert requested == [
        (
            "https://eprel.ec.europa.eu/api/products/lightsources/123456/labels",
            {"noRedirect": "true", "format": "PNG"},
        ),
        (
            "https://eprel.ec.europa.eu/labels/lightsources/Label_123456_big_color.svg",
            None,
        ),
    ]
    assert asset is not None
    assert asset.download_url.endswith("Label_123456_big_color.svg")
    assert asset.content == b"<svg />"


def test_fetch_datasheet_returns_none_when_eprel_has_no_fiche(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        requests.Session,
        "request",
        lambda self, method, url, **kwargs: DummyResponse(404, {}),
    )

    client = EprelClient()

    assert client.fetch_datasheet(_details()) is None


def test_a_500_and_a_504_are_retried(slept: list[float]) -> None:
    with (
        _eprel_server((500, {}, 0), (504, {}, 0), (200, {}, 0)) as server,
        _client(server) as client,
    ):
        assert client.fetch_product("lightsources", "123456") is not None

    assert server.paths == ["/api/products/lightsources/123456"] * 3


# -- Edge paths: what the client does with answers that are not the happy one.


def _answering(
    monkeypatch: pytest.MonkeyPatch, *responses: requests.Response
) -> list[tuple[str, dict[str, str] | None]]:
    """Answer the client's requests in order; return what it asked for."""
    queue = list(responses)
    requested: list[tuple[str, dict[str, str] | None]] = []

    def fake_request(self: Any, method: str, url: str, **kwargs: Any) -> requests.Response:
        requested.append((url, kwargs.get("params")))
        return queue.pop(0)

    monkeypatch.setattr(requests.Session, "request", fake_request)
    return requested


def _not_json(status_code: int = 200) -> requests.Response:
    response = requests.Response()
    response.status_code = status_code
    response._content = b"<html>gateway</html>"
    response.headers["Content-Type"] = "text/html"
    return response


def test_without_an_api_suffix_the_site_is_the_base_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requested = _answering(
        monkeypatch,
        DummyResponse(200, {"address": "/labels/x.png"}),
        DummyResponse(200, b"\x89PNG"),
    )

    with EprelClient(base_url="https://eprel.test/") as client:
        assert client.base_url == "https://eprel.test"
        client.fetch_label(_details())

    assert requested[0][0] == "https://eprel.test/products/lightsources/123456/labels"
    assert requested[1][0] == "https://eprel.test/labels/x.png"


def test_check_api_key_needs_a_key_before_asking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requested = _answering(monkeypatch)

    with (
        EprelClient(base_url="https://eprel.test/api") as client,
        pytest.raises(EprelAuthenticationError, match="API key"),
    ):
        client.check_api_key()

    assert requested == []


def test_check_api_key_404_points_at_the_base_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _answering(monkeypatch, DummyResponse(404, {}))

    with (
        EprelClient("secret", base_url="https://eprel.test/api") as client,
        pytest.raises(EprelResponseError, match=r"no product search at https://eprel\.test/api"),
    ):
        client.check_api_key()


def test_check_api_key_raises_on_a_server_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _answering(monkeypatch, DummyResponse(500, {}))

    with (
        EprelClient("secret", base_url="https://eprel.test/api") as client,
        pytest.raises(requests.HTTPError),
    ):
        client.check_api_key()


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (_not_json(), "invalid JSON"),
        (DummyResponse(200, "ok"), "unexpected payload"),
    ],
    ids=["html", "json-string"],
)
def test_check_api_key_rejects_an_answer_that_is_not_a_search(
    monkeypatch: pytest.MonkeyPatch, response: requests.Response, message: str
) -> None:
    _answering(monkeypatch, response)

    with (
        EprelClient("secret", base_url="https://eprel.test/api") as client,
        pytest.raises(EprelResponseError, match=message),
    ):
        client.check_api_key()


def test_fetch_product_sends_no_key_when_none_is_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent_headers: list[dict[str, str]] = []

    def fake_request(self: Any, method: str, url: str, **kwargs: Any) -> DummyResponse:
        sent_headers.append(kwargs["headers"])
        return DummyResponse(200, PRODUCT_PAYLOAD)

    monkeypatch.setattr(requests.Session, "request", fake_request)

    with EprelClient(base_url="https://eprel.test/api") as client:
        client.fetch_product("lightsources", "123456")

    assert sent_headers == [{"Accept": "application/json"}]


def test_fetch_product_rejects_a_payload_that_is_not_an_object(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _answering(monkeypatch, DummyResponse(200, [PRODUCT_PAYLOAD]))

    with (
        EprelClient(base_url="https://eprel.test/api") as client,
        pytest.raises(EprelResponseError, match="non-object"),
    ):
        client.fetch_product("lightsources", "123456")


def test_fetch_product_needs_a_product_group_from_somewhere(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _answering(monkeypatch, DummyResponse(200, {"productGroup": None}))

    with (
        EprelClient(base_url="https://eprel.test/api") as client,
        pytest.raises(EprelResponseError, match="product group"),
    ):
        client.fetch_product("  ", "123456")


def test_fetch_product_falls_back_to_the_requested_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _answering(monkeypatch, DummyResponse(200, {"energyClass": " A "}))

    with EprelClient(base_url="https://eprel.test/api") as client:
        details = client.fetch_product("lightsources", "123456")

    assert details is not None
    assert details.product_group == "lightsources"
    assert details.registration_number == "123456"
    assert details.version_id is None
    assert details.energy_class == "A"


def _fetched(monkeypatch: pytest.MonkeyPatch, **fields: Any) -> LightSourceProduct:
    _answering(monkeypatch, DummyResponse(200, PRODUCT_PAYLOAD | fields))
    with EprelClient(base_url="https://eprel.test/api") as client:
        details = client.fetch_product("lightsources", "123456")
    assert isinstance(details, LightSourceProduct)
    return details


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"powerOnMode": 15.0}, "15"),
        ({"powerOnMode": 4.5}, "4.5"),
        ({"powerOnMode": " 4,5  W "}, "4,5 W"),
        ({"powerOnMode": "   "}, None),
        ({"powerOnMode": True}, None),
        ({"powerOnMode": {"value": 15}}, None),
        ({"nominalPower": 7}, "7"),
        ({"power": 9}, "9"),
    ],
    ids=[
        "whole-float",
        "fraction",
        "text-squeezed",
        "blank-text",
        "bool",
        "object",
        "nominalPower",
        "power",
    ],
)
def test_numbers_come_back_as_text(
    monkeypatch: pytest.MonkeyPatch, fields: dict[str, Any], expected: str | None
) -> None:
    assert _fetched(monkeypatch, **fields).nominal_power_w == expected


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"correlatedColourTemperature": 2700}, "2700"),
        ({"correlatedColorTemperature": 3000}, "3000"),
        ({"correlatedColourTemp": [6500]}, "6500"),
        ({"correlatedColourTemp": [{"value": 2700}, {"value": 2700}]}, "2700"),
        (
            {
                "correlatedColourTemp": [2700, 6500],
                "correlatedColourTempMin": 2700,
                "correlatedColourTempMax": 6500,
            },
            "2700-6500",
        ),
        (
            {"correlatedColourTempMin": 4000, "correlatedColourTempMax": 4000},
            "4000",
        ),
        ({"correlatedColorTempMin": 2200, "correlatedColorTempMax": 5000}, "2200-5000"),
        ({"correlatedColourTemp": [2700, 6500]}, "2700"),
        ({"correlatedColourTempMin": 2700}, "2700"),
        ({"correlatedColourTempMax": 6500}, "6500"),
        ({"correlatedColourTemp": "4000"}, None),
        ({}, None),
    ],
    ids=[
        "direct-colour",
        "direct-color",
        "one-plain-value",
        "repeated-value",
        "several-values-with-range",
        "equal-range",
        "range-color-spelling",
        "several-values-without-range",
        "min-only",
        "max-only",
        "list-that-is-not-a-list",
        "missing",
    ],
)
def test_correlated_colour_temperature(
    monkeypatch: pytest.MonkeyPatch, fields: dict[str, Any], expected: str | None
) -> None:
    assert _fetched(monkeypatch, **fields).colour_temperature_k == expected


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"beamAngle": 36}, "36"),
        ({"minBeamAngle": 24, "maxBeamAngle": 60}, "24-60"),
        ({"minBeamAngle": 120, "maxBeamAngle": 120}, "120"),
        ({"minBeamAngle": 24}, None),
        ({"beamAngleCorrespondence": "SPHERE_360"}, "360"),
        ({"beamAngleCorrespondence": "OTHER"}, None),
    ],
    ids=["direct", "range", "equal-range", "min-only", "sphere", "other"],
)
def test_beam_angle(
    monkeypatch: pytest.MonkeyPatch, fields: dict[str, Any], expected: str | None
) -> None:
    assert _fetched(monkeypatch, **fields).beam_angle_degrees == expected


def test_a_download_that_is_not_json_is_fetched_from_the_same_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requested = _answering(
        monkeypatch,
        DummyResponse(200, b"\x89PNG"),
        DummyResponse(200, b"\x89PNG"),
    )

    with EprelClient(base_url="https://eprel.test/api") as client:
        asset = client.fetch_label(_details())

    label_url = "https://eprel.test/api/products/lightsources/123456/labels"
    assert requested == [
        (label_url, {"noRedirect": "true", "format": "PNG"}),
        (f"{label_url}?noRedirect=true&format=PNG", None),
    ]
    assert asset is not None
    assert asset.download_url == f"{label_url}?noRedirect=true&format=PNG"
    assert asset.content == b"\x89PNG"


@pytest.mark.parametrize("key", ["url", "downloadUrl"])
def test_the_download_address_has_other_names(monkeypatch: pytest.MonkeyPatch, key: str) -> None:
    requested = _answering(
        monkeypatch,
        DummyResponse(200, {key: "fiches/123456_DE.pdf"}),
        DummyResponse(200, b"%PDF"),
    )

    with EprelClient(base_url="https://eprel.test/api") as client:
        asset = client.fetch_datasheet(_details(), language="de")

    assert requested[0][1] == {"noRedirect": "true", "language": "DE"}
    assert requested[1] == ("https://eprel.test/fiches/123456_DE.pdf", None)
    assert asset is not None
    assert asset.content == b"%PDF"


def test_a_download_answer_without_an_address_means_no_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requested = _answering(monkeypatch, DummyResponse(200, {"address": "  "}))

    with EprelClient(base_url="https://eprel.test/api") as client:
        assert client.fetch_label(_details()) is None

    assert len(requested) == 1


def test_a_download_answer_that_is_not_an_object_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _answering(monkeypatch, DummyResponse(200, ["/labels/x.png"]))

    with (
        EprelClient(base_url="https://eprel.test/api") as client,
        pytest.raises(EprelResponseError, match="non-object"),
    ):
        client.fetch_label(_details())


def test_a_file_gone_between_address_and_download_means_no_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _answering(
        monkeypatch,
        DummyResponse(200, {"address": "/labels/x.png"}),
        DummyResponse(404, {}),
    )

    with EprelClient(base_url="https://eprel.test/api") as client:
        assert client.fetch_label(_details()) is None


@pytest.mark.parametrize(
    "responses",
    [
        (DummyResponse(500, {}),),
        (DummyResponse(200, {"address": "/labels/x.png"}), DummyResponse(500, {})),
    ],
    ids=["address", "file"],
)
def test_a_failed_download_raises_rather_than_returning_nothing(
    monkeypatch: pytest.MonkeyPatch, responses: tuple[DummyResponse, ...]
) -> None:
    # None means "EPREL has no file"; a caller that read a failure as that
    # would delete the stored label.
    _answering(monkeypatch, *responses)

    with (
        EprelClient(base_url="https://eprel.test/api") as client,
        pytest.raises(requests.HTTPError),
    ):
        client.fetch_label(_details())


def test_the_file_itself_is_fetched_without_the_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent_headers: list[dict[str, str]] = []
    responses = [
        DummyResponse(200, {"address": "/labels/x.png"}),
        DummyResponse(200, b"\x89PNG"),
    ]

    def fake_request(self: Any, method: str, url: str, **kwargs: Any) -> DummyResponse:
        sent_headers.append(kwargs["headers"])
        return responses.pop(0)

    monkeypatch.setattr(requests.Session, "request", fake_request)

    with EprelClient("secret", base_url="https://eprel.test/api") as client:
        client.fetch_label(_details())

    assert [("x-api-key" in headers) for headers in sent_headers] == [True, False]


# -- The product: one class per group the library knows, the answer kept.


def test_another_group_comes_as_a_plain_product(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answer = {
        "eprelRegistrationNumber": "234567",
        "productGroup": "refrigeratingappliances2019",
        "versionId": 3,
        "energyClass": "D",
        "energyConsAnnual": 205,
    }
    _answering(monkeypatch, DummyResponse(200, answer))

    with EprelClient(base_url="https://eprel.test/api") as client:
        product = client.fetch_product("refrigeratingappliances2019", "234567")

    assert type(product) is EprelProduct
    assert product.product_group == "refrigeratingappliances2019"
    assert product.version_id == "3"
    assert product.energy_class == "D"
    assert product.payload["energyConsAnnual"] == 205
    assert not hasattr(product, "luminous_flux_lm")


def test_the_answer_is_kept_as_a_read_only_copy() -> None:
    answer: dict[str, Any] = {"energyClass": "F", "correlatedColourTemp": [4000]}
    product = LightSourceProduct(answer, registration_number="123456", product_group="lightsources")

    answer["energyClass"] = "A"
    answer["correlatedColourTemp"].append(6500)

    assert product.energy_class == "F"
    assert product.colour_temperature_k == "4000"
    with pytest.raises(TypeError):
        product.payload["energyClass"] = "A"  # type: ignore[index]


def test_a_product_names_its_registration() -> None:
    assert repr(_details()) == (
        "LightSourceProduct(registration_number='123456', "
        "product_group='lightsources', version_id='7654321')"
    )


@pytest.mark.parametrize(
    ("fetch", "kwargs", "params"),
    [
        ("fetch_label", {}, {"noRedirect": "true", "format": "PNG"}),
        ("fetch_label", {"format": "svg"}, {"noRedirect": "true", "format": "SVG"}),
        ("fetch_datasheet", {}, {"noRedirect": "true", "language": "EN"}),
        (
            "fetch_datasheet",
            {"language": "fr"},
            {"noRedirect": "true", "language": "FR"},
        ),
    ],
    ids=["label-default", "label-svg", "sheet-default", "sheet-french"],
)
def test_format_and_language_are_chosen_per_request(
    monkeypatch: pytest.MonkeyPatch,
    fetch: str,
    kwargs: dict[str, str],
    params: dict[str, str],
) -> None:
    requested = _answering(
        monkeypatch,
        DummyResponse(200, {"address": "/files/x"}),
        DummyResponse(200, b"file"),
    )

    with EprelClient(base_url="https://eprel.test/api") as client:
        getattr(client, fetch)(_details(), **kwargs)

    assert requested[0][1] == params
