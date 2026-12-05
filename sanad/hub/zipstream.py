"""A .zip made while it downloads (2026-11-26): "Download folder" on the shared-folder page.

Files are STORED (photos and videos don't shrink anyway), so the archive's exact size is known before the first
byte: the response has a Content-Length and the browser shows progress and time left. Nothing is written to disk,
and the first bytes go out at once (the old way built the whole .zip first). Each file's CRC is only known after
its data, so every entry has a data descriptor (flag bit 3); names are UTF-8 (bit 11, Arabic names stay right).
ZIP64 fields are added only where a size or an offset needs them (files of 4 GB+, archives past 4 GB), so small
archives stay plain zip for old unzip tools. Windows Explorer, macOS, 7-Zip and Python's zipfile read both.

entries: [(arcname, size, mtime, read)] where read() yields the file's bytes. A file that turns out shorter or
longer than its size (changed meanwhile) is padded with zeros / cut, so the archive keeps the size it promised.
"""
import logging
import struct
import time
import zlib

log = logging.getLogger("drive")

LIMIT = 0xFFFFFFFF


def _dos(mtime):
    t = time.localtime(max(mtime, 315532800))          # zip can't go before 1980
    return (t.tm_hour << 11) | (t.tm_min << 5) | (t.tm_sec // 2), ((t.tm_year - 1980) << 9) | (t.tm_mon << 5) | t.tm_mday


def _local(name, size, mtime, big):
    tm, dt = _dos(mtime)
    extra = struct.pack("<HHQQ", 1, 16, 0, 0) if big else b""
    return struct.pack("<IHHHHHIIIHH", 0x04034B50, 45 if big else 20, 0x0808, 0, tm, dt, 0,
                       LIMIT if big else 0, LIMIT if big else 0, len(name), len(extra)) + name + extra


def _desc(crc, size, big):
    return struct.pack("<IIQQ", 0x08074B50, crc, size, size) if big else struct.pack("<IIII", 0x08074B50, crc, size, size)


def _central(name, size, mtime, crc, offset):
    tm, dt = _dos(mtime)
    z = b""
    if size >= LIMIT:
        z += struct.pack("<QQ", size, size)
    if offset >= LIMIT:
        z += struct.pack("<Q", offset)
    extra = struct.pack("<HH", 1, len(z)) + z if z else b""
    big = bool(z)
    return struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50, 45 if big else 20, 45 if big else 20, 0x0808, 0, tm, dt, crc,
                       min(size, LIMIT), min(size, LIMIT), len(name), len(extra), 0, 0, 0, 0,
                       min(offset, LIMIT)) + name + extra


def _end(count, cd_size, cd_offset):
    big = count >= 0xFFFF or cd_size >= LIMIT or cd_offset >= LIMIT
    out = b""
    if big:
        z64 = cd_offset + cd_size
        out += struct.pack("<IQHHIIQQQQ", 0x06064B50, 44, 45, 45, 0, 0, count, count, cd_size, cd_offset)
        out += struct.pack("<IIQI", 0x07064B50, 0, z64, 1)
    return out + struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, min(count, 0xFFFF), min(count, 0xFFFF),
                             min(cd_size, LIMIT), min(cd_offset, LIMIT), 0)


def _layout(entries):
    """[(name bytes, size, mtime, read, offset, big)], central directory offset."""
    out, off = [], 0
    for arc, size, mtime, read in entries:
        name = arc.encode("utf-8")
        big = size >= LIMIT
        out.append((name, size, mtime, read, off, big))
        off += len(_local(name, size, mtime, big)) + size + len(_desc(0, size, big))
    return out, off


def total(entries) -> int:
    """Exact size of the archive these entries make."""
    lay, cd_offset = _layout(entries)
    cd_size = sum(len(_central(n, s, m, 0, o)) for n, s, m, _, o, _ in lay)
    return cd_offset + cd_size + len(_end(len(lay), cd_size, cd_offset))


def stream(entries):
    """Yield the archive's bytes."""
    lay, cd_offset = _layout(entries)
    crcs = []
    for name, size, mtime, read, off, big in lay:
        yield _local(name, size, mtime, big)
        crc, sent = 0, 0
        try:
            for chunk in read():
                if sent + len(chunk) > size:
                    chunk = chunk[:size - sent]
                if chunk:
                    crc = zlib.crc32(chunk, crc)
                    sent += len(chunk)
                    yield chunk
                if sent >= size:
                    break
        except (OSError, KeyError) as e:
            log.warning("zip: %s broke off at %d of %d: %r", name.decode("utf-8", "replace"), sent, size, e)
        if sent < size:                                   # changed or unreadable: keep the promised size
            log.warning("zip: %s is shorter than listed, padded", name.decode("utf-8", "replace"))
            pad = b"\0" * min(1 << 20, size - sent)
            while sent < size:
                piece = pad[:size - sent]
                crc = zlib.crc32(piece, crc)
                sent += len(piece)
                yield piece
        crcs.append(crc)
        yield _desc(crc, size, big)
    cd = b"".join(_central(n, s, m, c, o) for (n, s, m, _, o, _), c in zip(lay, crcs))
    yield cd
    yield _end(len(lay), len(cd), cd_offset)
