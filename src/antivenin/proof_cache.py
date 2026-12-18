"""Persist successful SMT obligations for identical checked snapshots."""

import hashlib
import os
import stat
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING

from . import PROFILE, __version__

if TYPE_CHECKING:
    from .verification import CheckedModule


@dataclass(frozen=True)
class ProofCache:
    directory: Path
    solver_digest: str

    def entry(self, scope: str, timeout_ms: int, script: str) -> Path:
        identity = "\0".join(
            ("antivenin-unsat-v1", __version__, PROFILE, self.solver_digest, scope, str(timeout_ms))
        )
        digest = hashlib.sha256(
            f"{identity}\0{script}".encode("utf-8", errors="surrogateescape")
        ).hexdigest()
        return self.directory / f"{digest}.unsat"


def executable_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def snapshot_digest(module: "CheckedModule") -> str:
    modules = {id(module): module}
    stack = [module]
    while stack:
        current = stack.pop()
        for child in (*current.children.values(), *current.linked_modules):
            if id(child) not in modules:
                modules[id(child)] = child
                stack.append(child)
    parts = sorted(
        (item.path.as_posix(), item.digest, item.source_digest) for item in modules.values()
    )
    digest = hashlib.sha256()
    for part in parts:
        digest.update("\0".join(part).encode("utf-8", errors="surrogateescape"))
        digest.update(b"\0")
    for path, fingerprint in sorted(module.dependency_digests):
        digest.update(f"{path}\0{fingerprint}\0".encode("utf-8", errors="surrogateescape"))
    return digest.hexdigest()


def is_proved(entry: Path) -> bool:
    try:
        if not stat.S_ISREG(entry.lstat().st_mode):
            return False
        with entry.open("rb") as stream:
            return stream.read(7) == b"unsat\n"
    except OSError:
        return False


def remember_proof(entry: Path) -> None:
    staged = None
    try:
        entry.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with NamedTemporaryFile(dir=entry.parent, delete=False) as stream:
            staged = Path(stream.name)
            stream.write(b"unsat\n")
        os.replace(staged, entry)
    except OSError:
        # A cache write is optional and must not change the verification verdict.
        pass
    finally:
        if staged is not None:
            with suppress(OSError):
                staged.unlink()
