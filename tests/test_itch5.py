"""Zero-dependency test suite for the ITCH 5.0 golden model.

Run:  python tests/test_itch5.py  (stdlib unittest, no pytest needed)
      python -m unittest discover -s tests -v

LAYOUTS below is an executable copy of the official field tables (NASDAQ
TotalView-ITCH 5.0, sections 1.1-1.8): parser and builders are both checked
against it, and every message length is re-derived from the field offsets.
"""
import gzip
import importlib.util
import os
import random
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import itch5
from itch5 import builders, spec
from itch5.book import BookError, ShadowBook
from itch5.parser import (
    ItchParserError,
    is_binaryfile,
    iter_binaryfile,
    iter_messages,
    parse_message,
)
from itch5.stats import main as stats_main
from itch5.stream import iter_chunks, iter_file_chunks
from itch5.tape import MarketReplay, TradeTape
from itch5.trace import format_message, iter_trace
from itch5.trace import main as trace_main

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NS_10AM = 10 * 3600 * 10**9

# ---------------------------------------------------------------------------
# Field tables copied from the spec. Offsets are absolute within the message.
# kind: "i" unsigned big-endian int, "a" alpha (left justified, right padded
# with spaces), "c" single ASCII char, "-" a byte the parser does not decode.
# ---------------------------------------------------------------------------
HEADER = [
    ("type", 0, 1, "c"),
    ("stock_locate", 1, 2, "i"),
    ("tracking", 3, 2, "i"),
    ("ts_ns", 5, 6, "i"),
]
LAYOUTS = {
    "S": [("event", 11, 1, "c")],
    "R": [("stock", 11, 8, "a"), ("market_category", 19, 1, "c"),
          ("financial_status", 20, 1, "c"), ("round_lot_size", 21, 4, "i"),
          ("round_lots_only", 25, 1, "c"),
          ("issue_classification", 26, 1, "c"),
          ("issue_sub_type", 27, 2, "a"), ("authenticity", 29, 1, "c"),
          ("short_sale_threshold", 30, 1, "c"), ("ipo_flag", 31, 1, "c"),
          ("luld_tier", 32, 1, "c"), ("etp_flag", 33, 1, "c"),
          ("etp_leverage_factor", 34, 4, "i"), ("inverse", 38, 1, "c")],
    "H": [("stock", 11, 8, "a"), ("trading_state", 19, 1, "c"),
          ("reserved", 20, 1, "-"), ("reason", 21, 4, "a")],
    "Y": [("stock", 11, 8, "a"), ("reg_sho_action", 19, 1, "c")],
    "L": [("mpid", 11, 4, "a"), ("stock", 15, 8, "a"),
          ("primary_market_maker", 23, 1, "c"),
          ("market_maker_mode", 24, 1, "c"),
          ("market_participant_state", 25, 1, "c")],
    "V": [("level_1", 11, 8, "i"), ("level_2", 19, 8, "i"),
          ("level_3", 27, 8, "i")],
    "W": [("breached_level", 11, 1, "c")],
    "K": [("stock", 11, 8, "a"), ("ipo_quotation_release_time", 19, 4, "i"),
          ("ipo_quotation_release_qualifier", 23, 1, "c"),
          ("ipo_price", 24, 4, "i")],
    "J": [("stock", 11, 8, "a"),
          ("auction_collar_reference_price", 19, 4, "i"),
          ("upper_auction_collar_price", 23, 4, "i"),
          ("lower_auction_collar_price", 27, 4, "i"),
          ("auction_collar_extension", 31, 4, "i")],
    "h": [("stock", 11, 8, "a"), ("market_code", 19, 1, "c"),
          ("operational_halt_action", 20, 1, "c")],
    "A": [("order_ref", 11, 8, "i"), ("side", 19, 1, "c"),
          ("shares", 20, 4, "i"), ("stock", 24, 8, "a"),
          ("price", 32, 4, "i")],
    "F": [("order_ref", 11, 8, "i"), ("side", 19, 1, "c"),
          ("shares", 20, 4, "i"), ("stock", 24, 8, "a"),
          ("price", 32, 4, "i"), ("attribution", 36, 4, "a")],
    "E": [("order_ref", 11, 8, "i"), ("exec_shares", 19, 4, "i"),
          ("match", 23, 8, "i")],
    "C": [("order_ref", 11, 8, "i"), ("exec_shares", 19, 4, "i"),
          ("match", 23, 8, "i"), ("printable", 31, 1, "c"),
          ("exec_price", 32, 4, "i")],
    "X": [("order_ref", 11, 8, "i"), ("cancel_shares", 19, 4, "i")],
    "D": [("order_ref", 11, 8, "i")],
    "U": [("orig_ref", 11, 8, "i"), ("new_ref", 19, 8, "i"),
          ("new_shares", 27, 4, "i"), ("new_price", 31, 4, "i")],
    "P": [("order_ref", 11, 8, "i"), ("side", 19, 1, "c"),
          ("shares", 20, 4, "i"), ("stock", 24, 8, "a"),
          ("price", 32, 4, "i"), ("match", 36, 8, "i")],
    "Q": [("shares", 11, 8, "i"), ("stock", 19, 8, "a"),
          ("cross_price", 27, 4, "i"), ("match", 31, 8, "i"),
          ("cross_type", 39, 1, "c")],
    "B": [("match", 11, 8, "i")],
    "I": [("paired_shares", 11, 8, "i"), ("imbalance_shares", 19, 8, "i"),
          ("imbalance_direction", 27, 1, "c"), ("stock", 28, 8, "a"),
          ("far_price", 36, 4, "i"), ("near_price", 40, 4, "i"),
          ("current_reference_price", 44, 4, "i"), ("cross_type", 48, 1, "c"),
          ("price_variation_indicator", 49, 1, "c")],
    "N": [("stock", 11, 8, "a"), ("interest_flag", 19, 1, "c")],
    "O": [("stock", 11, 8, "a"), ("open_eligibility_status", 19, 1, "c"),
          ("minimum_allowable_price", 20, 4, "i"),
          ("maximum_allowable_price", 24, 4, "i"),
          ("near_execution_price", 28, 4, "i"),
          ("near_execution_time", 32, 8, "i"),
          ("lower_price_range_collar", 40, 4, "i"),
          ("upper_price_range_collar", 44, 4, "i")],
}
DIRECTORY_FIELDS = (
    "stock", "market_category", "financial_status", "round_lot_size",
    "round_lots_only", "issue_classification", "issue_sub_type", "authenticity",
    "short_sale_threshold", "ipo_flag", "luld_tier", "etp_flag",
    "etp_leverage_factor", "inverse")

# builder function + {parser key: builder parameter} for every decoded type
BUILDERS = {
    "S": (builders.system_event, {"event": "code"}),
    "R": (builders.stock_directory, {k: k for k in DIRECTORY_FIELDS}),
    "H": (builders.stock_trading_action,
          {k: k for k in ("stock", "trading_state", "reason")}),
    "A": (builders.add_order,
          {"order_ref": "ref", "side": "side", "shares": "shares",
           "stock": "stock", "price": "price"}),
    "F": (builders.add_order,
          {"order_ref": "ref", "side": "side", "shares": "shares",
           "stock": "stock", "price": "price", "attribution": "mpid"}),
    "E": (builders.order_executed,
          {"order_ref": "ref", "exec_shares": "exec_shares",
           "match": "match"}),
    "C": (builders.order_executed_price,
          {"order_ref": "ref", "exec_shares": "exec_shares",
           "match": "match", "printable": "printable",
           "exec_price": "exec_price"}),
    "X": (builders.order_cancel,
          {"order_ref": "ref", "cancel_shares": "cancel_shares"}),
    "D": (builders.order_delete, {"order_ref": "ref"}),
    "U": (builders.order_replace,
          {"orig_ref": "orig_ref", "new_ref": "new_ref",
           "new_shares": "new_shares", "new_price": "new_price"}),
    "P": (builders.trade_non_cross,
          {"order_ref": "ref", "side": "side", "shares": "shares",
           "stock": "stock", "price": "price", "match": "match"}),
    "Q": (builders.cross_trade,
          {"shares": "shares", "stock": "stock",
           "cross_price": "cross_price", "match": "match",
           "cross_type": "cross_type"}),
    "B": (builders.broken_trade, {"match": "match"}),
}
HEADER_KEYS = {key for key, _, _, _ in HEADER}
STOCKS = ["AAPL", "TSLA", "Z", "ABCDEFGH", "SPY", ""]


def sample_int(off, size):
    """Distinct, non-zero value for the unsigned field of `size` bytes at `off`."""
    return int.from_bytes(bytes((off + 3 * k) % 254 + 1 for k in range(size)), "big")


def sample_alpha(off, size):
    """ASCII value shorter than the field, so right-padding gets exercised."""
    n = size - 2 if size >= 4 else size
    return "".join(chr(ord("A") + (off + k) % 26) for k in range(n))


def sample_values(mtype):
    """Semantic field values for one message of type `mtype`."""
    vals = {"type": mtype}
    for key, off, size, kind in HEADER[1:] + LAYOUTS[mtype]:
        if kind == "i":
            vals[key] = sample_int(off, size)
        elif kind == "a":
            vals[key] = sample_alpha(off, size)
        elif kind == "c":
            vals[key] = chr(ord("a") + off % 26)
    return vals


def encode(mtype, vals):
    """Hand-encode one message from the spec offsets (independent of builders)."""
    buf = bytearray(spec.LENGTHS[mtype])
    for key, off, size, kind in HEADER + LAYOUTS[mtype]:
        if kind == "-":  # reserved byte: space padded per the spec
            buf[off:off + size] = b" " * size
            continue
        v = vals[key]
        if kind == "i":
            buf[off:off + size] = v.to_bytes(size, "big")
        elif kind == "a":
            buf[off:off + size] = v.ljust(size).encode("ascii")
        elif kind == "c":
            buf[off] = ord(v)
    return bytes(buf)


def expected_fields(mtype, vals):
    """The fields the parser must return: header always, body if decoded."""
    keys = HEADER_KEYS if mtype not in spec.DECODED else set(vals)
    return {k: vals[k] for k in keys}


def opaque(mtype, body=None):
    """A message of an undecoded type: header + opaque body of spec length."""
    if body is None:
        body = bytes((7 * i) % 256 for i in range(spec.LENGTHS[mtype] - 11))
    return builders.header(mtype) + body


def binaryfile(msgs, zero=False) -> bytes:
    """NASDAQ sample-file layout: a 2-byte length in front of every message.

    zero=True writes zeros instead of lengths, the way the older test file
    ex20101224.TEST_ITCH_50 does.
    """
    return b"".join((0 if zero else len(m)).to_bytes(2, "big") + m for m in msgs)


def random_int(rng, nbytes):
    return rng.getrandbits(8 * nbytes)


def add_mpid(ref, side, shares, stock, price):
    return builders.add_order(ref, side, shares, stock, price, mpid="NSDQ")


def random_decoded(rng):
    """One random decoded message: (builder bytes, fields the parser must return)."""
    t = rng.choice(sorted(spec.DECODED))
    ts_ns = random_int(rng, 6)
    kw, exp = {}, {}
    if t == "S":
        kw = dict(code=rng.choice("OSQMEC"))
        exp = {"event": kw["code"]}
    elif t == "R":
        kw = dict(stock=rng.choice(STOCKS),
                  market_category=rng.choice("QGSNAPZV "),
                  financial_status=rng.choice("DENO"),
                  round_lot_size=random_int(rng, 4),
                  issue_sub_type=rng.choice(["", "Z", "EM"]),
                  etp_leverage_factor=random_int(rng, 4),
                  inverse=rng.choice("YN"))
        exp = {k: kw[k] for k in (
            "stock", "market_category", "financial_status", "round_lot_size",
            "issue_sub_type", "etp_leverage_factor", "inverse")}
    elif t == "H":
        kw = dict(stock=rng.choice(STOCKS), trading_state=rng.choice("HPQT"),
                  reason=rng.choice(["", "T1", "LUDP", "MWC1"]))
        exp = {k: kw[k] for k in ("stock", "trading_state", "reason")}
    elif t in ("A", "F"):
        kw = dict(ref=random_int(rng, 8), side=rng.choice("BS"),
                  shares=random_int(rng, 4), stock=rng.choice(STOCKS),
                  price=random_int(rng, 4))
        exp = {"order_ref": kw["ref"], "side": kw["side"],
               "shares": kw["shares"], "stock": kw["stock"],
               "price": kw["price"]}
        if t == "F":
            kw["mpid"] = rng.choice(["NSDQ", "MPID", "AB", "W"])
            exp["attribution"] = kw["mpid"]
    elif t in ("E", "C"):
        kw = dict(ref=random_int(rng, 8), exec_shares=random_int(rng, 4),
                  match=random_int(rng, 8))
        exp = {"order_ref": kw["ref"], "exec_shares": kw["exec_shares"],
               "match": kw["match"]}
        if t == "C":
            kw.update(printable=rng.choice("YN"),
                      exec_price=random_int(rng, 4))
            exp.update(printable=kw["printable"], exec_price=kw["exec_price"])
    elif t == "X":
        kw = dict(ref=random_int(rng, 8), cancel_shares=random_int(rng, 4))
        exp = {"order_ref": kw["ref"], "cancel_shares": kw["cancel_shares"]}
    elif t == "D":
        kw = dict(ref=random_int(rng, 8))
        exp = {"order_ref": kw["ref"]}
    elif t == "U":
        kw = dict(orig_ref=random_int(rng, 8), new_ref=random_int(rng, 8),
                  new_shares=random_int(rng, 4), new_price=random_int(rng, 4))
        exp = dict(kw)
    elif t == "P":
        kw = dict(ref=random_int(rng, 8), side=rng.choice("BS"),
                  shares=random_int(rng, 4), stock=rng.choice(STOCKS),
                  price=random_int(rng, 4), match=random_int(rng, 8))
        exp = {"order_ref": kw["ref"], "side": kw["side"],
               "shares": kw["shares"], "stock": kw["stock"],
               "price": kw["price"], "match": kw["match"]}
    elif t == "Q":
        kw = dict(shares=random_int(rng, 8), stock=rng.choice(STOCKS),
                  cross_price=random_int(rng, 4), match=random_int(rng, 8),
                  cross_type=rng.choice("OCH"))
        exp = dict(kw)
    elif t == "B":
        kw = dict(match=random_int(rng, 8))
        exp = dict(kw)
    return BUILDERS[t][0](**kw, ts_ns=ts_ns), dict(exp, type=t, ts_ns=ts_ns)


class NaiveBook:
    """Independent re-implementation of the shadow book (differential oracle).

    Keeps only per-order state, recomputes levels from scratch, and applies
    the same four fault rules as book.py.
    """

    def __init__(self):
        self.orders = {}
        self.unresolved = self.duplicates = self.clamped = self.rejected = 0

    def apply(self, m):
        t = m["type"]
        ref = m.get("order_ref", m.get("orig_ref"))
        if t in ("A", "F"):
            if m["shares"] == 0 or m["price"] == 0:
                self.rejected += 1
                return
            self.duplicates += ref in self.orders
            self.orders[ref] = {"side": m["side"], "shares": m["shares"],
                                "stock": m["stock"], "price": m["price"]}
        elif ref not in self.orders:
            self.unresolved += 1
        elif t in ("E", "C", "X"):
            asked = m["cancel_shares"] if t == "X" else m["exec_shares"]
            self.clamped += asked > self.orders[ref]["shares"]
            self.orders[ref]["shares"] = max(
                0, self.orders[ref]["shares"] - asked)
        elif t == "D":
            del self.orders[ref]
        elif t == "U":
            old = self.orders.pop(ref)
            if m["new_shares"] == 0 or m["new_price"] == 0:
                self.rejected += 1
            else:
                self.duplicates += m["new_ref"] in self.orders
                self.orders[m["new_ref"]] = {
                    "side": old["side"], "shares": m["new_shares"],
                    "stock": old["stock"], "price": m["new_price"]}
        self.orders = {r: o for r, o in self.orders.items() if o["shares"] > 0}

    def levels(self):
        return aggregate(self.orders)

    def bbo(self, stock):
        bid, ask = [], []
        for (sym, side), lv in self.levels().items():
            if sym == stock:
                (bid if side == "B" else ask).extend(lv.items())
        return (max(bid) if bid else None), (min(ask) if ask else None)

    def crossed(self):
        out = []
        for stock in sorted({s for s, _ in self.levels()}):
            bb, ba = self.bbo(stock)
            if bb and ba and bb[0] >= ba[0]:
                out.append(stock)
        return out


def aggregate(orders):
    """Price levels implied by a dict of orders (the book's core invariant)."""
    lv = {}
    for o in orders.values():
        key = (o["stock"], o["side"])
        lv.setdefault(key, {})
        lv[key][o["price"]] = lv[key].get(o["price"], 0) + o["shares"]
    return lv


def dense(levels):
    """Levels without the empty (stock, side) buckets the book keeps around."""
    return {k: v for k, v in levels.items() if v}


def assert_book_consistent(test, bk):
    test.assertEqual(dense(bk.levels), aggregate(bk.orders))
    for o in bk.orders.values():
        test.assertGreater(o["shares"], 0)
        test.assertGreater(o["price"], 0)
    for lv in bk.levels.values():
        for shares in lv.values():
            test.assertGreater(shares, 0)


def counters(bk):
    return bk.unresolved, bk.duplicates, bk.clamped, bk.rejected


class TestSpecTable(unittest.TestCase):
    def test_all_builders_match_spec_lengths(self):
        self.assertEqual(spec.LENGTHS["A"], 36)
        self.assertEqual(spec.LENGTHS["E"], 31)
        self.assertEqual(spec.LENGTHS["U"], 35)

    def test_lengths_match_official_spec(self):
        # literal copy of the spec's 24 message types and lengths
        self.assertEqual(spec.LENGTHS, {
            "S": 12, "R": 39, "H": 25, "Y": 20, "L": 26, "V": 35, "W": 12,
            "K": 28, "J": 35, "h": 21, "A": 36, "F": 40, "E": 31, "C": 36,
            "X": 23, "D": 19, "U": 35, "P": 44, "Q": 40, "B": 19, "I": 50,
            "N": 20, "O": 48})

    def test_length_is_the_end_of_the_last_field(self):
        self.assertEqual(set(LAYOUTS), set(spec.LENGTHS))
        for mtype in spec.LENGTHS:
            with self.subTest(mtype=mtype):
                last = max(off + size
                           for _, off, size, _ in HEADER + LAYOUTS[mtype])
                self.assertEqual(spec.LENGTHS[mtype], last)

    def test_every_builder_produces_its_spec_length(self):
        self.assertEqual(set(BUILDERS), spec.DECODED)
        for mtype, (fn, argmap) in BUILDERS.items():
            vals = sample_values(mtype)
            kwargs = {param: vals[key] for key, param in argmap.items()}
            with self.subTest(mtype=mtype):
                self.assertEqual(len(fn(**kwargs)), spec.LENGTHS[mtype])


class TestRoundtrip(unittest.TestCase):
    def test_add_order_roundtrip(self):
        buf = builders.add_order(42, "B", 100, "AAPL", 301500, ts_ns=NS_10AM)
        msg = parse_message(buf, 0)
        self.assertEqual(msg["type"], "A")
        self.assertEqual(msg["order_ref"], 42)
        self.assertEqual(msg["side"], "B")
        self.assertEqual(msg["shares"], 100)
        self.assertEqual(msg["stock"], "AAPL")
        self.assertEqual(msg["price"], 301500)
        self.assertEqual(msg["ts_ns"], NS_10AM)
        self.assertEqual(spec.price_display(301500), 30.15)

    def test_add_order_mpid(self):
        buf = builders.add_order(7, "S", 50, "MSFT", 415250, mpid="MPID")
        msg = parse_message(buf, 0)
        self.assertEqual(msg["type"], "F")
        self.assertEqual(msg["attribution"], "MPID")

    def test_add_order_with_empty_mpid_is_a_plain_add_order(self):
        # builder convention: an empty MPID means "no attribution" -> type A
        self.assertEqual(
            builders.add_order(7, "S", 50, "MSFT", 415250, mpid=""),
            builders.add_order(7, "S", 50, "MSFT", 415250),
        )
        self.assertEqual(builders.add_order(7, "S", 50, "MSFT", 415250)[0:1], b"A")

    def test_replace_roundtrip(self):
        buf = builders.order_replace(1, 2, 300, 301600)
        msg = parse_message(buf, 0)
        self.assertEqual((msg["orig_ref"], msg["new_ref"]), (1, 2))
        self.assertEqual(msg["new_shares"], 300)
        self.assertEqual(msg["new_price"], 301600)

    def test_every_type_decodes_to_the_spec_offsets(self):
        for mtype in spec.LENGTHS:
            vals = sample_values(mtype)
            msg = parse_message(encode(mtype, vals), 0)
            with self.subTest(mtype=mtype):
                expected = expected_fields(mtype, vals)
                self.assertEqual({k: msg[k] for k in expected}, expected)
                body = set(msg) - HEADER_KEYS - {"_off", "_len"}
                self.assertEqual(body, set(expected) - HEADER_KEYS)
                self.assertEqual(msg["_off"], 0)
                self.assertEqual(msg["_len"], spec.LENGTHS[mtype])
                self.assertEqual(mtype in spec.DECODED, bool(body))

    def test_builders_are_byte_exact_to_the_spec(self):
        for mtype, (fn, argmap) in BUILDERS.items():
            vals = sample_values(mtype)
            vals["stock_locate"] = vals["tracking"] = 0  # builders.header()
            kwargs = {param: vals[key] for key, param in argmap.items()}
            with self.subTest(mtype=mtype):
                self.assertEqual(fn(**kwargs, ts_ns=vals["ts_ns"]),
                                 encode(mtype, vals))

    def test_alpha_padding_and_numeric_extremes(self):
        # full-width and empty alpha fields, all-zero and all-one integers
        cases = [
            (builders.add_order(0, "B", 0, "", 0),
             dict(order_ref=0, side="B", shares=0, stock="", price=0)),
            (builders.add_order(2**64 - 1, "S", 2**32 - 1, "ABCDEFGH",
                                2**32 - 1, ts_ns=2**48 - 1, mpid="WXYZ"),
             dict(order_ref=2**64 - 1, side="S", shares=2**32 - 1,
                  stock="ABCDEFGH", price=2**32 - 1, ts_ns=2**48 - 1,
                  attribution="WXYZ")),
            (builders.stock_trading_action("TSLA", "H", ""),
             dict(stock="TSLA", trading_state="H", reason="")),
            (builders.stock_trading_action("TSLA", "T", "LUDP"),
             dict(stock="TSLA", trading_state="T", reason="LUDP")),
            (builders.stock_directory("SPY", issue_sub_type="",
                                      etp_leverage_factor=2**32 - 1),
             dict(stock="SPY", issue_sub_type="",
                  etp_leverage_factor=2**32 - 1)),
            (builders.cross_trade(0, "ZZZ", 0, 0, "C"),
             dict(shares=0, stock="ZZZ", cross_price=0, match=0,
                  cross_type="C")),
        ]
        for buf, expected in cases:
            with self.subTest(expected=expected):
                msg = parse_message(buf, 0)
                for key, value in expected.items():
                    self.assertEqual(msg[key], value)

    def test_stock_directory_decodes(self):
        buf = builders.stock_directory(
            "AAPL",
            market_category="Q",
            round_lot_size=100,
            issue_sub_type="  ",
            ipo_flag="N",
            luld_tier="1",
            etp_leverage_factor=3,
            inverse="Y",
        )
        msg = parse_message(buf, 0)
        self.assertEqual(msg["type"], "R")
        self.assertEqual(msg["stock"], "AAPL")
        self.assertEqual(msg["market_category"], "Q")
        self.assertEqual(msg["round_lot_size"], 100)
        self.assertEqual(msg["issue_sub_type"], "")
        self.assertEqual(msg["luld_tier"], "1")
        self.assertEqual(msg["etp_leverage_factor"], 3)
        self.assertEqual(msg["inverse"], "Y")

    def test_header_fields_roundtrip(self):
        vals = sample_values("A")
        msg = parse_message(encode("A", vals), 0)
        for key in ("stock_locate", "tracking", "ts_ns"):
            self.assertEqual(msg[key], vals[key])
        self.assertNotEqual(msg["stock_locate"], 0)

    def test_trading_action_field_names_follow_the_spec(self):
        # 'H' is Stock Trading Action: stock, trading state, reserved, reason
        msg = parse_message(
            builders.stock_trading_action("AAPL", "H", "T1"), 0)
        self.assertEqual(msg["trading_state"], "H")
        self.assertEqual(msg["reason"], "T1")
        self.assertNotIn("state", msg)

    def test_opaque_types_pass_through_with_their_length(self):
        for mtype in sorted(set(spec.LENGTHS) - spec.DECODED):
            with self.subTest(mtype=mtype):
                stream = opaque("A") + opaque(mtype) + opaque("D")
                msgs = list(iter_messages(stream))
                self.assertEqual([m["type"] for m in msgs], ["A", mtype, "D"])
                self.assertEqual(msgs[1]["_len"], spec.LENGTHS[mtype])
                self.assertEqual(
                    msgs[2]["_off"], spec.LENGTHS["A"] + spec.LENGTHS[mtype]
                )
                self.assertEqual(set(msgs[1]), HEADER_KEYS | {"_off", "_len"})

    def test_stream_offsets(self):
        stream = (
            builders.system_event("O")
            + builders.add_order(1, "B", 100, "AAPL", 301500)
            + builders.order_executed(1, 40, 1)
            + builders.order_delete(1)
        )
        msgs = list(iter_messages(stream))
        self.assertEqual([m["type"] for m in msgs], ["S", "A", "E", "D"])
        self.assertEqual(msgs[0]["_off"], 0)
        self.assertEqual(msgs[1]["_off"], 12)
        self.assertEqual(msgs[2]["_off"], 48)
        self.assertEqual(msgs[3]["_off"], 79)

    def test_start_offset(self):
        stream = opaque("S") + opaque("R") + opaque("A") + opaque("D")
        msgs = list(iter_messages(stream, start=spec.LENGTHS["S"]))
        self.assertEqual([m["type"] for m in msgs], ["R", "A", "D"])
        self.assertEqual(msgs[0]["_off"], spec.LENGTHS["S"])


class TestBinaryFile(unittest.TestCase):
    """NASDAQ sample files: a 2-byte big-endian length in front of every message."""

    def setUp(self):
        self.msgs = [builders.system_event("O"),
                     builders.stock_directory("AAPL"),
                     builders.add_order(1, "B", 100, "AAPL", 301500),
                     builders.order_delete(1)]
        self.raw = b"".join(self.msgs)
        self.head = b"\x00\x0cS\x00\x00\x00\x00\x0a\x0a\x60\xaa\xdb\x93O"  # real file

    def test_detect(self):
        self.assertFalse(is_binaryfile(self.raw))
        self.assertFalse(is_binaryfile(b""))
        self.assertTrue(is_binaryfile(binaryfile(self.msgs)))
        self.assertTrue(is_binaryfile(binaryfile(self.msgs, zero=True)))
        self.assertTrue(is_binaryfile(self.head))
        # first bytes of the production sample: 00 0c 'S', 00 27 'R'
        self.assertEqual(self.head[:3], b"\x00\x0cS")
        self.assertEqual(len(self.msgs[0]), int.from_bytes(self.head[:2], "big"))

    def test_real_lengths(self):
        framed = binaryfile(self.msgs)
        msgs = list(iter_binaryfile(framed))
        self.assertEqual([m["type"] for m in msgs], ["S", "R", "A", "D"])
        off = 0
        for msg, raw in zip(msgs, self.msgs, strict=True):
            self.assertEqual(msg["_off"], off + 2)
            self.assertEqual(framed[off:off + 2], len(raw).to_bytes(2, "big"))
            self.assertEqual(framed[off + 2:off + 2 + len(raw)], raw)
            off += 2 + len(raw)
        self.assertEqual(off, len(framed))

    def test_zero_lengths_of_the_older_test_file(self):
        for zero in (False, True):
            with self.subTest(zero=zero):
                msgs = list(iter_binaryfile(binaryfile(self.msgs, zero=zero)))
                self.assertEqual([m["_len"] for m in msgs],
                                 [len(m) for m in self.msgs])
                self.assertEqual(msgs[2]["order_ref"], 1)

    def test_wrong_length_is_an_error(self):
        bad = b"\x00\x0d" + self.msgs[0]  # 13, but 'S' is 12 bytes
        with self.assertRaisesRegex(ItchParserError, "disagrees"):
            list(iter_binaryfile(bad))
        with self.assertRaisesRegex(ItchParserError, "truncated length prefix"):
            list(iter_binaryfile(self.raw[:1]))
        with self.assertRaisesRegex(ItchParserError, "unknown message type"):
            list(iter_binaryfile(b"\x00\x0c\x01" + b"\x00" * 11))

    def test_end_of_session_marker(self):
        framed = binaryfile(self.msgs) + b"\x00\x00"
        self.assertEqual([m["type"] for m in iter_binaryfile(framed)],
                         ["S", "R", "A", "D"])
        # a zero length followed by anything but the end of the file is a message
        with self.assertRaises(ItchParserError):
            list(iter_binaryfile(binaryfile(self.msgs) + b"\x00\x00\x00"))

    def test_raw_reader_rejects_the_framed_layout_and_vice_versa(self):
        with self.assertRaises(ItchParserError):
            list(iter_messages(binaryfile(self.msgs)))
        with self.assertRaises(ItchParserError):
            list(iter_binaryfile(self.raw))


class TestErrors(unittest.TestCase):
    def test_truncated_raises(self):
        buf = builders.add_order(1, "B", 100, "AAPL", 301500)
        for cut in range(1, len(buf)):
            with self.assertRaises(ItchParserError):
                list(iter_messages(buf[:cut]))

    def test_every_type_truncated_at_every_byte_raises(self):
        for mtype in spec.LENGTHS:
            buf = encode(mtype, sample_values(mtype))
            for cut in range(1, len(buf)):
                with (
                    self.subTest(mtype=mtype, cut=cut),
                    self.assertRaises(ItchParserError),
                ):
                    list(iter_messages(buf[:cut]))
        self.assertEqual(list(iter_messages(b"")), [])

    def test_truncated_stream_keeps_the_whole_messages(self):
        stream = b"".join(opaque(t) for t in spec.LENGTHS)
        bounds, off = {0}, 0
        for t in spec.LENGTHS:
            off += spec.LENGTHS[t]
            bounds.add(off)
        n_expected = 0
        for cut in range(len(stream) + 1):
            if cut in bounds:
                msgs = list(iter_messages(stream[:cut]))
                self.assertEqual(len(msgs), n_expected)
                n_expected += 1
            else:
                with self.subTest(cut=cut), self.assertRaises(ItchParserError):
                    list(iter_messages(stream[:cut]))

    def test_unknown_type_raises(self):
        bad = b"\x01" + b"\x00" * 30
        with self.assertRaises(ItchParserError):
            list(iter_messages(bad))

    def test_every_letter_is_known_and_every_other_byte_rejected(self):
        for value in range(256):
            buf = bytes([value]) + b"\x00" * 60
            if chr(value) in spec.LENGTHS:
                self.assertEqual(parse_message(buf, 0)["type"], chr(value))
            else:
                with self.subTest(value=value), self.assertRaises(ItchParserError):
                    list(iter_messages(buf))


class TestFuzz(unittest.TestCase):
    """Seeded fuzz: the same cases on every run, so a failure is reproducible."""

    def test_random_bytes_never_crash(self):
        rng = random.Random(20261028)
        for _ in range(500):
            blob = bytes(rng.randrange(256) for _ in range(rng.randrange(5, 80)))
            try:
                list(iter_messages(blob))
            except ItchParserError:
                pass  # the only allowed exception

    def test_valid_prefix_then_garbage(self):
        rng = random.Random(42)
        for _ in range(200):
            head = builders.add_order(1, "B", 10, "AAPL", 301500)
            tail = bytes(rng.randrange(256) for _ in range(rng.randrange(1, 30)))
            try:
                list(iter_messages(head + tail))
            except ItchParserError:
                pass

    def test_random_garbage_never_crash_in_either_framing(self):
        rng = random.Random(777)
        for _ in range(300):
            blob = bytes(rng.randrange(256) for _ in range(rng.randrange(1, 120)))
            for reader in (iter_messages, iter_binaryfile):
                try:
                    list(reader(blob))
                except ItchParserError:
                    pass

    def test_roundtrip_streams_raw_and_framed(self):
        # 1,000 streams of 1-19 random decoded messages; parsed raw, with real
        # length prefixes and with the zero prefixes of the older test file
        rng = random.Random(20261226)
        n_msgs = 0
        for _ in range(1000):
            parts, expected, off = [], [], 0
            for _ in range(rng.randrange(1, 20)):
                buf, exp = random_decoded(rng)
                parts.append(buf)
                expected.append((off, exp))
                off += len(buf)
            msgs = list(iter_messages(b"".join(parts)))
            self.assertEqual([m["_off"] for m in msgs], [o for o, _ in expected])
            for msg, (_, exp) in zip(msgs, expected, strict=True):
                for key, value in exp.items():
                    self.assertEqual(msg[key], value, msg["_off"])
            for zero in (False, True):
                framed = binaryfile(parts, zero=zero)
                self.assertTrue(is_binaryfile(framed))
                self.assertEqual([m["_off"] for m in iter_binaryfile(framed)],
                                 [o + 2 * (i + 1) for i, (o, _) in enumerate(expected)])
            n_msgs += len(parts)
        self.assertGreaterEqual(n_msgs, 9000)  # ~10k messages actually parsed


class TestShadowBook(unittest.TestCase):
    def test_full_order_lifecycle(self):
        bk = ShadowBook()
        stream = (
            builders.add_order(1, "B", 100, "AAPL", 301500)
            + builders.add_order(2, "S", 200, "AAPL", 301700)
            + builders.add_order(3, "S", 150, "AAPL", 301800)
            + builders.order_executed(2, 50, 1)
            + builders.order_cancel(1, 40)
            + builders.order_replace(3, 4, 300, 301900)
            + builders.order_delete(1)
        )
        n = bk.apply_stream(stream)
        self.assertEqual(n, 7)
        bb, ba = bk.bbo("AAPL")
        self.assertIsNone(bb)
        self.assertEqual(ba, (301700, 150))
        self.assertEqual(bk.levels[("AAPL", "S")][301900], 300)
        assert_book_consistent(self, bk)
        self.assertEqual(counters(bk), (0, 0, 0, 0))
        self.assertEqual(bk.crossed(), [])

    def test_trades_do_not_touch_book(self):
        bk = ShadowBook()
        stream = (builders.add_order(1, "B", 100, "AAPL", 301500)
                  + builders.trade_non_cross(999, "B", 100, "AAPL", 301500, 5)
                  + builders.cross_trade(1000, "AAPL", 301550, 6)
                  + builders.broken_trade(5))
        bk.apply_stream(stream)
        self.assertEqual(bk.bbo("AAPL")[0], (301500, 100))
        self.assertEqual(len(bk.orders), 1)

    def test_spread(self):
        bk = ShadowBook()
        bk.apply_stream(
            builders.add_order(1, "B", 10, "TSLA", 250000)
            + builders.add_order(2, "S", 10, "TSLA", 250200)
        )
        self.assertEqual(bk.spread("TSLA"), 200)

    def test_mpid_add_order_feeds_the_book_like_add_order(self):
        bk = ShadowBook()
        bk.apply_stream(builders.add_order(1, "S", 70, "MSFT", 415250, mpid="NSDQ"))
        self.assertEqual(bk.bbo("MSFT"), (None, (415250, 70)))

    def test_aggregation_at_one_price_and_top_of_book(self):
        bk = ShadowBook()
        bk.apply_stream(
            builders.add_order(1, "B", 100, "AAPL", 301500)
            + builders.add_order(2, "B", 50, "AAPL", 301500)
            + builders.add_order(3, "B", 10, "AAPL", 301400)
            + builders.add_order(4, "S", 20, "AAPL", 301700)
            + builders.add_order(5, "B", 5, "TSLA", 250000)
        )
        self.assertEqual(bk.bbo("AAPL"), ((301500, 150), (301700, 20)))
        self.assertEqual(bk.spread("AAPL"), 200)
        self.assertEqual(bk.bbo("TSLA"), ((250000, 5), None))
        self.assertIsNone(bk.spread("TSLA"))
        self.assertEqual(bk.bbo("NVDA"), (None, None))

    def test_partial_then_full_execution(self):
        bk = ShadowBook()
        bk.apply_stream(builders.add_order(1, "B", 100, "AAPL", 301500))
        bk.apply(parse_message(builders.order_executed(1, 40, 1), 0))
        self.assertEqual(bk.orders[1]["shares"], 60)
        self.assertEqual(bk.levels[("AAPL", "B")], {301500: 60})
        bk.apply(parse_message(builders.order_executed(1, 60, 2), 0))
        self.assertNotIn(1, bk.orders)
        self.assertEqual(dense(bk.levels), {})
        self.assertEqual(bk.bbo("AAPL"), (None, None))

    def test_execution_with_price_and_cancel_are_cumulative(self):
        bk = ShadowBook()
        bk.apply_stream(
            builders.add_order(1, "S", 100, "AAPL", 301500)
            + builders.order_cancel(1, 10)
            + builders.order_executed_price(1, 30, 1, "N", 301400)
            + builders.order_executed(1, 20, 2)
        )
        self.assertEqual(bk.orders[1]["shares"], 40)
        self.assertEqual(bk.levels[("AAPL", "S")], {301500: 40})

    def test_cancel_of_the_remaining_shares_removes_the_level(self):
        bk = ShadowBook()
        bk.apply_stream(
            builders.add_order(1, "B", 100, "AAPL", 301500)
            + builders.order_cancel(1, 100)
        )
        self.assertEqual(dense(bk.levels), {})

    def test_zero_share_cancel_and_execution_are_noops(self):
        bk = ShadowBook()
        bk.apply_stream(
            builders.add_order(1, "B", 100, "AAPL", 301500)
            + builders.order_cancel(1, 0)
            + builders.order_executed(1, 0, 1)
        )
        self.assertEqual(bk.orders[1]["shares"], 100)
        self.assertEqual(counters(bk), (0, 0, 0, 0))

    def test_over_execution_is_clamped_to_zero_and_counted(self):
        bk = ShadowBook()
        bk.apply_stream(
            builders.add_order(1, "B", 100, "AAPL", 301500)
            + builders.order_executed(1, 150, 1)
        )
        self.assertEqual(bk.orders, {})
        self.assertEqual(dense(bk.levels), {})
        self.assertEqual(counters(bk), (0, 0, 1, 0))

    def test_replace_moves_the_order_and_keeps_side_and_stock(self):
        bk = ShadowBook()
        bk.apply_stream(
            builders.add_order(1, "S", 100, "AAPL", 301500)
            + builders.order_replace(1, 2, 300, 301900)
        )
        self.assertEqual(
            bk.orders,
            {2: {"side": "S", "shares": 300, "stock": "AAPL", "price": 301900}},
        )
        self.assertEqual(bk.levels, {("AAPL", "S"): {301900: 300}})

    def test_replace_of_an_unknown_order_is_ignored(self):
        # no side/stock to inherit from: nothing is placed, nothing invented
        bk = ShadowBook()
        bk.apply(parse_message(builders.order_replace(1, 2, 300, 301900), 0))
        self.assertEqual(bk.orders, {})
        self.assertEqual(dense(bk.levels), {})
        self.assertEqual(counters(bk), (1, 0, 0, 0))

    def test_replace_with_nothing_to_place_removes_the_old_order(self):
        bk = ShadowBook()
        bk.apply_stream(
            builders.add_order(1, "B", 100, "AAPL", 301500)
            + builders.order_replace(1, 2, 0, 301600)
        )
        self.assertEqual(bk.orders, {})
        self.assertEqual(dense(bk.levels), {})
        self.assertEqual(counters(bk), (0, 0, 0, 1))

    def test_modify_and_delete_of_unknown_orders_are_counted(self):
        bk = ShadowBook()
        bk.apply_stream(
            builders.order_executed(7, 10, 1)
            + builders.order_executed_price(7, 10, 1, "Y", 301500)
            + builders.order_cancel(7, 10)
            + builders.order_delete(7)
            + builders.order_delete(7)
        )
        self.assertEqual(bk.orders, {})
        self.assertEqual(dense(bk.levels), {})
        self.assertEqual(bk.msg_count, 5)
        self.assertEqual(counters(bk), (5, 0, 0, 0))

    def test_duplicate_add_replaces_instead_of_double_counting(self):
        bk = ShadowBook()
        bk.apply_stream(
            builders.add_order(1, "B", 100, "AAPL", 301500)
            + builders.add_order(1, "B", 30, "AAPL", 301500)
        )
        self.assertEqual(bk.orders[1]["shares"], 30)
        self.assertEqual(bk.levels[("AAPL", "B")], {301500: 30})
        self.assertEqual(counters(bk), (0, 1, 0, 0))

    def test_replace_onto_a_live_reference_replaces_it(self):
        bk = ShadowBook()
        bk.apply_stream(
            builders.add_order(1, "B", 100, "AAPL", 301500)
            + builders.add_order(2, "B", 50, "AAPL", 301500)
            + builders.order_replace(1, 2, 10, 301500)
        )
        self.assertEqual(bk.orders, {2: {"side": "B", "shares": 10,
                                         "stock": "AAPL", "price": 301500}})
        self.assertEqual(bk.levels[("AAPL", "B")], {301500: 10})
        self.assertEqual(counters(bk), (0, 1, 0, 0))

    def test_add_with_zero_shares_or_price_is_rejected(self):
        for bad in (builders.add_order(1, "B", 0, "AAPL", 301500),
                    builders.add_order(1, "B", 100, "AAPL", 0)):
            with self.subTest(bad=bad):
                bk = ShadowBook()
                bk.apply(parse_message(bad, 0))
                self.assertEqual(bk.orders, {})
                self.assertEqual(bk.levels, {})
                self.assertEqual(counters(bk), (0, 0, 0, 1))

    def test_crossed_lists_symbols_with_bid_at_or_above_ask(self):
        bk = ShadowBook()
        bk.apply_stream(
            builders.add_order(1, "B", 10, "AAPL", 301500)
            + builders.add_order(2, "S", 10, "AAPL", 301500)  # locked
            + builders.add_order(3, "B", 10, "TSLA", 250000)
            + builders.add_order(4, "S", 10, "TSLA", 249900)  # crossed
            + builders.add_order(5, "B", 10, "MSFT", 415250)
            + builders.add_order(6, "S", 10, "MSFT", 415300)  # fine
        )
        self.assertEqual(bk.crossed(), ["AAPL", "TSLA"])

    def test_strict_mode_raises_on_the_first_fault(self):
        cases = [
            (builders.order_delete(1), "unresolved"),
            (builders.add_order(1, "B", 10, "AAPL", 301500) * 2, "duplicates"),
            (builders.add_order(1, "B", 10, "AAPL", 301500)
             + builders.order_executed(1, 20, 1), "clamped"),
            (builders.add_order(1, "B", 0, "AAPL", 301500), "rejected"),
        ]
        for stream, kind in cases:
            with self.subTest(kind=kind):
                bk = ShadowBook(strict=True)
                with self.assertRaisesRegex(BookError, kind):
                    bk.apply_stream(stream)
                # lenient default: the same stream is counted, not raised
                lenient = ShadowBook()
                lenient.apply_stream(stream)
                self.assertEqual(getattr(lenient, kind), 1)

    def test_apply_stream_reads_the_sample_file_layout(self):
        bk = ShadowBook()
        msgs = [builders.add_order(1, "B", 100, "AAPL", 301500),
                builders.add_order(2, "S", 100, "AAPL", 301600),
                builders.order_delete(1)]
        self.assertEqual(bk.apply_stream(binaryfile(msgs), binaryfile=True), 3)
        self.assertEqual(bk.bbo("AAPL"), (None, (301600, 100)))

    def test_random_order_flow_matches_a_naive_model(self):
        # 500 random order flows, faults included (refs seen and unseen,
        # over-fills, duplicate references, zero shares / price): orders,
        # levels, all four counters, BBO and crossed() must match NaiveBook
        # after every single message
        rng = random.Random(1234)
        for _ in range(500):
            bk, naive, live, next_ref = ShadowBook(), NaiveBook(), set(), 1
            stock = rng.choice(STOCKS[:4])
            for _ in range(rng.randrange(1, 60)):
                roll = rng.random()
                if not live or roll < 0.35:
                    add = builders.add_order if rng.random() < 0.7 else add_mpid
                    shares = rng.choice([0, rng.randrange(1, 5000)])
                    price = rng.choice([0, rng.randrange(1, 10**6)])
                    ref = (rng.choice(sorted(live))
                           if live and rng.random() < 0.05 else next_ref)
                    next_ref += ref == next_ref
                    buf = add(ref, rng.choice("BS"), shares, stock, price)
                else:
                    ref = rng.choice(sorted(live)) if rng.random() < 0.8 else 10**9
                    if roll < 0.55:
                        buf = builders.order_executed(ref, rng.randrange(0, 6000), 1)
                    elif roll < 0.7:
                        buf = builders.order_cancel(ref, rng.randrange(0, 6000))
                    elif roll < 0.85:
                        buf = builders.order_delete(ref)
                    else:
                        buf = builders.order_replace(
                            ref,
                            next_ref,
                            rng.choice([0, rng.randrange(1, 5000)]),
                            rng.choice([0, rng.randrange(1, 10**6)]),
                        )
                        next_ref += 1
                msg = parse_message(buf, 0)
                bk.apply(msg)
                naive.apply(msg)
                live = set(naive.orders)
                self.assertEqual(bk.orders, naive.orders)
                self.assertEqual(dense(bk.levels), naive.levels())
                self.assertEqual(counters(bk), counters(naive))
                self.assertEqual(bk.bbo(stock), naive.bbo(stock))
                self.assertEqual(bk.crossed(), naive.crossed())
                assert_book_consistent(self, bk)


class TestStatsCli(unittest.TestCase):
    def run_stats(self, content: bytes, *extra: str) -> tuple:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "sample.itch")
            with open(path, "wb") as f:
                f.write(content)
            out = StringIO()
            with redirect_stdout(out):
                code = stats_main([path, *extra])
        return code, out.getvalue()

    def test_clean_raw_file(self):
        code, out = self.run_stats(
            builders.system_event("O") + builders.add_order(1, "B", 1, "AAPL", 1)
        )
        self.assertEqual(code, 0)
        self.assertIn("framing: contiguous raw ITCH stream", out)
        self.assertIn("messages: 2", out)
        self.assertNotIn("time span", out)  # zero timestamps are not real times
        self.assertNotIn("book:", out)

    def test_sample_file_layouts(self):
        msgs = [builders.stock_directory("AAPL", ts_ns=NS_10AM),
                builders.add_order(1, "B", 1, "AAPL", 1, ts_ns=NS_10AM + 1)]
        for zero in (False, True):
            with self.subTest(zero=zero):
                code, out = self.run_stats(binaryfile(msgs, zero=zero))
                self.assertEqual(code, 0)
                self.assertIn("framing: BinaryFILE", out)
                self.assertIn("messages: 2", out)
                self.assertIn("time span: 10:00:00 .. 10:00:00", out)

    def test_book_replay(self):
        stream = (builders.add_order(1, "B", 100, "AAPL", 301500)
                  + builders.add_order(2, "S", 100, "AAPL", 301600)
                  + builders.order_executed(1, 150, 1)
                  + builders.order_delete(1)
                  + builders.add_order(3, "B", 0, "AAPL", 301500))
        code, out = self.run_stats(stream, "--book")
        self.assertEqual(code, 0)
        self.assertIn("book: live orders 1   unresolved refs 1   duplicate refs 0   "
                      "clamped 1   rejected 1   crossed 0", out)
        # the over-sized execute is the only print: 150 shares at the resting price
        self.assertIn("trades: prints 1   volume 150   broken 0   "
                      "unmatched broken 0   unpriced 0", out)

    def test_gzip_input_is_read_as_a_stream(self):
        stream = binaryfile([builders.system_event("O"),
                             builders.add_order(1, "B", 1, "AAPL", 1, ts_ns=NS_10AM)])
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "sample.itch.gz")
            with gzip.open(path, "wb") as f:
                f.write(stream)
            out = StringIO()
            with redirect_stdout(out):
                code = stats_main([path, "--book"])
        self.assertEqual(code, 0)
        self.assertIn("gzip, decompressed while parsing", out.getvalue())
        self.assertIn("framing: BinaryFILE", out.getvalue())
        self.assertIn("messages: 2", out.getvalue())
        self.assertIn("book: live orders 1   unresolved refs 0", out.getvalue())
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "raw.itch.gz")
            with gzip.open(path, "wb") as f:
                f.write(b"".join([builders.system_event("O")]))
            out = StringIO()
            with redirect_stdout(out):
                self.assertEqual(stats_main([path]), 0)
            self.assertIn("framing: contiguous raw ITCH stream", out.getvalue())

    def test_unreadable_gzip_exits_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "bad.itch.gz")
            with open(path, "wb") as f:
                f.write(b"\x1f\x8b\x08\x00not really gzip")
            out = StringIO()
            with redirect_stdout(out):
                self.assertEqual(stats_main([path]), 2)
            self.assertIn("[ERROR]", out.getvalue())

    def test_corrupt_file_exits_nonzero(self):
        code, out = self.run_stats(
            builders.system_event("O") + b"\x01" + b"\x00" * 30
        )
        self.assertEqual(code, 1)
        self.assertIn("[STOP] unknown message type", out)

    def test_missing_file_and_empty_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = StringIO()
            with redirect_stdout(out):
                code = stats_main([os.path.join(tmp, "nope.itch")])
            self.assertEqual(code, 2)
            self.assertIn("[ERROR]", out.getvalue())
        code, out = self.run_stats(b"")
        self.assertEqual(code, 0)
        self.assertIn("messages: 0", out)


class TestTrace(unittest.TestCase):
    def setUp(self):
        self.stream = (builders.system_event("O")
                       + builders.add_order(1, "B", 100, "AAPL", 301500,
                                            ts_ns=NS_10AM)
                       + builders.add_order(2, "S", 50, "AAPL", 301700)
                       + builders.order_executed(1, 40, 1)
                       + builders.order_delete(1))

    def test_one_line_per_message_in_spec_order(self):
        lines = list(iter_trace(iter_messages(self.stream)))
        self.assertEqual(lines, [
            "0 S stock_locate=0 tracking=0 ts_ns=0 event=O",
            f"12 A stock_locate=0 tracking=0 ts_ns={NS_10AM} order_ref=1 side=B "
            "shares=100 stock=AAPL price=301500",
            "48 A stock_locate=0 tracking=0 ts_ns=0 order_ref=2 side=S shares=50 "
            "stock=AAPL price=301700",
            "84 E stock_locate=0 tracking=0 ts_ns=0 order_ref=1 exec_shares=40 match=1",
            "115 D stock_locate=0 tracking=0 ts_ns=0 order_ref=1",
        ])
        # the same input traces to the same lines
        self.assertEqual(list(iter_trace(iter_messages(self.stream))), lines)

    def test_framed_offsets_and_cli(self):
        msgs = [self.stream[0:12], self.stream[12:48]]
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "sample.itch")
            with open(path, "wb") as f:
                f.write(binaryfile(msgs))
            out = StringIO()
            with redirect_stdout(out):
                self.assertEqual(trace_main([path]), 0)
            lines = out.getvalue().splitlines()
            self.assertTrue(lines[0].startswith("2 S "))
            self.assertTrue(lines[1].startswith("16 A "))
            self.assertEqual(len(lines), 2)
            out = StringIO()
            with redirect_stdout(out):
                self.assertEqual(trace_main([path, "--book"]), 0)
        lines = out.getvalue().splitlines()
        self.assertEqual(lines[2], "#16 book AAPL bid=301500@100 ask=-")
        self.assertEqual(len(lines), 3)

    def test_book_lines_follow_book_messages_only(self):
        lines = list(iter_trace(iter_messages(self.stream), book=True))
        self.assertEqual(len(lines), 5 + 4)  # S does not touch the book
        self.assertEqual(lines[2], "#12 book AAPL bid=301500@100 ask=-")
        self.assertEqual(lines[4], "#48 book AAPL bid=301500@100 ask=301700@50")
        self.assertEqual(lines[6], "#84 book AAPL bid=301500@60 ask=301700@50")
        self.assertEqual(lines[8], "#115 book AAPL bid=- ask=301700@50")

    def test_unknown_order_has_no_book_line(self):
        lines = list(iter_trace(iter_messages(builders.order_delete(1)), book=True))
        self.assertEqual(lines, ["0 D stock_locate=0 tracking=0 ts_ns=0 order_ref=1"])

    def test_cli_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "bad.itch")
            with open(path, "wb") as f:
                f.write(builders.system_event("O") + b"\x01\x02\x03")
            out = StringIO()
            with redirect_stdout(out):
                self.assertEqual(trace_main([path]), 1)
            self.assertIn("[STOP]", out.getvalue())
            out = StringIO()
            with redirect_stdout(out):
                self.assertEqual(trace_main([os.path.join(tmp, "nope")]), 2)
            self.assertIn("[ERROR]", out.getvalue())
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            with self.assertRaises(SystemExit):  # argparse usage error
                trace_main([])
        self.assertEqual(out.getvalue(), "")

    def test_format_message_keeps_raw_integers(self):
        self.assertEqual(format_message(parse_message(builders.broken_trade(7), 0)),
                         "0 B stock_locate=0 tracking=0 ts_ns=0 match=7")


def load_fetch_script():
    """Import scripts/fetch_sample_head.py as a module (it is not a package)."""
    path = os.path.join(ROOT, "scripts", "fetch_sample_head.py")
    spec_obj = importlib.util.spec_from_file_location("fetch_sample_head", path)
    module = importlib.util.module_from_spec(spec_obj)
    spec_obj.loader.exec_module(module)
    return module


class TestStream(unittest.TestCase):
    """iter_chunks: the same messages whatever way the bytes arrive."""

    def setUp(self):
        self.msgs = [builders.system_event("O"), builders.stock_directory("AAPL"),
                     opaque("I"), builders.add_order(1, "B", 100, "AAPL", 301500),
                     opaque("N"), builders.order_executed(1, 40, 1), opaque("h"),
                     builders.order_delete(1), builders.cross_trade(0, "TSLA", 1, 2)]
        # (bytes, is BinaryFILE): raw, real length prefixes, zero prefixes
        self.layouts = [(b"".join(self.msgs), False),
                        (binaryfile(self.msgs), True),
                        (binaryfile(self.msgs, zero=True), True)]

    def reference(self, data, framed):
        return list(iter_binaryfile(data) if framed else iter_messages(data))

    def test_every_two_way_split(self):
        for data, framed in self.layouts:
            expected = self.reference(data, framed)
            for cut in range(len(data) + 1):
                with self.subTest(framed=framed, cut=cut):
                    self.assertEqual(list(iter_chunks([data[:cut], data[cut:]])),
                                     expected)

    def test_one_byte_at_a_time_with_empty_chunks_mixed_in(self):
        for data, framed in self.layouts:
            expected = self.reference(data, framed)
            singles = [data[i:i + 1] for i in range(len(data))]
            chunks = [b"", b""] + [c for s in singles for c in (s, b"")] + [b""]
            self.assertEqual(list(iter_chunks(chunks)), expected)

    def test_random_chunking_matches_the_buffer_readers(self):
        rng = random.Random(4242)
        for _ in range(300):
            parts = [random_decoded(rng)[0] for _ in range(rng.randrange(1, 15))]
            for data, framed in ((b"".join(parts), False),
                                 (binaryfile(parts), True),
                                 (binaryfile(parts, zero=True), True)):
                expected = self.reference(data, framed)
                chunks, pos = [], 0
                while pos < len(data):
                    step = rng.randrange(1, 40)
                    chunks.append(data[pos:pos + step])
                    pos += step
                self.assertEqual(list(iter_chunks(chunks)), expected)

    def test_framing_is_detected_from_the_first_byte(self):
        for data, framed in self.layouts:
            self.assertEqual(list(iter_chunks([data])), self.reference(data, framed))
        self.assertEqual(list(iter_chunks([])), [])

    def test_truncated_tail_raises(self):
        for data, framed in self.layouts:
            for cut in (1, len(data) - 1):
                with (self.subTest(framed=framed, cut=cut),
                      self.assertRaisesRegex(ItchParserError, "truncated stream")):
                    list(iter_chunks([data[:cut]]))

    def test_end_of_session_marker(self):
        data = binaryfile(self.msgs) + b"\x00\x00"
        self.assertEqual([m["type"] for m in iter_chunks([data])],
                         ["S", "R", "I", "A", "N", "E", "h", "D", "Q"])
        single = [data[i:i + 1] for i in range(len(data))]
        self.assertEqual(len(list(iter_chunks(single))), 9)
        with self.assertRaises(ItchParserError):
            list(iter_chunks([binaryfile(self.msgs) + b"\x00\x00\x00"]))

    def test_bad_records_are_reported_with_stream_offsets(self):
        with self.assertRaisesRegex(ItchParserError, "at offset 12"):
            list(iter_chunks([self.msgs[0] + b"\x01" + b"\x00" * 20]))
        with self.assertRaisesRegex(ItchParserError, "at offset 16"):
            list(iter_chunks([b"\x00", b"\x0c", self.msgs[0],
                              b"\x00\x0c\x02" + b"\x00" * 20]))
        bad = b"\x00\x0d" + self.msgs[0] + b"\x00"  # length 13 for a 12-byte 'S'
        with self.assertRaisesRegex(ItchParserError, "disagrees"):
            list(iter_chunks([bad[:5], bad[5:]]))

    def test_gzip_file_chunks(self):
        data = b"".join(self.msgs)
        with tempfile.TemporaryDirectory() as tmp:
            raw = os.path.join(tmp, "a.itch")
            with open(raw, "wb") as f:
                f.write(data)
            with gzip.open(raw + ".gz", "wb") as f:
                f.write(data)
            self.assertEqual(b"".join(iter_file_chunks(raw)), data)
            self.assertEqual(b"".join(iter_file_chunks(raw + ".gz")), data)
            self.assertEqual(b"".join(iter_file_chunks(raw + ".gz", chunk_size=3)),
                             data)
            self.assertEqual(
                [m["type"] for m in iter_chunks(iter_file_chunks(raw + ".gz", 5))],
                [m["type"] for m in iter_messages(data)])
            with open(os.path.join(tmp, "bad.gz"), "wb") as f:
                f.write(b"\x1f\x8b\x08\x00junk junk junk")
            with self.assertRaises(OSError):
                list(iter_file_chunks(os.path.join(tmp, "bad.gz")))


class TestTradeTape(unittest.TestCase):
    def test_prints_by_the_spec_rules(self):
        r = MarketReplay()
        r.apply_stream(
            builders.add_order(1, "S", 100, "AAPL", 301500)             # resting
            + builders.order_executed(1, 40, 11)                        # E
            + builders.order_executed_price(1, 30, 12, "Y", 301400)     # C, printable
            + builders.order_executed_price(1, 30, 13, "N", 301400)     # C, hidden
            + builders.trade_non_cross(0, "B", 50, "AAPL", 301550, 14)  # P
            + builders.cross_trade(1000, "AAPL", 301600, 15)            # Q bulk
            + builders.cross_trade(0, "AAPL", 301600, 16)               # Q empty
            + builders.broken_trade(14)                                 # undo P
            + builders.broken_trade(99)                                 # no such print
        )
        tape = r.tape
        self.assertEqual(tape.shares, {"AAPL": 40 + 30 + 1000})
        self.assertEqual(tape.turnover,
                         {"AAPL": 40 * 301500 + 30 * 301400 + 1000 * 301600})
        self.assertEqual(tape.prints, {"AAPL": 3})
        self.assertEqual(tape.vwap("AAPL"),
                         (40 * 301500 + 30 * 301400 + 1000 * 301600) // 1070)
        self.assertIsNone(tape.vwap("MSFT"))
        self.assertEqual((tape.broken, tape.unmatched_broken, tape.unpriced),
                         (2, 1, 0))
        assert_book_consistent(self, r.book)

    def test_broken_execution_is_reversed(self):
        r = MarketReplay()
        r.apply_stream(builders.add_order(1, "B", 100, "AAPL", 301500)
                       + builders.order_executed(1, 25, 5))
        self.assertEqual(r.tape.shares, {"AAPL": 25})
        r.apply(parse_message(builders.broken_trade(5), 0))
        self.assertEqual(r.tape.shares, {"AAPL": 0})
        self.assertEqual(r.tape.turnover, {"AAPL": 0})
        self.assertEqual(r.tape.prints, {"AAPL": 0})
        self.assertIsNone(r.tape.vwap("AAPL"))

    def test_execution_of_an_unknown_order_is_unpriced(self):
        r = MarketReplay()
        r.apply_stream(builders.order_executed(7, 10, 1)
                       + builders.order_executed_price(7, 10, 2, "Y", 301500))
        self.assertEqual((r.tape.shares, r.tape.unpriced), ({}, 2))
        self.assertEqual(counters(r.book), (2, 0, 0, 0))

    def test_tape_alone(self):
        tape = TradeTape()
        tape.add("AAPL", 100, 301500, 1)
        tape.add("AAPL", 300, 301700, 2)
        tape.add("TSLA", 10, 250000, 3)
        tape.add(None, 5, 1, 4)
        self.assertEqual(tape.vwap("AAPL"), (301500 * 100 + 301700 * 300) // 400)
        self.assertEqual(tape.vwap("TSLA"), 250000)
        self.assertEqual(tape.unpriced, 1)
        tape.remove(1)
        self.assertEqual(tape.vwap("AAPL"), 301700)
        tape.remove(1)  # already removed: counted, but nothing to undo
        self.assertEqual((tape.broken, tape.unmatched_broken), (2, 1))


class TestFetchHead(unittest.TestCase):
    def test_trim_to_record_cuts_the_partial_tail(self):
        mod = load_fetch_script()
        data = binaryfile([builders.system_event("O"),
                           builders.add_order(1, "B", 1, "AAPL", 1)])
        for tail in (b"", b"\x00", b"\x00\x24", b"\x00\x24A\x00\x00",
                     data[:5], b"\x00\x00"):
            with self.subTest(tail=tail):
                self.assertEqual(mod.trim_to_record(data + tail), (data, 2))
        self.assertEqual(mod.DEFAULT_URL,
                         "https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/"
                         "01302019.NASDAQ_ITCH50.gz")


class TestConventions(unittest.TestCase):
    def test_price_is_kept_as_scaled_integer(self):
        self.assertEqual(spec.PRICE_SCALE, 10_000)
        self.assertEqual(spec.price_display(0x77359400), 200000.0)  # spec max
        self.assertEqual(spec.price_display(0), 0.0)

    def test_timestamp_display_uses_integer_math(self):
        self.assertEqual(spec.timestamp_display(0), "00:00:00")
        self.assertEqual(spec.timestamp_display(NS_10AM), "10:00:00")
        self.assertEqual(spec.timestamp_display(NS_10AM + 1), "10:00:00")
        self.assertEqual(
            spec.timestamp_display(86_399 * 10**9 + 999_999_999), "23:59:59"
        )
        self.assertEqual(spec.timestamp_display(11_202_475_298_710), "03:06:42")

    def test_version_matches_pyproject(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "pyproject.toml"), encoding="utf-8") as f:
            declared = re.search(r'^version\s*=\s*"([^"]+)"', f.read(), re.M)
        self.assertIsNotNone(declared)
        self.assertEqual(itch5.__version__, declared.group(1))


if __name__ == "__main__":
    unittest.main(verbosity=2)
