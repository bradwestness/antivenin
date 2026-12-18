"""Parse the supported VerifiedMark expression grammar with Core precedence."""

import re

from .errors import VerificationError
from .logic import Term, binary, conjunction, is_none, literal, require, sequence_call, unary
from .sequences import PREDICATES
from .string_literals import STRING, STRING_TOKEN, decode_string

TOKEN = re.compile(
    r"[ \t]*("
    + STRING_TOKEN
    + r"|0[xX][0-9a-fA-F]+|[0-9]+|[A-Za-z_][A-Za-z_0-9]*|<=|>=|==|!=|[(),+*<>-])"
)
ORDERING = {"<", "<=", ">", ">="}
PRECEDENCE = {
    "implies": 1,
    "or": 2,
    "and": 3,
    "==": 4,
    "!=": 4,
    "is": 5,
    "<": 5,
    "<=": 5,
    ">": 5,
    ">=": 5,
    "+": 6,
    "-": 6,
    "*": 7,
}


class Expression:
    def __init__(self, text: str, names: dict[str, Term], line: int):
        self.names = names
        self.line = line
        self.tokens = self.scan(text.strip())
        self.cursor = 0

    def scan(self, text: str) -> list[str]:
        tokens = []
        position = 0
        while position < len(text):
            match = TOKEN.match(text, position)
            if match is None:
                raise VerificationError(
                    f"Unsupported contract syntax near {text[position : position + 20]!r}.",
                    stage="parse",
                    line=self.line,
                )
            tokens.append(match[1])
            position = match.end()
        return [*tokens, ""]

    def take(self) -> str:
        token = self.tokens[self.cursor]
        if not token:
            raise VerificationError(
                "Incomplete contract expression.", stage="parse", line=self.line
            )
        self.cursor += 1
        return token

    def parse(self) -> Term:
        term = self.parse_at(1)
        if token := self.tokens[self.cursor]:
            raise VerificationError(f"Unexpected token {token!r}.", stage="parse", line=self.line)
        return require(term, bool, self.line)

    def parse_at(self, minimum: int) -> Term:
        left = self.atom()
        equality_seen = False
        while (precedence := PRECEDENCE.get(self.tokens[self.cursor], 0)) >= minimum:
            operator = self.take()
            if operator == "is":
                left = self.none_predicate(left)
                continue
            if operator in ORDERING:
                left = self.ordering(left, operator, precedence)
                continue
            if operator in {"==", "!="}:
                if equality_seen:
                    raise VerificationError(
                        "Equality does not chain in contracts.", stage="parse", line=self.line
                    )
                equality_seen = True
            right = self.parse_at(precedence if operator == "implies" else precedence + 1)
            left = binary("=>" if operator == "implies" else operator, left, right, self.line)
        return left

    def none_predicate(self, term: Term) -> Term:
        negate = self.tokens[self.cursor] == "not"
        if negate:
            self.take()
        if self.take() != "None":
            raise VerificationError(
                "Expected None after is or is not.", stage="parse", line=self.line
            )
        condition = is_none(term)
        return unary("not", condition) if negate else condition

    def ordering(self, left: Term, operator: str, precedence: int) -> Term:
        terms = []
        while True:
            right = self.parse_at(precedence + 1)
            terms.append(binary(operator, left, right, self.line))
            if self.tokens[self.cursor] not in ORDERING:
                return conjunction(terms)
            left = right
            operator = self.take()

    def atom(self) -> Term:
        token = self.take()
        if token == "(":
            return self.group()
        if token in {"-", "not"}:
            return unary(token, self.atom(), self.line)
        if STRING.fullmatch(token):
            return literal(decode_string(token, self.line))
        if token in PREDICATES | {"len"} and self.tokens[self.cursor] == "(":
            return self.sequence_builtin(token)
        if token == "None":
            return literal(None)
        if token in {"true", "false"}:
            return literal(token == "true")
        if token[0].isdigit():
            base = 16 if token.lower().startswith("0x") else 10
            try:
                return literal(int(token, base))
            except ValueError as error:
                raise VerificationError(
                    "Contract integer literal is too large.", stage="parse", line=self.line
                ) from error
        if token not in self.names:
            raise VerificationError(
                f"Unknown contract name {token!r}.", stage="parse", line=self.line
            )
        return self.names[token]

    def group(self) -> Term:
        term = self.parse_at(1)
        if self.take() != ")":
            raise VerificationError("Expected ')' in contract.", stage="parse", line=self.line)
        return term

    def sequence_builtin(self, name: str) -> Term:
        self.take()
        args = [self.parse_at(1)]
        while self.tokens[self.cursor] == ",":
            self.take()
            args.append(self.parse_at(1))
        if self.take() != ")":
            raise VerificationError(
                "Expected ')' after predicate arguments.", stage="parse", line=self.line
            )
        return sequence_call(name, args, self.line)
