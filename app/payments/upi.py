from __future__ import annotations

import re
import struct
import zlib
from decimal import Decimal
from urllib.parse import quote

_UPI_ID_RE = re.compile(r"^[a-zA-Z0-9.\-_]{2,64}@[a-zA-Z][a-zA-Z0-9.\-]{1,32}$")


def is_valid_upi_id(upi_id: str) -> bool:
    return bool(_UPI_ID_RE.match((upi_id or "").strip()))


def build_upi_uri(
    upi_id: str,
    payee_name: str,
    amount: Decimal | float | str | None = None,
    currency: str = "INR",
    note: str = "Blip split",
) -> str:
    """Build a standard NPCI UPI payment deep link (works with GPay, PhonePe, Paytm, BHIM)."""
    params = [
        f"pa={quote(upi_id.strip(), safe='@._-')}",
        f"pn={quote((payee_name or 'Member').strip()[:40])}",
        f"cu={quote((currency or 'INR').upper())}",
    ]
    if amount is not None:
        amt = Decimal(str(amount)).quantize(Decimal("0.01"))
        if amt > 0:
            params.append(f"am={amt}")
    if note:
        params.append(f"tn={quote(note.strip()[:40])}")
    return f"upi://pay?{'&'.join(params)}"


# ---------------------------------------------------------------------------
# Compact pure-Python QR code encoder (Byte mode, ECC Level L, Versions 1..10)
# Zero third-party deps — renders razor-sharp SVG and PNG bytes offline.
# ---------------------------------------------------------------------------

# (total_data_codewords, ec_codewords_per_block, num_blocks_g1, data_g1, num_blocks_g2, data_g2)
_QR_SPEC_L: dict[int, tuple[int, int, int, int, int, int]] = {
    1: (19, 7, 1, 19, 0, 0),
    2: (34, 10, 1, 34, 0, 0),
    3: (55, 15, 1, 55, 0, 0),
    4: (80, 20, 1, 80, 0, 0),
    5: (108, 26, 1, 108, 0, 0),
    6: (136, 18, 2, 68, 0, 0),
    7: (156, 20, 2, 78, 0, 0),
    8: (194, 24, 2, 97, 0, 0),
    9: (232, 30, 2, 116, 0, 0),
    10: (274, 18, 2, 68, 2, 69),
}

_ALIGN_POS: dict[int, list[int]] = {
    1: [],
    2: [6, 18],
    3: [6, 22],
    4: [6, 26],
    5: [6, 30],
    6: [6, 34],
    7: [6, 22, 38],
    8: [6, 24, 42],
    9: [6, 26, 46],
    10: [6, 28, 50],
}

# Precomputed GF(256) exp/log tables with primitive polynomial 0x11d
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_gen_poly(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        next_poly = [0] * (len(poly) + 1)
        root = _GF_EXP[i]
        for j, coeff in enumerate(poly):
            next_poly[j] ^= coeff
            next_poly[j + 1] ^= _gf_mul(coeff, root)
        poly = next_poly
    return poly


def _rs_remainder(data: list[int], ec_len: int) -> list[int]:
    gen = _rs_gen_poly(ec_len)
    res = list(data) + [0] * ec_len
    for i in range(len(data)):
        factor = res[i]
        if factor != 0:
            for j in range(1, len(gen)):
                res[i + j] ^= _gf_mul(gen[j], factor)
    return res[len(data):]


def _choose_version(byte_len: int) -> int:
    for v in range(1, 11):
        cap = _QR_SPEC_L[v][0]
        count_bits = 8 if v <= 9 else 16
        needed_bits = 4 + count_bits + byte_len * 8
        if needed_bits <= cap * 8:
            return v
    raise ValueError("Payload too long for compact QR encoder")


def _encode_data_codewords(payload: bytes, version: int) -> list[int]:
    total_cw, ec_per_blk, g1_cnt, g1_len, g2_cnt, g2_len = _QR_SPEC_L[version]
    count_bits = 8 if version <= 9 else 16

    bits: list[int] = []
    # Mode 0100 (byte)
    for b in (0, 1, 0, 0):
        bits.append(b)
    for i in range(count_bits - 1, -1, -1):
        bits.append((len(payload) >> i) & 1)
    for byte in payload:
        for i in range(7, -1, -1):
            bits.append((byte >> i) & 1)

    max_bits = total_cw * 8
    for _ in range(min(4, max_bits - len(bits))):
        bits.append(0)
    while len(bits) % 8 != 0:
        bits.append(0)

    cws = [
        int("".join(str(b) for b in bits[i : i + 8]), 2)
        for i in range(0, len(bits), 8)
    ]
    pad_bytes = (0xEC, 0x11)
    p_idx = 0
    while len(cws) < total_cw:
        cws.append(pad_bytes[p_idx % 2])
        p_idx += 1

    # Split into blocks and compute ECC
    blocks: list[list[int]] = []
    ec_blocks: list[list[int]] = []
    pos = 0
    for _ in range(g1_cnt):
        blk = cws[pos : pos + g1_len]
        pos += g1_len
        blocks.append(blk)
        ec_blocks.append(_rs_remainder(blk, ec_per_blk))
    for _ in range(g2_cnt):
        blk = cws[pos : pos + g2_len]
        pos += g2_len
        blocks.append(blk)
        ec_blocks.append(_rs_remainder(blk, ec_per_blk))

    # Interleave data then ECC
    interleaved: list[int] = []
    max_data = max(len(b) for b in blocks)
    for i in range(max_data):
        for blk in blocks:
            if i < len(blk):
                interleaved.append(blk[i])
    for i in range(ec_per_blk):
        for ec in ec_blocks:
            interleaved.append(ec[i])
    return interleaved


def _place_finder(matrix: list[list[int | None]], r0: int, c0: int) -> None:
    size = len(matrix)
    for r in range(-1, 8):
        for c in range(-1, 8):
            rr, cc = r0 + r, c0 + c
            if 0 <= rr < size and 0 <= cc < size:
                if r in (0, 6) and 0 <= c <= 6:
                    matrix[rr][cc] = 1
                elif c in (0, 6) and 0 <= r <= 6:
                    matrix[rr][cc] = 1
                elif 2 <= r <= 4 and 2 <= c <= 4:
                    matrix[rr][cc] = 1
                else:
                    matrix[rr][cc] = 0


def _place_alignment(matrix: list[list[int | None]], cr: int, cc: int) -> None:
    for r in range(-2, 3):
        for c in range(-2, 3):
            rr, cc2 = cr + r, cc + c
            val = 1 if max(abs(r), abs(c)) in (0, 2) else 0
            matrix[rr][cc2] = val


def _bch_format(data5: int) -> int:
    # Generator 10100110111 (0x537), masked with 101010000010010 (0x5412)
    val = data5 << 10
    for i in range(4, -1, -1):
        if val & (1 << (i + 10)):
            val ^= 0x537 << i
    return ((data5 << 10) | val) ^ 0x5412


def _bch_version(ver: int) -> int:
    val = ver << 12
    for i in range(5, -1, -1):
        if val & (1 << (i + 12)):
            val ^= 0x1F25 << i
    return (ver << 12) | val


def encode_qr_matrix(text: str) -> list[list[bool]]:
    """Encode UTF-8 text into a QR boolean matrix (True = dark module)."""
    payload = text.encode("utf-8")
    version = _choose_version(len(payload))
    size = version * 4 + 17
    matrix: list[list[int | None]] = [[None] * size for _ in range(size)]
    is_func = [[False] * size for _ in range(size)]

    def mark_func() -> None:
        for rr in range(size):
            for cc in range(size):
                if matrix[rr][cc] is not None:
                    is_func[rr][cc] = True

    _place_finder(matrix, 0, 0)
    _place_finder(matrix, 0, size - 7)
    _place_finder(matrix, size - 7, 0)

    # Alignment patterns
    pos_list = _ALIGN_POS[version]
    for ar in pos_list:
        for ac in pos_list:
            if (ar < 9 and ac < 9) or (ar < 9 and ac > size - 10) or (ar > size - 10 and ac < 9):
                continue
            _place_alignment(matrix, ar, ac)

    # Timing patterns
    for i in range(8, size - 8):
        bit = 1 if i % 2 == 0 else 0
        if matrix[6][i] is None:
            matrix[6][i] = bit
        if matrix[i][6] is None:
            matrix[i][6] = bit

    # Dark module
    matrix[4 * version + 9][8] = 1

    # Reserve format info cells
    for i in range(9):
        if matrix[8][i] is None:
            matrix[8][i] = 0
        if matrix[i][8] is None:
            matrix[i][8] = 0
    for i in range(8):
        if matrix[8][size - 1 - i] is None:
            matrix[8][size - 1 - i] = 0
        if matrix[size - 1 - i][8] is None:
            matrix[size - 1 - i][8] = 0

    # Version info for v >= 7
    if version >= 7:
        v_bits = _bch_version(version)
        for i in range(18):
            bit = (v_bits >> i) & 1
            r = i // 3
            c = size - 11 + (i % 3)
            matrix[r][c] = bit
            matrix[c][r] = bit

    mark_func()

    # Place data bits with zig-zag scan
    cws = _encode_data_codewords(payload, version)
    stream: list[int] = []
    for cw in cws:
        for i in range(7, -1, -1):
            stream.append((cw >> i) & 1)

    bit_idx = 0
    col = size - 1
    up = True
    while col > 0:
        if col == 6:
            col -= 1
        row_range = range(size - 1, -1, -1) if up else range(size)
        for r in row_range:
            for dc in (0, -1):
                c = col + dc
                if not is_func[r][c]:
                    b = stream[bit_idx] if bit_idx < len(stream) else 0
                    bit_idx += 1
                    # Mask 0: (r + c) % 2 == 0
                    if (r + c) % 2 == 0:
                        b ^= 1
                    matrix[r][c] = b
        col -= 2
        up = not up

    # Write format info: ECC L = 01, Mask 0 = 000 -> data5 = 0b01000
    fmt = _bch_format(0b01000)
    fmt_bits = [(fmt >> i) & 1 for i in range(15)]
    coords_a = [
        (8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
        (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8),
    ]
    coords_b = [
        (size - 1, 8), (size - 2, 8), (size - 3, 8), (size - 4, 8),
        (size - 5, 8), (size - 6, 8), (size - 7, 8),
        (8, size - 8), (8, size - 7), (8, size - 6), (8, size - 5),
        (8, size - 4), (8, size - 3), (8, size - 2), (8, size - 1),
    ]
    for i, bit in enumerate(fmt_bits):
        r, c = coords_a[14 - i]
        matrix[r][c] = bit
        r2, c2 = coords_b[14 - i]
        matrix[r2][c2] = bit

    return [[bool(cell) for cell in row] for row in matrix]


def render_qr_svg(text: str, scale: int = 6, border: int = 4) -> str:
    """Render a QR code as crisp inline SVG markup."""
    mat = encode_qr_matrix(text)
    n = len(mat)
    total = (n + border * 2) * scale
    rects = [
        f'<rect width="{total}" height="{total}" fill="#FFFFFF"/>'
    ]
    for r, row in enumerate(mat):
        for c, dark in enumerate(row):
            if dark:
                x = (c + border) * scale
                y = (r + border) * scale
                rects.append(f'<rect x="{x}" y="{y}" width="{scale}" height="{scale}" fill="#13162B"/>')
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}" '
        f'width="{total}" height="{total}" shape-rendering="crispEdges">'
        + "".join(rects)
        + "</svg>"
    )


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def render_qr_png(text: str, scale: int = 8, border: int = 4) -> bytes:
    """Render a QR code directly to grayscale PNG bytes using Python stdlib only."""
    mat = encode_qr_matrix(text)
    n = len(mat)
    dim = (n + border * 2) * scale
    raw_rows = bytearray()
    white_row = b"\xff" * dim
    for _ in range(border * scale):
        raw_rows.append(0)
        raw_rows.extend(white_row)
    for row in mat:
        line = bytearray(b"\xff" * (border * scale))
        for dark in row:
            line.extend((b"\x13" if dark else b"\xff") * scale)
        line.extend(b"\xff" * (border * scale))
        for _ in range(scale):
            raw_rows.append(0)
            raw_rows.extend(line)
    for _ in range(border * scale):
        raw_rows.append(0)
        raw_rows.extend(white_row)

    ihdr = struct.pack(">IIBBBBB", dim, dim, 8, 0, 0, 0, 0)
    idat = zlib.compress(bytes(raw_rows), level=6)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )
