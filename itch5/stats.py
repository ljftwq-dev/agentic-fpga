"""ITCH file stats CLI — run against a real NASDAQ TotalView sample file.

Usage:  python -m itch5.stats <path/to/sample.itch> [--book]

Reads both layouts: NASDAQ's sample files ("BinaryFILE": a 2-byte length in
front of every message, auto-detected) and a raw contiguous ITCH stream. The
file is memory-mapped, so multi-GB samples do not need to fit in RAM. Exit
status is 0 only if the whole file parsed cleanly.

--book also replays the order flow through the shadow book and reports its
fault counters; every one of them should be 0 on a complete feed.
"""
import argparse
import contextlib
import mmap
import os
import sys
import time
from collections import Counter

from .book import ShadowBook
from .parser import ItchParserError, is_binaryfile, iter_binaryfile, iter_messages
from .spec import timestamp_display


@contextlib.contextmanager
def open_mapped(path: str):
    """Yield the file's bytes memory-mapped (b'' for an empty file)."""
    with open(path, "rb") as f:
        if os.fstat(f.fileno()).st_size == 0:
            yield b""
        else:
            with mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as buf:
                yield buf


def replay(buf, binaryfile: bool = False, book: ShadowBook | None = None):
    """Parse `buf`; returns (counts, message bytes, first/last timestamp, clean).

    With `book`, every message is applied to it as it is parsed.
    """
    counts: Counter[str] = Counter()
    n_bytes = 0
    ts_min, ts_max = None, None
    source = iter_binaryfile(buf) if binaryfile else iter_messages(buf)
    try:
        for msg in source:
            counts[msg["type"]] += 1
            n_bytes += msg["_len"]
            ts = msg["ts_ns"]
            if ts:
                ts_min = ts if ts_min is None else min(ts_min, ts)
                ts_max = ts if ts_max is None else max(ts_max, ts)
            if book is not None:
                book.apply(msg)
    except ItchParserError as e:
        print(f"[STOP] {e}  (parsed {n_bytes:,} message bytes cleanly "
              "before this)")
        return counts, n_bytes, ts_min, ts_max, False
    return counts, n_bytes, ts_min, ts_max, True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Message histogram of an ITCH 5.0 file.")
    parser.add_argument("path", help="sample file (.itch)")
    parser.add_argument("--book", action="store_true",
                        help="also replay the order flow through the shadow book")
    args = parser.parse_args(argv)

    counts: Counter[str] = Counter()
    n_bytes = 0
    ts_min = ts_max = None
    clean = True
    binaryfile = False
    book = ShadowBook() if args.book else None
    t0 = time.perf_counter()
    try:
        with open_mapped(args.path) as buf:
            t_map = time.perf_counter() - t0
            binaryfile = is_binaryfile(buf)
            t0 = time.perf_counter()
            counts, n_bytes, ts_min, ts_max, clean = replay(
                buf, binaryfile, book)
            t_parse = time.perf_counter() - t0
            n_file = len(buf)
    except OSError as e:
        print(f"[ERROR] cannot open {args.path}: {e}")
        return 2

    total = sum(counts.values())
    print(f"file: {args.path}  ({n_file:,} bytes, mapped {t_map:.2f}s)")
    print("framing: " + ("BinaryFILE, a 2-byte length before each message"
                         if binaryfile else "contiguous raw ITCH stream"))
    print(f"messages: {total:,}   message bytes: {n_bytes:,}   "
          f"parse: {t_parse:.2f}s  ({total / max(t_parse, 1e-9):,.0f} msg/s)")
    if ts_min is not None and ts_max is not None:
        print(f"time span: {timestamp_display(ts_min)} .. "
              f"{timestamp_display(ts_max)}")
    print("\ntype  count      share")
    for t, c in counts.most_common():
        print(f"  {t}   {c:>10,}  {c / total * 100:5.1f}%")
    if book is not None:
        print(f"\nbook: live orders {len(book.orders):,}   "
              f"unresolved refs {book.unresolved:,}   "
              f"duplicate refs {book.duplicates:,}   "
              f"clamped {book.clamped:,}   rejected {book.rejected:,}   "
              f"crossed {len(book.crossed()):,}")
    return 0 if clean else 1


if __name__ == "__main__":
    sys.exit(main())
