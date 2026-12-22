"""What EPREL answers about a product, and the files it serves for one.

A product is EPREL's answer itself, kept as it came; its properties read their
value from it when asked. One class per product group whose fields this
library knows: ``LightSourceProduct`` for ``lightsources``. Every other group
comes as ``EprelProduct``, whose ``payload`` holds all EPREL sent.

Numbers come back as text, because EPREL also gives ranges: a light source
that can be set from 2700 to 6500 kelvin has the colour temperature
``"2700-6500"``. A property never raises; a value EPREL did not send, or sent
in a shape this library does not know, is ``None``.
"""

from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any


class EprelProduct:
    """One registration in EPREL, of any product group."""

    __slots__ = ("_payload", "_product_group", "_registration_number")

    def __init__(
        self,
        payload: Mapping[str, Any],
        *,
        registration_number: str,
        product_group: str,
    ) -> None:
        self._payload: Mapping[str, Any] = MappingProxyType(deepcopy(dict(payload)))
        self._registration_number = registration_number
        self._product_group = product_group

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(registration_number={self.registration_number!r}, "
            f"product_group={self.product_group!r}, version_id={self.version_id!r})"
        )

    @property
    def payload(self) -> Mapping[str, Any]:
        """EPREL's answer as it came, read-only."""
        return self._payload

    @property
    def registration_number(self) -> str:
        return self._registration_number

    @property
    def product_group(self) -> str:
        return self._product_group

    @property
    def version_id(self) -> str | None:
        """EPREL publishes every change to a registration as a new version
        with its own id; the registration number stays. Same id, same data."""
        return _number(self._payload.get("versionId"))

    @property
    def energy_class(self) -> str | None:
        return _text(self._payload.get("energyClass"))


class LightSourceProduct(EprelProduct):
    """A registration in the product group ``lightsources``."""

    __slots__ = ()

    @property
    def nominal_power_w(self) -> str | None:
        """Power in the on mode, in watts."""
        return _number(
            self._payload.get("powerOnMode")
            or self._payload.get("nominalPower")
            or self._payload.get("power")
        )

    @property
    def luminous_flux_lm(self) -> str | None:
        """Luminous flux, in lumen."""
        return _number(self._payload.get("luminousFlux") or self._payload.get("lumenOutput"))

    @property
    def colour_temperature_k(self) -> str | None:
        """Correlated colour temperature in kelvin: ``"2700"``, or
        ``"2700-6500"`` for a light source that can be set within a range."""
        return _colour_temperature(self._payload)

    @property
    def beam_angle_degrees(self) -> str | None:
        """Beam angle in degrees: ``"36"``, a range such as ``"20-40"``, or
        ``"360"`` for a light source that shines all round."""
        return _beam_angle(self._payload)

    @property
    def cap_type(self) -> str | None:
        """The cap, such as ``"E27"`` or ``"GU10"``."""
        return _text(self._payload.get("capType"))

    @property
    def equivalent_power(self) -> str | None:
        """The power of the incandescent lamp it claims to replace."""
        return _number(self._payload.get("equivalentPower"))

    @property
    def energy_consumption_kwh_1000h(self) -> str | None:
        """Energy consumption in the on mode, in kWh per 1000 hours: the large
        number on the label."""
        return _number(
            self._payload.get("energyConsOnMode")
            or self._payload.get("energyConsumption1000h")
            or self._payload.get("energyConsumptionKwh1000h")
        )


# The product groups with a class of their own.
_PRODUCT_CLASSES: Mapping[str, type[EprelProduct]] = MappingProxyType(
    {"lightsources": LightSourceProduct}
)


@dataclass(frozen=True, slots=True)
class EprelAsset:
    """A file EPREL serves for a product: its label or its product
    information sheet."""

    download_url: str
    content: bytes


def _text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = " ".join(value.split())
    return normalized or None


def _number(value: Any) -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return format(value, "g")
    return _text(value)


def _range(low: str | None, high: str | None) -> str | None:
    if low is None or high is None:
        return None
    if low == high:
        return low
    return f"{low}-{high}"


def _colour_temperature(payload: Mapping[str, Any]) -> str | None:
    direct_value = _number(
        payload.get("correlatedColourTemperature") or payload.get("correlatedColorTemperature")
    )
    if direct_value is not None:
        return direct_value

    min_value = _number(
        payload.get("correlatedColourTempMin") or payload.get("correlatedColorTempMin")
    )
    max_value = _number(
        payload.get("correlatedColourTempMax") or payload.get("correlatedColorTempMax")
    )

    raw_values = payload.get("correlatedColourTemp") or payload.get("correlatedColorTemp")
    parsed_values: list[str] = []
    if isinstance(raw_values, list):
        for item in raw_values:
            if isinstance(item, dict):
                normalized = _number(
                    item.get("correlatedColourTemperature")
                    or item.get("correlatedColorTemperature")
                    or item.get("value")
                )
            else:
                normalized = _number(item)
            if normalized is not None and normalized not in parsed_values:
                parsed_values.append(normalized)

    if len(parsed_values) == 1:
        return parsed_values[0]

    min_max = _range(min_value, max_value)
    if min_max is not None:
        return min_max

    if parsed_values:
        return parsed_values[0]

    return min_value or max_value


def _beam_angle(payload: Mapping[str, Any]) -> str | None:
    direct_value = _number(payload.get("beamAngle"))
    if direct_value is not None:
        return direct_value

    min_max = _range(_number(payload.get("minBeamAngle")), _number(payload.get("maxBeamAngle")))
    if min_max is not None:
        return min_max

    if _text(payload.get("beamAngleCorrespondence")) == "SPHERE_360":
        return "360"

    return None
