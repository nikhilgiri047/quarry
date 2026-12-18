from __future__ import annotations

import pytest

from quarry.text.analyzer import ENGLISH_STOP_WORDS, Analyzer, fold
from quarry.text.stemmer import fold_suffixes
from quarry.text.typo import distance, edit_weight, max_typos, prefix_distance


class TestFolding:
    def test_diacritics_removed(self) -> None:
        assert fold("Résumé") == "resume"

    def test_casefolded(self) -> None:
        assert fold("SCIENCE Fiction") == "science fiction"

    def test_ligature_and_sharp_s(self) -> None:
        assert fold("Straße") == "strasse"


class TestAnalyzer:
    def test_positions_skip_stop_words_but_keep_gaps(self) -> None:
        analyzer = Analyzer(stemming=False)
        tokens = analyzer.analyze("the solar wind")
        assert [token.term for token in tokens] == ["solar", "wind"]
        assert [token.position for token in tokens] == [1, 2]

    def test_offsets_refer_to_original_text(self) -> None:
        analyzer = Analyzer(stemming=False)
        text = "Résumé reading"
        token = analyzer.analyze(text)[0]
        assert text[token.start : token.end] == "Résumé"

    def test_stop_words_can_be_kept(self) -> None:
        analyzer = Analyzer()
        tokens = analyzer.analyze("the solar wind", drop_stop_words=False)
        assert [token.term for token in tokens] == ["the", "solar", "wind"]

    def test_no_stop_words_configuration(self) -> None:
        analyzer = Analyzer(stop_words=frozenset())
        assert "the" in analyzer.terms("the solar wind")

    def test_cjk_emits_unigrams_and_bigrams(self) -> None:
        analyzer = Analyzer(stemming=False)
        terms = analyzer.terms("東京の天気")
        assert "東" in terms and "東京" in terms
        assert "天" in terms and "天気" in terms

    def test_numbers_are_indexed(self) -> None:
        analyzer = Analyzer()
        assert "2021" in analyzer.terms("released in 2021")

    def test_stemming_is_applied(self) -> None:
        analyzer = Analyzer()
        assert analyzer.terms("batteries") == ["battery"]
        assert analyzer.terms("running") == ["run"]

    def test_empty_text(self) -> None:
        assert Analyzer().analyze("") == []

    def test_stop_word_membership(self) -> None:
        analyzer = Analyzer()
        assert analyzer.is_stop_word("The")
        assert not analyzer.is_stop_word("solar")
        assert "the" in ENGLISH_STOP_WORDS


class TestStemmer:
    @pytest.mark.parametrize(
        ("word", "expected"),
        [
            ("reviews", "review"),
            ("categories", "category"),
            ("boxes", "box"),
            ("running", "run"),
            ("class", "class"),
            ("lens", "len"),
            ("quickly", "quick"),
            ("as", "as"),
        ],
    )
    def test_folds(self, word: str, expected: str) -> None:
        assert fold_suffixes(word) == expected

    def test_make_and_making_agree(self) -> None:
        assert fold_suffixes("make") == fold_suffixes("making")

    def test_idempotent(self) -> None:
        for word in ["battery", "studies", "running", "quick"]:
            once = fold_suffixes(word)
            assert fold_suffixes(once) == once


class TestTypoTolerance:
    def test_identical_words_cost_nothing(self) -> None:
        assert distance("solar", "solar") == 0

    def test_transposition_costs_one(self) -> None:
        assert distance("teh", "the") == 1
        assert distance("stauts", "status") == 1

    def test_first_character_typo_costs_two(self) -> None:
        assert distance("caturday", "saturday", 2) > 2
        assert distance("saturday", "caturday", 2) == 3

    def test_longer_edit_is_capped(self) -> None:
        assert distance("kitten", "sitting", 2) == 3

    def test_length_difference_capped(self) -> None:
        assert distance("a", "abcdef", 2) == 3

    def test_budget_by_length(self) -> None:
        assert max_typos("cat") == 0
        assert max_typos("solar") == 1
        assert max_typos("universal") == 2

    def test_prefix_distance(self) -> None:
        assert prefix_distance("sola", "solar") == 0
        assert prefix_distance("solar", "solaris") == 0
        assert prefix_distance("xyz", "solar") == 3

    def test_prefix_distance_budget(self) -> None:
        assert prefix_distance("sloar", "solar", 1) == 2

    def test_edit_weight_decreases(self) -> None:
        assert edit_weight(0) > edit_weight(1) > edit_weight(2)
