"""Decode the default, uncompressed VCDIFF format used by the bundled xdelta."""

import mmap
import zlib


VCD_SOURCE = 0x01
VCD_ADLER32 = 0x04
MAX_WINDOW = 32 * 1024 * 1024
RUN, ADD, COPY = range(3)


def default_code_table():
    """The 256 instruction codes specified in section 5.6 of RFC 3284."""
    table = [((RUN, 0, 0),)]
    table.extend(((ADD, size, 0),) for size in range(18))
    for mode in range(9):
        table.extend(((COPY, size, mode),) for size in (0, *range(4, 19)))
    for mode in range(9):
        for add_size in range(1, 5):
            for copy_size in range(4, 7 if mode < 6 else 5):
                table.append(((ADD, add_size, 0), (COPY, copy_size, mode)))
    table.extend(((COPY, 4, mode), (ADD, 1, 0)) for mode in range(9))
    return tuple(table)


CODE_TABLE = default_code_table()


class Reader:
    def __init__(self, data):
        self.data = memoryview(data)
        self.position = 0

    def __bool__(self):
        return self.position < len(self.data)

    def take(self, length):
        end = self.position + length
        if end > len(self.data):
            raise ValueError("VCDIFF stream ended early")
        data = self.data[self.position : end]
        self.position = end
        return data

    def byte(self):
        return self.take(1)[0]

    def integer(self):
        result = 0
        for _ in range(5):
            value = self.byte()
            result = (result << 7) | (value & 0x7F)
            if value < 0x80:
                return result
        raise ValueError("Invalid VCDIFF integer")


class AddressCache:
    def __init__(self):
        self.near = [0] * 4
        self.same = [0] * 768
        self.next_near = 0

    def read(self, mode, addresses, here):
        if mode < 6:
            encoded = addresses.integer()
            if mode == 0:
                address = encoded
            elif mode == 1:
                address = here - encoded
            else:
                address = self.near[mode - 2] + encoded
        else:
            address = self.same[(mode - 6) * 256 + addresses.byte()]
        if not 0 <= address < here:
            raise ValueError("VCDIFF copy address is out of range")
        self.near[self.next_near] = address
        self.next_near = (self.next_near + 1) % len(self.near)
        self.same[address % len(self.same)] = address
        return address


def copy_bytes(source, output, start, length):
    if start < len(source):
        source_length = min(length, len(source) - start)
        output.extend(source[start : start + source_length])
        length -= source_length
        start += source_length
    if length:
        start -= len(source)
        pattern = output[start : start + length]
        copies, remainder = divmod(length, len(pattern))
        output.extend(pattern * copies + pattern[:remainder])


def decode_window(window, source, flags):
    target_length = window.integer()
    if target_length > MAX_WINDOW or window.byte() != 0:
        raise ValueError("Unsupported VCDIFF window size or compression")
    data_length, instruction_length, address_length = (
        window.integer() for _ in range(3)
    )
    # xdelta3 adds a four-byte checksum before the three data sections.
    checksum = int.from_bytes(window.take(4), "big") if flags & VCD_ADLER32 else None
    data = Reader(window.take(data_length))
    instructions = Reader(window.take(instruction_length))
    addresses = Reader(window.take(address_length))
    if window:
        raise ValueError("VCDIFF window length does not match its sections")
    output = bytearray()
    cache = AddressCache()
    while instructions:
        for operation, size, mode in CODE_TABLE[instructions.byte()]:
            length = size or instructions.integer()
            if not 0 < length <= target_length - len(output):
                raise ValueError("VCDIFF instruction exceeds its target window")
            if operation == ADD:
                output.extend(data.take(length))
            elif operation == RUN:
                output.extend(bytes([data.byte()]) * length)
            else:
                start = cache.read(mode, addresses, len(source) + len(output))
                copy_bytes(source, output, start, length)
    if len(output) != target_length or data or addresses:
        raise ValueError("VCDIFF instructions do not match the declared window")
    if checksum is not None and checksum != zlib.adler32(output):
        raise ValueError("VCDIFF target checksum mismatch")
    return output


def apply_delta(source_path, delta, target_path):
    patch = Reader(delta)
    if patch.take(5) != b"\xd6\xc3\xc4\x00\x00":
        raise ValueError("Unsupported VCDIFF header")
    with (
        source_path.open("rb") as base,
        mmap.mmap(base.fileno(), 0, access=mmap.ACCESS_READ) as source,
        target_path.open("xb") as target,
    ):
        while patch:
            flags = patch.byte()
            if flags & ~(VCD_SOURCE | VCD_ADLER32):
                raise ValueError("Unsupported VCDIFF source mode")
            source_length, source_start = (0, 0)
            if flags & VCD_SOURCE:
                source_length, source_start = patch.integer(), patch.integer()
            if source_start + source_length > len(source):
                raise ValueError("Invalid VCDIFF source segment")
            window = Reader(patch.take(patch.integer()))
            # The source span can cover distant references even when the target window is small.
            with memoryview(source)[source_start : source_start + source_length] as segment:
                target.write(decode_window(window, segment, flags))
