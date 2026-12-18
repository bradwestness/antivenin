"""Deterministic Core fuzz inputs with reproducible endpoint samples."""

import random
import re
from dataclasses import dataclass

from verifiedmark.syntax import FUZZ_HEAD_RE, unwrap_backticks

from .arithmetic import accepts_value
from .errors import VerificationError
from .record_fixtures import comma_parts
from .value_types import BUFFER, INTEGERS, OPTIONALS, Sort, Value

RANGE = re.compile(r"(int|bytes|ascii|buf)\((-?\d+)\.\.=(-?\d+)(?:\s*,\s*(-?\d+)\.\.=(-?\d+))?\)")


def fuzz_heading(text: str, line: int) -> tuple[str, dict[str, str]]:
    match = FUZZ_HEAD_RE.fullmatch(text)
    if match is None:
        raise VerificationError("Malformed Fuzz heading.", stage="parse", line=line)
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
    return f"#### Fuzz ({match[1]} runs)", specs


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

    def sample(self, seed: int, randomizer: random.Random) -> Value:
        count = (self.low, self.high)[seed] if seed < 2 else randomizer.randint(self.low, self.high)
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


def parse_generator(directive: str, kind: Sort | None, line: int, overflow: str) -> Generator:
    kind = OPTIONALS.get(kind, kind)
    if directive == "bool" and kind in {bool, None}:
        return Generator(bool, 0, 1)
    if match := RANGE.fullmatch(directive):
        name, lo, hi, first, last = match.groups()
        low, high = int(lo), int(hi)
        if low <= high:
            if name == "int" and first is None and (kind is None or kind in INTEGERS):
                resolved = kind or int
                if all(accepts_value(resolved, overflow, item) for item in (low, high)):
                    return Generator(resolved, low, high)
            elif low >= 0:
                return sequence_generator(name, low, high, first, last, kind, line)
    raise VerificationError(f"Invalid typed generator {directive!r}.", stage="parse", line=line)


def sequence_generator(name, low, high, first, last, kind, line) -> Generator:
    if name == "bytes" and first is None and kind in {bytes, None}:
        return Generator(bytes, low, high, (0, 255))
    if name == "ascii" and first is None and kind in {str, None}:
        return Generator(str, low, high, (0, 127))
    if name == "buf" and first is not None and kind in {BUFFER, None} and int(first) <= int(last):
        return Generator(BUFFER, low, high, (int(first), int(last)))
    raise VerificationError(
        f"Invalid length or element range for {name!r}.", stage="parse", line=line
    )
