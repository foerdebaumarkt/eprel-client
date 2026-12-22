"""EPREL's public API: a product's registration, its label and its sheet."""

from __future__ import annotations

from collections.abc import Mapping
from types import TracebackType
from typing import Self
from urllib.parse import urlencode, urljoin

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .errors import EprelAuthenticationError, EprelResponseError
from .models import _PRODUCT_CLASSES, EprelAsset, EprelProduct, _text

DEFAULT_BASE_URL = "https://eprel.ec.europa.eu/api"

# Every request here is a GET, so asking again is harmless -- a 500 included.
# A Retry-After above a minute is cut to one: one header must not hold the
# caller for an hour.
_RETRY_ON_STATUS = frozenset({429, 500, 502, 503, 504})
_RETRY_AFTER_MAX_SECONDS = 60
# EPREL's API Gateway throttles without a Retry-After. urllib3 asks again at
# once the first time and then waits this times 2, 4, ...: with three retries
# 0, 4 and 8 s, long enough for a throttle to let up. At 0.5 the waits came to
# 3 s and a refused product stayed refused.
_BACKOFF_FACTOR = 2.0


def _retry_policy(max_retries: int) -> Retry:
    """urllib3's retry for EPREL: transient failures, with backoff and jitter.

    A refused or dropped connection, a read timeout before the response
    arrives and a status in ``_RETRY_ON_STATUS`` are retried; a Retry-After is
    honoured. A body that stalls halfway is not: requests streams it after
    urllib3 has handed the response over. When the
    retries are used up, the last response is returned rather than raised, so
    the status handling below sees it.
    """
    return Retry(
        total=max_retries,
        connect=max_retries,
        read=max_retries,
        status=max_retries,
        other=0,
        allowed_methods=frozenset({"GET"}),
        status_forcelist=_RETRY_ON_STATUS,
        backoff_factor=_BACKOFF_FACTOR,
        backoff_max=30.0,
        backoff_jitter=0.5,
        respect_retry_after_header=True,
        retry_after_max=_RETRY_AFTER_MAX_SECONDS,
        raise_on_status=False,
    )


class EprelClient:
    """A client for EPREL's public API: products, their labels and their
    product information sheets.

    It holds one HTTP session; use it as a context manager, or call
    ``close``. A session is not meant to be shared between threads, so give
    each thread a client of its own.
    """

    # Searching by model identifier needs a key, and "test" finds nothing:
    # an answer at all says the key works.
    _AUTH_PROBE_PRODUCT_GROUP = "lightsources"
    _AUTH_PROBE_MODEL_IDENTIFIER = "test"

    def __init__(
        self,
        api_key: str | None = None,
        *,
        base_url: str = DEFAULT_BASE_URL,
        connect_timeout: float = 3.0,
        read_timeout: float = 10.0,
        max_retries: int = 3,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        # Download addresses are relative to the site, not to the API.
        self._site_url = self.base_url.removesuffix("/api")
        self._timeout = (connect_timeout, read_timeout)
        self._session = requests.Session()
        adapter = HTTPAdapter(max_retries=_retry_policy(max_retries))
        self._session.mount("https://", adapter)
        self._session.mount("http://", adapter)

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._session.close()

    def check_api_key(self) -> None:
        """Ask EPREL whether it accepts the API key.

        Raises ``EprelAuthenticationError`` without a key or when EPREL
        refuses it, ``EprelResponseError`` when the answer is not one of the
        API (a wrong ``base_url``).
        """
        if not self.api_key:
            raise EprelAuthenticationError("An API key is needed to check it")

        response = self._request(
            f"{self.base_url}/products/{self._AUTH_PROBE_PRODUCT_GROUP}",
            params={"modelIdentifier": self._AUTH_PROBE_MODEL_IDENTIFIER},
        )
        if response.status_code == 404:
            raise EprelResponseError(f"EPREL has no product search at {self.base_url}")

        response.raise_for_status()
        try:
            payload = response.json()
        except ValueError as exc:
            raise EprelResponseError("EPREL answered the key check with invalid JSON") from exc
        if not isinstance(payload, (dict, list)):
            raise EprelResponseError("EPREL answered the key check with an unexpected payload")

    def fetch_product(self, product_group: str, registration_number: str) -> EprelProduct | None:
        """The registration ``registration_number`` in ``product_group``.

        A ``LightSourceProduct`` for ``lightsources``, an ``EprelProduct`` for
        every other group; ``None`` when EPREL has no such product in that
        group. The group cannot be left out: EPREL refuses a search by
        registration number alone to a public key.
        """
        response = self._request(f"{self.base_url}/products/{product_group}/{registration_number}")
        if response.status_code == 404:
            return None

        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise EprelResponseError("EPREL answered the product request with a non-object payload")

        resolved_group = _text(payload.get("productGroup") or product_group)
        resolved_registration = _text(payload.get("eprelRegistrationNumber") or registration_number)
        if resolved_group is None or resolved_registration is None:
            raise EprelResponseError(
                "EPREL's product answer has no product group or registration number"
            )

        product_class = _PRODUCT_CLASSES.get(resolved_group, EprelProduct)
        return product_class(
            payload,
            registration_number=resolved_registration,
            product_group=resolved_group,
        )

    # The label and the sheet are separate requests rather than part of
    # fetch_product: a caller that finds the version unchanged needs neither.
    def fetch_label(self, product: EprelProduct, *, format: str = "PNG") -> EprelAsset | None:
        """The product's energy label as a file, in ``format`` (such as
        ``"PNG"``, ``"SVG"`` or ``"PDF"``); ``None`` when EPREL has none."""
        return self._download_asset(
            f"{self._product_url(product)}/labels",
            params={"noRedirect": "true", "format": format.upper()},
        )

    def fetch_datasheet(self, product: EprelProduct, *, language: str = "EN") -> EprelAsset | None:
        """The product information sheet in ``language`` (an EU language
        code such as ``"EN"`` or ``"DE"``); ``None`` when EPREL has none."""
        return self._download_asset(
            f"{self._product_url(product)}/fiches",
            params={"noRedirect": "true", "language": language.upper()},
        )

    def _product_url(self, product: EprelProduct) -> str:
        return f"{self.base_url}/products/{product.product_group}/{product.registration_number}"

    def _download_asset(self, url: str, *, params: dict[str, str]) -> EprelAsset | None:
        download_url = self._resolve_download_url(url, params=params)
        if download_url is None:
            return None
        content = self._download_binary(download_url)
        if content is None:
            return None
        return EprelAsset(download_url=download_url, content=content)

    def _request(
        self,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        include_api_key: bool = True,
    ) -> requests.Response:
        headers = {"Accept": "application/json"}
        if include_api_key and self.api_key:
            headers["x-api-key"] = self.api_key

        response = self._session.request(
            "GET",
            url,
            params=params,
            headers=headers,
            timeout=self._timeout,
        )
        if response.status_code in {401, 403}:
            raise EprelAuthenticationError(f"EPREL refused the request ({response.status_code})")
        return response

    def _resolve_download_url(
        self,
        url: str,
        *,
        params: dict[str, str],
    ) -> str | None:
        response = self._request(url, params=params)
        if response.status_code == 404:
            return None

        response.raise_for_status()
        content_type = (response.headers.get("content-type") or "").lower()
        if "application/json" not in content_type:
            return f"{url}?{urlencode(params)}"

        payload = response.json()
        if not isinstance(payload, dict):
            raise EprelResponseError(
                "EPREL answered the download request with a non-object payload"
            )

        address = _text(payload.get("address") or payload.get("url") or payload.get("downloadUrl"))
        if address is None:
            return None
        return urljoin(f"{self._site_url}/", address.lstrip("/"))

    def _download_binary(self, download_url: str) -> bytes | None:
        # The file lies on EPREL's site, outside the API: it needs no key.
        response = self._request(download_url, include_api_key=False)
        if response.status_code == 404:
            return None

        response.raise_for_status()
        return response.content
