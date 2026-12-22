"""The command ``eprel``: EPREL's products, labels and sheets, and label QR codes.

Exit codes: 0 found, 1 not found (EPREL has no such product or file), 2 a
wrong call, 3 a failure (key refused, EPREL unreachable, image unreadable). A
script can thus tell "does not exist" from "did not work".
"""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import requests

from .client import DEFAULT_BASE_URL, EprelClient
from .errors import EprelAuthenticationError, EprelError
from .models import EprelAsset, EprelProduct, LightSourceProduct
from .qr import QrResult, read_registration_number

FOUND = 0
NOT_FOUND = 1
FAILED = 3

_LIGHT_SOURCES = "lightsources"


class _NotFound(Exception):
    """EPREL has no such product or file."""


def main(argv: Sequence[str] | None = None) -> int:
    _write_utf8()
    args = _parser().parse_args(argv)
    command: Callable[[argparse.Namespace], None] = args.command
    try:
        command(args)
    except _NotFound as exc:
        print(f"eprel: {exc}", file=sys.stderr)
        return NOT_FOUND
    except (EprelError, requests.RequestException, OSError) as exc:
        print(f"eprel: error: {exc}", file=sys.stderr)
        return FAILED
    except ModuleNotFoundError as exc:
        if exc.name not in ("PIL", "zxingcpp"):
            raise
        print(
            "eprel: error: reading label images needs Pillow and zxing-cpp; install "
            "the extra [qr] (pip install 'eprel-client[qr]')",
            file=sys.stderr,
        )
        return FAILED
    return FOUND


def _write_utf8() -> None:
    """Write UTF-8, wherever the output goes.

    Before Python 3.15, Windows writes output redirected to a file or a pipe
    in its ANSI code page, which holds few of the names EPREL holds: a
    supplier from Łódź would end the command. JSON is read as UTF-8 anyway.
    """
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")


def _parser() -> argparse.ArgumentParser:
    # The shared options go on every subcommand, so they may follow it:
    # `eprel product lightsources 123456 --json`.
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--json", action="store_true", help="print JSON instead of lines")
    shared.add_argument(
        "--api-key",
        default=os.environ.get("EPREL_API_KEY"),
        help="EPREL API key (default: $EPREL_API_KEY; the variable keeps the "
        "key out of the shell history)",
    )
    shared.add_argument(
        "--base-url",
        default=DEFAULT_BASE_URL,
        help=f"EPREL API address (default: {DEFAULT_BASE_URL})",
    )

    parser = argparse.ArgumentParser(
        prog="eprel",
        description="Query EPREL, the EU product registry for energy labels, "
        "and read registration numbers from label QR codes.",
    )
    commands = parser.add_subparsers(required=True, metavar="COMMAND")

    qr = commands.add_parser(
        "qr", parents=[shared], help="registration number from a label's QR code"
    )
    qr.add_argument("image", type=Path, help="label image")
    qr.set_defaults(command=_qr)

    product = commands.add_parser("product", parents=[shared], help="a registration's product data")
    _add_registration(product)
    product.add_argument("--raw", action="store_true", help="EPREL's full answer, as JSON")
    product.set_defaults(command=_product)

    label = commands.add_parser(
        "label", parents=[shared], help="save a registration's energy label"
    )
    _add_registration(label)
    label.add_argument("--format", default="PNG", help="PNG, SVG or PDF (default PNG)")
    label.add_argument("-o", "--output", type=Path, required=True, help="file to write")
    label.set_defaults(command=_label)

    sheet = commands.add_parser(
        "sheet", parents=[shared], help="save a registration's product sheet"
    )
    _add_registration(sheet)
    sheet.add_argument("--language", default="EN", help="EU language code (default EN)")
    sheet.add_argument("-o", "--output", type=Path, required=True, help="file to write")
    sheet.set_defaults(command=_sheet)

    lookup = commands.add_parser(
        "lookup",
        parents=[shared],
        help="label image -> registration number -> product data",
    )
    lookup.add_argument("image", type=Path, help="label image")
    lookup.add_argument(
        "--group",
        default=_LIGHT_SOURCES,
        help=f"product group to look the number up in (default {_LIGHT_SOURCES})",
    )
    lookup.add_argument("--raw", action="store_true", help="EPREL's full answer, as JSON")
    lookup.set_defaults(command=_lookup)

    check_key = commands.add_parser(
        "check-key", parents=[shared], help="does EPREL accept the API key?"
    )
    check_key.set_defaults(command=_check_key)

    return parser


def _add_registration(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("group", help="product group, such as lightsources")
    parser.add_argument("number", help="registration number")


def _client(args: argparse.Namespace) -> EprelClient:
    return EprelClient(args.api_key, base_url=args.base_url)


def _qr(args: argparse.Namespace) -> None:
    result = read_registration_number(args.image)
    if args.json:
        _print_json({"image": str(args.image), **_qr_fields(result)})
    else:
        print(result.registration_number)


def _product(args: argparse.Namespace) -> None:
    with _client(args) as client:
        product = _fetch(client, args.group, args.number)
    _print_product(product, args)


def _label(args: argparse.Namespace) -> None:
    with _client(args) as client:
        product = _fetch(client, args.group, args.number)
        asset = client.fetch_label(product, format=args.format)
    _save(asset, args, what="label")


def _sheet(args: argparse.Namespace) -> None:
    with _client(args) as client:
        product = _fetch(client, args.group, args.number)
        asset = client.fetch_datasheet(product, language=args.language)
    _save(asset, args, what="product sheet")


def _lookup(args: argparse.Namespace) -> None:
    result = read_registration_number(args.image)
    with _client(args) as client:
        product = _fetch(client, args.group, result.registration_number)
    if args.raw or args.json:
        data = product.payload if args.raw else _product_fields(product)
        _print_json({"qr": _qr_fields(result), "product": data})
        return
    _print_lines({"qr_payload": result.payload, **_product_fields(product)})


def _check_key(args: argparse.Namespace) -> None:
    if not args.api_key:
        raise EprelAuthenticationError("No API key: set EPREL_API_KEY or pass --api-key")
    with _client(args) as client:
        client.check_api_key()
    if args.json:
        _print_json({"accepted": True})
    else:
        print("EPREL accepts the API key")


def _fetch(client: EprelClient, group: str, number: str) -> EprelProduct:
    product = client.fetch_product(group, number)
    if product is None:
        raise _NotFound(f"EPREL has no {group} product {number}")
    return product


def _save(asset: EprelAsset | None, args: argparse.Namespace, *, what: str) -> None:
    if asset is None:
        raise _NotFound(f"EPREL has no {what} for {args.group} product {args.number}")
    output: Path = args.output
    output.write_bytes(asset.content)
    if args.json:
        _print_json(
            {
                "download_url": asset.download_url,
                "path": str(output),
                "bytes": len(asset.content),
            }
        )
    else:
        print(f"{output}: {len(asset.content)} bytes from {asset.download_url}")


def _qr_fields(result: QrResult) -> dict[str, str]:
    return {
        "payload": result.payload,
        "registration_number": result.registration_number,
    }


def _product_fields(product: EprelProduct) -> dict[str, str | None]:
    fields: dict[str, str | None] = {
        "registration_number": product.registration_number,
        "product_group": product.product_group,
        "version_id": product.version_id,
        "energy_class": product.energy_class,
    }
    if isinstance(product, LightSourceProduct):
        fields |= {
            "nominal_power_w": product.nominal_power_w,
            "luminous_flux_lm": product.luminous_flux_lm,
            "colour_temperature_k": product.colour_temperature_k,
            "beam_angle_degrees": product.beam_angle_degrees,
            "cap_type": product.cap_type,
            "equivalent_power": product.equivalent_power,
            "energy_consumption_kwh_1000h": product.energy_consumption_kwh_1000h,
        }
    return fields


def _print_product(product: EprelProduct, args: argparse.Namespace) -> None:
    if args.raw:
        # EPREL's answer is nested; it has no form worth printing as lines.
        _print_json(product.payload)
    elif args.json:
        _print_json(_product_fields(product))
    else:
        _print_lines(_product_fields(product))


def _print_lines(fields: dict[str, str | None]) -> None:
    for name, value in fields.items():
        print(f"{name}: {'-' if value is None else value}")


def _print_json(data: Any) -> None:
    # default=dict: the payload is a read-only mapping, which json cannot write.
    print(json.dumps(data, ensure_ascii=False, indent=2, default=dict))
