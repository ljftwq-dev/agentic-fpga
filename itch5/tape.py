"""Trade tape: printed volume and turnover per symbol, by the feed's own rules.

ITCH reports executions in four messages and one of them is a bulk print,
so adding every message's shares double counts. The rules are the spec's
(sections 1.4.1, 1.4.2, 1.5.1 - 1.5.3) and match what data vendors
normalise to:

- P  Trade (Non-Cross)     always a print, at its own price.
- Q  Cross Trade           one bulk print per symbol and cross, at the cross
                           price; zero shares means nothing matched.
- E  Order Executed        a print at the resting order's display price,
                           which the message does not carry: the shadow
                           book supplies it.
- C  Order Executed With Price   a print only when printable == 'Y'; a
                           non-printable one is already inside the later Q.
- B  Broken Trade          takes the execution with that match number out.

Everything stays in raw integers (prices are ITCH Price(4) units, turnover
is price * shares), so the FPGA side reproduces every number exactly.
"""
from .book import ShadowBook
from .parser import iter_binaryfile, iter_messages


class TradeTape:
    """Per-symbol printed volume and turnover; feed it through MarketReplay."""

    def __init__(self) -> None:
        self.shares: dict[str, int] = {}     # printed volume
        self.turnover: dict[str, int] = {}   # sum of price * shares, raw units
        self.prints: dict[str, int] = {}     # number of prints
        self.broken = 0                      # Broken Trade messages applied
        self.unmatched_broken = 0            # Broken Trade naming no recorded print
        self.unpriced = 0                    # E / C for an order the book lacks
        # match number -> (stock, shares, price) of the print it names
        self._by_match: dict[int, tuple[str, int, int]] = {}

    def add(self, stock: str | None, shares: int, price: int | None,
            match: int) -> None:
        """Record one print; a None stock or price could not be established."""
        if stock is None or price is None:
            self.unpriced += 1
            return
        self.shares[stock] = self.shares.get(stock, 0) + shares
        self.turnover[stock] = self.turnover.get(stock, 0) + price * shares
        self.prints[stock] = self.prints.get(stock, 0) + 1
        self._by_match[match] = (stock, shares, price)

    def remove(self, match: int) -> None:
        """Take the print with this match number back out (Broken Trade)."""
        self.broken += 1
        hit = self._by_match.pop(match, None)
        if hit is None:
            self.unmatched_broken += 1
            return
        stock, shares, price = hit
        self.shares[stock] -= shares
        self.turnover[stock] -= price * shares
        self.prints[stock] -= 1

    def vwap(self, stock: str) -> int | None:
        """Volume-weighted average price in raw units (floor), or None."""
        volume = self.shares.get(stock, 0)
        return self.turnover[stock] // volume if volume > 0 else None


class MarketReplay:
    """Shadow book and trade tape fed by one message stream, in the right order.

    E and C need the resting order's price and symbol, so the tape looks the
    order up in the book *before* the book applies the message.
    """

    def __init__(self, strict: bool = False) -> None:
        self.book = ShadowBook(strict)
        self.tape = TradeTape()
        self.msg_count = 0

    def apply(self, msg: dict) -> None:
        t = msg["type"]
        self.msg_count += 1
        if t in ("E", "C"):
            order = self.book.orders.get(msg["order_ref"])
            stock = order["stock"] if order else None
            price = msg["exec_price"] if t == "C" else (
                order["price"] if order else None)
            self.book.apply(msg)
            if t == "E" or msg["printable"] == "Y":
                self.tape.add(stock, msg["exec_shares"], price, msg["match"])
        else:
            self.book.apply(msg)
            if t == "P":
                self.tape.add(msg["stock"], msg["shares"], msg["price"],
                              msg["match"])
            elif t == "Q" and msg["shares"] > 0:
                self.tape.add(msg["stock"], msg["shares"], msg["cross_price"],
                              msg["match"])
            elif t == "B":
                self.tape.remove(msg["match"])

    def apply_stream(self, buf: bytes, binaryfile: bool = False) -> int:
        source = iter_binaryfile(buf) if binaryfile else iter_messages(buf)
        n = 0
        for msg in source:
            self.apply(msg)
            n += 1
        return n
