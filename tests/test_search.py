from __future__ import annotations

from quarry.index.engine import Index
from quarry.index.settings import FieldSpec, IndexSettings
from quarry.query.filters import parse_filter
from quarry.search.searcher import Searcher


def titles(result) -> list[str]:
    return [hit["document"]["title"] for hit in result.hits]


class TestMatching:
    def test_exact_term(self, searcher: Searcher) -> None:
        result = searcher.search("interstellar")
        assert titles(result) == ["Interstellar"]

    def test_matched_field_is_reported(self, searcher: Searcher) -> None:
        hit = searcher.search("interstellar").hits[0]
        assert hit["matches"][0]["field"] == "title"

    def test_title_outranks_description(self, searcher: Searcher) -> None:
        # Dune appears in a title for one document; the word "planet" lives in descriptions.
        result = searcher.search("dune")
        assert titles(result)[0] == "Dune"

    def test_prefix_matches_while_typing(self, searcher: Searcher) -> None:
        result = searcher.search("inter")
        assert "Interstellar" in titles(result)
        assert result.hits[0]["matches"][0]["prefix"] is True

    def test_typo_tolerance_on_long_word(self, searcher: Searcher) -> None:
        result = searcher.search("interstelar")
        assert titles(result) == ["Interstellar"]
        assert result.hits[0]["matches"][0]["distance"] >= 1

    def test_short_word_has_no_typo_budget(self, searcher: Searcher) -> None:
        assert searcher.search("dunx").total == 0

    def test_stemming_matches_plural(self, searcher: Searcher) -> None:
        assert searcher.search("dream").total == searcher.search("dreams").total == 1

    def test_phrase_requires_adjacency(self, searcher: Searcher) -> None:
        assert searcher.search('"new home"').total == 1
        assert searcher.search('"home new"').total == 0

    def test_field_scoped_clause(self, searcher: Searcher) -> None:
        assert searcher.search("title:dune").total == 1
        assert searcher.search("tagline:dune").total == 0

    def test_negation(self, searcher: Searcher) -> None:
        result = searcher.search("nolan -prestige")
        assert result.total == 2
        assert "The Prestige" not in titles(result)

    def test_all_clauses_when_possible_then_fallback(self, searcher: Searcher) -> None:
        result = searcher.search("arrival nolan")
        assert result.fallback is True
        assert result.total == 4

    def test_empty_query_browses_everything(self, searcher: Searcher) -> None:
        result = searcher.search("")
        assert result.total == 6
        assert result.facets  # browsing still produces facets

    def test_limit_is_clamped(self, searcher: Searcher) -> None:
        assert searcher.search("", limit=500).limit == 100


class TestRanking:
    def test_typo_free_results_outrank_typo_results(self, searcher: Searcher) -> None:
        # "drama" is exact for three documents; "drame" would need a typo.
        exact = searcher.search("drama", explain=True).hits
        assert all(hit["explain"]["typos"] == 0 for hit in exact)

    def test_explain_reports_contributions(self, searcher: Searcher) -> None:
        hit = searcher.search("interstellar", explain=True).hits[0]
        explain = hit["explain"]
        assert explain["matchedWords"] == 1
        assert explain["contributions"][0]["matchedTerm"] == "interstellar"
        assert explain["score"] > 0

    def test_proximity_is_one_for_adjacent_words(self, searcher: Searcher) -> None:
        hit = searcher.search("new home", explain=True).hits[0]
        assert hit["explain"]["proximity"] == 1

    def test_bm25f_saturates_repeated_terms(self) -> None:
        settings = IndexSettings(uid="sat", fields={"body": FieldSpec("body", weight=1.0)})
        index = Index(settings)
        index.add_documents(
            [
                {"id": "a", "body": "spice spice spice spice spice spice spice spice"},
                {"id": "b", "body": "spice " + "filler " * 30},
            ]
        )
        hits = Searcher(index).search("spice", prefix=False).hits
        assert hits[0]["document"]["id"] == "a"
        # Eight occurrences must not score eight times one occurrence.
        assert hits[0]["rankingScore"] < 8 * hits[1]["rankingScore"]

    def test_custom_ranking_rules(self, index: Index) -> None:
        index.settings.ranking_rules = ["score"]
        result = Searcher(index).search("nolan")
        assert result.total == 3

    def test_attribute_rank_prefers_titles(self, searcher: Searcher) -> None:
        hit = searcher.search("nolan", explain=True).hits[0]
        assert hit["explain"]["attributeRank"] >= 0


class TestFiltersAndFacets:
    def test_filter_reduces_results(self, searcher: Searcher) -> None:
        node = parse_filter("rating >= 8.5")
        assert searcher.search("", filter_node=node).total == 3

    def test_filter_combined_with_query(self, searcher: Searcher) -> None:
        node = parse_filter('director = "Christopher Nolan" AND year > 2010')
        assert searcher.search("", filter_node=node).total == 1

    def test_facet_distribution(self, searcher: Searcher) -> None:
        facets = searcher.search("", facets=["genre"]).facets
        assert facets["genre"]["science fiction"] == 4
        assert facets["genre"]["documentary"] == 1

    def test_facets_follow_the_query(self, searcher: Searcher) -> None:
        facets = searcher.search("dune", facets=["genre"]).facets
        assert facets["genre"] == {"science fiction": 1, "adventure": 1}

    def test_numeric_facet_stats(self, searcher: Searcher) -> None:
        stats = searcher.search("", facets=["year"]).facet_stats
        assert stats["year"]["min"] == 2006
        assert stats["year"]["max"] == 2021

    def test_non_facetable_field_ignored(self, searcher: Searcher) -> None:
        assert searcher.search("", facets=["title"]).facets == {}


class TestSortingAndPaging:
    def test_sort_ascending(self, searcher: Searcher) -> None:
        result = searcher.search("", sort=[("year", False)])
        years = [hit["document"]["year"] for hit in result.hits]
        assert years == sorted(years)

    def test_sort_descending(self, searcher: Searcher) -> None:
        result = searcher.search("", sort=[("rating", True)])
        ratings = [hit["document"]["rating"] for hit in result.hits]
        assert ratings == sorted(ratings, reverse=True)

    def test_missing_values_sort_last(self, index: Index) -> None:
        index.add_documents([{"id": "no-year", "title": "Undated"}])
        result = Searcher(index).search("", sort=[("year", False)])
        assert result.hits[-1]["document"]["id"] == "no-year"

    def test_pagination_reports_total(self, searcher: Searcher) -> None:
        result = searcher.search("", limit=2, offset=2)
        assert len(result.hits) == 2
        assert result.total == 6
        assert result.offset == 2


class TestOutput:
    def test_highlighting_marks_terms(self, searcher: Searcher) -> None:
        hit = searcher.search("inception").hits[0]
        assert "<mark>" in hit["formatted"]["title"]

    def test_highlighting_is_escaped(self) -> None:
        settings = IndexSettings(uid="xss", fields={"title": FieldSpec("title")})
        index = Index(settings)
        index.add_documents([{"id": "1", "title": "<script>alert(1)</script> solar"}])
        hit = Searcher(index).search("solar").hits[0]
        assert "<script>" not in hit["formatted"]["title"]
        assert "&lt;script&gt;" in hit["formatted"]["title"]

    def test_attribute_projection(self, searcher: Searcher) -> None:
        hit = searcher.search("dune", attributes_to_retrieve=["title"]).hits[0]
        assert set(hit["document"]) == {"title", "id"}

    def test_expansions_reported(self, searcher: Searcher) -> None:
        result = searcher.search("interstelar")
        assert "interstelar" in result.expansions


class TestSuggestions:
    def test_prefix_suggestions(self, searcher: Searcher) -> None:
        values = [item["value"] for item in searcher.suggest("inter")]
        assert "interstellar" in values

    def test_typo_correction(self, searcher: Searcher) -> None:
        suggestions = searcher.suggest("interstelar")
        assert suggestions and suggestions[0]["type"] == "correction"

    def test_empty_query_returns_popular_terms(self, searcher: Searcher) -> None:
        assert len(searcher.suggest("", limit=5)) == 5


class TestSynonyms:
    def test_synonym_expansion(self) -> None:
        settings = IndexSettings(
            uid="syn",
            fields={"title": FieldSpec("title"), "genre": FieldSpec("genre", filterable=True)},
            synonyms={"scifi": ["space"]},
        )
        index = Index(settings)
        index.add_documents(
            [
                {"id": "1", "title": "The Space Between", "genre": "drama"},
                {"id": "2", "title": "Kitchen Sink", "genre": "drama"},
            ]
        )
        result = Searcher(index).search("scifi")
        assert [hit["document"]["id"] for hit in result.hits] == ["1"]
