"""Bind and execute typed Markdown calls using Python parameter kinds."""

import re
from dataclasses import dataclass
from inspect import BoundArguments, Parameter, Signature

from .document import FunctionSpec
from .examples import FixtureData, checked_cell
from .record_fixtures import comma_parts
from .records import as_python
from .signature import ports_for
from .value_types import Port, Value
from .virtual_host import VirtualHost

CALL = re.compile(r"([A-Za-z_][A-Za-z_0-9]*)\((.*)\)")
KEYWORD = re.compile(r"([A-Za-z_][A-Za-z_0-9]*)\s*=\s*(.*)")


@dataclass(frozen=True)
class Invocation:
    function: str
    args: list[Value]
    kwargs: dict[str, Value]
    ports: dict[str, Port]


def call_parts(text: str) -> tuple[list[str], dict[str, str]]:
    args, kwargs = [], {}
    for part in comma_parts(text):
        if keyword := KEYWORD.fullmatch(part):
            name, value = keyword.groups()
            if name in kwargs or not value:
                raise ValueError(f"Repeated or empty sequence keyword {name!r}.")
            kwargs[name] = value
        elif kwargs:
            raise ValueError("positional arguments precede keyword arguments.")
        else:
            args.append(part)
    return args, kwargs


def bind_invocation(
    signature: Signature, text: str
) -> tuple[list[str], dict[str, str], dict[str, Port], BoundArguments]:
    args, kwargs = call_parts(text)
    ports = ports_for(signature)
    if kwargs.keys() & ports.keys():
        raise ValueError("capability ports are supplied by the runner.")
    return args, kwargs, ports, signature.bind(*args, **kwargs, **ports)


def parse_invocation(
    spec: FunctionSpec, args_text: str, data: FixtureData, line: int
) -> Invocation:
    args, kwargs, ports, bound = bind_invocation(spec.signature, args_text)
    values = {
        name: checked_cell(
            data, raw, spec.signature.parameters[name].annotation, spec.overflow, line
        )
        for name, raw in bound.arguments.items()
        if name not in ports
    }
    positional = [
        values[name]
        for name in list(bound.arguments)[: len(args)]
        if spec.signature.parameters[name].kind
        in {Parameter.POSITIONAL_ONLY, Parameter.POSITIONAL_OR_KEYWORD}
    ]
    return Invocation(
        spec.function.name, positional, {name: values[name] for name in kwargs}, ports
    )


def invoke(call: Invocation, namespace: dict, host: VirtualHost):
    ports = {name: getattr(host, port.parameter) for name, port in call.ports.items()}
    return namespace[call.function](
        *(as_python(arg, namespace) for arg in call.args),
        **{name: as_python(arg, namespace) for name, arg in call.kwargs.items()},
        **ports,
    )
