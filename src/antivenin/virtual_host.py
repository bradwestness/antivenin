"""In-memory Core host services. Requests and paths remain inside each run."""

import random
from dataclasses import dataclass, field

from verifiedmark.syntax import is_safe_relative_path

from .errors import VerificationError


@dataclass(frozen=True)
class Clock:
    ticks: int
    advance: bool = False


@dataclass(frozen=True)
class Row:
    key: int | str
    value: int | bytes | None
    setup: bool = False


@dataclass(frozen=True)
class File:
    path: str
    value: bytes | None
    setup: bool = False


@dataclass(frozen=True)
class Response:
    method: str
    url: str
    status: int | None
    body: bytes | None


@dataclass(frozen=True)
class Request:
    method: str
    url: str
    body: bytes


@dataclass(frozen=True)
class Stdin:
    value: bytes


@dataclass
class VirtualHost:
    clock_ms: int | None = None
    rows: dict[int | str, int | bytes] = field(default_factory=dict)
    rng: random.Random = field(default_factory=lambda: random.Random(0))
    calls: list[str] = field(default_factory=list)
    files: dict[str, bytes] = field(default_factory=dict)
    responses: dict[tuple[str, str], Response] = field(default_factory=dict)
    requests: list[Request] = field(default_factory=list)
    stdin: bytes = b""
    stdout: bytes = b""
    stderr: bytes = b""
    status: int | None = None

    def clock(self) -> int:
        if self.clock_ms is None:
            raise VerificationError(
                "Initialize the virtual clock before using it.", stage="scenario"
            )
        self.calls.append("clock")
        return self.clock_ms

    def load(self, key: int) -> int | None:
        self.calls.append(f"load:{key!r}")
        return self.rows.get(key)

    def store(self, key: int, item: int) -> None:
        self.calls.append(f"store:{key!r}:{item!r}")
        self.rows[key] = item

    def db_get(self, key: str) -> bytes | None:
        self.calls.append(f"db_get:{key!r}")
        return self.rows.get(key)

    def db_put(self, key: str, item: bytes) -> None:
        self.calls.append(f"db_put:{key!r}:{item!r}")
        self.rows[key] = item

    def rand_int(self, low: int, high: int) -> int:
        if low > high:
            raise VerificationError("Virtual RNG range must be ordered.", stage="scenario")
        self.calls.append(f"rand_int:{low}:{high}")
        return self.rng.randint(low, high)

    def fs_read(self, path: str) -> bytes | None:
        self.calls.append(f"fs_read:{path!r}")
        return self.files.get(virtual_path(path))

    def fs_write(self, path: str, data: bytes) -> None:
        self.calls.append(f"fs_write:{path!r}:{data!r}")
        self.files[virtual_path(path)] = data

    def http_request(self, method: str, url: str, body: bytes) -> bytes | None:
        self.calls.append(f"http_request:{method!r}:{url!r}:{body!r}")
        self.requests.append(Request(method, url, body))
        response = self.responses.get((method, url))
        if response is None:
            raise VerificationError(
                "Virtual HTTP request has no registered response.", stage="scenario"
            )
        self.status = response.status
        return response.body

    def http_status(self) -> int | None:
        self.calls.append("http_status")
        return self.status

    def read_stdin(self) -> bytes:
        self.calls.append("read_stdin")
        return self.stdin

    def write_stdout(self, data: bytes) -> None:
        self.calls.append("write_stdout")
        self.stdout += data

    def write_stderr(self, data: bytes) -> None:
        self.calls.append("write_stderr")
        self.stderr += data

    def apply_setup(self, step: Clock | Row | File | Response | Stdin) -> None:
        match step:
            case Clock(ticks=ticks, advance=False):
                self.clock_ms = ticks
            case Stdin(value=data):
                self.stdin = data
            case Row(key=key, value=None, setup=True):
                self.rows.pop(key, None)
            case Row(key=key, value=item, setup=True):
                self.rows[key] = item
            case File(path=path, value=None, setup=True):
                self.files.pop(path, None)
            case File(path=path, value=item, setup=True):
                self.files[path] = item
            case Response(method=method, url=url):
                self.responses[method, url] = step
            case _:
                raise VerificationError("Expected a virtual host setup step.", stage="scenario")


def virtual_path(path: str) -> str:
    if not is_safe_relative_path(path):
        raise VerificationError("Virtual filesystem path escapes its root.", stage="scenario")
    return path.replace("\\", "/")
