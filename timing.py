"""Record P1 input from each SNES frame for the R3000 game scheduler."""

from struct import pack_into

from bridge_rom import supervisor_rom


def patch_fixed_timing(source_dir):
    path = source_dir / "d_net.c"
    source = path.read_text(encoding="utf-8")
    entry = "void NetUpdate(void) {"
    assert source.count(entry) == 1
    # The upstream display calls NetUpdate, which would otherwise generate
    # additional local commands during rendering. Fixed tics already own input.
    source = source.replace(entry, entry + "\n#ifdef PTS_FIXED_TICS\n  return;\n#endif")
    path.write_text(source, encoding="utf-8")


def rev4_supervisor_rom():
    image = bytearray(supervisor_rom())
    heartbeat = bytes.fromhex("af 08 00 70 1a 8f 08 00 70")
    entry = image.index(heartbeat)
    routine_offset = 0xF80
    routine_address = 0x8000 + routine_offset
    poll_history = bytes.fromhex(
        "af 08 00 70 1a aa"     # Load heartbeat, increment, copy to X.
        "af 00 00 70 9f 00 08 70"  # Record pad low at $700800,X.
        "af 01 00 70 9f 00 09 70"  # Record pad high at $700900,X.
        "af 02 00 70 9f 00 0a 70"  # Record port 2 low at $700A00,X.
        "af 03 00 70 9f 00 0b 70"  # Record port 2 high at $700B00,X.
        "af 04 00 70 9f 00 0c 70"  # Record port 3 extended buttons at $700C00,X.
        "8a 8f 08 00 70 60"     # Publish heartbeat last and return.
    )
    assert image[routine_offset:routine_offset + len(poll_history)] == b"\xff" * len(poll_history)
    image[routine_offset:routine_offset + len(poll_history)] = poll_history
    image[entry:entry + len(heartbeat)] = bytes([
        0x20, routine_address & 255, routine_address >> 8, *([0xEA] * 6)
    ])
    pack_into("<HH", image, 0x7FDC, 0xFFFF, 0)
    checksum = sum(image) & 0xFFFF
    pack_into("<HH", image, 0x7FDC, checksum ^ 0xFFFF, checksum)
    return bytes(image)
