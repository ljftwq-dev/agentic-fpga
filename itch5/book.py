"""Shadow order book built from ITCH order-flow messages.

The Python golden model for the 0.2.x FPGA order book kernel: consume the
A/F/E/C/X/D/U stream, maintain live orders + aggregated price levels, and
answer top-of-book queries. Deliberately simple (dict-of-dict) — speed is
the FPGA's job, correctness is this model's job.

Fault handling is explicit so the FPGA side can mirror it rule by rule:

- a message naming an order the book does not have (e.g. a stream that
  starts mid-day) is ignored and counted in `unresolved`; the book never
  invents an order whose side or stock is unknown;
- an Add / Replace onto an order reference that is still live replaces the
  stale order (`duplicates`);
- an Execute / Cancel for more shares than the order has left is clamped
  to zero (`clamped`);
- an Add / Replace with zero shares or a zero price is not placed
  (`rejected`).

Every counter should stay 0 on a clean feed; `crossed()` should stay empty.
With `strict=True` the first such message raises BookError instead.
"""
from .parser import iter_binaryfile, iter_messages

BOOK_TYPES = frozenset("AFECXDU")


class BookError(Exception):
    """Raised by ShadowBook(strict=True) on the first message it had to second-guess."""


class ShadowBook:
    def __init__(self, strict: bool = False):
        # order_ref -> {side, shares, stock, price}
        self.orders: dict[int, dict] = {}
        # (stock, side) -> {price -> total_shares}
        self.levels: dict[tuple[str, str], dict[int, int]] = {}
        self.msg_count = 0
        self.strict = strict
        # fault counters, all expected to stay 0 on a clean feed
        self.unresolved = 0
        self.duplicates = 0
        self.clamped = 0
        self.rejected = 0

    # ---- stream in ----
    def apply(self, msg: dict) -> None:
        t = msg["type"]
        self.msg_count += 1
        if t in ("A", "F"):
            if msg["shares"] > 0 and msg["price"] > 0:
                if self._add(msg["order_ref"], msg["side"], msg["shares"],
                             msg["stock"], msg["price"]):
                    self._fault(msg, "duplicates")
            else:
                self._fault(msg, "rejected")
        elif t == "U":
            # side, stock and attribution cannot change on a replace: they
            # are inherited from the original Add Order (spec section 1.4.5)
            o = self.orders.pop(msg["orig_ref"], None)
            if o is None:
                self._fault(msg, "unresolved")
            else:
                self._level(o["stock"], o["side"], o["price"], -o["shares"])
                if msg["new_shares"] > 0 and msg["new_price"] > 0:
                    if self._add(msg["new_ref"], o["side"], msg["new_shares"],
                                 o["stock"], msg["new_price"]):
                        self._fault(msg, "duplicates")
                else:
                    self._fault(msg, "rejected")
        elif t in ("E", "C"):
            self._reduce(msg, msg["order_ref"], msg["exec_shares"])
        elif t == "X":
            self._reduce(msg, msg["order_ref"], msg["cancel_shares"])
        elif t == "D":
            o = self.orders.pop(msg["order_ref"], None)
            if o is None:
                self._fault(msg, "unresolved")
            else:
                self._level(o["stock"], o["side"], o["price"], -o["shares"])
        # S/P/Q/B/H: no effect on the book

    def apply_stream(self, buf: bytes, binaryfile: bool = False) -> int:
        source = iter_binaryfile(buf) if binaryfile else iter_messages(buf)
        n = 0
        for msg in source:
            self.apply(msg)
            n += 1
        return n

    # ---- internals ----
    def _add(self, ref, side, shares, stock, price) -> bool:
        """Place an order; returns True if it replaced a still-live reference."""
        old = self.orders.get(ref)
        if old is not None:
            self._level(old["stock"], old["side"], old["price"], -old["shares"])
        self.orders[ref] = {"side": side, "shares": shares,
                            "stock": stock, "price": price}
        self._level(stock, side, price, shares)
        return old is not None

    def _reduce(self, msg, ref, shares):
        o = self.orders.get(ref)
        if o is None:
            self._fault(msg, "unresolved")
            return
        if shares <= 0:
            return
        if shares > o["shares"]:
            self._fault(msg, "clamped")
        take = min(shares, o["shares"])
        o["shares"] -= take
        self._level(o["stock"], o["side"], o["price"], -take)
        if o["shares"] == 0:
            del self.orders[ref]

    def _level(self, stock, side, price, delta):
        lv = self.levels.setdefault((stock, side), {})
        cur = lv.get(price, 0) + delta
        if cur > 0:
            lv[price] = cur
        else:
            lv.pop(price, None)

    def _fault(self, msg, kind):
        setattr(self, kind, getattr(self, kind) + 1)
        if self.strict:
            raise BookError(f"{kind}: {msg['type']} message at offset {msg['_off']}")

    # ---- queries ----
    def bbo(self, stock: str):
        """Return (best_bid, best_ask) as (price, shares) or None tuples."""
        bid = self.levels.get((stock, "B"), {})
        ask = self.levels.get((stock, "S"), {})
        bb = max(bid.items()) if bid else None
        ba = min(ask.items()) if ask else None
        return bb, ba

    def spread(self, stock: str):
        bb, ba = self.bbo(stock)
        if bb and ba:
            return ba[0] - bb[0]
        return None

    def crossed(self) -> list:
        """Symbols whose best bid is at or above the best ask (sorted).

        Empty on a clean feed: a displayed book never crosses, so a non-empty
        list means a message was applied to the wrong side or price.
        """
        stocks = {stock for stock, _ in self.levels}
        crossed = []
        for stock in sorted(stocks):
            bb, ba = self.bbo(stock)
            if bb and ba and bb[0] >= ba[0]:
                crossed.append(stock)
        return crossed
