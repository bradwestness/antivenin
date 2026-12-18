"""Decode Core scalar constants without executing spec text."""

import ast

from verifiedmark import SpecDocument

from .errors import VerificationError
from .signature import scalar_literal
from .string_literals import STRING, decode_string
from .value_types import Value


def constants_for(document: SpecDocument) -> dict[str, Value]:
    constants = {}
    for constant in document.constants:
        try:
            text = constant.raw_value
            if text in {"true", "false"}:
                constants[constant.name] = text == "true"
            elif STRING.fullmatch(text):
                constants[constant.name] = decode_string(text, constant.line)
            else:
                constants[constant.name] = scalar_literal(ast.parse(text, mode="eval").body)
        except (SyntaxError, VerificationError) as error:
            raise VerificationError(
                f"Unsupported value for constant {constant.name!r}.",
                stage="parse",
                line=constant.line,
            ) from error
    return constants
