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
- `itch5.book`: fault handling is explicit instead of accidental. An Order
  Replace naming an order the book has never seen no longer creates a
  phantom order with side and stock `"?"` (spec 1.4.5: both come from the
  original Add Order); a repeated Add on a live order reference replaces
  the order instead of counting its shares twice; an Add / Replace with
  zero shares or a zero price is not placed. Each case is counted in
  `ShadowBook.unresolved`, `duplicates`, `clamped` or `rejected`.
- `itch5.stats`: exit status is 1 when parsing stops early and 2 when the
  file cannot be opened (both used to be 0); the file is memory-mapped
  instead of being read into RAM whole.
- README: the two circuit schematics are Yosys renders of a smoke kernel
  from the toolchain bring-up, not of adpcm, and are RTL-level views;
  removed the unsourced "3,266 gate-level cells" figure.
- README: the VerilogEval pass rates now quote the published numbers
  (43.5% / 60.0% for GPT-4 at pass@1, about 59-63% for GPT-4 Turbo and
  GPT-4o a year later) instead of "~72%", which no source in the repo
  backs up.

### Added

- NASDAQ sample files are BinaryFILE: a 2-byte big-endian length in front
  of every message (the older test file `ex20101224.TEST_ITCH_50` stores
  zeros there). `is_binaryfile()` tells them from a raw stream,
  `iter_binaryfile()` reads them and checks each length against the spec,
  and both CLIs auto-detect the layout.
- `itch5.stream`: the same decoder over an iterable of byte chunks
  (`iter_chunks`), reassembling records split across chunk boundaries;
  `iter_file_chunks` reads plain or `.gz` files, so both CLIs accept
  `.itch.gz` input without decompressing to disk.
- `itch5.tape`: printed volume and turnover per symbol by the feed's own
  rules (`TradeTape`), and `MarketReplay`, which feeds the shadow book and
  the tape from one stream in the right order. `P` and `Q` are prints, `E`
  prints at the resting order's price, `C` only when printable (a
  non-printable one is already inside the later `Q` bulk print), `B` takes
  a print back out; everything stays in raw integers.
- `itch5.book`: `ShadowBook(strict=True)` raises `BookError` on the first
  fault instead of counting it; `crossed()` lists the symbols whose best
  bid is at or above the best ask.
- `itch5.stats --book`: replays the order flow through the shadow book and
  the trade tape and prints the fault counters, the crossed books and the
  printed volume. On the head of the production sample
  `01302019.NASDAQ_ITCH50` (721,022 messages) every book counter is 0.
- `itch5.trace`: `format_message()` and `python -m itch5.trace <file>
  [--book]` print one canonical line per message (`<offset> <TYPE>
  key=value ...`, optionally followed by the BBO) — the file to diff the
  FPGA parser's output against.
- `scripts/fetch_sample_head.py`: fetches only the first 8 MB of a NASDAQ
  sample day's gzip file and cuts it at the last complete record, so the
  validation runs in the README are one command to reproduce. Sample data
  is never committed (`*.itch` is ignored).
- Stock Directory (`R`) decoding, `builders.stock_directory()`,
  `builders.stock_trading_action()` and `spec.timestamp_display()`.
- Tests, 12 → 82: an executable copy of the spec field tables that parser
  and builders are checked against; truncation / unknown-type /
  length-prefix checks for every message type; the chunked decoder against
  the buffer readers for every two-way split, byte by byte and under 300
  random chunkings; the trade-tape rules message by message; seeded fuzz
  (1,000 builder round-trip streams parsed three ways, 300 random blobs
  through both readers, 500 random order flows with deliberate faults
  compared message by message with an independent naive book); shadow-book
  edge cases, strict mode, trace, stats CLI and fetch-script tests — all
  in temp dirs.
- `pyproject.toml` (zero dependencies, version 0.0.1) and this changelog.
- CI: the test suite on Python 3.10 and 3.12 with no dependencies, plus a
  lint job running `ruff` and `mypy` at pinned versions; read-only
  permissions, a concurrency group and job timeouts.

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
