# eprel-client

A client for [EPREL](https://eprel.ec.europa.eu/), the EU's product registry
for energy labelling, and a reader for the registration number in the QR code
of an EU energy label.

- **Fetch a registration:** its energy class, its version and, for light
  sources, the values the label and the product information sheet state.
- **Download the files EPREL holds for it:** the energy label (PNG, SVG or
  PDF) and the product information sheet in any EU language.
- **Read a label image:** since 2021 every EU energy label carries a QR code
  that leads to the product's EPREL entry. The number in it is the
  registration number.

As a command:

```bash
eprel lookup label.png                       # label image -> registration number -> product data
eprel product lightsources 123456            # a registration's product data
eprel label lightsources 123456 -o label.svg --format SVG
```

As a library:

```python
import os

from eprel_client import EprelClient, LightSourceProduct, read_registration_number

number = read_registration_number("label.png").registration_number
with EprelClient(os.environ["EPREL_API_KEY"]) as client:
    product = client.fetch_product("lightsources", number)
    if isinstance(product, LightSourceProduct):
        print(product.energy_class, product.luminous_flux_lm, product.colour_temperature_k)
```

## Installation

```bash
pip install eprel-client          # the API client and the command
pip install "eprel-client[qr]"    # and reading label images
```

The extra `[qr]` installs [Pillow](https://python-pillow.org/), which opens
the image, and [zxing-cpp](https://github.com/zxing-cpp/zxing-cpp), which
reads the code. Both come as wheels for Linux, macOS and Windows, so nothing
else has to be installed.

To have the command `eprel` on its own, on any of the three:

```bash
uv tool install "eprel-client[qr]"    # or: pipx install "eprel-client[qr]"
```

Python 3.12 or newer.

## API key

EPREL's own page says its public API needs a key for searching and fetching
models. Measured in October 2026, a registration fetched by its number came
back without a key, while a search or a listing of a product group did not;
`check-key` searches. The client sends the key whenever it has one, which
keeps code working should EPREL hold to its own rule.

EPREL issues the key on request at
[Request Public API Key](https://eprel.ec.europa.eu/screen/requestpublicapikey):

1. Fill in the form: who requests the key, a contact email address, how the
   data will be used, and the name and https URL of the application. EPREL
   turns it into the *EPREL Declaration*, a PDF.
2. Sign the declaration electronically, without changing it. The signature
   has to carry a certificate that identifies the signer: a picture of a
   signature or a self-made certificate does not do.
3. Upload the signed PDF (at most 2 MB) through the link EPREL sends to the
   contact address. EPREL checks it automatically and sends the key to the
   same address.

**Requesting it as a person** is the short way. With a national ID card that
has an online function, a qualified remote signature needs nothing else: a
trust service provider identifies you through the card and signs the PDF
you upload. A key requested this way, signed with D-Trust's sign-me and the
German AusweisApp, was issued. At the time of writing, sign-me identifies
by ID card for free, and a new account's credits cover the signature.

**Requesting it for an organisation** asks for a qualified electronic seal of
that organisation, from a provider on the EU Trusted List. Its organisation
identifier is the trade-register one (`NTR<country>-<EUID>`), and the
organisation's name in the form has to match the seal's character for
character.

Before uploading, the EU's
[DSS validator](https://ec.europa.eu/digital-building-blocks/DSS/webapp-demo/validation)
shows what kind of signature the PDF carries.

The client sends the key in the `x-api-key` header, and `check-key` asks
EPREL whether it accepts it. The command reads the key from `EPREL_API_KEY`,
or from `--api-key`. The variable keeps the key out of the shell history.

### Terms of use

The [terms](https://ec.europa.eu/assets/move-ener/eprel/EPREL%20Public/Public%20API%20Term%20and%20Conditions/API_TERMS_AND_CONDITIONS_EN.pdf),
in force since 3 June 2024, bind whoever holds the key. These touch code that
uses this library:

- Data stored locally has to be kept up to date, corrections and deletions
  included (Art. 4 §2 f). `None` and an exception tell the two cases apart
  (see "How EPREL behaves" below).
- Published data keeps its attribution to EPREL (Art. 4 §3).
- The key has to be guarded against unauthorised use (Art. 4 §4).
- No use may suggest that the Commission endorses it (Art. 6 §6, Art. 7 §6).
- The Commission can end access at any time. Whoever breaks the terms has to
  delete the data obtained (Art. 5).

This library is not affiliated with or endorsed by the European Commission.

## The command

```text
eprel qr LABEL                      registration number from the label's QR code
eprel product GROUP NUMBER          product data, one line per value
eprel product GROUP NUMBER --raw    EPREL's full answer, as JSON
eprel label GROUP NUMBER -o FILE    the energy label (--format PNG, SVG or PDF; default PNG)
eprel sheet GROUP NUMBER -o FILE    the product information sheet (--language, default EN)
eprel lookup LABEL                  QR code -> registration number -> product data (--group, default lightsources)
eprel check-key                     does EPREL accept the API key?
```

`GROUP` is EPREL's product group, such as `lightsources`. Every command
takes `--json` for output a script can read, and `--base-url` for another
EPREL address.

| Exit code | Meaning |
| --- | --- |
| 0 | found |
| 1 | not found: EPREL has no such product or file |
| 2 | wrong call |
| 3 | failure: key refused, EPREL unreachable, image unreadable, file not writable |

A script can thus tell "does not exist" from "did not work".

## The library

Everything public is importable from `eprel_client`.

### `EprelClient`

```python
EprelClient(api_key=None, *, base_url=DEFAULT_BASE_URL,
            connect_timeout=3.0, read_timeout=10.0, max_retries=3)
```

The client holds one HTTP session. Use it as a context manager, or call
`close()`. Give each thread a client of its own.

- **`fetch_product(product_group, registration_number)`** returns a
  `LightSourceProduct` for `lightsources` and an `EprelProduct` for every
  other group. It returns `None` when EPREL has no such product in that
  group. The group cannot be left out, because EPREL refuses a search by
  registration number alone to a public key.
- **`fetch_label(product, *, format="PNG")` and
  `fetch_datasheet(product, *, language="EN")`** return an `EprelAsset`
  (`download_url`, `content`), or `None` when EPREL has no such file.
- **`check_api_key()`** raises `EprelAuthenticationError` when there is no
  key or EPREL refuses it.

### Products

A product is EPREL's answer, kept as it came. Its properties read their value
from it when asked:

- **Every product:** `registration_number`, `product_group`, `version_id`,
  `energy_class` and `payload`, which is EPREL's whole answer as a read-only
  mapping. `payload` is how to use a group this library does not model.
- **`LightSourceProduct`** adds `nominal_power_w`, `luminous_flux_lm`,
  `colour_temperature_k`, `beam_angle_degrees`, `cap_type`,
  `equivalent_power` and `energy_consumption_kwh_1000h`.

Numbers come back as text, because EPREL also gives ranges. A light source
that can be set from 2700 to 6500 kelvin has the colour temperature
`"2700-6500"`, and one that shines all round has the beam angle `"360"`. A
property never raises: a value EPREL did not send, or sent in a shape the
library does not know, is `None`.

### QR codes

- **`read_registration_number(image)`** takes the image's bytes or its path.
  It returns a `QrResult`: `payload` (the QR code's text) and
  `registration_number`.
- **`extract_registration_number(payload)`** gets the number from a QR code's
  text you have read yourself. It needs nothing of the extra `[qr]`.

### Errors

| Error | When |
| --- | --- |
| `EprelError` | base of every error the library raises itself |
| `EprelAuthenticationError` | no key where one is needed, or EPREL refused it (401, 403) |
| `EprelResponseError` | EPREL answered with something it should not, such as no JSON object |
| `QrError` | an image yields no registration number |

A request that still fails after its retries comes out as the `requests`
exception that reports it.

## How EPREL behaves, and what the library does about it

- **`None` means "EPREL has no such product or file", never "it did not
  work".** A failure raises. A caller that keeps an earlier copy of a label
  can therefore delete it on `None` and keep it on an exception. If the two
  meant the same, every outage would cost good data.
- **Each change to a registration is a new version.** The registration number
  stays, and `version_id` changes. The same `version_id` means the same data,
  which is how a caller can skip unchanged products. EPREL sends no ETag.
- **EPREL throttles without saying how long to wait.** Its gateway answers a
  burst with 429 and no `Retry-After`.
  - The client retries 429 and 5xx answers, refused or dropped connections
    and read timeouts, up to `max_retries` times.
  - The first retry comes at once, the next ones after 4 and 8 seconds, plus
    some jitter.
  - A `Retry-After` is honoured, up to a minute.
  - All requests are GETs, so asking again is harmless.
- **The label and the sheet take two requests each:** EPREL first answers
  with the file's address, then serves the file. They are fetched only when
  asked for, so a caller that finds the version unchanged needs neither.

## Licence

Apache License 2.0 (`LICENSE`, `NOTICE`).

## Development

See `CONTRIBUTING.md`, `docs/ci-cd.md` and, for maintainers, `docs/releasing.md`.
