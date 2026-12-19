"""Validate foreign VerifiedMark attestations and build contract-only callees."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from inspect import Parameter, Signature
from pathlib import Path
from types import NoneType

from verifiedmark import SpecDocument, validate_report

from .constants import constants_for
from .document import FunctionSpec
from .errors import VerificationError
from .modular import Callee, contract_model
from .value_types import IntWidth, Sort
from .wasm_binary import WasmDecodeError, WasmModule, decode_wasm

FOREIGN: dict[str, tuple[str, str]] = {
    ".rs.v.md": ("rust", "verifiedmark-rust/0.2"),
    ".cs.v.md": ("dotnet", "verifiedmark-dotnet/0.2"),
    ".wasm.v.md": ("wasm", "verifiedmark-wasm/0.2"),
    ".trn.v.md": ("wasm", "verifiedmark-wasm/0.2"),
    ".go.v.md": ("core", "verifiedmark-go/0.1"),
    ".ts.v.md": ("core", "verifiedmark-ts/0.1"),
}

FOREIGN_SORTS: dict[str, Sort] = {
    "bool": bool,
    "i32": IntWidth.I32,
    "i64": IntWidth.I64,
    "int": int,
    "f64": float,
    "bytes": bytes,
    "string": str,
    "unit": NoneType,
}


@dataclass(frozen=True)
class AttestedWasm:
    path: Path
    digest: str
    module: WasmModule


@dataclass(frozen=True)
class AttestationBundle:
    base: Path
    entries: tuple[tuple[str, dict], ...]

    def find(self, target: Path, workspace: Path) -> tuple[str, dict] | None:
        matches = [
            (spec, report)
            for spec, report in self.entries
            if _matches_spec(spec, target, self.base, workspace)
        ]
        if len(matches) > 1:
            raise _problem(f"Duplicate attestation entry for {target.name!r}.")
        return matches[0] if matches else None


def _problem(message: str) -> VerificationError:
    return VerificationError(message, stage="dependencies")


def _matches_spec(raw: str, target: Path, base: Path, workspace: Path) -> bool:
    normalized = raw.replace("\\", "/")
    candidate = Path(normalized)
    roots = (candidate,) if candidate.is_absolute() else (base / normalized, workspace / normalized)
    for item in roots:
        try:
            if item.resolve(strict=False) == target:
                return True
        except (OSError, RuntimeError):
            continue
    return False


def load_attestations(path: Path) -> AttestationBundle:
    try:
        resolved = path.resolve(strict=True)
        payload = json.loads(resolved.read_bytes())
    except (OSError, RuntimeError, ValueError) as error:
        raise _problem(f"Could not load attestation bundle {path.name!r}.") from error
    if not isinstance(payload, list):
        raise _problem(f"Attestation bundle {path.name!r} must be a JSON list of receipts.")
    entries = []
    for item in payload:
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("spec"), str)
            or not item["spec"].strip()
            or not isinstance(item.get("report"), dict)
        ):
            raise _problem(f"Malformed receipt entry in attestation bundle {path.name!r}.")
        entries.append((item["spec"], item["report"]))
    return AttestationBundle(resolved.parent, tuple(entries))


def foreign_profile(path: Path) -> tuple[str, str] | None:
    return next((info for suffix, info in FOREIGN.items() if path.name.endswith(suffix)), None)


def strip_foreign_suffix(name: str) -> str:
    for suffix in FOREIGN:
        if name.endswith(suffix):
            return name.removesuffix(suffix)
    return name


def foreign_import_sources(path: Path, root: Path, alias: str) -> set[str]:
    relative = strip_foreign_suffix(path.relative_to(root).as_posix())
    dotted = ".".join(relative.split("/"))
    bare = strip_foreign_suffix(path.name)
    return {alias, "." + alias, dotted, bare, "." + bare}


def attest(
    path: Path,
    raw: bytes,
    workspace: Path,
    profile: str,
    bundle: AttestationBundle | None = None,
) -> AttestedWasm | None:
    bundled = bundle.find(path, workspace) if bundle is not None else None
    if bundled is not None:
        spec_key, report = bundled
    else:
        spec_key, report = "", _load_sidecar(path, workspace)
    digests = attested_digests(report, path, profile)
    digest = _select_digest(digests, path, workspace, spec_key)
    _verify_digest(digest, raw, path)
    if profile == "verifiedmark-wasm/0.2":
        return _attested_wasm_artifact(report, path, workspace, spec_key)
    return None


def _wasm_key(spec_key: str) -> str:
    if not spec_key:
        return ""
    normalized = spec_key.replace("\\", "/")
    for suffix in (".wasm.v.md", ".trn.v.md"):
        if normalized.endswith(suffix):
            return normalized.removesuffix(suffix) + ".wasm"
    return ""


def _read_confined_artifact(wasm_path: Path, workspace: Path) -> bytes:
    try:
        resolved = wasm_path.resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise _problem(f"Missing or unsafe Wasm artifact {wasm_path.name!r}.") from error
    if not resolved.is_relative_to(workspace) or not resolved.is_file():
        raise _problem(f"Missing or unsafe Wasm artifact {wasm_path.name!r}.")
    try:
        return resolved.read_bytes()
    except OSError as error:
        raise _problem(f"Could not read Wasm artifact {wasm_path.name!r}.") from error


def _attested_wasm_artifact(
    report: dict, path: Path, workspace: Path, spec_key: str
) -> AttestedWasm | None:
    extensions = report.get("extensions") or {}
    wasm_path = path.with_name(strip_foreign_suffix(path.name) + ".wasm")
    has_digests = "artifact_digests" in extensions
    sibling_present = wasm_path.exists() or wasm_path.is_symlink()
    if not has_digests and not sibling_present:
        return None
    artifact_digests = extensions.get("artifact_digests")
    if not isinstance(artifact_digests, dict):
        raise _problem(f"Missing or invalid artifact digest for {wasm_path.name!r}.")
    expected = _select_digest(artifact_digests, wasm_path, workspace, _wasm_key(spec_key))
    if not expected:
        raise _problem(f"Missing artifact digest for {wasm_path.name!r}.")
    raw = _read_confined_artifact(wasm_path, workspace)
    _verify_digest(expected, raw, wasm_path)
    try:
        module = decode_wasm(raw)
    except WasmDecodeError as error:
        raise _problem(f"Invalid WebAssembly artifact {wasm_path.name!r}: {error}") from error
    return AttestedWasm(wasm_path, hashlib.sha256(raw).hexdigest(), module)


def _load_sidecar(path: Path, workspace: Path):
    try:
        sidecar = path.with_name(path.name + ".verified.json").resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise _problem(f"Missing or unsafe attestation for {path.name!r}.") from error
    if not sidecar.is_relative_to(workspace) or not sidecar.is_file():
        raise _problem(f"Missing attestation for {path.name!r}.")
    try:
        return json.loads(sidecar.read_bytes())
    except (ValueError, OSError) as error:
        raise _problem(f"Invalid attestation for {path.name!r}.") from error


def _select_digest(digests: dict, path: Path, workspace: Path, spec_key: str) -> str:
    rel = path.relative_to(workspace).as_posix()
    for key in (rel, path.name, spec_key):
        if key and key in digests:
            value = digests[key]
            if not isinstance(value, str):
                raise _problem(f"Invalid content digest for {path.name!r}.")
            return value
    return ""


def _verify_digest(digest: str, raw: bytes, path: Path) -> None:
    algorithm, _, expected = digest.partition(":")
    if algorithm == "sha256":
        actual = hashlib.sha256(raw).hexdigest()
    elif algorithm == "blake3":
        from blake3 import blake3

        actual = blake3(raw).hexdigest()
    else:
        raise _problem(f"No matching content digest for {path.name!r}.")
    if actual != expected:
        raise _problem(f"Attestation digest differs for {path.name!r}.")


def attested_digests(report, path: Path, profile: str) -> dict:
    if isinstance(report, dict) and _valid_receipt_fields(report, profile):
        try:
            if not validate_report(report):
                return report["digests"]
        except (AttributeError, KeyError, TypeError, ValueError):
            pass
    raise _problem(
        f"Attestation for {path.name!r} is malformed, failing, or has the wrong profile."
    )


def _valid_receipt_fields(report: dict, profile: str) -> bool:
    identity = report.get("tool")
    extensions = report.get("extensions", {})
    digests = report.get("digests")
    return (
        isinstance(identity, dict)
        and isinstance(identity.get("name"), str)
        and bool(identity["name"].strip())
        and isinstance(extensions, dict)
        and isinstance(digests, dict)
        and report.get("schema_version") == "verifiedmark-report/0.2"
        and report.get("passed") is True
        and report.get("stage") == "ok"
        and report.get("profile") == profile
        and extensions.get("mode") not in {"check", "prove"}
        and extensions.get("core_conformance") != "partial"
    )


def foreign_function_specs(document: SpecDocument) -> dict[str, FunctionSpec]:
    """Build portable-Core function signatures for a foreign specification."""
    specs: dict[str, FunctionSpec] = {}
    for fn in document.functions:
        if fn.return_type not in FOREIGN_SORTS or any(
            param.type not in FOREIGN_SORTS for param in fn.parameters
        ):
            continue
        params = [
            Parameter(
                param.name,
                Parameter.POSITIONAL_OR_KEYWORD,
                annotation=FOREIGN_SORTS[param.type],
            )
            for param in fn.parameters
        ]
        signature = Signature(params, return_annotation=FOREIGN_SORTS[fn.return_type])
        specs[fn.name] = FunctionSpec(
            fn, signature, [], [], [], [], [], overflow=document.limits.overflow
        )
    return specs


def foreign_exports(document: SpecDocument) -> dict[str, Callee]:
    """Build assume-guarantee callees for portable-Core functions in a foreign spec."""
    constants = constants_for(document)
    exports: dict[str, Callee] = {}
    for name, spec in foreign_function_specs(document).items():
        try:
            exports[name] = contract_model(spec, constants, None)
        except VerificationError:
            continue
    return exports
