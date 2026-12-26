"""ITCH file stats CLI — run against a real NASDAQ TotalView sample file.

Usage:  python -m itch5.stats <path/to/sample.itch>

Handles both layouts seen in the wild: a raw contiguous ITCH stream, and
NASDAQ's public sample files, which store two NUL bytes in front of every
message (auto-detected). The file is memory-mapped, so multi-GB samples do
not need to fit in RAM. Exit status is 0 only if the whole file parsed
cleanly.
"""
import contextlib
import mmap
import os
import sys
import time
from collections import Counter

from .parser import ItchParserError, detect_nul_pad, iter_messages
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


def main(path: str) -> int:
    counts: Counter[str] = Counter()
    n_bytes = 0
    ts_min, ts_max = None, None
    clean = True
    nul_pad = 0
    t0 = time.perf_counter()
    try:
        with open_mapped(path) as buf:
            t_map = time.perf_counter() - t0
            nul_pad = detect_nul_pad(buf)
            t0 = time.perf_counter()
            try:
                for msg in iter_messages(buf, nul_pad=nul_pad):
                    counts[msg["type"]] += 1
                    n_bytes += msg["_len"]
                    ts = msg["ts_ns"]
                    if ts:
                        ts_min = ts if ts_min is None else min(ts_min, ts)
                        ts_max = ts if ts_max is None else max(ts_max, ts)
            except ItchParserError as e:
                clean = False
                print(f"[STOP] {e}  (parsed {n_bytes:,} message bytes "
                      "cleanly before this)")
            t_parse = time.perf_counter() - t0
            n_file = len(buf)
    except OSError as e:
        print(f"[ERROR] cannot open {path}: {e}")
        return 2

    total = sum(counts.values())
    print(f"file: {path}  ({n_file:,} bytes, mapped {t_map:.2f}s)")
    print("framing: " + (f"{nul_pad} NUL bytes before each message"
                         if nul_pad else "contiguous raw ITCH stream"))
    print(f"messages: {total:,}   message bytes: {n_bytes:,}   "
          f"parse: {t_parse:.2f}s  ({total / max(t_parse, 1e-9):,.0f} msg/s)")
    if ts_min is not None and ts_max is not None:
        print(f"time span: {timestamp_display(ts_min)} .. "
              f"{timestamp_display(ts_max)}")
    print("\ntype  count      share")
    for t, c in counts.most_common():
        print(f"  {t}   {c:>10,}  {c / total * 100:5.1f}%")
    return 0 if clean else 1


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(1)
    sys.exit(main(sys.argv[1]))
