"""Advanced search features."""

import re
import math
from collections import Counter


def tfidf_ranking(documents, query):
    """TF-IDF based document ranking."""
    query_terms = query.lower().split()
    doc_scores = []
    for doc in documents:
        text = (doc.get("title", "") + " " + doc.get("content", "")).lower()
        score = 0
        for term in query_terms:
            tf = text.count(term) / max(1, len(text.split()))
            idf = math.log(len(documents) / max(1, sum(1 for d in documents if term in (d.get("title", "") + " " + d.get("content", "")).lower())))
            score += tf * idf
        doc_scores.append({"id": doc.get("id"), "score": round(score, 4)})
    return sorted(doc_scores, key=lambda x: x["score"], reverse=True)


def fuzzy_search(documents, query, threshold=0.6):
    """Fuzzy search with edit distance."""
    def edit_distance(s1, s2):
        if len(s1) < len(s2):
            return edit_distance(s2, s1)
        if len(s2) == 0:
            return len(s1)
        prev = range(len(s2) + 1)
        for i, c1 in enumerate(s1):
            curr = [i + 1]
            for j, c2 in enumerate(s2):
                curr.append(min(prev[j + 1] + 1, curr[j] + 1, prev[j] + (c1 != c2)))
            prev = curr
        return prev[len(s2)]

    results = []
    for doc in documents:
        text = (doc.get("title", "") + " " + doc.get("content", "")).lower()
        words = text.split()
        best_score = 0
        for word in words:
            dist = edit_distance(query.lower(), word)
            max_len = max(len(query), len(word))
            similarity = 1 - (dist / max_len) if max_len > 0 else 0
            best_score = max(best_score, similarity)
        if best_score >= threshold:
            results.append({"id": doc.get("id"), "score": round(best_score, 3)})
    return sorted(results, key=lambda x: x["score"], reverse=True)


def faceted_search(documents, filters):
    """Filter documents by multiple facets."""
    results = documents
    for field, value in filters.items():
        if isinstance(value, list):
            results = [d for d in results if d.get(field) in value]
        else:
            results = [d for d in results if d.get(field) == value]
    return results


def search_suggestions(documents, prefix, limit=5):
    """Generate search suggestions based on document content."""
    words = set()
    for doc in documents:
        text = (doc.get("title", "") + " " + doc.get("content", "")).lower()
        for word in text.split():
            if word.startswith(prefix.lower()) and len(word) > len(prefix):
                words.add(word)
    return sorted(list(words))[:limit]


def relevance_feedback(documents, relevant_ids, query):
    """Rocchio algorithm for relevance feedback."""
    # Simplified: boost scores of relevant documents
    alpha, beta = 1.0, 0.75
    results = []
    for doc in documents:
        base_score = 1.0 if any(term in (doc.get("title", "") + " " + doc.get("content", "")).lower() for term in query.lower().split()) else 0
        if doc.get("id") in relevant_ids:
            base_score += beta
        results.append({"id": doc.get("id"), "score": round(base_score, 3)})
    return sorted(results, key=lambda x: x["score"], reverse=True)