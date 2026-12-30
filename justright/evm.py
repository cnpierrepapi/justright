"""Reading EVM chains with nothing but the standard library: keccak, ABI words, batched calls."""
import functools, json

_RC = []
_r = 1
for _ in range(24):
    c = 0
    for j in range(7):
        if _r & 1:
            c |= 1 << ((1 << j) - 1)
        _r = (_r << 1) ^ (0x171 if _r & 0x80 else 0)
    _RC.append(c)
_ROT = [[0, 36, 3, 41, 18], [1, 44, 10, 45, 2], [62, 6, 43, 15, 61], [28, 55, 25, 21, 56], [27, 20, 39, 8, 14]]
_M = (1 << 64) - 1


def _rol(v, n):
    return ((v << n) | (v >> (64 - n))) & _M if n else v


def keccak256(data: bytes) -> bytes:
    a = [[0] * 5 for _ in range(5)]
    p = bytearray(data) + b"\x01"
    p += b"\x00" * (-len(p) % 136)
    p[-1] |= 0x80
    for off in range(0, len(p), 136):
        for i in range(17):
            a[i % 5][i // 5] ^= int.from_bytes(p[off + 8 * i:off + 8 * i + 8], "little")
        for rc in _RC:
            c = [a[x][0] ^ a[x][1] ^ a[x][2] ^ a[x][3] ^ a[x][4] for x in range(5)]
            d = [c[(x - 1) % 5] ^ _rol(c[(x + 1) % 5], 1) for x in range(5)]
            a = [[a[x][y] ^ d[x] for y in range(5)] for x in range(5)]
            b = [[0] * 5 for _ in range(5)]
            for x in range(5):
                for y in range(5):
                    b[y][(2 * x + 3 * y) % 5] = _rol(a[x][y], _ROT[x][y])
            a = [[b[x][y] ^ (~b[(x + 1) % 5][y] & b[(x + 2) % 5][y] & _M) for y in range(5)] for x in range(5)]
            a[0][0] ^= rc
    return b"".join(a[i % 5][i // 5].to_bytes(8, "little") for i in range(4))


@functools.lru_cache(512)
def sel(sig):
    return keccak256(sig.encode())[:4].hex()


def word(v):
    if isinstance(v, str):
        v = int(v, 16)
    return (v % (1 << 256)).to_bytes(32, "big").hex()


def words(hexs):
    h = hexs[2:] if hexs.startswith("0x") else hexs
    return [int(h[i:i + 64], 16) for i in range(0, len(h) - len(h) % 64, 64)]


def signed(v, bits=256):
    v &= (1 << bits) - 1
    return v - (1 << bits) if v >> (bits - 1) else v


def addr(w):
    return "0x" + (w % (1 << 160)).to_bytes(20, "big").hex()


MULTICALL3 = "0xcA11bde05977b3631167028862bE2a173976CA11"
_AGG3 = sel("aggregate3((address,bool,bytes)[])")


def encode_multicall(calls):
    """calls: [(address, hexdata without 0x)] -> calldata for Multicall3.aggregate3 with failures allowed."""
    tails, off, heads = [], 32 * len(calls), []
    for to, data in calls:
        heads.append(word(off))
        n = len(data) // 2
        body = word(to) + word(1) + word(96) + word(n) + data + "00" * (-n % 32)
        tails.append(body)
        off += len(body) // 2
    return "0x" + _AGG3 + word(32) + word(len(calls)) + "".join(heads) + "".join(tails)


def decode_multicall(res, n):
    """-> list of hex strings (no 0x) or None where the call failed. Raises ValueError on a malformed answer."""
    b = bytes.fromhex(res[2:])
    u = lambda p: int.from_bytes(b[p:p + 32], "big")
    if len(b) < 64 or u(32) != n:
        raise ValueError("multicall answer has the wrong shape")
    out = []
    for i in range(n):
        p = 64 + u(64 + 32 * i)
        ok, q = u(p), p + u(p + 32)
        ln = u(q)
        if q + 32 + ln > len(b):
            raise ValueError("multicall answer is cut short")
        out.append(b[q + 32:q + 32 + ln].hex() if ok and ln else None)
    return out
