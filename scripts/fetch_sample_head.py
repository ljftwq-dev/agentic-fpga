#!/usr/bin/env python3
"""Download the head of a NASDAQ TotalView-ITCH 5.0 sample day for validation.

NASDAQ publishes whole sample days as multi-GB gzip files. This fetches only
the first few MB of the gzip stream (HTTP Range), decompresses what arrived
and cuts the result at the last complete BinaryFILE record, so that

    python -m itch5.stats <out> --book

runs in seconds. The sample is market data: it is never committed.

Usage:  python scripts/fetch_sample_head.py [out.itch] [--mb 8] [--url URL]
"""
import argparse
import hashlib
import os
import sys
import urllib.request
import zlib

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from itch5.parser import ItchParserError, is_binaryfile, iter_binaryfile  # noqa: E402

DEFAULT_URL = ("https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/"
               "01302019.NASDAQ_ITCH50.gz")


def fetch_head(url: str, mb: int) -> bytes:
    """First `mb` MB of the gzip stream at `url`, decompressed as far as they go."""
    want = mb << 20
    request = urllib.request.Request(url, headers={
        "User-Agent": "agentic-fpga itch5", "Range": f"bytes=0-{want - 1}"})
    with urllib.request.urlopen(request, timeout=120) as response:
        compressed = response.read(want)
    return zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(compressed)


def trim_to_record(buf: bytes) -> tuple[bytes, int]:
    """Cut a BinaryFILE buffer after its last complete record: (data, messages)."""
    messages, end = 0, 0
    try:
        for msg in iter_binaryfile(buf):
            messages += 1
            end = msg["_off"] + msg["_len"]
    except ItchParserError:
        pass  # the partial record at the end is exactly what gets cut off
    return buf[:end], messages


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("out", nargs="?", default="sample_head.itch")
    parser.add_argument("--mb", type=int, default=8,
                        help="how many MB of the gzip stream to fetch (default 8)")
    parser.add_argument("--url", default=DEFAULT_URL)
    args = parser.parse_args(argv)
    raw = fetch_head(args.url, args.mb)
    if not is_binaryfile(raw):
        print("[ERROR] the download is not a BinaryFILE ITCH 5.0 sample "
              f"(first bytes {raw[:4].hex()})")
        return 1
    data, messages = trim_to_record(raw)
    with open(args.out, "wb") as f:
        f.write(data)
    digest = hashlib.sha256(data).hexdigest()
    print(f"{args.out}: {messages:,} messages, {len(data):,} bytes, sha256 {digest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
