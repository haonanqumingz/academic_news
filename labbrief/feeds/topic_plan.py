"""Compute the local preview and the actual, bounded public search with the same rules."""

import datetime as dt
import math
import re

from labbrief.feeds.sources import CN, TOPIC_GROUP_SIZE, TOPIC_TERM_LIMIT, _topic_queries, topic_terms
from labbrief.recommendations import semantic


def _translations(word):
    chinese = bool(re.search("[一-鿿]", word))
    forms = [v for v in semantic.equivalent_forms(word)
             if bool(re.search("[一-鿿]", v)) != chinese and (not chinese or len(v) > 3)]
    # Prefer precise English phrases over short abbreviations such as MLIP.
    if chinese:
        forms.sort(key=lambda v: len(v) <= 5)
    return forms[:2]


def _plan(words, bilingual, day):
    primary = topic_terms(words, limit=80 if bilingual else TOPIC_TERM_LIMIT)
    if not bilingual or not primary:
        return primary, [], len(primary), 1, 1
    # Keep translations next to their topics. Rotate a full window once per
    # local day so an automatic retry uses the same plan. Even a long list
    # keeps the existing per-sync budget of at most three requests per provider.
    originals = {word.casefold() for word in primary}
    expanded = []
    for word in primary:
        expanded.append(word)
        expanded.extend(v for v in _translations(word) if v.casefold() not in originals)
    candidates = topic_terms(expanded, limit=len(expanded))
    total = len(candidates)
    batches = math.ceil(total / TOPIC_TERM_LIMIT)
    batch = (day or dt.datetime.now(CN).date()).toordinal() % batches
    terms = candidates
    if batches > 1:
        # User lists are often grouped by project. Search six phrases from
        # each third of the list daily instead of deferring entire projects.
        terms = []
        groups = TOPIC_TERM_LIMIT // TOPIC_GROUP_SIZE
        for i in range(groups):
            group = candidates[i * total // groups:(i + 1) * total // groups]
            offset = batch * len(group) // batches
            terms.extend((group[offset:] + group[:offset])[:TOPIC_GROUP_SIZE])
    added = [term for term in terms if term.casefold() not in originals]
    return terms, added, total, batch + 1, batches


def phrases(words, *, bilingual=False, day=None):
    return _plan(words, bilingual, day)[0]


def preview(words, *, bilingual, day=None):
    result, added, total, batch, batches = _plan(words, bilingual, day)
    return {
        "terms": result,
        "limit": TOPIC_TERM_LIMIT,
        "added": added,
        "batch": batch,
        "batches": batches,
        "total": total,
        "queries": {kind: [q for _, _, q in _topic_queries(kind, result)]
                    for kind in ("openalex", "arxiv")} if result else {},
    }
