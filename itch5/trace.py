"""Canonical text trace of an ITCH stream — the file you diff the FPGA against.

Usage:  python -m itch5.trace <path/to/sample.itch> [--book]

One line per message, `<offset> <TYPE> key=value ...`, fields in spec order,
prices and timestamps as the raw integers the wire carries. The HLS / RTL
parser prints the same lines from its side; `diff` of the two files is the
message-by-message comparison, and the offset in front of each line names
the first message where the two disagree.

With --book a `#` line follows every message that touches the order book,
carrying the BBO of the affected symbol right after the message is applied.
"""
import argparse
import sys

from .book import BOOK_TYPES, ShadowBook
from .parser import ItchParserError, is_binaryfile, iter_binaryfile, iter_messages
from .stats import open_mapped

_HIDDEN = ("type", "_off", "_len")


def format_message(msg: dict) -> str:
    """`<offset> <TYPE> key=value ...` for one parsed message."""
    fields = " ".join(f"{k}={v}" for k, v in msg.items() if k not in _HIDDEN)
    return f"{msg['_off']} {msg['type']} {fields}"


def format_bbo(bbo) -> str:
    """`bid=<price>@<shares> ask=<price>@<shares>` with `-` for an empty side."""

    def side(level):
        return "-" if level is None else f"{level[0]}@{level[1]}"

    return f"bid={side(bbo[0])} ask={side(bbo[1])}"


def _stock_of(book: ShadowBook, msg: dict):
    """Symbol the message touches, looked up before the book is changed."""
    if "stock" in msg:
        return msg["stock"]
    ref = msg.get("order_ref", msg.get("orig_ref"))
    if ref is None:
        return None
    order = book.orders.get(ref)
    return order["stock"] if order else None


def iter_trace(buf: bytes, binaryfile: bool = False, book: bool = False):
    """Yield trace lines for every message in `buf` (see the module docstring)."""
    source = iter_binaryfile(buf) if binaryfile else iter_messages(buf)
    shadow = ShadowBook()
    for msg in source:
        yield format_message(msg)
        if book and msg["type"] in BOOK_TYPES:
            stock = _stock_of(shadow, msg)
            shadow.apply(msg)
            if stock is not None:
                yield f"#{msg['_off']} book {stock} {format_bbo(shadow.bbo(stock))}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Print one canonical line per ITCH message.")
    parser.add_argument("path", help="sample file (.itch)")
    parser.add_argument("--book", action="store_true",
                        help="also print the BBO after every book message")
    args = parser.parse_args(argv)
    out = sys.stdout
    try:
        with open_mapped(args.path) as buf:
            for line in iter_trace(buf, is_binaryfile(buf), book=args.book):
                out.write(line + "\n")
        out.flush()
    except ItchParserError as e:
        print(f"[STOP] {e}")
        return 1
    except OSError as e:
        print(f"[ERROR] cannot open {args.path}: {e}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
