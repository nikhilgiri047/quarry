from __future__ import annotations

import pytest

from quarry.query.filters import FilterError, field_value, parse_filter

DOC = {
    "id": "a",
    "genre": ["science fiction", "drama"],
    "year": 2014,
    "rating": 8.7,
    "streaming": False,
    "director": "Christopher Nolan",
    "meta": {"tag": "classic"},
    "notes": "",
}


def matches(expression: str, document=None) -> bool:
    node = parse_filter(expression)
    assert node is not None
    return node.matches(document or DOC)


class TestValues:
    def test_equality_is_case_insensitive(self) -> None:
        assert matches('director = "christopher nolan"')

    def test_list_field_matches_any_element(self) -> None:
        assert matches('genre = "drama"')
        assert not matches('genre = "horror"')

    def test_inequality_requires_no_element(self) -> None:
        assert matches('genre != "horror"')
        assert not matches('genre != "drama"')

    def test_boolean_equality(self) -> None:
        assert matches("streaming = false")
        assert not matches("streaming = true")

    def test_numeric_comparisons(self) -> None:
        assert matches("year > 2013")
        assert matches("year >= 2014")
        assert not matches("year < 2014")
        assert matches("rating <= 8.7")

    def test_number_against_string_is_a_mismatch_not_an_error(self) -> None:
        assert not matches("director > 5")

    def test_between_inclusive_and_order_insensitive(self) -> None:
        assert matches("year BETWEEN 2010 AND 2020")
        assert matches("year BETWEEN 2020 AND 2010")
        assert not matches("year BETWEEN 1990 AND 2000")

    def test_in_list(self) -> None:
        assert matches('director IN ["Denis Villeneuve", "Christopher Nolan"]')
        assert not matches('director IN ["Nobody"]')

    def test_exists(self) -> None:
        assert matches("director EXISTS")
        assert not matches("notes EXISTS")
        assert not matches("missing EXISTS")

    def test_nested_field_path(self) -> None:
        assert matches('meta.tag = "classic"')
        assert field_value(DOC, "meta.tag") == "classic"
        assert field_value(DOC, "meta.missing") is None


class TestLogic:
    def test_and_or_precedence(self) -> None:
        # OR binds loosest: (year = 1990) OR (year = 2014 AND rating > 8)
        assert matches("year = 1990 OR year = 2014 AND rating > 8")
        assert not matches("year = 1990 OR year = 2014 AND rating > 9")

    def test_parentheses_override_precedence(self) -> None:
        assert not matches("(year = 1990 OR year = 2014) AND rating > 9")

    def test_implicit_and(self) -> None:
        assert matches('director = "Christopher Nolan" year = 2014')

    def test_not(self) -> None:
        assert matches("NOT year = 1990")
        assert not matches("NOT year = 2014")

    def test_nested_parentheses(self) -> None:
        assert matches("((year = 2014))")

    def test_empty_filter_is_none(self) -> None:
        assert parse_filter("") is None
        assert parse_filter("   ") is None


class TestErrors:
    def test_unknown_field_rejected_when_restricted(self) -> None:
        with pytest.raises(FilterError, match="not filterable"):
            parse_filter('nope = "x"', allowed_fields={"year"})

    def test_allowed_fields_pass(self) -> None:
        assert parse_filter("year > 2000", allowed_fields={"year"}) is not None

    def test_double_operator_reports_position(self) -> None:
        with pytest.raises(FilterError) as excinfo:
            parse_filter("year >> 2")
        assert excinfo.value.position == 6

    def test_unterminated_string(self) -> None:
        with pytest.raises(FilterError, match="unterminated"):
            parse_filter('director = "Nolan')

    def test_missing_operator(self) -> None:
        with pytest.raises(FilterError, match="operator"):
            parse_filter("year")

    def test_unexpected_token(self) -> None:
        with pytest.raises(FilterError, match="unexpected token"):
            parse_filter("year > 2000 2001")

    def test_empty_brackets(self) -> None:
        with pytest.raises(FilterError):
            parse_filter("director IN []")

    def test_unbalanced_parenthesis(self) -> None:
        with pytest.raises(FilterError):
            parse_filter("(year > 2000")

    def test_empty_expression(self) -> None:
        with pytest.raises(FilterError, match="empty"):
            parse_filter("()")

    def test_field_access_in_error_message(self) -> None:
        with pytest.raises(FilterError, match="expected an operator"):
            parse_filter("year EXISTS EXISTS")
