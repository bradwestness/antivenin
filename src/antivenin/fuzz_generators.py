"""Deterministic Core fuzz inputs with reproducible endpoint samples."""

import random
import re
from dataclasses import dataclass

from verifiedmark.syntax import FUZZ_HEAD_RE, parse_simulate_heading, unwrap_backticks

from .arithmetic import accepts_value
from .errors import VerificationError
from .record_fixtures import comma_parts
from .value_types import BUFFER, INTEGERS, OPTIONALS, Sort, Value

BOUND = r"(-?[0-9]+|[A-Za-z_][A-Za-z_0-9]*)"
RANGE = re.compile(rf"(int|bytes|ascii|buf)\({BOUND}\.\.={BOUND}(?:\s*,\s*{BOUND}\.\.={BOUND})?\)")


def fuzz_heading(text: str, line: int) -> tuple[str, dict[str, str]]:
    match = FUZZ_HEAD_RE.fullmatch(text)
    if match is None:
        raise VerificationError("Malformed Fuzz heading.", stage="parse", line=line)
    digits = match[1].lstrip("0") or "0"
    if len(digits) > 5 or not 1 <= int(digits) <= 10_000:
        raise VerificationError("Fuzz runs must be in 1..10000.", stage="parse", line=line)
    specs = {}
    try:
        for entry in comma_parts(match[2] or ""):
            raw_name, separator, directive = entry.partition(":")
            name = unwrap_backticks(raw_name.strip()) or raw_name.strip()
            if not separator or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", name) or name in specs:
                raise ValueError
            specs[name] = directive.strip()
    except ValueError as error:
        raise VerificationError(
            "Invalid or duplicate Fuzz generator.", stage="parse", line=line
        ) from error
    return f"#### Fuzz ({digits} runs)", specs


def validate_simulation_heading(heading: str, line: int) -> None:
    try:
        _, problem = parse_simulate_heading(heading)
    except ValueError:
        problem = "Simulation count or seed is outside its specified range."
    if problem:
        raise VerificationError(problem, stage="parse", line=line)


@dataclass(frozen=True)
class Generator:
    kind: Sort
    low: int
    high: int
    values: tuple[int, int] | None = None

    @property
    def varied(self) -> bool:
        return self.low != self.high or (
            self.values is not None and self.values[0] != self.values[1]
        )

    @property
    def has_distinct_endpoints(self) -> bool:
        if self.kind is BUFFER and self.values is not None:
            return self.low != self.high or self.values[0] != self.values[1]
        if self.kind is bool:
            return False
        return self.low != self.high

    @property
    def needs_nonempty_lower_sample(self) -> bool:
        return (
            self.kind == BUFFER
            and self.low == 0 < self.high
            and self.values is not None
            and self.values[0] != self.values[1]
        )

    def sample(self, seed: int, randomizer: random.Random, *, nonempty: bool = False) -> Value:
        count = (self.low, self.high)[seed] if seed < 2 else randomizer.randint(self.low, self.high)
        if nonempty and self.needs_nonempty_lower_sample:
            count = 1
        if self.values is None:
            return bool(count) if self.kind is bool else count
        low, high = self.values
        if seed == 0:
            items = [low] * count
        elif seed == 1:
            items = [high] * count
        else:
            items = [randomizer.randint(low, high) for _ in range(count)]
        if self.kind is bytes:
            return bytes(items)
        if self.kind is str:
            return "".join(map(chr, items))
        return items


def numeric_bound(raw: str, constants: dict[str, Value], line: int) -> int:
    if raw.lstrip("-").isdigit():
        return int(raw)
    if type(value := constants.get(raw)) is int:
        return value
    raise VerificationError(f"Unknown integer bound {raw!r}.", stage="parse", line=line)


def parse_generator(
    directive: str, kind: Sort | None, line: int, overflow: str, constants: dict[str, Value]
) -> Generator:
    kind = OPTIONALS.get(kind, kind)
    if directive == "bool" and kind in {bool, None}:
        return Generator(bool, 0, 1)
    if match := RANGE.fullmatch(directive):
        name, lo, hi, first, last = match.groups()
        low, high = numeric_bound(lo, constants, line), numeric_bound(hi, constants, line)
        values = (
            None
            if first is None
            else (numeric_bound(first, constants, line), numeric_bound(last, constants, line))
        )
        if low <= high:
            if name == "int" and first is None and (kind is None or kind in INTEGERS):
                resolved = kind or int
                if all(accepts_value(resolved, overflow, item) for item in (low, high)):
                    return Generator(resolved, low, high)
            elif low >= 0:
                return sequence_generator(name, low, high, values, kind, line)
    raise VerificationError(f"Invalid typed generator {directive!r}.", stage="parse", line=line)


def sequence_generator(name, low, high, values, kind, line) -> Generator:
    if name == "bytes" and values is None and kind in {bytes, None}:
        return Generator(bytes, low, high, (0, 255))
    if name == "ascii" and values is None and kind in {str, None}:
        return Generator(str, low, high, (0, 127))
    if name == "buf" and values is not None and kind in {BUFFER, None} and values[0] <= values[1]:
        return Generator(BUFFER, low, high, values)
    raise VerificationError(
        f"Invalid length or element range for {name!r}.", stage="parse", line=line
    )
