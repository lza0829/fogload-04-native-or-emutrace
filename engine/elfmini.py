"""极简 ELF64 读取器：只按符号名取符号覆盖的字节区间。

用户态仿真链用它从预编译样本里取出 ``ENC/PART_A/KP1...`` 编码表，
模拟的是同一份二进制里的数据，而不是另抄一份答案。
只支持本仓自带的 x86-64 little-endian 样本；任何异常都由调用方回退。
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import Iterable

ELF_MAGIC = b"\x7fELF"


class ElfReadError(Exception):
    pass


def _cstr(data: bytes, base: int, offset: int) -> str:
    end = data.index(b"\0", base + offset)
    return data[base + offset : end].decode("ascii", "replace")


def read_symbol_bytes(path: str | Path, name: str) -> bytes | None:
    """返回符号 ``name`` 在文件中的原始字节；找不到/格式不符返回 None。"""
    p = Path(path)
    try:
        data = p.read_bytes()
    except OSError:
        return None
    if data[:4] != ELF_MAGIC or data[4] != 2 or data[5] != 1:  # ELF64 / little-endian
        return None

    e_shoff = struct.unpack_from("<Q", data, 0x28)[0]
    e_shentsize = struct.unpack_from("<H", data, 0x3A)[0]
    e_shnum = struct.unpack_from("<H", data, 0x3C)[0]
    e_shstrndx = struct.unpack_from("<H", data, 0x3E)[0]
    if not e_shoff or e_shnum == 0 or e_shstrndx >= e_shnum:
        return None

    sections: list[dict] = []
    for i in range(e_shnum):
        off = e_shoff + i * e_shentsize
        name_off, _typ, _flags, addr, offset, size, link, _info, _align, entsize = (
            struct.unpack_from("<IIQQQQIIQQ", data, off)
        )
        sections.append(
            {
                "name_off": name_off,
                "addr": addr,
                "offset": offset,
                "size": size,
                "link": link,
                "entsize": entsize,
            }
        )

    shstr = sections[e_shstrndx]
    try:
        sec_names = [_cstr(data, shstr["offset"], s["name_off"]) for s in sections]
    except ValueError:
        return None

    sym_index = next((i for i, n in enumerate(sec_names) if n == ".symtab"), None)
    if sym_index is None:
        return None
    sym = sections[sym_index]
    if sym["entsize"] and sym["entsize"] != 24:
        return None
    strtab = sections[sym["link"]] if sym["link"] < len(sections) else None
    if strtab is None:
        return None

    for off in range(sym["offset"], sym["offset"] + sym["size"], 24):
        try:
            st_name, _info, _other, _shndx, st_value, st_size = struct.unpack_from(
                "<IBBHQQ", data, off
            )
        except struct.error:
            break
        if not st_name or not st_size:
            continue
        try:
            sym_name = _cstr(data, strtab["offset"], st_name)
        except ValueError:
            continue
        if sym_name != name:
            continue
        file_off: int | None = None
        for s in sections:
            if s["addr"] and s["addr"] <= st_value < s["addr"] + s["size"]:
                file_off = s["offset"] + (st_value - s["addr"])
                break
        if file_off is None:
            file_off = st_value  # 个别布局下 vaddr==offset
        if file_off + st_size > len(data):
            return None
        return bytes(data[file_off : file_off + st_size])
    return None


def read_symbols(path: str | Path, names: Iterable[str]) -> dict[str, bytes]:
    out: dict[str, bytes] = {}
    for n in names:
        b = read_symbol_bytes(path, n)
        if b is not None:
            out[n] = b
    return out
