"""Validate foreign VerifiedMark attestations and build contract-only callees."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from inspect import Parameter, Signature
from pathlib import Path
from types import NoneType

from verifiedmark import SpecDocument, validate_report
from verifiedmark.syntax import is_safe_relative_path

from . import CORE
from .constants import constants_for
from .document import FunctionSpec
from .errors import VerificationError
from .modular import Callee, contract_model
from .value_types import IntWidth, Sort
from .wasm_binary import WasmDecodeError, WasmModule, decode_wasm

FOREIGN: dict[str, tuple[str, str]] = {
    ".rs.v.md": ("rust", "verifiedmark-rust/"),
    ".cs.v.md": ("dotnet", "verifiedmark-dotnet/"),
    ".wasm.v.md": ("wasm", "verifiedmark-wasm/"),
    ".trn.v.md": ("wasm", "verifiedmark-wasm/"),
    ".go.v.md": ("core", "verifiedmark-go/"),
    ".ts.v.md": ("core", "verifiedmark-ts/"),
}

SUPPORTED_REPORT_SCHEMAS = frozenset(
    {"verifiedmark-report/0.5", "verifiedmark-report/0.4", "verifiedmark-report/0.3"}
)
SUPPORTED_CORES = frozenset({CORE, "verifiedmark-core/0.4", "verifiedmark-core/0.3"})

SUPPORTED_WASM_ABIS = frozenset({"wasm-core-v1", "wasm-core-i64"})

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
class AttestedForeign:
    overflow: str
    capabilities: frozenset[str]
    wasm: AttestedWasm | None = None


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


def compatible_foreign_overflow(owner: str, target: str) -> bool:
    return owner == target or (owner == "unbounded" and target == "checked")


def attest(
    path: Path,
    raw: bytes,
    workspace: Path,
    profile: str,
    bundle: AttestationBundle | None = None,
) -> AttestedForeign:
    bundled = bundle.find(path, workspace) if bundle is not None else None
    if bundled is not None:
        spec_key, report = bundled
        receipt_base = bundle.base
    else:
        spec_key, report = "", _load_sidecar(path, workspace)
        receipt_base = path.parent
    _validate_receipt(report, path, profile)
    entry = _select_evidence(report["evidence"], path, receipt_base, workspace, spec_key)
    _verify_evidence_header(entry, path, raw, profile, report["profile"])
    if digests := report.get("digests"):
        digest = _select_digest(digests, path, workspace, spec_key)
        if digest:
            _verify_digest(digest, raw, path)
    _verify_checked_inputs(entry["checked_inputs"], path, receipt_base, workspace)
    overflow, capabilities = _effective_policy(entry["effective_policy"], path)
    wasm = (
        _attested_wasm_artifact(entry, path, receipt_base, workspace)
        if profile.startswith("verifiedmark-wasm/")
        else None
    )
    return AttestedForeign(overflow=overflow, capabilities=capabilities, wasm=wasm)


def _select_evidence(
    evidence: list[dict], path: Path, receipt_base: Path, workspace: Path, spec_key: str
) -> dict:
    matches = [
        item
        for item in evidence
        if _matches_spec(item["spec"], path, receipt_base, workspace)
        or (spec_key and item["spec"] == spec_key)
    ]
    if not matches:
        raise _problem(f"Missing federation evidence for {path.name!r}.")
    if len(matches) > 1:
        raise _problem(f"Ambiguous federation evidence for {path.name!r}.")
    return matches[0]


def _verify_evidence_header(
    entry: dict, path: Path, raw: bytes, profile: str, report_profile: str
) -> None:
    if entry["eligible"] is not True:
        raise _problem(f"Ineligible federation evidence for {path.name!r}.")
    if entry["core"] not in SUPPORTED_CORES:
        raise _problem(
            f"Unsupported Core version {entry['core']!r} in federation evidence for {path.name!r}."
        )
    if not entry["profile"].startswith(profile) or entry["profile"] != report_profile:
        raise _problem(
            f"Mismatched profile {entry['profile']!r} in federation evidence for {path.name!r}."
        )
    _verify_digest(entry["spec_digest"], raw, path)


def _effective_policy(policy: dict, path: Path) -> tuple[str, frozenset[str]]:
    overflow = policy["overflow"]
    perms = policy["permissions"]
    mode = perms["mode"]
    if mode == "unspecified":
        raise _problem(f"Unspecified effective permissions in evidence for {path.name!r}.")
    declared = {cap.lower() for cap in perms["capabilities"]}
    denied = {cap.lower() for cap in perms.get("denied", ())}
    if declared == {"pure"}:
        capabilities: frozenset[str] = frozenset()
    elif "pure" in declared:
        raise _problem(f"Invalid permissions in evidence for {path.name!r}.")
    else:
        capabilities = frozenset(declared - denied)
    return overflow, capabilities


def _resolve_confined_input(
    raw_rel: str, receipt_base: Path, spec_dir: Path, workspace: Path, kind: str
) -> Path:
    if not is_safe_relative_path(raw_rel, allow_parent=True):
        raise _problem(f"Unsafe {kind} path {raw_rel!r}.")
    normalized = raw_rel.replace("\\", "/")
    for root in (workspace, receipt_base, spec_dir):
        candidate = root / normalized
        if not (candidate.exists() or candidate.is_symlink()):
            continue
        try:
            resolved = candidate.resolve(strict=True)
        except (OSError, RuntimeError) as error:
            raise _problem(f"Missing or unsafe {kind} {raw_rel!r}.") from error
        if resolved.is_relative_to(workspace) and resolved.is_file():
            return resolved
        raise _problem(f"Missing or unsafe {kind} {raw_rel!r}.")
    raise _problem(f"Missing or unsafe {kind} {raw_rel!r}.")


def _verify_checked_inputs(
    checked_inputs: dict, path: Path, receipt_base: Path, workspace: Path
) -> None:
    if not checked_inputs:
        raise _problem(f"Federation evidence for {path.name!r} has empty checked_inputs.")
    for rel, expected in checked_inputs.items():
        resolved = _resolve_confined_input(
            rel, receipt_base, path.parent, workspace, "checked input"
        )
        try:
            content = resolved.read_bytes()
        except OSError as error:
            raise _problem(f"Could not read checked input {rel!r}.") from error
        _verify_digest(expected, content, resolved, label="Checked input")


def _attested_wasm_artifact(
    entry: dict, path: Path, receipt_base: Path, workspace: Path
) -> AttestedWasm | None:
    artifact = entry.get("artifact")
    sibling = path.with_name(strip_foreign_suffix(path.name) + ".wasm")
    if artifact is None:
        if sibling.exists() or sibling.is_symlink():
            raise _problem(f"Missing artifact digest in federation evidence for {sibling.name!r}.")
        return None
    if artifact["abi"] not in SUPPORTED_WASM_ABIS:
        raise _problem(
            f"Unsupported WebAssembly artifact ABI {artifact['abi']!r} for {path.name!r}."
        )
    wasm_path = _resolve_confined_input(
        artifact["path"], receipt_base, path.parent, workspace, "Wasm artifact"
    )
    if wasm_path.suffix != ".wasm":
        raise _problem(f"Unsupported Wasm artifact path {artifact['path']!r}.")
    try:
        raw = wasm_path.read_bytes()
    except OSError as error:
        raise _problem(f"Could not read Wasm artifact {wasm_path.name!r}.") from error
    _verify_digest(artifact["digest"], raw, wasm_path, label="Artifact")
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


def _verify_digest(digest: str, raw: bytes, path: Path, *, label: str = "Attestation") -> None:
    algorithm, _, expected = digest.partition(":")
    if algorithm == "sha256":
        actual = hashlib.sha256(raw).hexdigest()
    elif algorithm == "blake3":
        from blake3 import blake3

        actual = blake3(raw).hexdigest()
    else:
        raise _problem(f"No matching {label.lower()} digest for {path.name!r}.")
    if actual != expected:
        raise _problem(f"{label} digest differs for {path.name!r}.")


def _validate_receipt(report: object, path: Path, profile: str) -> None:
    if isinstance(report, dict) and _valid_receipt_fields(report, profile):
        try:
            if not validate_report(report):
                return
        except (AttributeError, KeyError, TypeError, ValueError):
            pass
    raise _problem(
        f"Attestation for {path.name!r} is malformed, failing, or has the wrong profile."
    )


def _valid_receipt_fields(report: dict, profile: str) -> bool:
    identity = report.get("tool")
    extensions = report.get("extensions") if "extensions" in report else {}
    digests = report.get("digests") if "digests" in report else {}
    evidence = report.get("evidence")
    return (
        isinstance(identity, dict)
        and isinstance(identity.get("name"), str)
        and bool(identity["name"].strip())
        and isinstance(extensions, dict)
        and isinstance(digests, dict)
        and isinstance(evidence, list)
        and bool(evidence)
        and report.get("schema_version") in SUPPORTED_REPORT_SCHEMAS
        and report.get("passed") is True
        and report.get("stage") == "ok"
        and isinstance(report.get("profile"), str)
        and report["profile"].startswith(profile)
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
