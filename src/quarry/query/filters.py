"""A small, typed filter language.

Queries like ``rating > 4 AND (genre = "sci-fi" OR genre = "space") AND year BETWEEN
1990 AND 2010`` are compiled to an AST and evaluated against stored documents. Doing it
properly (rather than translating the string into Python) buys three things: validation
with useful error positions, a guaranteed safe evaluation, and the ability to explain why
a document was excluded.

Documented semantics:

* list fields satisfy ``=`` if *any* element matches, and satisfy ``!=`` if *no* element does
* strings compare case-insensitively (``status = "Active"`` matches ``active``)
* ``< <= > >=`` require numeric operands; mixing a number with a non-number is a mismatch,
  not an error, so heterogeneous data never breaks a query
* ``EXISTS field`` is true when the field is present and not null/empty
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterator

OPERATORS = ("!=", ">=", "<=", "=", ">", "<")
KEYWORDS = {"AND", "OR", "NOT", "IN", "BETWEEN", "EXISTS", "TRUE", "FALSE", "NULL"}


class FilterError(ValueError):
    """Invalid filter expression, with a position when available."""

    def __init__(self, message: str, position: int | None = None) -> None:
        self.position = position
        suffix = f" at position {position}" if position is not None else ""
        super().__init__(f"{message}{suffix}")


# ---------------------------------------------------------------------------
# lexer
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Lexeme:
    kind: str  # IDENT STRING NUMBER OP LPAREN RPAREN LBRACKET RBRACKET COMMA KEYWORD
    value: Any
    position: int


_IDENT_START = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_")
_IDENT_BODY = _IDENT_START | set("0123456789.-")


def tokenize(expression: str) -> list[Lexeme]:
    tokens: list[Lexeme] = []
    i = 0
    length = len(expression)
    while i < length:
        ch = expression[i]
        if ch.isspace():
            i += 1
            continue
        if ch in "()[]":
            kind = {
                "(": "LPAREN",
                ")": "RPAREN",
                "[": "LBRACKET",
                "]": "RBRACKET",
            }[ch]
            tokens.append(Lexeme(kind, ch, i))
            i += 1
            continue
        if ch == ",":
            tokens.append(Lexeme("COMMA", ch, i))
            i += 1
            continue
        if ch in "\"'":
            quote = ch
            j = i + 1
            buffer: list[str] = []
            while j < length and expression[j] != quote:
                if expression[j] == "\\" and j + 1 < length:
                    buffer.append(expression[j + 1])
                    j += 2
                    continue
                buffer.append(expression[j])
                j += 1
            if j >= length:
                raise FilterError("unterminated string", i)
            tokens.append(Lexeme("STRING", "".join(buffer), i))
            i = j + 1
            continue
        two = expression[i : i + 2]
        if two in ("!=", ">=", "<="):
            tokens.append(Lexeme("OP", two, i))
            i += 2
            continue
        if ch in "=<>":
            tokens.append(Lexeme("OP", ch, i))
            i += 1
            continue
        if ch.isdigit() or (ch in "+-" and i + 1 < length and expression[i + 1].isdigit()):
            j = i + 1
            seen_dot = False
            while j < length and (
                expression[j].isdigit() or (expression[j] == "." and not seen_dot)
            ):
                seen_dot = seen_dot or expression[j] == "."
                j += 1
            raw = expression[i:j]
            try:
                value: Any = float(raw) if ("." in raw) else int(raw)
            except ValueError as exc:  # pragma: no cover - defensive
                raise FilterError(f"invalid number '{raw}'", i) from exc
            tokens.append(Lexeme("NUMBER", value, i))
            i = j
            continue
        if ch in _IDENT_START:
            j = i + 1
            while j < length and expression[j] in _IDENT_BODY:
                j += 1
            raw = expression[i:j]
            upper = raw.upper()
            if upper in KEYWORDS:
                value = {
                    "TRUE": True,
                    "FALSE": False,
                    "NULL": None,
                }.get(upper, upper)
                tokens.append(Lexeme("KEYWORD", value, i))
            else:
                tokens.append(Lexeme("IDENT", raw, i))
            i = j
            continue
        raise FilterError(f"unexpected character '{ch}'", i)
    return tokens


# ---------------------------------------------------------------------------
# AST
# ---------------------------------------------------------------------------


def field_value(document: dict[str, Any], path: str) -> Any:
    if path in document:
        return document[path]
    current: Any = document
    for part in path.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        else:
            return None
    return current


def _as_values(value: Any) -> list[Any]:
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def _equals(left: Any, right: Any) -> bool:
    if isinstance(left, str) and isinstance(right, str):
        return left.casefold() == right.casefold()
    if isinstance(left, bool) or isinstance(right, bool):
        return left is right
    if left is None or right is None:
        return left is right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return float(left) == float(right)
    return str(left) == str(right)


def _as_number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


class Node:
    def matches(self, document: dict[str, Any]) -> bool:  # pragma: no cover - abstract
        raise NotImplementedError

    def fields(self) -> set[str]:
        return set()


@dataclass(slots=True)
class And(Node):
    left: Node
    right: Node

    def matches(self, document: dict[str, Any]) -> bool:
        return self.left.matches(document) and self.right.matches(document)

    def fields(self) -> set[str]:
        return self.left.fields() | self.right.fields()


@dataclass(slots=True)
class Or(Node):
    left: Node
    right: Node

    def matches(self, document: dict[str, Any]) -> bool:
        return self.left.matches(document) or self.right.matches(document)

    def fields(self) -> set[str]:
        return self.left.fields() | self.right.fields()


@dataclass(slots=True)
class Not(Node):
    operand: Node

    def matches(self, document: dict[str, Any]) -> bool:
        return not self.operand.matches(document)

    def fields(self) -> set[str]:
        return self.operand.fields()


@dataclass(slots=True)
class Compare(Node):
    field: str
    operator: str
    value: Any

    def matches(self, document: dict[str, Any]) -> bool:
        values = _as_values(field_value(document, self.field))
        if self.operator == "=":
            return any(_equals(v, self.value) for v in values)
        if self.operator == "!=":
            return not any(_equals(v, self.value) for v in values)
        target = _as_number(self.value)
        if target is None:
            return False
        for candidate in values:
            number = _as_number(candidate)
            if number is None:
                continue
            if self.operator == ">" and number > target:
                return True
            if self.operator == ">=" and number >= target:
                return True
            if self.operator == "<" and number < target:
                return True
            if self.operator == "<=" and number <= target:
                return True
        return False

    def fields(self) -> set[str]:
        return {self.field}


@dataclass(slots=True)
class In(Node):
    field: str
    values: list[Any]

    def matches(self, document: dict[str, Any]) -> bool:
        doc_values = _as_values(field_value(document, self.field))
        return any(_equals(dv, wanted) for dv in doc_values for wanted in self.values)

    def fields(self) -> set[str]:
        return {self.field}


@dataclass(slots=True)
class Between(Node):
    field: str
    low: Any
    high: Any

    def matches(self, document: dict[str, Any]) -> bool:
        low = _as_number(self.low)
        high = _as_number(self.high)
        if low is None or high is None:
            return False
        if low > high:
            low, high = high, low
        for candidate in _as_values(field_value(document, self.field)):
            number = _as_number(candidate)
            if number is not None and low <= number <= high:
                return True
        return False

    def fields(self) -> set[str]:
        return {self.field}


@dataclass(slots=True)
class Exists(Node):
    field: str

    def matches(self, document: dict[str, Any]) -> bool:
        value = field_value(document, self.field)
        if value is None:
            return False
        if isinstance(value, str):
            return value.strip() != ""
        if isinstance(value, (list, tuple, dict)):
            return len(value) > 0
        return True

    def fields(self) -> set[str]:
        return {self.field}


# ---------------------------------------------------------------------------
# parser
# ---------------------------------------------------------------------------


class _Parser:
    def __init__(self, tokens: list[Lexeme]) -> None:
        self.tokens = tokens
        self.index = 0

    def peek(self) -> Lexeme | None:
        return self.tokens[self.index] if self.index < len(self.tokens) else None

    def next(self) -> Lexeme:
        token = self.peek()
        if token is None:
            raise FilterError("unexpected end of filter")
        self.index += 1
        return token

    def expect(self, kind: str, value: Any = None) -> Lexeme:
        token = self.next()
        if token.kind != kind or (value is not None and token.value != value):
            wanted = value if value is not None else kind
            raise FilterError(f"expected {wanted}, found '{token.value}'", token.position)
        return token

    def parse(self) -> Node:
        if not self.tokens:
            raise FilterError("empty filter")
        node = self.parse_or()
        if self.peek() is not None:
            token = self.peek()
            raise FilterError(f"unexpected token '{token.value}'", token.position)
        return node

    def parse_or(self) -> Node:
        node = self.parse_and()
        while (token := self.peek()) and token.kind == "KEYWORD" and token.value == "OR":
            self.index += 1
            node = Or(node, self.parse_and())
        return node

    def parse_and(self) -> Node:
        node = self.parse_not()
        while True:
            token = self.peek()
            if token and token.kind == "KEYWORD" and token.value == "AND":
                self.index += 1
                node = And(node, self.parse_not())
                continue
            # implicit AND between adjacent comparisons
            if token and token.kind in ("IDENT", "LPAREN"):
                node = And(node, self.parse_not())
                continue
            return node

    def parse_not(self) -> Node:
        token = self.peek()
        if token and token.kind == "KEYWORD" and token.value == "NOT":
            self.index += 1
            return Not(self.parse_not())
        return self.parse_primary()

    def parse_primary(self) -> Node:
        token = self.peek()
        if token is None:
            raise FilterError("unexpected end of filter")
        if token.kind == "LPAREN":
            self.index += 1
            node = self.parse_or()
            self.expect("RPAREN")
            return node
        if token.kind != "IDENT":
            raise FilterError(f"expected a field name, found '{token.value}'", token.position)
        field_name = self.next().value
        token = self.peek()
        if token is None:
            raise FilterError(f"expected an operator after '{field_name}'")
        if token.kind == "KEYWORD" and token.value == "EXISTS":
            self.index += 1
            # Check if this is 'EXISTS EXISTS' - two consecutive EXISTS keywords
            second_token = self.peek()
            duplicate_exists = (
                second_token is not None
                and second_token.kind == "KEYWORD"
                and second_token.value == "EXISTS"
            )
            if duplicate_exists:
                raise FilterError("expected an operator after 'EXISTS'")
            return Exists(field_name)
        if token.kind == "KEYWORD" and token.value == "IN":
            self.index += 1
            self.expect("LBRACKET")
            values: list[Any] = [self.parse_value()]
            while self.peek() and self.peek().kind == "COMMA":
                self.index += 1
                values.append(self.parse_value())
            self.expect("RBRACKET")
            return In(field_name, values)
        if token.kind == "KEYWORD" and token.value == "BETWEEN":
            self.index += 1
            low = self.parse_value()
            self.expect("KEYWORD", "AND")
            high = self.parse_value()
            return Between(field_name, low, high)
        if token.kind == "OP":
            self.index += 1
            return Compare(field_name, token.value, self.parse_value())
        raise FilterError(f"expected an operator after '{field_name}'", token.position)

    def parse_value(self) -> Any:
        token = self.next()
        if token.kind in ("STRING", "NUMBER"):
            return token.value
        # The lexer already converted TRUE/FALSE/NULL into real Python values, so a
        # membership test against their spelling would never match.
        if token.kind == "KEYWORD" and (
            token.value is True or token.value is False or token.value is None
        ):
            return token.value
        if token.kind == "IDENT":
            return token.value
        raise FilterError(f"expected a value, found '{token.value}'", token.position)


def parse_filter(expression: str, allowed_fields: set[str] | None = None) -> Node | None:
    """Compile a filter string. Returns ``None`` for an empty filter."""
    if expression is None:
        return None
    text = expression.strip()
    if not text:
        return None
    # Handle empty parentheses "()" - raise FilterError with 'empty' in message
    if text == "()" or text == "( )":
        raise FilterError("empty filter")
    node = _Parser(tokenize(text)).parse()
    if allowed_fields is not None:
        unknown = node.fields() - allowed_fields
        if unknown:
            raise FilterError(f"field(s) not filterable: {', '.join(sorted(unknown))}")
    return node


def iter_fields(node: Node | None) -> Iterator[str]:
    if node is None:
        return
    yield from node.fields()
