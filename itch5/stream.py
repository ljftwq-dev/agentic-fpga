"""Streaming decoder: ITCH messages from an iterable of byte chunks.

The feed-handler shape of the golden model. `iter_chunks` takes what a
socket, a pipe or a gzip reader hands you, reassembles records that are
split across chunk boundaries, and yields the same dicts as
parser.iter_messages / parser.iter_binaryfile, with absolute stream offsets.
"""
import gzip
import re
import zlib
from collections.abc import Iterable, Iterator

from . import spec
from .parser import ItchParserError, parse_message

CHUNK_SIZE = 1 << 20


def _record_len(buf: bytes, off: int, binaryfile: bool,
                base: int = 0) -> int | None:
    """Size of the record at buf[off:], or None while more bytes are needed.

    Raises ItchParserError as soon as the bytes present prove the record bad
    (`base` is added to the offset in the message).
    """
    n = len(buf) - off
    if not binaryfile:
        if n < 1:
            return None
        mtype, where = chr(buf[off]), off
    elif n < 2 or (buf[off] == 0 and buf[off + 1] == 0 and n < 3):
        return None  # length prefix, or the type byte behind a zero prefix, missing
    elif buf[off] or buf[off + 1]:
        return 2 + int.from_bytes(buf[off:off + 2], "big")
    else:
        mtype, where = chr(buf[off + 2]), off + 2  # zero prefix: ask the message
    if mtype not in spec.LENGTHS:
        raise ItchParserError(
            f"unknown message type {mtype!r} (0x{buf[where]:02x}) "
            f"at offset {base + where}")
    return 2 + spec.LENGTHS[mtype] if binaryfile else spec.LENGTHS[mtype]


def iter_chunks(chunks: Iterable[bytes],
                binaryfile: bool | None = None) -> Iterator[dict]:
    """Yield messages from successive byte chunks.

    The framing (raw stream or BinaryFILE) is detected from the first byte
    unless `binaryfile` is given. Bytes left over at the end of the stream
    raise ItchParserError, except a BinaryFILE end-of-session marker (a
    lone zero length).
    """
    buf, off, base = b"", 0, 0  # next record at buf[off]; base = offset of buf[0]
    for chunk in chunks:
        if not chunk:
            continue
        if binaryfile is None:
            binaryfile = chunk[0] == 0
        buf = buf[off:] + chunk if off else buf + chunk
        base += off
        off = 0
        while off < len(buf):
            size = _record_len(buf, off, binaryfile, base)
            if size is None or len(buf) - off < size:
                break
            msg_off = off + 2 if binaryfile else off
            try:
                msg = parse_message(buf, msg_off)
            except ItchParserError as e:  # report the offset in the stream
                raise ItchParserError(
                    re.sub(r"offset \d+", f"offset {base + msg_off}", str(e))
                ) from None
            length = int.from_bytes(buf[off:off + 2], "big")
            if binaryfile and length not in (0, msg["_len"]):
                raise ItchParserError(
                    f"BinaryFILE length at offset {base + off} disagrees with "
                    f"the {msg['type']!r} message length {msg['_len']}")
            msg["_off"] = base + msg_off
            yield msg
            off += size
    tail = buf[off:]
    if tail and not (binaryfile and tail == b"\x00\x00"):
        raise ItchParserError(
            f"truncated stream: {len(tail)} trailing byte(s) at offset {base + off}")


def iter_file_chunks(path: str, chunk_size: int = CHUNK_SIZE) -> Iterator[bytes]:
    """Yield a file's bytes in chunks; `.gz` files are decompressed on the fly.

    A damaged gzip stream surfaces as OSError, like an unreadable file.
    """
    opener = gzip.open if path.endswith(".gz") else open
    try:
        with opener(path, "rb") as f:
            while True:
                chunk = f.read(chunk_size)
                if not chunk:
                    return
                yield chunk
    except (EOFError, zlib.error) as e:
        raise OSError(f"{path}: damaged gzip stream ({e})") from e
