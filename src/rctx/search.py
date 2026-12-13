"""Deterministic lexical discovery over committed metadata."""

from difflib import SequenceMatcher

from .catalog import discovery
from .model import require, string, tokens


def similarity(term, word):
    if term == word:
        return 95
    if len(term) >= 2 and word.startswith(term):
        return 85
    if len(term) >= 3 and term in word:
        return 78
    if min(len(term), len(word)) >= 4 and abs(len(term) - len(word)) <= 2:
        score = SequenceMatcher(None, term, word, autojunk=False).ratio()
        if score >= 0.76:
            return round(75 * score)
    return 0


def rank(terms, row):
    title = tokens(row["name"])
    if terms == title:
        return 100
    words = set(title + tokens(" ".join([row.get("description", ""), *row.get("tags", [])])))
    scores = [max((similarity(term, word) for word in words), default=0) for term in terms]
    return round(sum(scores) / len(scores), 2) if all(scores) else 0


def search(registry, query, remote=None, namespace=None, tag=None, limit=10):
    terms = tokens(string(query, 2048, "query"))
    require(terms, "Enter a searchable term", "EMPTY_QUERY")
    require(len(terms) <= 128 and 1 <= limit <= 100, "Invalid search limits")
    hits = []
    for row in discovery(registry, remote, namespace):
        if tag is None or tag in row.get("tags", []):
            score = rank(terms, row)
            if score:
                hits.append({**row, "score": score})
    hits.sort(key=lambda row: (-row["score"], row["address"]))
    return {"hits": hits[:limit], "fresh": True, "complete": True}
