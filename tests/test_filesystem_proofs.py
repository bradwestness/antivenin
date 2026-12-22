"""Path confinement proofs through Antivenin's verification entry point."""

import shutil

import pytest
from verifiedmark import validate_report

from antivenin.verification import run

Z3 = shutil.which("z3")
pytestmark = pytest.mark.skipif(Z3 is None, reason="Z3 is required for filesystem proofs")

HEADER = """# Available

## Permissions

- Only: `fs`

## Behavior

### `available(key: str, *, fs_read: Callable[[str], bytes | None]) -> bool`

- Given `{given}`
"""
SCENARIO = """
#### Scenario: read a staged event

- Given `fs["order7"] = "queued"`
- When `available("order7")`
- Then `returns == true`
- When `available("missing")`
- Then `returns == false`
"""


def verify_path(tmp_path, given, *, body="    return fs_read(key) is not None", scenario=""):
    spec = tmp_path / "available.py.v.md"
    suffix = scenario if scenario else "- Unchecked: `path confinement proof only`\n"
    spec.write_text(HEADER.format(given=given) + suffix)
    spec.with_name("available.py").write_text(
        "from collections.abc import Callable\n\n"
        "def available(key: str, *, fs_read: Callable[[str], bytes | None]) -> bool:\n"
        f"{body}\n"
    )
    report = run([spec], proof=True, z3=Z3)
    assert not validate_report(report)
    return report


def test_bounded_alphanumeric_filesystem_key(tmp_path):
    report = verify_path(
        tmp_path, "1 <= len(key) <= 64 and is_ascii_alphanumeric(key)", scenario=SCENARIO
    )
    assert report["passed"], report["diagnostics"]
    assert report["extensions"]["scenarios_checked"] == 1


def test_alphanumeric_key_can_be_proved_nonempty_at_call(tmp_path):
    report = verify_path(
        tmp_path,
        "is_ascii_alphanumeric(key)",
        body='    if key != "":\n        return fs_read(key) is not None\n    return False',
    )
    assert report["passed"], report["diagnostics"]


@pytest.mark.parametrize(
    ("given", "unsafe"),
    [
        ('is_ascii_alphanumeric(key) and key == ""', ""),
        ('(is_ascii_alphanumeric(key) or key == ":") and key == ":"', ":"),
        ('not is_ascii_alphanumeric(key) and key == ".."', ".."),
    ],
)
def test_path_proof_rejects_unsafe_keys(tmp_path, given, unsafe):
    report = verify_path(tmp_path, given)
    assert report["stage"] == "proof"
    [diagnostic] = report["diagnostics"]
    assert diagnostic["message"] == "Virtual filesystem path may escape its root."
    assert diagnostic["witness"]["inputs"] == {"key": unsafe}


def test_nested_path_uses_general_confinement_proof(tmp_path):
    report = verify_path(tmp_path, 'key == "events/order7"')
    assert report["passed"], report["diagnostics"]


def test_alphanumeric_fact_applies_only_to_the_checked_expression(tmp_path):
    report = verify_path(
        tmp_path,
        'key == "order7" and is_ascii_alphanumeric(key)',
        body='    return fs_read(":" + key) is not None',
    )
    assert report["stage"] == "proof"
    [diagnostic] = report["diagnostics"]
    assert diagnostic["witness"]["inputs"] == {"key": "order7"}
