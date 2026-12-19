"""Zero-dependency WebAssembly 1.0 stack-machine evaluator and Python ABI bridge."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from inspect import Signature
from types import NoneType

from .document import FunctionSpec
from .errors import VerificationError
from .value_types import IntWidth, Sort
from .wasm_binary import I32, I64, FuncType, WasmFunc, WasmModule

MASK32 = 0xFFFFFFFF
MASK64 = 0xFFFFFFFFFFFFFFFF
MAX_STEPS = 1_000_000
MAX_CALL_DEPTH = 256
WASM_PARAM_TYPES: dict[Sort, int] = {bool: I32, IntWidth.I32: I32, IntWidth.I64: I64}


class WasmTrap(ValueError):
    """Raised when a WebAssembly function traps or exceeds execution bounds."""


@dataclass
class _Label:
    kind: str
    target_pc: int
    arity: int
    stack_height: int


def _signed(value: int, bits: int) -> int:
    sign = 1 << (bits - 1)
    return value - (1 << bits) if value >= sign else value


def _div_s(a: int, b: int, bits: int) -> int:
    sa, sb = _signed(a, bits), _signed(b, bits)
    if sb == 0 or (sa == -(1 << (bits - 1)) and sb == -1):
        raise WasmTrap("WebAssembly signed integer division trap.")
    q = abs(sa) // abs(sb)
    return (-q if (sa < 0) ^ (sb < 0) else q) & ((1 << bits) - 1)


def _div_u(a: int, b: int) -> int:
    if b == 0:
        raise WasmTrap("WebAssembly unsigned integer division by zero.")
    return a // b


def _rem_s(a: int, b: int, bits: int) -> int:
    sa, sb = _signed(a, bits), _signed(b, bits)
    if sb == 0:
        raise WasmTrap("WebAssembly signed integer remainder by zero.")
    r = abs(sa) % abs(sb)
    return (-r if sa < 0 else r) & ((1 << bits) - 1)


def _rem_u(a: int, b: int) -> int:
    if b == 0:
        raise WasmTrap("WebAssembly unsigned integer remainder by zero.")
    return a % b


def _clz(value: int, bits: int) -> int:
    return bits if value == 0 else bits - value.bit_length()


def _ctz(value: int, bits: int) -> int:
    return bits if value == 0 else (value & -value).bit_length() - 1


def _rotl(a: int, b: int, bits: int) -> int:
    k = b & (bits - 1)
    mask = (1 << bits) - 1
    return ((a << k) | (a >> (bits - k))) & mask if k else a


def _rotr(a: int, b: int, bits: int) -> int:
    k = b & (bits - 1)
    mask = (1 << bits) - 1
    return ((a >> k) | (a << (bits - k))) & mask if k else a


UNARY_OPS: dict[int, Callable[[int], int]] = {
    0x45: lambda a: int(a == 0),
    0x50: lambda a: int(a == 0),
    0x67: lambda a: _clz(a, 32),
    0x68: lambda a: _ctz(a, 32),
    0x69: lambda a: a.bit_count(),
    0x79: lambda a: _clz(a, 64),
    0x7A: lambda a: _ctz(a, 64),
    0x7B: lambda a: a.bit_count(),
    0xA7: lambda a: a & MASK32,
    0xAC: lambda a: _signed(a, 32) & MASK64,
    0xAD: lambda a: a & MASK32,
}

BINARY_OPS: dict[int, Callable[[int, int], int]] = {
    0x46: lambda a, b: int(a == b),
    0x47: lambda a, b: int(a != b),
    0x48: lambda a, b: int(_signed(a, 32) < _signed(b, 32)),
    0x49: lambda a, b: int(a < b),
    0x4A: lambda a, b: int(_signed(a, 32) > _signed(b, 32)),
    0x4B: lambda a, b: int(a > b),
    0x4C: lambda a, b: int(_signed(a, 32) <= _signed(b, 32)),
    0x4D: lambda a, b: int(a <= b),
    0x4E: lambda a, b: int(_signed(a, 32) >= _signed(b, 32)),
    0x4F: lambda a, b: int(a >= b),
    0x51: lambda a, b: int(a == b),
    0x52: lambda a, b: int(a != b),
    0x53: lambda a, b: int(_signed(a, 64) < _signed(b, 64)),
    0x54: lambda a, b: int(a < b),
    0x55: lambda a, b: int(_signed(a, 64) > _signed(b, 64)),
    0x56: lambda a, b: int(a > b),
    0x57: lambda a, b: int(_signed(a, 64) <= _signed(b, 64)),
    0x58: lambda a, b: int(a <= b),
    0x59: lambda a, b: int(_signed(a, 64) >= _signed(b, 64)),
    0x5A: lambda a, b: int(a >= b),
    0x6A: lambda a, b: (a + b) & MASK32,
    0x6B: lambda a, b: (a - b) & MASK32,
    0x6C: lambda a, b: (a * b) & MASK32,
    0x6D: lambda a, b: _div_s(a, b, 32),
    0x6E: _div_u,
    0x6F: lambda a, b: _rem_s(a, b, 32),
    0x70: _rem_u,
    0x71: lambda a, b: a & b,
    0x72: lambda a, b: a | b,
    0x73: lambda a, b: a ^ b,
    0x74: lambda a, b: (a << (b & 31)) & MASK32,
    0x75: lambda a, b: (_signed(a, 32) >> (b & 31)) & MASK32,
    0x76: lambda a, b: a >> (b & 31),
    0x77: lambda a, b: _rotl(a, b, 32),
    0x78: lambda a, b: _rotr(a, b, 32),
    0x7C: lambda a, b: (a + b) & MASK64,
    0x7D: lambda a, b: (a - b) & MASK64,
    0x7E: lambda a, b: (a * b) & MASK64,
    0x7F: lambda a, b: _div_s(a, b, 64),
    0x80: _div_u,
    0x81: lambda a, b: _rem_s(a, b, 64),
    0x82: _rem_u,
    0x83: lambda a, b: a & b,
    0x84: lambda a, b: a | b,
    0x85: lambda a, b: a ^ b,
    0x86: lambda a, b: (a << (b & 63)) & MASK64,
    0x87: lambda a, b: (_signed(a, 64) >> (b & 63)) & MASK64,
    0x88: lambda a, b: a >> (b & 63),
    0x89: lambda a, b: _rotl(a, b, 64),
    0x8A: lambda a, b: _rotr(a, b, 64),
}


class WasmVM:
    """Deterministic stack-machine evaluator for import-free Wasm 1.0 modules."""

    def __init__(self, module: WasmModule, *, step_budget: int = MAX_STEPS):
        self.module = module
        self.step_budget = step_budget

    def call_export(self, name: str, args: list[int]) -> int | None:
        if name not in self.module.exports:
            raise WasmTrap(f"WebAssembly module does not export {name!r}.")
        budget = [self.step_budget]
        return self._call(self.module.exports[name], args, budget, 0)

    def _call(self, index: int, args: list[int], budget: list[int], depth: int) -> int | None:
        if depth >= MAX_CALL_DEPTH:
            raise WasmTrap("WebAssembly call depth limit exceeded.")
        if not 0 <= index < len(self.module.funcs):
            raise WasmTrap("WebAssembly function index out of range.")
        func = self.module.funcs[index]
        signature = self.module.types[func.type_index]
        if len(args) != len(signature.params):
            raise WasmTrap("WebAssembly argument count mismatch.")
        locals_ = [*args, *([0] * len(func.locals))]
        stack: list[int] = []
        labels = [_Label("func", len(func.ops), len(signature.results), 0)]
        pc = 0
        while pc < len(func.ops):
            budget[0] -= 1
            if budget[0] < 0:
                raise WasmTrap("WebAssembly step budget exceeded.")
            pc = self._step(func, pc, locals_, stack, labels, budget, depth)
        if not signature.results:
            return None
        if not stack:
            raise WasmTrap("WebAssembly function returned without a value.")
        return stack[-1]

    def _step(
        self,
        func: WasmFunc,
        pc: int,
        locals_: list[int],
        stack: list[int],
        labels: list[_Label],
        budget: list[int],
        depth: int,
    ) -> int:
        opcode, imm = func.ops[pc]
        if unary := UNARY_OPS.get(opcode):
            stack.append(unary(_pop(stack)))
            return pc + 1
        if binary := BINARY_OPS.get(opcode):
            rhs, lhs = _pop(stack), _pop(stack)
            stack.append(binary(lhs, rhs))
            return pc + 1
        if opcode in {0x41, 0x42}:
            assert isinstance(imm, int)
            stack.append(imm)
            return pc + 1
        if opcode in {0x20, 0x21, 0x22, 0x1A, 0x1B}:
            return self._local_or_param(opcode, imm, locals_, stack, pc)
        return self._control(func, opcode, imm, stack, labels, budget, depth, pc)

    def _local_or_param(
        self, opcode: int, imm: object, locals_: list[int], stack: list[int], pc: int
    ) -> int:
        if opcode == 0x1A:
            _pop(stack)
        elif opcode == 0x1B:
            cond, val2, val1 = _pop(stack), _pop(stack), _pop(stack)
            stack.append(val1 if cond != 0 else val2)
        else:
            assert isinstance(imm, int)
            if not 0 <= imm < len(locals_):
                raise WasmTrap("WebAssembly local index out of range.")
            if opcode == 0x20:
                stack.append(locals_[imm])
            elif opcode == 0x21:
                locals_[imm] = _pop(stack)
            else:
                locals_[imm] = _peek(stack)
        return pc + 1

    def _control(
        self,
        func: WasmFunc,
        opcode: int,
        imm: object,
        stack: list[int],
        labels: list[_Label],
        budget: list[int],
        depth: int,
        pc: int,
    ) -> int:
        if opcode == 0x01:
            return pc + 1
        if opcode == 0x00:
            raise WasmTrap("WebAssembly unreachable trap.")
        if opcode in {0x02, 0x03, 0x04}:
            return _enter_block(func, opcode, stack, labels, pc)
        if opcode == 0x05:
            labels.pop()
            return func.else_ends[pc] + 1
        if opcode == 0x0B:
            labels.pop()
            return pc + 1
        if opcode in {0x0C, 0x0D, 0x0E, 0x0F}:
            return _branch(opcode, imm, stack, labels, pc)
        if opcode == 0x10:
            assert isinstance(imm, int)
            return self._invoke_call(imm, stack, budget, depth, pc)
        raise WasmTrap(f"Unsupported WebAssembly opcode 0x{opcode:02x}.")

    def _invoke_call(
        self, index: int, stack: list[int], budget: list[int], depth: int, pc: int
    ) -> int:
        if not 0 <= index < len(self.module.funcs):
            raise WasmTrap("WebAssembly call target out of range.")
        sig = self.module.types[self.module.funcs[index].type_index]
        arity = len(sig.params)
        if len(stack) < arity:
            raise WasmTrap("WebAssembly stack underflow on call.")
        call_args = stack[len(stack) - arity :]
        del stack[len(stack) - arity :]
        result = self._call(index, call_args, budget, depth + 1)
        if result is not None:
            stack.append(result)
        return pc + 1


def _pop(stack: list[int]) -> int:
    if not stack:
        raise WasmTrap("WebAssembly stack underflow.")
    return stack.pop()


def _peek(stack: list[int]) -> int:
    if not stack:
        raise WasmTrap("WebAssembly stack underflow.")
    return stack[-1]


def _enter_block(
    func: WasmFunc, opcode: int, stack: list[int], labels: list[_Label], pc: int
) -> int:
    blk = func.blocks[pc]
    if opcode == 0x02:
        labels.append(_Label("block", blk.end_pc + 1, blk.arity, len(stack)))
        return pc + 1
    if opcode == 0x03:
        labels.append(_Label("loop", blk.start_pc + 1, 0, len(stack)))
        return pc + 1
    cond = _pop(stack)
    if cond != 0:
        labels.append(_Label("if", blk.end_pc + 1, blk.arity, len(stack)))
        return pc + 1
    if blk.else_pc is not None:
        labels.append(_Label("if", blk.end_pc + 1, blk.arity, len(stack)))
        return blk.else_pc + 1
    return blk.end_pc + 1


def _branch(opcode: int, imm: object, stack: list[int], labels: list[_Label], pc: int) -> int:
    if opcode == 0x0D and _pop(stack) == 0:
        return pc + 1
    if opcode == 0x0F:
        level = len(labels) - 1
    elif opcode == 0x0E:
        targets, default = imm  # type: ignore[misc]
        index = _pop(stack)
        level = targets[index] if 0 <= index < len(targets) else default
    else:
        assert isinstance(imm, int)
        level = imm
    if not 0 <= level < len(labels):
        raise WasmTrap("WebAssembly branch depth out of range.")
    target_idx = len(labels) - 1 - level
    label = labels[target_idx]
    if len(stack) < label.stack_height + label.arity:
        raise WasmTrap("WebAssembly stack underflow on branch.")
    carried = stack[len(stack) - label.arity :] if label.arity else []
    del stack[label.stack_height :]
    stack.extend(carried)
    del labels[target_idx + 1 if label.kind == "loop" else target_idx :]
    return label.target_pc


def _encode_arg(value: object, sort: Sort) -> int:
    if sort is bool:
        if type(value) is not bool:
            raise TypeError(f"Expected bool for WebAssembly parameter, got {type(value).__name__}.")
        return 1 if value else 0
    if type(value) is not int:
        raise TypeError(f"Expected int for WebAssembly parameter, got {type(value).__name__}.")
    if sort is IntWidth.I32:
        if not -(1 << 31) <= value < (1 << 31):
            raise OverflowError("Argument outside WebAssembly i32 range.")
        return value & MASK32
    if not -(1 << 63) <= value < (1 << 63):
        raise OverflowError("Argument outside WebAssembly i64 range.")
    return value & MASK64


def _decode_result(raw: int | None, sort: Sort) -> bool | int | None:
    if sort is NoneType:
        return None
    if raw is None:
        raise WasmTrap("WebAssembly export returned no value.")
    if sort is bool:
        return raw != 0
    return _signed(raw, 32 if sort is IntWidth.I32 else 64)


def _expected_wasm_type(signature: Signature) -> FuncType | None:
    params = []
    for param in signature.parameters.values():
        if param.annotation not in WASM_PARAM_TYPES:
            return None
        params.append(WASM_PARAM_TYPES[param.annotation])
    ret = signature.return_annotation
    if ret is NoneType:
        return FuncType(tuple(params), ())
    if ret not in WASM_PARAM_TYPES:
        return None
    return FuncType(tuple(params), (WASM_PARAM_TYPES[ret],))


def bind_wasm_exports(
    module: WasmModule, specs: dict[str, FunctionSpec], artifact_name: str
) -> dict[str, Callable]:
    """Bind attested Wasm exports to typed Python callables matching spec signatures."""
    vm = WasmVM(module)
    runtime: dict[str, Callable] = {}
    for name, spec in specs.items():
        expected = _expected_wasm_type(spec.signature)
        if expected is None:
            runtime[name] = _unsupported_export(artifact_name, name)
            continue
        if name not in module.exports:
            raise VerificationError(
                f"Attested Wasm artifact {artifact_name!r} does not export {name!r}.",
                stage="dependencies",
            )
        actual = module.types[module.funcs[module.exports[name]].type_index]
        if actual != expected:
            raise VerificationError(
                f"Attested Wasm export {name!r} in {artifact_name!r} does not match spec signature.",
                stage="dependencies",
            )
        runtime[name] = _make_callable(vm, name, spec.signature)
    return runtime


def _make_callable(vm: WasmVM, name: str, signature: Signature) -> Callable:
    params = list(signature.parameters.values())
    ret_sort = signature.return_annotation

    def _invoke(*args, **kwargs):
        bound = signature.bind(*args, **kwargs)
        encoded = [_encode_arg(bound.arguments[param.name], param.annotation) for param in params]
        return _decode_result(vm.call_export(name, encoded), ret_sort)

    return _invoke


def _unsupported_export(artifact_name: str, name: str) -> Callable:
    def _fail(*args, **kwargs):
        raise ValueError(
            f"Wasm export {name!r} in {artifact_name!r} uses non-scalar types unsupported by the Python Wasm runtime."
        )

    return _fail
