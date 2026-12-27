"""itch5 — NASDAQ TotalView-ITCH 5.0 golden reference model.

parser  : binary -> message dicts (offset-annotated for FPGA diffing);
          raw streams and NASDAQ sample files (BinaryFILE)
builders: semantic fields -> exact-length binary (test inverse of parser)
book    : shadow order book from the A/F/E/C/X/D/U stream, explicit faults
tape    : printed volume / turnover per symbol (cross prints not double counted)
stream  : the same decoder over an iterable of byte chunks (sockets, gzip)
stats   : CLI histogram for real ITCH sample files (+ --book replay)
trace   : one canonical line per message, the file you diff the FPGA against
spec    : message length table + price / timestamp conventions
"""
__version__ = "0.0.1"
