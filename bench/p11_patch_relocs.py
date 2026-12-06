#!/usr/bin/env python3
"""Rewrite relaxable x86-64 GOTPCREL relocations to plain GOTPCREL.

LLVM 23 BOLT instrumentation (JITLink) rejects
R_X86_64_{,REX_}GOTPCRELX with "unsupported edge kind
RequestGOTAndTransformToPCRel32GOTLoadRelaxable".  The linker has already
decided not to relax these few remaining GOT loads, so recording them as the
classic R_X86_64_GOTPCREL is equivalent and lets instrumentation run.
"""

import struct
import sys

R_X86_64_GOTPCREL = 9
RELAXABLE = {41, 42}  # GOTPCRELX, REX_GOTPCRELX


def main():
    src, dst = sys.argv[1], sys.argv[2]
    data = bytearray(open(src, "rb").read())
    assert data[:4] == b"\x7fELF" and data[4] == 2 and data[5] == 1
    e_shoff, = struct.unpack_from("<Q", data, 0x28)
    e_shentsize, e_shnum = struct.unpack_from("<HH", data, 0x3a)
    patched = 0
    for i in range(e_shnum):
        off = e_shoff + i * e_shentsize
        sh_type, = struct.unpack_from("<I", data, off + 4)
        if sh_type != 4:  # SHT_RELA
            continue
        sh_offset, sh_size = struct.unpack_from("<QQ", data, off + 0x18)
        sh_entsize, = struct.unpack_from("<Q", data, off + 0x38)
        for j in range(sh_size // sh_entsize):
            r_off = sh_offset + j * sh_entsize
            r_info, = struct.unpack_from("<Q", data, r_off + 8)
            if (r_info & 0xffffffff) in RELAXABLE:
                r_info = (r_info & ~0xffffffff) | R_X86_64_GOTPCREL
                struct.pack_into("<Q", data, r_off + 8, r_info)
                patched += 1
    open(dst, "wb").write(data)
    print("patched %d relaxable GOT relocations" % patched)


if __name__ == "__main__":
    main()
