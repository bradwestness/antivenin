"""Zero-dependency WebAssembly 1.0 binary decoder for import-free portable modules."""

from __future__ import annotations

from dataclasses import dataclass

WASM_HEADER = b"\x00asm\x01\x00\x00\x00"
I32 = 0x7F
I64 = 0x7E
VOID = 0x40
VALTYPES = frozenset({I32, I64})
BLOCK_OPS = {0x02: "block", 0x03: "loop", 0x04: "if"}
U32_IMM_OPS = frozenset({0x0C, 0x0D, 0x10, 0x20, 0x21, 0x22})
NO_IMM_OPS = frozenset(
    {
        0x00,
        0x01,
        0x05,
        0x0B,
        0x0F,
        0x1A,
        0x1B,
        *range(0x45, 0x5B),
        *range(0x67, 0x8B),
        0xA7,
        0xAC,
        0xAD,
    }
)
SKIPPED_SECTIONS = frozenset({0, 4, 5, 6, 9, 11, 12})


class WasmDecodeError(ValueError):
    """Raised when a WebAssembly binary is malformed or outside the portable subset."""


@dataclass(frozen=True)
class FuncType:
    params: tuple[int, ...]
    results: tuple[int, ...]


@dataclass(frozen=True)
class BlockInfo:
    kind: str
    start_pc: int
    else_pc: int | None
    end_pc: int
    arity: int


@dataclass(frozen=True)
class WasmFunc:
    type_index: int
    locals: tuple[int, ...]
    ops: tuple[tuple[int, object], ...]
    blocks: dict[int, BlockInfo]
    else_ends: dict[int, int]


@dataclass(frozen=True)
class WasmModule:
    types: tuple[FuncType, ...]
    funcs: tuple[WasmFunc, ...]
    exports: dict[str, int]


class _Reader:
    def __init__(self, data: bytes, pos: int = 0, end: int | None = None):
        self.data = data
        self.pos = pos
        self.end = len(data) if end is None else end

    def eof(self) -> bool:
        return self.pos >= self.end

    def byte(self) -> int:
        if self.pos >= self.end:
            raise WasmDecodeError("Unexpected end of WebAssembly binary.")
        value = self.data[self.pos]
        self.pos += 1
        return value

    def take(self, count: int) -> bytes:
        if count < 0 or self.pos + count > self.end:
            raise WasmDecodeError("Truncated WebAssembly section or payload.")
        chunk = self.data[self.pos : self.pos + count]
        self.pos += count
        return chunk

    def subreader(self, count: int) -> _Reader:
        if count < 0 or self.pos + count > self.end:
            raise WasmDecodeError("Truncated WebAssembly section.")
        start = self.pos
        self.pos += count
        return _Reader(self.data, start, self.pos)

    def u32(self) -> int:
        return self._leb_unsigned(32)

    def i32(self) -> int:
        return self._leb_signed(32)

    def i64(self) -> int:
        return self._leb_signed(64)

    def _leb_unsigned(self, bits: int) -> int:
        result = 0
        shift = 0
        limit = (bits + 6) // 7
        for _ in range(limit):
            byte = self.byte()
            result |= (byte & 0x7F) << shift
            if not (byte & 0x80):
                if result >= (1 << bits):
                    raise WasmDecodeError("LEB128 integer overflow.")
                return result
            shift += 7
        raise WasmDecodeError("Unterminated LEB128 integer.")

    def _leb_signed(self, bits: int) -> int:
        result = 0
        shift = 0
        limit = (bits + 6) // 7
        for _ in range(limit):
            byte = self.byte()
            result |= (byte & 0x7F) << shift
            shift += 7
            if not (byte & 0x80):
                if byte & 0x40:
                    result |= -(1 << shift)
                if not -(1 << (bits - 1)) <= result < (1 << (bits - 1)):
                    raise WasmDecodeError("Signed LEB128 integer overflow.")
                return result
        raise WasmDecodeError("Unterminated signed LEB128 integer.")

    def name(self) -> str:
        raw = self.take(self.u32())
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError as error:
            raise WasmDecodeError("Invalid UTF-8 in WebAssembly export name.") from error


def _valtype(reader: _Reader) -> int:
    kind = reader.byte()
    if kind not in VALTYPES:
        raise WasmDecodeError(f"Unsupported WebAssembly value type 0x{kind:02x}.")
    return kind


def _read_types(reader: _Reader) -> tuple[FuncType, ...]:
    types = []
    for _ in range(reader.u32()):
        if reader.byte() != 0x60:
            raise WasmDecodeError("Expected WebAssembly function type tag 0x60.")
        params = tuple(_valtype(reader) for _ in range(reader.u32()))
        results = tuple(_valtype(reader) for _ in range(reader.u32()))
        if len(results) > 1:
            raise WasmDecodeError("Multi-value WebAssembly returns are unsupported.")
        types.append(FuncType(params, results))
    if not reader.eof():
        raise WasmDecodeError("Trailing bytes in WebAssembly type section.")
    return tuple(types)


def _read_exports(reader: _Reader) -> dict[str, int]:
    exports: dict[str, int] = {}
    for _ in range(reader.u32()):
        name = reader.name()
        kind = reader.byte()
        index = reader.u32()
        if kind == 0x00:
            if name in exports:
                raise WasmDecodeError(f"Duplicate WebAssembly export {name!r}.")
            exports[name] = index
    if not reader.eof():
        raise WasmDecodeError("Trailing bytes in WebAssembly export section.")
    return exports


def _read_immediate(opcode: int, reader: _Reader) -> object:
    if opcode in BLOCK_OPS:
        bt = reader.byte()
        if bt == VOID:
            return 0
        if bt in VALTYPES:
            return 1
        raise WasmDecodeError(f"Unsupported WebAssembly block type 0x{bt:02x}.")
    if opcode in U32_IMM_OPS:
        return reader.u32()
    if opcode == 0x0E:
        targets = tuple(reader.u32() for _ in range(reader.u32()))
        return (targets, reader.u32())
    if opcode == 0x41:
        return reader.i32() & 0xFFFFFFFF
    if opcode == 0x42:
        return reader.i64() & 0xFFFFFFFFFFFFFFFF
    if opcode in NO_IMM_OPS:
        return None
    raise WasmDecodeError(f"Unsupported WebAssembly opcode 0x{opcode:02x}.")


def _decode_body(reader: _Reader, type_index: int) -> WasmFunc:
    locals_list: list[int] = []
    for _ in range(reader.u32()):
        count = reader.u32()
        valtype = _valtype(reader)
        if len(locals_list) + count > 4096:
            raise WasmDecodeError("Too many WebAssembly locals.")
        locals_list.extend([valtype] * count)
    ops: list[tuple[int, object]] = []
    blocks: dict[int, BlockInfo] = {}
    else_ends: dict[int, int] = {}
    stack: list[list[object]] = []
    while not reader.eof():
        pc = len(ops)
        opcode = reader.byte()
        imm = _read_immediate(opcode, reader)
        ops.append((opcode, imm))
        if _track_control(opcode, pc, imm, stack, blocks, else_ends):
            break
    if stack or not reader.eof() or not ops or ops[-1][0] != 0x0B:
        raise WasmDecodeError("Malformed WebAssembly function body.")
    return WasmFunc(type_index, tuple(locals_list), tuple(ops), blocks, else_ends)


def _track_control(
    opcode: int,
    pc: int,
    imm: object,
    stack: list[list[object]],
    blocks: dict[int, BlockInfo],
    else_ends: dict[int, int],
) -> bool:
    if opcode in BLOCK_OPS:
        stack.append([BLOCK_OPS[opcode], pc, None, imm])
        return False
    if opcode == 0x05:
        if not stack or stack[-1][0] != "if" or stack[-1][2] is not None:
            raise WasmDecodeError("Unexpected WebAssembly 'else' instruction.")
        stack[-1][2] = pc
        return False
    if opcode == 0x0B:
        if not stack:
            return True
        kind, start_pc, else_pc, arity = stack.pop()
        assert isinstance(kind, str) and isinstance(start_pc, int) and isinstance(arity, int)
        assert else_pc is None or isinstance(else_pc, int)
        blocks[start_pc] = BlockInfo(kind, start_pc, else_pc, pc, arity)
        if else_pc is not None:
            else_ends[else_pc] = pc
    return False


def _read_code(reader: _Reader, type_indices: list[int]) -> tuple[WasmFunc, ...]:
    count = reader.u32()
    if count != len(type_indices):
        raise WasmDecodeError("WebAssembly code section count differs from function section.")
    funcs = tuple(
        _decode_body(reader.subreader(reader.u32()), type_index) for type_index in type_indices
    )
    if not reader.eof():
        raise WasmDecodeError("Trailing bytes in WebAssembly code section.")
    return funcs


def decode_wasm(raw: bytes) -> WasmModule:
    """Decode a WebAssembly 1.0 binary into an executable portable module."""
    if len(raw) < len(WASM_HEADER) or raw[: len(WASM_HEADER)] != WASM_HEADER:
        raise WasmDecodeError("Invalid WebAssembly 1.0 binary header.")
    reader = _Reader(raw, len(WASM_HEADER))
    state: dict[str, object] = {"types": (), "type_indices": [], "exports": {}, "funcs": ()}
    while not reader.eof():
        _read_section(reader.byte(), reader.subreader(reader.u32()), state)
    types: tuple[FuncType, ...] = state["types"]  # type: ignore[assignment]
    type_indices: list[int] = state["type_indices"]  # type: ignore[assignment]
    exports: dict[str, int] = state["exports"]  # type: ignore[assignment]
    funcs: tuple[WasmFunc, ...] = state["funcs"]  # type: ignore[assignment]
    if len(funcs) != len(type_indices) or any(idx >= len(types) for idx in type_indices):
        raise WasmDecodeError("Invalid WebAssembly function/type table.")
    if any(idx >= len(funcs) for idx in exports.values()):
        raise WasmDecodeError("WebAssembly export index out of range.")
    return WasmModule(types, funcs, exports)


def _read_section(section_id: int, section: _Reader, state: dict[str, object]) -> None:
    if section_id in SKIPPED_SECTIONS:
        return
    if section_id == 1:
        state["types"] = _read_types(section)
    elif section_id == 2:
        if section.u32() != 0:
            raise WasmDecodeError("WebAssembly module must be import-free.")
    elif section_id == 3:
        state["type_indices"] = [section.u32() for _ in range(section.u32())]
    elif section_id == 7:
        state["exports"] = _read_exports(section)
    elif section_id == 10:
        type_indices: list[int] = state["type_indices"]  # type: ignore[assignment]
        state["funcs"] = _read_code(section, type_indices)
    else:
        raise WasmDecodeError(f"Unsupported WebAssembly section id {section_id}.")
