"""Memory card encryption (phonestore): sizes, pieces, wrong piece / damaged data refused. No phone needed."""
import os

import pytest

from drive import phonestore as ps


@pytest.fixture(autouse=True)
def temp_key(tmp_path, monkeypatch):
    monkeypatch.setattr(ps, "KEY_FILE", tmp_path / "k.key")
    monkeypatch.setattr(ps, "_aead", None)


@pytest.mark.parametrize("n", [0, 1, ps.PIECE - 1, ps.PIECE, ps.PIECE + 1, 5 * ps.PIECE + 77, 4 * 1024 ** 3 + 3])
def test_sizes_round_trip(n):
    assert ps.plain_size(ps.enc_size(n)) == n


def test_pieces_seal_and_open():
    data = os.urandom(ps.PIECE)
    blob = ps.seal(data, 7)
    assert len(blob) == ps.BLK and data not in blob
    assert ps.unseal(blob, 7) == data
    with pytest.raises(ps.PhoneError):
        ps.unseal(blob, 8)                                   # a piece moved to another place
    bad = bytearray(blob); bad[40] ^= 1
    with pytest.raises(ps.PhoneError):
        ps.unseal(bytes(bad), 7)                             # damaged on the card
    assert len(ps.KEY_FILE.read_bytes()) == 32


# ---- reads (2026-11-26): the fast reader / adb exec-out are faked by a reader over bytes in memory
def fake_reader(monkeypatch, stored, cut=None):
    """ps._reader yields `stored` from an offset in odd-sized chunks; `cut` = break off once after that many bytes."""
    state = {"cut": cut}

    def reader(path, offset):
        sent = 0
        for i in range(offset, len(stored), 70001):
            chunk = stored[i:i + 70001]
            if state["cut"] is not None and sent + len(chunk) > state["cut"]:
                yield chunk[:state["cut"] - sent]
                state["cut"] = None
                raise ConnectionResetError("adb hiccup")
            sent += len(chunk)
            yield chunk
    monkeypatch.setattr(ps, "_reader", reader)


@pytest.mark.parametrize("cut", [None, 1, 300000])
def test_plain_ranges(monkeypatch, cut):
    data = os.urandom(5 * ps.PIECE + 1234)
    for start, n in [(0, len(data)), (1, 10), (ps.BLOCK - 1, 2), (200000, 99999), (len(data) - 3, 50)]:
        fake_reader(monkeypatch, data, cut)
        assert b"".join(ps._bytes("/storage/x/Sanad/a", start, n)) == data[start:start + n]


@pytest.mark.parametrize("cut", [None, 5000, ps.BLK + 3])
def test_encrypted_ranges(monkeypatch, cut):
    data = os.urandom(4 * ps.PIECE + 999)
    stored = b"".join(ps.seal(data[i:i + ps.PIECE], n) for n, i in enumerate(range(0, len(data), ps.PIECE)))
    for start, n in [(0, len(data)), (5, 7), (ps.PIECE - 2, 4), (3 * ps.PIECE + 10, 5000), (len(data) - 1, 10)]:
        fake_reader(monkeypatch, stored, cut)
        assert b"".join(ps._stream_enc("/storage/x/Sanad/a.senc", start, n)) == data[start:start + n]


def test_fast_reader_falls_back(monkeypatch):
    """No reader on the phone (setup fails) -> adb exec-out dd is used."""
    monkeypatch.setattr(ps, "_fast_setup", lambda restart=False: None)
    monkeypatch.setattr(ps, "_dd_read", lambda path, offset: iter([b"abcdef"[offset:]]))
    assert b"".join(ps._bytes("/storage/x/Sanad/a", 2, 3)) == b"cde"
