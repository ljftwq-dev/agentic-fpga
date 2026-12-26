# Changelog

All notable changes to this project are documented in this file. The format
follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the
project adheres to [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Fixed

- `itch5`: the message length table was wrong in a way that stopped the
  parser at the first Stock Directory message, which every trading day
  starts with. `R` (Stock Directory, 39 bytes) was missing and its name and
  length were attached to `Y` (which is the 20-byte Reg SHO message); `I`
  (NOII, 50), `N` (Retail Interest, 20) and `O` (Direct Listing with
  Capital Raise, 48) were missing too. The table now covers all 24 message
  types of the spec.
- `itch5.book`: an Order Replace naming an order the book has never seen no
  longer creates a phantom order with side and stock `"?"`. The message is
  ignored and counted in the new `ShadowBook.unresolved` (as are Execute /
  Cancel / Delete on unknown orders).
- `itch5.book`: a repeated Add Order on a live order reference replaces the
  order instead of counting its shares twice at the old price level.
- `itch5.stats`: exit status is 1 when parsing stops early and 2 when the
  file cannot be opened (both used to be 0); the file is memory-mapped
  instead of being read into RAM whole.
- README: the two circuit schematics are Yosys renders of the smoke kernel,
  not of adpcm, and are RTL-level views; removed the unsourced
  "3,266 gate-level cells" figure.

### Added

- NASDAQ's public sample files store two NUL bytes in front of every
  message. `detect_nul_pad()` recognises the layout, `iter_messages(...,
  nul_pad=)` and `ShadowBook.apply_stream(..., nul_pad=)` read it, and the
  stats CLI auto-detects it. Raw, contiguous streams remain the default.
- Stock Directory (`R`) decoding, `builders.stock_directory()`,
  `builders.stock_trading_action()` and `spec.timestamp_display()`.
- Tests, 12 → 52: an executable copy of the spec field tables that parser
  and builders are checked against, truncation and unknown-type checks for
  every message type, seeded fuzz (builder round-trip streams, random
  order flows compared with an independent naive book), shadow-book edge
  cases (replace, partial fill, unknown orders) and stats CLI tests.
- `pyproject.toml` (zero dependencies, version 0.0.1), a GitHub Actions
  workflow running the test suite on Python 3.10 and 3.12, and this
  changelog.

### Changed

- `itch5`: the `H` (Stock Trading Action) field `state` is renamed
  `trading_state`, matching the spec's field name.
- `itch5.__version__` is `0.0.1`, matching the release tag and
  `pyproject.toml` (it read `0.1.0`, a milestone that does not exist yet).

## [0.0.1] - 2026-09-27

### Added

- WSL2 toolchain bootstrap for the Bambu 2024.10 AppImage with all fixes
  scripted in `setup/bambu_appimage_fix.sh`.
- Official CHStone/adpcm example run end to end: C → RTL (9,583
  flip-flops) → Verilator co-simulation PASS.
