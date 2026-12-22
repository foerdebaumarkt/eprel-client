# Changelog

What changes for someone who uses the command or the library, newest first.
Versions follow the tags of this repository.

## Unreleased

## 0.1.0 – 2026-12-22

The first release: a client for EPREL's public API, a reader for the
registration number in an energy label's QR code, and the command `eprel`
for both.

### Added

- `EprelClient` with `fetch_product`, `fetch_label`, `fetch_datasheet` and
  `check_api_key`; products as `EprelProduct` and `LightSourceProduct`.
- `read_registration_number` and `extract_registration_number` for label QR
  codes, with the extra `[qr]`. The codes are read with zxing-cpp, which comes
  as a wheel, so the package needs nothing from the system on Linux, macOS or
  Windows.
- The errors, all under `EprelError`.
- The command `eprel` with `qr`, `product`, `label`, `sheet`, `lookup` and
  `check-key`.
