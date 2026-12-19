"""Parse the supported VerifiedMark expression grammar with Core precedence."""

import re
from collections.abc import Callable

from .arithmetic import negative, operate
from .errors import VerificationError
from .floating import UNSIGNED_DECIMAL
from .indexed import indexed
from .logic import (
    Term,
    byte_literal,
    conditional,
    conjunction,
    is_none,
    literal,
    require,
    sequence_call,
    unary,
)
from .records import (
    IDENTIFIER,
    Enumeration,
    Record,
    Records,
    VariantUnion,
    compare,
    field_access,
    tag,
    unwrap,
)
from .safety import Requirement
from .sequences import PREDICATES, UNARY
from .string_literals import STRING, STRING_TOKEN, decode_string
from .value_types import NamedType, payload_type

TOKEN = re.compile(
    r"[ \t]*("
    + STRING_TOKEN
    + "|"
    + UNSIGNED_DECIMAL
    + r"|0[xX][0-9a-fA-F]+|[0-9]+|[A-Za-z_][A-Za-z_0-9]*|<<|>>|<=|>=|==|!=|\\\||[().,{}:+*/%<>|&^-])"
)
ORDERING = {"<", "<=", ">", ">="}
SYNTAX_TERM = literal(True)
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
    "between": 5,
    "|": 6,
    "^": 7,
    "&": 8,
    "<<": 9,
    ">>": 9,
    "+": 10,
    "-": 10,
    "*": 11,
    "/": 11,
    "%": 11,
}


class Expression:
    def __init__(
        self,
        text: str,
        names: dict[str, Term],
        line: int,
        overflow: str = "unbounded",
        records: Records | None = None,
        *,
        allow_old: bool = False,
        call: Callable[[str, list[Term], int, bool], Term] | None = None,
        truth: Callable[[Term], bool | None] | None = None,
        syntax_only: bool = False,
    ):
        self.names = names
        self.line = line
        self.overflow = overflow
        self.records = {} if records is None else records
        self.allow_old = allow_old
        self.call = call
        self.truth = truth
        self.syntax_only = syntax_only
        self.active = True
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
            tokens.append(match[1].removeprefix("\\") if match[1] == r"\|" else match[1])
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

    def parse_value(self) -> Term:
        term = self.parse_at(1)
        if token := self.tokens[self.cursor]:
            raise VerificationError(f"Unexpected token {token!r}.", stage="parse", line=self.line)
        return term

    def parse(self) -> Term:
        return require(self.parse_value(), bool, self.line)

    def parse_at(self, minimum: int) -> Term:
        left = self.atom()
        equality_seen = False
        while (precedence := PRECEDENCE.get(self.tokens[self.cursor], 0)) >= minimum:
            operator = self.take()
            if operator == "is":
                left = self.variant_predicate(left)
                continue
            if operator in ORDERING:
                left = self.ordering(left, operator, precedence)
                continue
            if operator == "between":
                left = self.between(left, precedence)
                continue
            if operator in {"==", "!="}:
                if equality_seen:
                    raise VerificationError(
                        "Equality does not chain in contracts.", stage="parse", line=self.line
                    )
                equality_seen = True
            right_minimum = precedence if operator == "implies" else precedence + 1
            right = (
                self.branch(right_minimum, left, operator != "or")
                if operator in {"and", "or", "implies"}
                else self.parse_at(right_minimum)
            )
            left = self.binary(operator, left, right)
        return left

    def branch(self, minimum: int, condition: Term, expected: bool) -> Term:
        active = self.active
        if active and self.truth is not None:
            self.active = self.truth(condition) is expected
        try:
            return self.parse_at(minimum)
        finally:
            self.active = active

    def binary(self, operator: str, left: Term, right: Term) -> Term:
        if self.syntax_only:
            return SYNTAX_TERM
        if operator in {"==", "!="}:
            right = byte_literal(right, left.sort, self.line)
            left = byte_literal(left, right.sort, self.line)
            return compare(self.records, operator, left, right, self.line)
        return operate(
            "=>" if operator == "implies" else operator,
            left,
            right,
            self.overflow,
            self.line,
            contract=True,
        )

    def variant_predicate(self, term: Term) -> Term:
        negate = self.tokens[self.cursor] == "not"
        if negate:
            self.take()
        variant = self.identifier()
        if self.syntax_only:
            return SYNTAX_TERM
        definition = self.records.get(term.sort)
        if variant == "None":
            condition = is_none(term)
        elif variant == "Some" and payload_type(term.sort) is not None:
            condition = unary("not", is_none(term))
        elif isinstance(definition, (Enumeration, VariantUnion)):
            condition = definition.is_variant(term, variant, self.line)
        else:
            raise VerificationError(
                "Expected None or a declared variant after is or is not.",
                stage="parse",
                line=self.line,
            )
        return unary("not", condition) if negate else condition

    def ordering(self, left: Term, operator: str, precedence: int) -> Term:
        terms = []
        while True:
            right = self.branch(precedence + 1, conjunction(terms), True)
            terms.append(self.binary(operator, left, right))
            if self.tokens[self.cursor] not in ORDERING:
                return conjunction(terms)
            left = right
            operator = self.take()

    def atom(self) -> Term:
        token = self.take()
        if token in {"-", "not"}:
            operand = self.atom()
            if self.syntax_only:
                return SYNTAX_TERM
            if token == "-":
                return negative(operand, self.overflow, self.line, contract=True)
            return unary(token, operand, self.line)
        term = self.primary(token)
        while self.tokens[self.cursor] == ".":
            self.take()
            name = self.identifier()
            if not self.syntax_only:
                term = field_access(self.records, term, name, self.line)
        return term

    def primary(self, token: str) -> Term:
        if token == "(":
            return self.group()
        if token == "if":
            condition = self.parse_at(1)
            self.expect("then")
            yes = self.branch(1, condition, True)
            self.expect("else")
            no = self.branch(1, condition, False)
            return SYNTAX_TERM if self.syntax_only else conditional(condition, yes, no, self.line)
        if token in PREDICATES | {"len"} and self.tokens[self.cursor] == "(":
            return self.sequence_builtin(token)
        if token in {"tag", "unwrap"} and self.tokens[self.cursor] == "(":
            args = self.arguments()
            if len(args) != 1:
                raise VerificationError(
                    f"{token} requires one argument.", stage="parse", line=self.line
                )
            return self.variant_builtin(token, args[0])
        if token in {"old", "load", "load_u8", "forall"} and self.tokens[self.cursor] == "(":
            return self.indexed_builtin(token)
        if (
            self.tokens[self.cursor] == "."
            and isinstance(definition := self.records.get(NamedType(token)), Enumeration)
            and token not in self.names
        ):
            self.take()
            return definition.member(self.identifier(), self.line)
        return self.named_value(token)

    def variant_builtin(self, token: str, argument: Term) -> Term:
        if self.syntax_only:
            return SYNTAX_TERM
        return (tag if token == "tag" else unwrap)(self.records, argument, self.line)

    def identifier(self) -> str:
        token = self.take()
        if IDENTIFIER.fullmatch(token) is None:
            raise VerificationError(
                f"Expected an identifier, got {token!r}.", stage="parse", line=self.line
            )
        return token

    def named_value(self, token: str) -> Term:
        upcoming = self.tokens[self.cursor]
        if self.syntax_only and upcoming in {"(", "{"} and IDENTIFIER.fullmatch(token):
            return self.construct_record(None)
        if isinstance(record := self.records.get(NamedType(token)), Record) and upcoming in {
            "(",
            "{",
        }:
            return self.construct_record(record)
        if (
            self.call is not None
            and upcoming == "("
            and re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", token)
        ):
            return self.call(token, self.arguments(), self.line, self.active)
        return self.value(token)

    def construct_record(self, record: Record | None) -> Term:
        if self.tokens[self.cursor] == "(":
            arguments = self.arguments()
            return (
                SYNTAX_TERM
                if record is None
                else record.construct(arguments, {}, self.overflow, self.line)
            )
        self.expect("{")
        fields = {}
        while self.tokens[self.cursor] != "}":
            name = self.identifier()
            if name in fields:
                raise VerificationError(
                    "Duplicate record literal field.", stage="parse", line=self.line
                )
            self.expect(":")
            fields[name] = self.parse_at(1)
            if self.tokens[self.cursor] != ",":
                break
            self.take()
        self.expect("}")
        return (
            SYNTAX_TERM
            if record is None
            else record.construct([], fields, self.overflow, self.line)
        )

    def arguments(self) -> list[Term]:
        self.expect("(")
        args = []
        while self.tokens[self.cursor] != ")":
            args.append(self.parse_at(1))
            if self.tokens[self.cursor] != ",":
                break
            self.take()
        self.expect(")")
        return args

    def indexed_builtin(self, token: str) -> Term:
        self.expect("(")
        if token == "forall":
            return self.quantifier()
        if token == "old":
            return self.pre_state()
        target = self.parse_at(1)
        self.expect(",")
        index = self.parse_at(1)
        self.expect(")")
        if self.syntax_only:
            return SYNTAX_TERM
        if token == "load_u8":
            require(target, bytes, self.line)
        return indexed(target, index, self.line)

    def pre_state(self) -> Term:
        if not self.allow_old:
            raise VerificationError(
                "old is only valid in postconditions.", stage="parse", line=self.line
            )
        original = self.names
        self.names = {name: value for name, value in self.names.items() if name != "result"}
        try:
            term = self.parse_at(1)
            self.expect(")")
            return term
        finally:
            self.names = original

    def quantifier(self) -> Term:
        name = self.take()
        if name == "result" or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", name):
            raise VerificationError(
                "Expected a named quantified integer.", stage="parse", line=self.line
            )
        symbol = f"index{self.cursor}"
        self.expect(",")
        lower = self.parse_at(1)
        self.expect(",")
        upper = self.parse_at(1)
        self.expect(",")
        original = self.names
        self.names = {**self.names, name: Term(int, symbol)}
        try:
            body = self.parse_at(1)
            self.expect(")")
        finally:
            self.names = original
        if self.syntax_only:
            return SYNTAX_TERM
        lower, upper = (require(bound, int, self.line) for bound in (lower, upper))
        body = require(body, bool, self.line)
        domain = f"(and (<= {lower.smt} {symbol}) (< {symbol} {upper.smt}))"
        quantify = f"(forall (({symbol} Int)) (=> {domain} "
        safety = tuple(
            Requirement(quantify + check.formula + "))", check.message, check.line)
            for check in body.checks
        )
        return Term(bool, quantify + body.smt + "))", lower.checks + upper.checks + safety)

    def value(self, token: str) -> Term:
        if STRING.fullmatch(token):
            return literal(decode_string(token, self.line))
        if token == "None":
            return literal(None)
        if token in {"true", "false"}:
            return literal(token == "true")
        if re.fullmatch(UNSIGNED_DECIMAL, token):
            return literal(float(token))
        if token[0].isdigit():
            base = 16 if token.lower().startswith("0x") else 10
            try:
                return literal(int(token, base))
            except ValueError as error:
                raise VerificationError(
                    "Contract integer literal is too large.", stage="parse", line=self.line
                ) from error
        if (
            self.syntax_only
            and IDENTIFIER.fullmatch(token)
            and token not in PRECEDENCE.keys() | {"then", "else"}
        ):
            return SYNTAX_TERM
        if token not in self.names:
            raise VerificationError(
                f"Unknown contract name {token!r}.", stage="parse", line=self.line
            )
        return self.names[token]

    def group(self) -> Term:
        term = self.parse_at(1)
        self.expect(")")
        return term

    def between(self, value: Term, precedence: int) -> Term:
        lower = self.parse_at(precedence + 1)
        self.expect("and")
        lower_bound = self.binary("<=", lower, value)
        upper = self.branch(precedence + 1, lower_bound, True)
        return conjunction([lower_bound, self.binary("<=", value, upper)])

    def expect(self, token: str) -> None:
        if self.take() != token:
            raise VerificationError(
                f"Expected {token!r} in contract.", stage="parse", line=self.line
            )

    def sequence_builtin(self, name: str) -> Term:
        args = self.arguments()
        if self.syntax_only:
            count = 1 if name in UNARY or name == "len" else 2
            if len(args) != count:
                raise VerificationError(
                    f"{name} requires {count} argument(s).", stage="parse", line=self.line
                )
            return SYNTAX_TERM
        if len(args) == 2:
            args[1] = byte_literal(args[1], args[0].sort, self.line)
        return sequence_call(name, args, self.line)
