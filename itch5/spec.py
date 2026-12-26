"""ITCH 5.0 message spec table (NASDAQ TotalView-ITCH protocol).

Total message lengths (including the 11-byte header) for every message type
in the official specification (NASDAQ TotalView-ITCH 5.0, sections 1.1-1.8:
24 message types). The table is transcribed from the spec; tests/test_itch5.py
re-derives every length from the field offsets, so a typo cannot hide.

Header (11 bytes):
    Message Type      1 byte  printable ASCII
    Stock Locate      2 bytes unsigned big-endian
    Tracking Number   2 bytes unsigned big-endian
    Timestamp         6 bytes unsigned big-endian (ns since midnight)

Price fields: 4-byte unsigned big-endian integer, implied 4 decimals
(divide by PRICE_SCALE = 10_000). Kept as raw ints everywhere; use
price_display() only for presentation (avoids float contamination).
"""

PRICE_SCALE = 10_000
NS_PER_SECOND = 1_000_000_000

# total message length in bytes (header included)
LENGTHS = {
    "S": 12,   # System Event
    "R": 39,   # Stock Directory
    "H": 25,   # Stock Trading Action
    "Y": 20,   # Reg SHO Short Sale Price Test Restricted Indicator
    "L": 26,   # Market Participant Position
    "V": 35,   # MWCB Decline Level
    "W": 12,   # MWCB Status
    "K": 28,   # IPO Quoting Period Update
    "J": 35,   # LULD Auction Collar
    "h": 21,   # Operational Halt
    "A": 36,   # Add Order (No MPID Attribution)
    "F": 40,   # Add Order (MPID Attribution)
    "E": 31,   # Order Executed
    "C": 36,   # Order Executed With Price
    "X": 23,   # Order Cancel
    "D": 19,   # Order Delete
    "U": 35,   # Order Replace
    "P": 44,   # Trade (Non-Cross)
    "Q": 40,   # Cross Trade
    "B": 19,   # Broken Trade
    "I": 50,   # NOII (Net Order Imbalance Indicator)
    "N": 20,   # Retail Price Improvement Indicator
    "O": 48,   # Direct Listing with Capital Raise Price Discovery
}

# message types whose full body layout is decoded by parser.py;
# every other type is skipped as an opaque body of known length
DECODED = frozenset("SRHAFECXDUPQB")


def price_display(raw: int) -> float:
    """Render a raw ITCH price int for humans only (never for math)."""
    return round(raw / PRICE_SCALE, 4)


def timestamp_display(ts_ns: int) -> str:
    """Render a raw ITCH timestamp (ns since midnight) as 'HH:MM:SS'.

    Integer arithmetic only, so the FPGA side can reproduce it bit for bit.
    """
    total_s, _ = divmod(ts_ns, NS_PER_SECOND)
    h, rem = divmod(total_s, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"
