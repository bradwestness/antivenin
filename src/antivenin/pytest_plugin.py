"""Opt-in native collection of cases from Markdown specifications."""

from pathlib import Path

import pytest

from .discovery import SUFFIX
from .examples import Example, example_value, matches_example
from .execution import module_namespace
from .scenarios import Scenario, run_scenario
from .verification import check_module


def pytest_collect_file(file_path: Path, parent: pytest.Collector) -> pytest.File | None:
    if file_path.name.endswith(SUFFIX):
        return MarkdownFile.from_parent(parent, path=file_path)
    return None


class MarkdownFile(pytest.File):
    def collect(self):
        module, diagnostics = check_module(self.path)
        if module is None:
            errors = "\n".join(
                f"{d.file or d.spec}:{d.line or 1}: [{d.stage}] {d.message}" for d in diagnostics
            )
            raise self.CollectError(errors)
        if module.examples or module.scenarios:
            namespace = module_namespace(module)
            for example in module.examples:
                yield MarkdownExample.from_parent(
                    self, name=example.id, example=example, namespace=namespace
                )
            for scenario in module.scenarios:
                yield MarkdownScenario.from_parent(
                    self, name=scenario.id, scenario=scenario, namespace=namespace
                )


class MarkdownExample(pytest.Item):
    def __init__(self, *, example: Example, namespace: dict, **kwargs):
        super().__init__(**kwargs)
        self.example = example
        self.namespace = namespace

    def runtest(self):
        actual = example_value(self.namespace, self.example)
        assert matches_example(actual, self.example), (
            f"{self.example.function}{self.example.inputs} returned {actual!r}; "
            f"expected {self.example.expected!r}"
        )

    def reportinfo(self):
        return self.path, self.example.line - 1, self.name


class MarkdownScenario(pytest.Item):
    def __init__(self, *, scenario: Scenario, namespace: dict, **kwargs):
        super().__init__(**kwargs)
        self.scenario = scenario
        self.namespace = namespace

    def runtest(self):
        issue = run_scenario(self.namespace, self.scenario, str(self.path))
        assert issue is None, issue.to_dict() if issue else ""

    def reportinfo(self):
        return self.path, self.scenario.line - 1, self.name
