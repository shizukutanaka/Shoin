"""Citation extraction and machine verification.

Differentiator (spec REQ-006): hallucinated attributions are mechanically
detectable (arXiv:2412.18004). Four dependency-free, LLM-free checks run on
every generated text:

1. Range check (`validate_citations`): an [S#] number must point at a real
   source. Out-of-range numbers are the narrowest form of citation hallucination.
2. Grounding confirmation (`verify_grounding`): when a cited sentence's wording
   lexically overlaps the source it cites, the citation is *confirmed* — strong
   positive evidence the claim is supported.
3. Mis-numbering detection (`verify_grounding`): when a cited sentence does NOT
   match its cited source but DOES strongly match a *different* source, the
   citation number is very likely wrong — a high-precision error signal.
4. Uncited-assertion detection (`uncited_sentences`): checks 2 and 3 only look
   at sentences that already carry a citation. A hallucinated or unsupported
   claim with *zero* citations anywhere in it is invisible to those checks —
   this scans for exactly that gap (docs/product-review.md priority item #1).
5. Numeric-consistency check (`numeric_mismatches`): checks 2 and 3 compare
   wording, which misses the most common hallucination shape the citation
   literature actually documents (arXiv:2510.20303, ACL-industry CiteFix):
   a correctly-attributed sentence carrying a *fabricated* statistic. A claim
   citing [S1] that asserts a digit string S1 never contains is flagged — the
   highest-precision hallucination signal available without an NLI model.
6. Quote-mismatch check (`quote_mismatches`): a 「…」/"…" span cited to S_n
   but appearing verbatim in a *different* source is exact-string proof the
   number is wrong — folded into `misattributed` (v0.2.187).
7. Degeneration check (`degenerate_spans`): verbatim ≥3× repetition in the
   answer itself — the failure shape small local LLMs are prone to
   (v0.2.188).
8. Unit-consistency check (`unit_mismatches`): the numeric check asks only
   whether a digit string exists; a number present under a DIFFERENT unit
   ("100km" vs "100m", "100億円" vs "100万円") is the same magnitude of
   fabrication and invisible to it (v0.2.190).
9. Negation-polarity check (`negation_mismatches`): a claim mirroring a
   source sentence with the negation flipped ("効果はない" citing "効果は
   ある") scores high bigram overlap and is CONFIRMED by check 2 — only a
   parity count catches the inversion (v0.2.201, extended to antonym/degree
   swaps in v0.2.202).
10. Self-contradiction check (`self_contradictions`): the same flip inside
   the answer itself — "効果はある" early, "効果はない" later. A single-
   contiguous-span difference is required so a different-subject contrast
   ("Aは効果がある。Bは効果がない") stays silent (v0.2.204).

A lexical signal is asymmetric: high overlap reliably *confirms* support, but
low overlap is inconclusive (a correct synonym paraphrase and a true
misattribution both score ~0). So the checks only *assert* what they can stand
behind — confirmation, or a wrong number — and stay silent otherwise rather
than falsely accusing a correctly paraphrased answer.

No aggregate grounding score is emitted: a ratio of confirmed/cited would be
0.0 when all citations are valid synonym paraphrases (inconclusive, not bad),
which contradicts the "stay silent when inconclusive" principle.  The
`confirmed`, `misattributed`, and `uncited` lists are the complete, honest
signal — concrete evidence the user can inspect, not a single opaque number.
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from collections.abc import Iterator
from decimal import Decimal
from fractions import Fraction
from types import MappingProxyType
from typing import NotRequired, TypedDict

from .chunk import (
    _digit_fold,
    _match_fold,
    _sentence_parts,
)

# A citation lives inside square brackets and may combine several sources:
# [S1] / [S1, S2] / [S1; S3] / [S1 and S2] / [S1][S2]. Full-width brackets,
# digits and 'Ｓ' (common from JP-first models) are normalized via NFKC first.
_BRACKET_RE = re.compile(r"\[([^\[\]]+)\]")
_SNUM_RE = re.compile(r"[Ss]\s*(\d+)")

# A cited sentence whose character-bigram overlap with a source reaches this is
# treated as lexically supported by that source. Calibrated for CJK, where
# content words are kanji that survive paraphrase.
CONFIRM_MIN = 0.30
# A citation is flagged mis-numbered only when some *other* source beats the
# cited one by at least this margin — a deliberately wide gap so synonym
# paraphrase (which matches nothing strongly) is never mistaken for a wrong number.
MISMATCH_GAP = 0.20
# An answer citing fewer than this fraction of the sources it was given may be
# ignoring retrieved evidence — a signal the reader should know about, since the
# product's promise is that answers are grounded in *the user's* sources. Shared
# by every surface that reports coverage (Web UI badge, CLI report, Markdown
# export) so the three cannot drift apart on what counts as "low".
COVERAGE_LOW = 0.5

# Phrases the system prompt (qa.py SYSTEM_PROMPT rule 3) instructs the model to use
# when a fact is not in the sources ("state explicitly that it's not in the source,
# do not fill in by guessing"). A sentence containing one of these is the *correct*
# response to missing information, not an unsupported assertion — it must not be
# flagged by uncited_sentences() even though it carries no [S#] citation.
_DISCLAIMER_MARKERS = (
    "記載なし",
    "記載がない",
    "記載がありませ",
    "記載はありませ",
    "記載は見当たら",
    "記載されていませ",
    "記載されていない",
    "言及がありませ",
    "言及はありませ",
    "記述がありませ",
    "記述はありませ",
    "記述されていませ",
    "情報がありませ",
    "明記されていませ",
    "述べられていませ",
    "記されていませ",
    "確認できませ",
    "見つかりませ",
    "not in the source",
    "not mentioned",
    "not found in the source",
    "not stated",
    "not described",
    "not specified",
    "not documented",
    "not provided",
    "not covered",
    "no information",
    "isn't mentioned",
    "aren't mentioned",
    "does not mention",
    "doesn't mention",
)

# Framing sentences describe the answer's own structure ("以下に要点を示します",
# "要点は以下の通りです", "as follows") — they assert nothing about the
# sources, so flagging them as unsupported assertions is a false positive on
# every well-organized answer. The patterns require a structural verb and
# bound the tail tightly, so "以下の通り：効果はある" (framing prefix + real
# claim) does NOT match — only lines that are framing all the way through.
_FRAMING_RE = re.compile(
    r"^(以下|上記|以上|前項|前述|次に)[のにはが：:、]?"
    r"[^。]{0,10}(示し|まとめ|説明|記載|列挙|言及|確認|紹介|報告|述べ)"
    r"[^。]{0,10}。?$"
    r"|^(要点|結論|まとめ|結果)は(以下|上記|前項|前述)の通り(です|である)?。?$"
    r"|^(the following|as follows|in summary|in conclusion|"
    r"as (noted|shown|described|mentioned) (above|below))[^.]{0,30}\.?$",
    re.IGNORECASE,
)

# A line ending in an enumeration-introducing shape scopes the list block that
# follows it: "効果は以下の通り[S1]：\n・効果は高い" cites S1 over the whole
# enumeration, so flagging each item as an unsupported assertion is a false
# positive on the most common LLM list style. Two shapes qualify — a closing
# colon, or the 通り-enumeration forms already recognised by _FRAMING_RE. A
# 。-terminated claim ("効果は高い[S1]。") does NOT introduce a list, and
# "思った通り"-style comparisons don't enumerate either, so the 通り branch
# requires the same enumeration words as _FRAMING_RE.
_LIST_INTRO_RE = re.compile(
    r"(?:[:：]|(?:以下|次|上記|前項|前述)の(?:通り|とおり)(?:です|である|だ|でした)?)"
    r"\s*[。．.、,：:]?\s*$"
)

# Markdown structural lines are not sentences and cannot carry the kind of
# claim uncited_sentences() exists to flag: an ATX heading is a label, a table
# row's cells are fragments (and a |---| separator asserts nothing at all), a
# horizontal rule is pure layout, and a "> " blockquote is itself an
# attribution form. Fenced code blocks are handled separately below since the
# code INSIDE them isn't prose either — both need the same exclusion.
_STRUCTURAL_LINE_RE = re.compile(
    r"^\s*(?:#{1,6}\s|\|.*\|\s*$|[\-*_~]{3,}\s*$|>)"
)
# Fence open/close markers. `in_fence` in uncited_sentences() toggles on these;
# everything between a pair is code, not prose sentences. 0-3 leading spaces
# only (CommonMark): a 4-space-indented ``` is indented-code content, not a
# fence — matching it as one flipped in_fence and swallowed real prose.
_FENCE_RE = re.compile(r"^ {0,3}(?:```|~~~)")
# Indented code blocks (v0.2.217): a 4-space/tab-indented line is ALSO code —
# but only when the previous line is blank (or the block is already open).
# Otherwise the indent is a lazy continuation of a wrapped paragraph
# (CommonMark), so prose with incidental leading spaces stays visible.
_INDENT_CODE_RE = re.compile(r"^(?: {4}|\t)")


def _strip_fences(text: str) -> str:
    """Remove code blocks and their contents — fenced and indented alike,
    since code is not prose: repeated statements or reassigned values inside
    either must not feed the degeneration/self-contradiction signals
    (uncited_sentences() tracks the same boundaries inline for its
    pending-resolution logic). An unterminated fence runs to end-of-file,
    matching Markdown."""
    out: list[str] = []
    in_fence = False
    in_code = False
    prev_blank = True
    for line in text.split("\n"):
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            in_code = False
            prev_blank = False
            continue
        if in_fence:
            continue
        if not line.strip():
            # Blank lines keep an open indented block alive and are kept in
            # the output — every consumer ignores them anyway.
            prev_blank = True
            out.append(line)
            continue
        if _INDENT_CODE_RE.match(line) and (in_code or prev_blank):
            in_code = True
            continue
        in_code = False
        prev_blank = False
        out.append(line)
    return "\n".join(out)

# Common English question-starter words. LLMs asked for "no decoration" often
# omit trailing "?" in list form; these words reliably identify questions.
_EN_QUESTION_STARTERS = frozenset(
    "what how why when where who which does is are was were will would could should can".split()
)


def looks_like_question(text: str) -> bool:
    """Heuristic "is this a question" detector.

    Single source of truth for a check needed in two places — uncited_sentences()
    below (a question asserts nothing, so it must not be flagged as an unsupported
    claim) and studio.py's suggest_questions() (extracting candidate questions from
    LLM output). v0.2.77 through v0.2.79 each independently discovered the other
    call site recognized a question pattern this one didn't (？/か/でしょう/ください,
    one at a time) — three successive partial fixes to two copies of the same
    heuristic drifting apart. Centralizing it here means the two can no longer
    diverge; both call sites now go through this one function.

    NFKC-normalizes first so full-width "？" is treated identically to ASCII "?".
    """
    norm = unicodedata.normalize("NFKC", text)
    if "?" in norm:
        return True
    base = norm.rstrip("。.!?")
    if base.endswith(("か", "ください", "でしょう")):
        return True
    # Strip a trailing contraction ("What's", "Who'd", "What'll") before the
    # lookup — the bare frozenset entries would otherwise never match "what's".
    first_word = norm.split()[0].casefold().split("'")[0] if norm.split() else ""
    return first_word in _EN_QUESTION_STARTERS


class CitationReport(TypedDict):
    cited: list[int]
    invalid: list[int]
    coverage: float
    n_sources: int
    source_map: dict[str, str]
    # Maps "S1" -> actual source DB id. Present when the caller supplies source_ids,
    # absent on old persisted reports — consumers must guard with .get().
    source_id_map: NotRequired[dict[str, int]]
    source_revisions: NotRequired[dict[str, int]]
    # Grounding checks (present only when source bodies are supplied):
    #   confirmed         -> S-numbers whose cited sentence is lexically supported
    #   misattributed     -> S-numbers whose cited sentence clearly belongs elsewhere
    #   numeric_mismatch  -> S-numbers whose cited claim asserts a number the
    #                        source never contains (present only when non-empty)
    #   quote_mismatch    -> S-numbers cited for a verbatim quote that lives in
    #                        a different source; also folded into `misattributed`
    #                        (present only when non-empty)
    #   unit_mismatch     -> S-numbers whose cited claim asserts a number the
    #                        source carries under an incompatible unit
    #                        (present only when non-empty)
    confirmed: NotRequired[list[int]]
    misattributed: NotRequired[list[int]]
    #   misattributed_suggested -> "S#"-keyed map wrong S-number → the source
    #                        the claim actually matches (verbatim provenance
    #                        wins over bigram argmax; v0.2.220)
    misattributed_suggested: NotRequired[dict[str, str]]
    numeric_mismatch: NotRequired[list[int]]
    quote_mismatch: NotRequired[list[int]]
    unit_mismatch: NotRequired[list[int]]
    #   negation_mismatch -> S-numbers whose cited claim mirrors a source
    #                        sentence with the negation polarity flipped
    #                        (present only when non-empty)
    negation_mismatch: NotRequired[list[int]]
    #   self_contradiction -> sentences contradicting an earlier sentence of
    #                        the same answer (present only when non-empty)
    self_contradiction: NotRequired[list[str]]
    # True when the LLM was unreachable and the answer is search-only excerpts.
    # Absent on non-degraded responses and old persisted reports.
    degraded: NotRequired[bool]
    # True when generation ended with finish_reason "length" — the answer hit
    # MAX_TOKENS mid-output. Generation-side signal (not a citation check);
    # absent on complete responses and old persisted reports.
    truncated: NotRequired[bool]
    # Maps "S1" -> excerpt of the text actually retrieved as context for the answer.
    # Allows the UI to show the supporting passage immediately on seal-click without
    # an extra HTTP fetch. Absent on old persisted reports — consumers must guard.
    source_excerpts: NotRequired[dict[str, str]]
    # Maps "S1" -> section breadcrumb (heading path, title-prefix stripped) the
    # excerpt came from, e.g. "光合成のしくみ > 明反応". Lets the UI show WHICH section
    # a citation is grounded in, not just its text. Only present for S-numbers with
    # a non-empty section. Absent on old persisted reports — consumers must guard.
    source_contexts: NotRequired[dict[str, str]]
    # Maps "S1" -> the chunk ids whose text was actually placed in the prompt for
    # that source. Lets the UI mark those exact passages inside the full source
    # text, so a reader can verify the cited wording in its original position
    # instead of trusting a detached excerpt (visual source attribution).
    # Absent on old persisted reports — consumers must guard.
    source_chunk_ids: NotRequired[dict[str, list[int]]]
    # Maps "S1" -> the retrieval-provenance detail of that source's top hit
    # (rrf_bm25_rank / rrf_vec_rank / lex) — WHICH retrieval channel surfaced it.
    # A source found only by vector recall (no bm25 rank, lex==0) is exactly the
    # class unsupported claims come from, so the why-it-surfaced signal belongs
    # next to the what-it-said excerpts. Absent on old persisted reports and
    # degraded reports built without a context — consumers must guard.
    source_detail: NotRequired[dict[str, dict[str, float]]]
    # Sentences that assert content with zero [S#] citations anywhere in them —
    # invisible to verify_grounding(), which only checks already-cited sentences.
    # Present only when n_sources > 0 (nothing to cite against otherwise).
    # Absent on old persisted reports — consumers must guard.
    uncited: NotRequired[list[str]]
    #   uncited_supported -> subset of `uncited` whose claim DOES lexically
    #                        appears in some source — a
    #                        missing-[S#] citation omission, NOT an unsupported
    #                        assertion; the ungrounded remainder is the
    #                        dangerous kind (present only when non-empty)
    uncited_supported: NotRequired[list[str]]
    #   uncited_supported_source -> sentence -> best-matching "S#" the
    #   citation was most likely omitted from
    uncited_supported_source: NotRequired[dict[str, str]]
    # Snippets of verbatim repetition signalling an LLM degeneration loop —
    # answer-internal, so present whenever it fires (no sources needed).
    # Absent on old persisted reports — consumers must guard.
    degenerate: NotRequired[list[str]]


def extract_citations(text: str) -> list[int]:
    """Return the sorted unique source numbers cited in *text*.

    Only S-numbers *inside brackets* count, so a bare "S1" in prose is not a
    false positive, while combined forms like "[S1, S2]" are both captured.
    """
    norm = unicodedata.normalize("NFKC", text or "")
    nums: set[int] = set()
    for span in _BRACKET_RE.findall(norm):
        nums.update(int(m) for m in _SNUM_RE.findall(span))
    return sorted(nums)


def validate_citations(text: str, n_sources: int) -> tuple[list[int], list[int]]:
    """Split citations into (valid, invalid) against *n_sources* real sources."""
    cited = extract_citations(text)
    valid = [c for c in cited if 1 <= c <= n_sources]
    invalid = [c for c in cited if c < 1 or c > n_sources]
    return valid, invalid


def _bigrams(text: str) -> set[str]:
    """Character bigrams of spelling-folded, whitespace-stripped text.

    _match_fold (v0.2.540) converges the spellings retrieval bridges —
    kana script, accents, digit rows, kyujitai, format chars — so an
    answer echoing a source word in a different orthography still
    overlaps it; previously every such pair scored 0 bigram overlap."""
    t = re.sub(r"\s+", "", _match_fold(text))
    if len(t) < 2:
        return set()
    return {t[i : i + 2] for i in range(len(t) - 1)}


def _overlap(claim: set[str], source: set[str]) -> float:
    """Fraction of the claim's bigrams that appear in the source."""
    return len(claim & source) / len(claim) if claim else 0.0


def _evidence_text(text: str) -> str:
    text = re.sub(r"^\s*A\d+:\s*", "", text, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", _match_fold(text)).strip(" .。!?！？、,;；")


def _wording_pattern(claim: str) -> str:
    ascii_word = "abcdefghijklmnopqrstuvwxyz0123456789"
    left = r"(?<![a-z0-9])" if claim[0] in ascii_word else ""
    right = r"(?![a-z0-9])" if claim[-1] in ascii_word else ""
    return left + re.escape(claim) + right


def _contains_wording(claim: str, source: str) -> bool:
    return bool(claim) and re.search(_wording_pattern(claim), source) is not None


_EN_CONTRACTIONS = MappingProxyType({
    "can't": "cannot", "won't": "will not",
    **{f"{aux}n't": f"{aux} not" for aux in (
        "is", "are", "was", "were", "do", "does", "did",
        "could", "would", "should", "has", "have", "had",
    )},
    **{f"{pronoun}'re": f"{pronoun} are" for pronoun in ("you", "we", "they")},
    **{f"{pronoun}'ve": f"{pronoun} have" for pronoun in ("you", "we", "they")},
    "i'm": "i am", "i've": "i have",
})
_EN_CONTRACTION_RE = re.compile(r"\b[a-z]+'[a-z]+\b(?!')")
_EN_DATE_COMMA_RE = re.compile(
    r"^((?:in|on) (?:\d{4}|january|february|march|april|may|june|july|august|"
    r"september|october|november|december|monday|tuesday|wednesday|thursday|"
    r"friday|saturday|sunday)), (?=[a-z])"
)
_JA_REGISTER = (
    ("でした", "だった"), ("です", "だ"), ("である", "だ"),
    ("しました", "した"), ("されました", "された"),
)


def _expand_english_contractions(text: str) -> str:
    return _EN_CONTRACTION_RE.sub(
        lambda m: _EN_CONTRACTIONS.get(m[0], m[0]), text.replace("’", "'")
    )


def _light_wording(wording: str) -> str:
    wording = wording.replace("“", '"').replace("”", '"')
    if any(mark in wording for mark in ('"', "「", "」", "『", "』")):
        return wording
    wording = _expand_english_contractions(wording)
    wording = _EN_DATE_COMMA_RE.sub(r"\1 ", wording)
    for polite, plain in _JA_REGISTER:
        if wording.endswith(polite):
            return wording[:-len(polite)] + plain
    return wording


def _segment_claims(norm: str, valid: list[int]) -> dict[int, list[str]]:
    """Attribute each citation to the clause-text that precedes it.

    A sentence carrying several citations makes several claims; comparing the
    WHOLE sentence against each cited source dilutes every one of them with
    the other clauses' wording. With ordinary Japanese clause joining
    ("…であり、…") that dilution is severe enough to push a correctly-cited
    source below CONFIRM_MIN *and* let a different co-cited source win by the
    MISMATCH_GAP margin — a false "wrong source number" accusation, which is
    exactly what this module's design forbids (v0.1.4: never accuse a correct
    answer). The citation markers are themselves the clause delimiters, so the
    split needs no NLI model or LLM: the text since the previous marker is what
    this marker cites. Sub-sentence attribution is where citation research is
    heading (arXiv:2509.20859); this is its dependency-free special case.

    Returns {} when the sentence has fewer than two citation positions — the
    whole-sentence comparison is already correct there and stays untouched.
    Shared by verify_grounding() (bigram overlap per clause) and
    numeric_mismatches() (digit strings per clause) so the two can never
    diverge on WHICH text a citation is held responsible for — the
    v0.2.77-79 duplicated-heuristic drift lesson.

    Each S-number maps to a LIST of clause texts, one per marker occurrence
    that cites it: "A.[S1] B.[S2,S1]" attributes both the A-clause and the
    B-clause to S1. Keeping every occurrence matters twice over — the first
    citation's clause would otherwise be overwritten, so a correct citation
    could be judged on a later co-cited clause (false accusation) and the
    earlier clause's numbers would escape numeric_mismatches entirely
    (missed flag). Callers evaluate each occurrence independently; a number
    may then land in both confirmed and misattributed, exactly as it already
    can across sentences.
    """
    spans = list(_BRACKET_RE.finditer(norm))
    cited_spans = [
        (m, [int(x) for x in _SNUM_RE.findall(m.group(1)) if int(x) in valid])
        for m in spans
    ]
    cited_spans = [(m, ns) for m, ns in cited_spans if ns]
    if len(cited_spans) < 2:
        return {}
    out: dict[int, list[str]] = {}
    prev_end = 0
    for m, ns in cited_spans:
        seg = _BRACKET_RE.sub(" ", norm[prev_end : m.start()]).strip()
        prev_end = m.end()
        if not _bigrams(seg):
            continue  # adjacent markers ("[S1][S2]") — fall back to the sentence
        for n in ns:
            out.setdefault(n, []).append(seg)
    return out


_SCOPE_HEAD_RE = re.compile(r"^(?:only|if|when|unless|during)\b|^(?:in|on) [^,]+,")
_SCOPE_TAIL_RE = re.compile(r"^[ ,;]*(?:only|if|when|while|unless|until|except|during|provided)\b")


def _drops_explicit_scope(wording: str, sentences: set[str]) -> bool:
    matched = False
    for sentence in sentences:
        if wording not in sentence:
            continue
        for match in re.finditer(_wording_pattern(wording), sentence):
            matched = True
            if not (
                _SCOPE_HEAD_RE.match(sentence[:match.start()])
                or _SCOPE_TAIL_RE.match(sentence[match.end():].removeprefix("."))
            ):
                return False
    return matched


def _quote_wording(text: str) -> str:
    return " ".join(_match_fold(text).split()).strip(" .。、,;；")


def _confirmation_matches(
    claim: str, wording: str, supported: bool, sentences: set[str], quote_sentences: set[str],
) -> bool:
    quote = _QUOTE_RE.fullmatch(_quote_wording(claim))
    if quote is not None:
        payload = _quote_wording(next(group for group in quote.groups() if group is not None))
        return bool(payload) and not payload.endswith("?") and payload in quote_sentences
    return supported and not _drops_explicit_scope(wording, sentences)


def verify_grounding(
    text: str,
    source_texts: dict[int, str],
    *,
    suggested: dict[int, int] | None = None,
    require_wording: bool = False,
) -> tuple[list[int], list[int]]:
    """Check each cited sentence against the source(s) it cites, lexically.

    Returns (confirmed, misattributed):
    - *confirmed*: S-numbers whose cited sentence is lexically supported by them.
    - *misattributed*: S-numbers whose cited sentence matches a *different* source
      far better than the cited one — a likely wrong citation number.

    *suggested*, when a dict is passed, is filled with the argmax that produced
    each misattributed flag — wrong S-number → the S-number the claim actually
    matches (v0.2.220).  Optional so existing two-tuple callers are unaffected.

    Reports use *require_wording*: overlap alone can hide a swapped entity or
    qualifier, so positive evidence requires contiguous matching wording or a
    full sentence equivalent under narrow spelling, register, or phrasing changes.
    A standalone quote must match an entire source sentence. Confirmation
    also abstains when a substring drops an explicit source qualifier.

    Sentences whose overlap with the cited source is merely low (no other source
    matches either) are left unflagged: that is the inconclusive case a lexical
    signal cannot tell apart from a correct synonym paraphrase.

    No aggregate score is returned.  A ratio of confirmed/cited would be 0.0
    when all citations are valid synonym paraphrases, which is the inconclusive
    case, not an error — emitting 0.0 would itself be a false negative assertion.
    """
    src_bg = {n: _bigrams(t) for n, t in source_texts.items()}
    src_wording = {n: _evidence_text(t) for n, t in source_texts.items()}
    src_parts = {n: list(_sentence_parts(t)) for n, t in source_texts.items()}
    src_sentences = {n: {_evidence_text(s) for s in parts} for n, parts in src_parts.items()}
    src_light = {
        n: {_light_wording(s) for s in sentences}
        for n, sentences in src_sentences.items()
    } if require_wording else {}
    confirmation_parts = {
        n: list(_confirmation_parts(parts))
        for n, parts in src_parts.items()
    } if require_wording else {}
    src_quotes = {n: {_quote_wording(s) for s in parts} for n, parts in confirmation_parts.items()}
    src_scope = {n: {_evidence_text(s) for s in parts} for n, parts in confirmation_parts.items()}
    src_paraphrases = {
        n: {key for s in sentences if (key := _paraphrase_key(s)) is not None}
        for n, sentences in src_scope.items()
    }
    src_nominalization_exclusions: dict[int, set[str]] = {}
    claim_keys: dict[str, tuple[tuple[str, ...] | None, str, set[str]]] = {}
    confirmed: set[int] = set()
    misattributed: set[int] = set()
    # Carry the most recent non-empty claim so that citation-only fragments
    # (produced by the period-space split, e.g. "Sentence. [S1]" → " [S1]") can
    # still be verified against the sentence they annotate.
    prev_claim = ""
    unconfirmed: set[int] = set()
    for raw, line_start in _citation_fragments(text):
        sentence = raw.strip()
        if not sentence:
            continue
        nums = [n for n in extract_citations(sentence) if n in source_texts]
        # NFKC-normalize before stripping brackets so that full-width citation brackets
        # ［Ｓ１］ (U+FF3B/U+FF3D) are also removed.  extract_citations already applies
        # NFKC internally; without this normalization, full-width brackets survive into
        # `bare`, producing spurious bigrams that inflate the claim denominator and
        # prevent prev_claim propagation for citation-only full-width fragments.
        bare = _BRACKET_RE.sub(" ", unicodedata.normalize("NFKC", sentence)).strip()
        if not nums:
            if _bigrams(bare):
                prev_claim = bare
            continue
        claim = bare if _bigrams(bare) else ""
        # Markers leading the fragment trail the previous claim ("A. [S1] B."
        # splits as "A." + "[S1] B.") — the shared backward convention in
        # _leading_markers assigns them prev_claim, not this fragment's text.
        # Snapshot before prev_claim advances to this fragment's own claim.
        lead = (
            _leading_markers(sentence, nums, line_start)
            if claim and prev_claim
            else set()
        )
        lead_claim = prev_claim
        if not claim:
            # Citation-only fragment after sentence boundary split (e.g. " [S1]").
            # Re-use the preceding sentence so the citation is still
            # verified rather than silently dropped.
            claim = prev_claim
        else:
            prev_claim = claim
        if not claim:
            continue
        # Sub-sentence attribution: when this sentence carries several citations,
        # each is judged against the clause it annotates rather than the whole
        # sentence (see _segment_claims). Empty dict → whole-sentence behavior.
        segments = _segment_claims(unicodedata.normalize("NFKC", sentence), nums)
        for n in nums:
            # Every occurrence of the number is judged independently
            # (_segment_claims' contract): a leading backward marker claims
            # prev_claim, and a later marker for the SAME number inside the
            # fragment claims its own segment — "[S1] B [S1]" checks both.
            claims_n = [lead_claim] if n in lead else []
            if n in segments:
                claims_n.extend(segments[n])
            if not claims_n:
                claims_n = [claim]
            for claim_n in claims_n:
                wording = _evidence_text(claim_n)
                supported_here = _contains_wording(wording, src_wording[n]) or (
                    require_wording and bool(wording) and _light_wording(wording) in src_light[n]
                )
                exact_elsewhere = None
                if wording and not supported_here:
                    exact_elsewhere = next(
                        (k for k in src_sentences if k != n and wording in src_sentences[k]), None
                    )
                if exact_elsewhere is not None:
                    misattributed.add(n)
                    if suggested is not None:
                        suggested[n] = exact_elsewhere
                    continue
                confirm_here = not require_wording or _confirmation_matches(
                    claim_n, wording, supported_here, src_scope[n], src_quotes[n],
                )
                if require_wording and not confirm_here:
                    if claim_n not in claim_keys:
                        claim_keys[claim_n] = (
                            _paraphrase_key(wording),
                            _nominalization_source(wording),
                            _bigrams(claim_n),
                        )
                    key, direct, claim_bg = claim_keys[claim_n]
                    confirm_here = key is not None and key in src_paraphrases[n]
                    if (
                        not confirm_here and not supported_here
                        and direct and direct in src_scope[n]
                        and not _NON_ASSERTION_RE.search(claim_n)
                    ):
                        if n not in src_nominalization_exclusions:
                            src_nominalization_exclusions[n] = {
                                _evidence_text(part) for part in confirmation_parts[n]
                                if _NON_ASSERTION_RE.search(part)
                            }
                        confirm_here = direct not in src_nominalization_exclusions[n]
                else:
                    claim_bg = _bigrams(claim_n)
                if not confirm_here:
                    unconfirmed.add(n)
                overlap_n = _overlap(claim_bg, src_bg[n])
                if overlap_n >= CONFIRM_MIN:
                    if confirm_here:
                        confirmed.add(n)
                    continue
                # A different source — including co-cited ones — may match far better,
                # indicating this specific S-number is wrong even if others in the same
                # sentence are correctly cited.
                # Compare rivals against the SAME clause, or the two sides of the
                # MISMATCH_GAP comparison would be measured on different units.
                best_k, best_other = max(
                    (
                        (k, _overlap(claim_bg, src_bg[k]))
                        for k in src_bg
                        if k != n
                    ),
                    key=lambda kv: kv[1],
                    default=(0, 0.0),
                )
                if best_other >= CONFIRM_MIN and best_other - overlap_n >= MISMATCH_GAP:
                    misattributed.add(n)
                    if suggested is not None:
                        suggested[n] = best_k
            # otherwise inconclusive (possibly a valid paraphrase) — stay silent
    return sorted(confirmed - unconfirmed), sorted(misattributed)


_DAY_WORD = r"(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|weekend)"
_DAY_ADJUNCT = rf"(?:on (?:{_DAY_WORD}s?|weekdays)|every {_DAY_WORD})"
_DAY_FRONT_RE = re.compile(rf"^({_DAY_ADJUNCT}), ([a-z][^,;]*)$")
_DAY_BACK_RE = re.compile(rf"^([a-z][^,;]*) ({_DAY_ADJUNCT})$")
_TIME_ABBREVIATION_RE = re.compile(r"\b[ap]\.m\.$", re.IGNORECASE)
_JA_ACTION_RE = re.compile(r"(?<=[一-龯]{2})(?:する|します|を行う|を行います)$")
_DAY_SCOPE_WORDS = frozenset({
    "that", "because", "before", "after", "until", "although", "whether", "and", "or", "but",
})
_DAY_EMBEDDING_RE = re.compile(
    r"\b(?:say|says|said|tell|tells|told|think|thinks|thought|know|knows|knew|"
    r"(?:announc|believ|decid|expect|promis|report|claim|confirm|suggest|assum|"
    r"learn|notic|predict|requir|recommend|warn)[a-z]*|who|whom|whose|which|"
    r"where|what|how|why|to)\b"
)
_SIMPLE_CLOCK_RE = re.compile(r"\b(?:before|after|until) (?:noon|midnight)$")


def _confirmation_parts(parts: list[str]) -> Iterator[str]:
    """Keep a scope clause attached when the splitter stops at a clock abbreviation."""
    pending = ""
    for part in parts:
        if pending:
            if _SCOPE_TAIL_RE.match(part.lstrip().casefold()):
                yield f"{pending} {part.lstrip()}"
                pending = ""
                continue
            yield pending
        pending = ""
        if _TIME_ABBREVIATION_RE.search(part.rstrip()):
            pending = part.rstrip()
        else:
            yield part
    if pending:
        yield pending


_QUOTATION_MARK_RE = re.compile(r'["「」『』“”]')
_NON_ASSERTION_RE = re.compile(r'["「」『』“”?？]')


def _paraphrase_key(wording: str) -> tuple[str, ...] | None:
    """Match only whole sentences with the same day and clause or action stem."""
    if _QUOTATION_MARK_RE.search(wording):
        return None
    front = _DAY_FRONT_RE.fullmatch(wording)
    back = _DAY_BACK_RE.fullmatch(wording) if front is None else None
    if front is not None:
        day, clause = front[1], front[2]
    elif back is not None:
        day, clause = back[2], back[1]
    else:
        day = clause = ""
    if day:
        words = _SIMPLE_CLOCK_RE.sub("", clause).split()
        if (
            not _SCOPE_HEAD_RE.match(clause)
            and not _DAY_EMBEDDING_RE.search(clause)
            and not _DAY_SCOPE_WORDS.intersection(words)
            and not any(_SCOPE_TAIL_RE.fullmatch(word) for word in words)
        ):
            return ("day", day, clause)
    action = _JA_ACTION_RE.search(wording)
    if action:
        return ("ja-action", wording[:action.start()])
    return None


_EN_ACTION_PARTICIPLES = MappingProxyType({
    "adjustment": "adjusted", "calibration": "calibrated", "cleaning": "cleaned",
    "closure": "closed", "disconnection": "disconnected", "inspection": "inspected",
    "installation": "installed", "locking": "locked", "movement": "moved",
    "removal": "removed", "repair": "repaired", "replacement": "replaced",
    "testing": "tested", "verification": "verified",
})
_EN_NOMINAL_OBJECT_RE = re.compile(r"(?:the|an?) [a-z0-9][a-z0-9 -]*")
_JA_NOMINAL_OBJECT_RE = re.compile(
    r"の(交換|点検|清掃|試験|検査|校正|取付|取り付け|設置|撤去|修理|施錠|解錠|閉鎖|開錠|移動)"
    r"を行(?:う|います)$"
)


def _nominalization_source(wording: str) -> str:
    """Rewrite an action noun to its direct predicate, retaining its arguments and scope."""
    action, of, rest = wording.partition(" of ")
    participle = _EN_ACTION_PARTICIPLES.get(action) if of else None
    if participle:
        for modality in (" is mandatory", " is required"):
            obj, found, scope = rest.partition(modality)
            if (
                found and (not scope or scope.startswith(" "))
                and _EN_NOMINAL_OBJECT_RE.fullmatch(obj)
            ):
                return f"{obj} must be {participle}{scope}"
    if wording.endswith(("を行う", "を行います")):
        match = _JA_NOMINAL_OBJECT_RE.search(wording)
        if match and match.start():
            return f"{wording[:match.start()]}を{match[1]}する"
    return ""


# --- numeric consistency (v0.2.184) ------------------------------------------

_NUM_TOKEN_RE = re.compile(r"\d+(?:\.\d+)?")
_NUM_COMMA_RE = re.compile(r"(?<=\d),(?=\d)")


def _numbers(text: str) -> set[str]:
    """Significant digit strings in text (NFKC-folded): ≥2 digits or a decimal.

    Single bare digits are excluded — nearly every Japanese text contains one
    (第3版, 3月), so flagging them would be noise, not signal. Thousand
    separators are stripped before matching so "1,234" and "1234" compare equal.
    """
    t = _NUM_COMMA_RE.sub("", unicodedata.normalize("NFKC", text))
    # _NUM_TOKEN_RE's \d is Unicode-wide: '٣٤٥' or '३४५' tokenize fine but
    # then compare verbatim — '٣٤٥' was flagged absent from a source
    # writing '345', the same value in another digit row (v0.2.541).
    # _digit_fold canonicalises every Nd row to ASCII before comparison.
    return {
        _digit_fold(m.group(0))
        for m in _NUM_TOKEN_RE.finditer(t)
        if "." in m.group(0) or len(m.group(0)) >= 2
    }


# Magnitude suffixes that turn "3.2万" into the value 32000 (v0.2.192).
# Japanese shorthand arithmetic is read constantly — a model legitimately
# expands "3.2万円" to "32000円" — so a digit-string presence check alone
# flags a correct restatement. "千万"/"百万" precede "万" in the alternation
# (ordered leftmost matching). Spelled-out numerals stay unchecked —
# ambiguous, per the module's silent principle.
_MAG_SUFFIX = {
    "千": 1_000,
    "万": 10_000,
    "百万": 1_000_000,
    "千万": 10_000_000,
    "億": 100_000_000,
    "兆": 1_000_000_000_000,
}
# Kanji numerals are NOT ambiguous — they follow positional notation
# (digit chars 一…九 plus place chars 十/百/千): "二十億" is unambiguously
# 20億, "百三万" is 103万, "一億二千万" is 120,000,000 (v0.2.195, replacing
# the v0.2.193 single-kanji-only approximation). Runs exclude the group
# separators 万/億/兆, which attach to the run as suffixes.
_KANJI_DIGIT = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_KANJI_PLACE = {"十": 10, "百": 100, "千": 1_000}
_KANJI_RUN = r"[一二三四五六七八九十百千]+"
_NUM_PART = rf"(?:\d+(?:\.\d+)?|{_KANJI_RUN})"
_MAG_SUF = r"(?:千万|百万|億|万|千|兆)"
_MAG_NUM_RE = re.compile(rf"({_NUM_PART})(千万|百万|億|万|千|兆)")
# Chained magnitudes (v0.2.194): "1億2000万" — or kanji "一億二千万", or mixed
# "一億2000万" — = 120,000,000. A chain is ≥2 adjacent numeral+suffix pairs;
# the sum is added alongside the per-part values.
_MAG_CHAIN_RE = re.compile(rf"(?:{_NUM_PART}{_MAG_SUF}){{2,}}")
# Big-magnitude positional tokens (v0.2.568): a 億/万/兆-delimited numeral is
# a sum of sub-10000 groups — digit strings, kanji runs, or digit+place
# shorthand (3千) — plus an optional unsuffixed tail as the last group:
# "一万二千三百四十五" = 一万 + 二千三百四十五 = 12345, "1億2345万6789" =
# 1億 + 2345万 + 6789.  The suffix-pair paths cannot see this shape: the
# tail has no suffix, so it dropped out and the truncated prefix registered
# a wrong sum ("一万二千三百四十五" → 12000, true 12345 missing).  Group
# segs may end in a place char only for digit parts ("3千億" = 3千 × 億);
# kanji runs carry their own place notation.
_MAG_BIG = r"(?:億|万|兆)"
_SEG = rf"(?:{_NUM_PART}[十百千]?)"
_MAG_TOKEN_RE = re.compile(rf"(?:{_SEG}{_MAG_BIG})+{_SEG}?")
_SEG_MAG_RE = re.compile(rf"({_SEG})({_MAG_BIG})")
# Bare kanji-numeral runs (v0.2.195): "十二人" ↔ "12人". The lookahead keeps
# the run maximal — a run ending right before another numeral or suffix char
# is a component of a larger form, not a standalone value.
_KANJI_BARE_RE = re.compile(r"([一二三四五六七八九十百千]{2,})(?![一二三四五六七八九十百千万億兆])")

# Era-name year spellings (元号) ↔ Gregorian year (v0.2.225): "令和6年" and
# "2024" assert the same year, but neither the digit extraction nor LIKE/FTS
# matches can see it.  One shared table keeps the numeric check (which uses
# the expansions to suppress false mismatches) and the query-side bridge in
# search._numeric_variants consistent.  (name, gregorian year of 元年,
# last gregorian year the era covers — bounds reject 昭和65年-type input.)
_ERAS: tuple[tuple[str, int, int], ...] = (
    ("明治", 1868, 1912),
    ("大正", 1912, 1926),
    ("昭和", 1926, 1989),
    ("平成", 1989, 2019),
    ("令和", 2019, 2050),  # ongoing — far-future era years aren't assertable
)
_ERA_NUM_RE = re.compile(r"(明治|大正|昭和|平成|令和)(元|\d+|[一二三四五六七八九十百千]+)年")
_ERA_BASE_END = {name: (base, end) for name, base, end in _ERAS}

# Spelled-out English numerals (v0.2.196): "three million" ↔ "3000000",
# "twenty-one" ↔ "21" — English sources assert the same values in words and
# the digit-string presence check flagged the correct restatement. "and" is
# deliberately not a separator ("one and two" is a list, not a sum), so the
# BrE "three hundred and twenty" splits into two runs — a documented miss,
# not a wrong expansion.
_EN_SMALL = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}
_EN_BIG = {"thousand": 1_000, "million": 1_000_000, "billion": 1_000_000_000}
_EN_NUM_RE = re.compile(
    r"(?<![a-zA-Z])("
    + "|".join([*_EN_SMALL, "hundred", *_EN_BIG])
    + r")(?:[ -]("
    + "|".join([*_EN_SMALL, "hundred", *_EN_BIG])
    + r"))*(?![a-zA-Z])",
    re.IGNORECASE,
)

# 歩合 notation (v0.2.197): "6割3分" = 63%, "五割" = 50%, "2割5分8厘" = 25.8%.
# 割 = 10%, 分 = 1%, 厘 = 0.1% — deterministic, so a claim asserting the
# percent value no longer false-flags. 割 is required: bare "五分" reads as
# minutes or as half of "五分五分" (50-50 odds), never a percentage alone.
_WARI_RE = re.compile(rf"({_NUM_PART})割(?:({_NUM_PART})分)?(?:({_NUM_PART})厘)?")

# Unit-conversion equivalence (v0.2.198): a claim saying "180分" against a
# source writing "3時間" asserts the same duration — yet 180 never occurs in
# the source text, so the presence check false-flagged. The conversion is
# deterministic within each dimension family; months and years stay out
# (28–31 days / 365–366 days are genuinely ambiguous).
_SCALE_FAMILIES: list[dict[str, int | Fraction]] = [
    {"秒": Fraction(1, 60), "分": 1, "時間": 60, "日": 1440, "週": 10080, "週間": 10080},
    {
        "mm": Fraction(1, 1000), "cm": Fraction(1, 100), "m": 1, "km": 1000,
        "ミリメートル": Fraction(1, 1000), "センチメートル": Fraction(1, 100),
        "メートル": 1, "キロメートル": 1000,
    },
    {"g": 1, "kg": 1000, "グラム": 1, "キログラム": 1000},
    {
        "ml": Fraction(1, 1000), "cc": Fraction(1, 1000), "L": 1,
        "ミリリットル": Fraction(1, 1000), "リットル": 1,
    },
]
_UNIT_SCALE = {u: (i, s) for i, fam in enumerate(_SCALE_FAMILIES) for u, s in fam.items()}
_CONV_WORD_UNITS = MappingProxyType({
    "second": "秒", "minute": "分", "hour": "時間", "day": "日", "week": "週",
    "millimeter": "mm", "centimeter": "cm", "meter": "m", "kilometer": "km",
    "millimetre": "mm", "centimetre": "cm", "metre": "m", "kilometre": "km",
    "gram": "g", "kilogram": "kg", "milliliter": "ml", "liter": "L",
    "millilitre": "ml", "litre": "L",
})
# Dedicated pair extractor — separate from _UNIT_NUM_RE because the unit check
# needs stricter handling of ambiguous calendar and clock notation.
_CONV_NUM_RE = re.compile(
    r"((?<!\d)[+\-−])?(\d+(?:\.\d+)?)[ \t]*(週間|時間|日|週|秒|分|[a-zA-Zμµ°%]+|[ァ-ヶー]+)"
)


def _conversion_pairs(
    text: str, *, kilo_unit: str = "",
) -> Iterator[tuple[re.Match[str], int, Fraction]]:
    for match in _CONV_NUM_RE.finditer(text):
        sign, number, unit = match.groups()
        alias = unit.casefold().removesuffix("s")
        entry = _UNIT_SCALE.get(_CONV_WORD_UNITS.get(alias, unit))
        if unit == "キロ":
            entry = _UNIT_SCALE.get(kilo_unit)
        if entry is None or (unit == "日" and text[:match.start()].rstrip().endswith("月")):
            continue
        family, scale = entry
        value = Fraction(Decimal(number)) * scale
        yield match, family, -value if sign in ("-", "−") else value


def _conv_values(text: str) -> set[tuple[int, Fraction]]:
    """(family, canonical value) pairs extractable from text, including
    adjacent same-family sums — "1時間30分" yields (time, 60), (time, 30),
    and (time, 90)."""
    t = _NUM_COMMA_RE.sub("", unicodedata.normalize("NFKC", text))
    ms = list(_conversion_pairs(t))
    vals: set[tuple[int, Fraction]] = set()
    for i, (_, fam, acc) in enumerate(ms):
        vals.add((fam, acc))
        for j in range(i + 1, len(ms)):
            nxt, next_family, value = ms[j]
            # Only whitespace or the additive conjunction 'と' may join a
            # same-family chain — '、', ',', '・', '/' enumerate separate
            # values: '1時間、30分' asserts 60 and 30, never 90.
            prev = ms[j - 1][0]
            gap = t[prev.end():nxt.start()]
            if (
                next_family != fam
                or nxt.group(1) is not None
                or (
                    ("\n" in gap or "\r" in gap)
                    and any(
                        m.group(3) not in _UNIT_SCALE or m.end(2) != m.start(3)
                        for m in (prev, nxt)
                    )
                )
                or not set(gap) <= {" ", "\t", "\n", "\r", "　", "と"}
            ):
                break
            acc += -value if acc < 0 else value
            vals.add((fam, acc))
    return vals


def _en_value(run: str) -> int | None:
    """Value of a spelled-out English numeral run, or None when ambiguous.

    Accumulates small numbers, multiplies by hundred/thousand/million/billion:
    "three hundred twenty five" → 325, "two million" → 2,000,000. An empty
    local reads as one ("a hundred" → 100, "million" → 1,000,000).
    """
    total = 0
    local = 0
    used = False
    prev_small = False
    pending_tens = False
    for tok in re.split(r"[ -]+", run.casefold()):
        if tok in _EN_SMALL:
            v = _EN_SMALL[tok]
            # A small-cluster is a numeral only as tens+optional-unit —
            # "one two", "fifteen three" enumerate, inconclusive → None.
            if pending_tens:
                if v >= 10:
                    return None
                pending_tens = False
            elif prev_small:
                return None
            elif v >= 20:
                pending_tens = True
            local += v
            prev_small = True
        elif tok == "hundred":
            local = (local or 1) * 100
            prev_small = False
            pending_tens = False
        else:
            total += (local or 1) * _EN_BIG[tok]
            local = 0
            prev_small = False
            pending_tens = False
        used = True
    return total + local if used else None


def _kanji_value(run: str) -> int | None:
    """Positional value of a kanji-numeral run, or None when ambiguous.

    Digits (一…九) apply to the place char (十/百/千) that follows them, or
    add to the running total at the end: "百三" → 100+3, "二十" → 2×10.
    A pure digit run like "二三" ("a few") carries no place char and is a
    counting sequence, not a numeral — inconclusive → None.
    """
    total = 0
    digit = 0
    seen_place = False
    for ch in run:
        if ch in _KANJI_DIGIT:
            if digit:
                return None  # consecutive digits ("一二三") — not a numeral
            digit = _KANJI_DIGIT[ch]
        else:
            total += (digit or 1) * _KANJI_PLACE[ch]
            digit = 0
            seen_place = True
    if not seen_place:
        return digit if len(run) == 1 else None
    return total + digit


def _part_value(part: str) -> float | None:
    if part[0].isdigit():
        return float(part)
    v = _kanji_value(part)
    return float(v) if v is not None else None


def _seg_value(seg: str) -> float | None:
    """Value of one sub-10000 group inside a magnitude token."""
    if seg[0].isdigit():
        if seg[-1] in _KANJI_PLACE:
            return float(seg[:-1]) * _KANJI_PLACE[seg[-1]]
        return float(seg)
    v = _kanji_value(seg)
    return float(v) if v is not None else None


def _numbers_expanded(text: str) -> set[str]:
    """_numbers() plus canonical values for magnitude-suffixed shorthand.

    A number carrying a 千/万/百万/千万/億/兆 suffix is represented by its
    expanded value INSTEAD of the raw digits: "3.2万" → {"32000"}. The raw
    string is removed because the written digits literally do not occur in a
    source that spelled the value out ("32000"), and keeping it would flag a
    correct restatement. Kanji numerals (一万, 十二万, 一億二千万) expand
    additively — no digit string exists to remove. Only integral expansions
    are added (non-integral values like 1.2345万 have no canonical spelling —
    inconclusive).
    """
    t = _NUM_COMMA_RE.sub("", unicodedata.normalize("NFKC", text))
    nums = _numbers(t)
    suffixed: set[str] = set()
    token_spans = [m.span() for m in _MAG_TOKEN_RE.finditer(t)]
    for m in _MAG_TOKEN_RE.finditer(t):
        total = 0.0
        end = 0
        for p in _SEG_MAG_RE.finditer(m.group(0)):
            seg = p.group(1)
            sv = _seg_value(seg)
            if sv is None:
                break
            if seg[0].isdigit():
                suffixed.add(seg.rstrip("十百千"))
            total += sv * _MAG_SUFFIX[p.group(2)]
            end = p.end()
        else:
            tail = m.group(0)[end:]
            sv = _seg_value(tail) if tail else 0.0
            if sv is None:
                continue
            if tail and tail[0].isdigit():
                suffixed.add(tail)
            v = total + sv
            r = round(v)
            if abs(v - r) < 1e-6:
                nums.add(str(r))
    # Numeral+suffix pairs inside a larger positional numeral are components,
    # not asserted values: "1億2000万" asserts 120,000,000 — keeping "1億"→1e8
    # and "2000万"→2e7 as separate members would flag a claim spelling the
    # summed value out — and "二千一" asserts 2001 via the bare-run path, so
    # the '二千' pair inside it must not also register 2000.
    chain_spans = token_spans + [
        m.span()
        for m in _MAG_CHAIN_RE.finditer(t)
        if not any(ts <= m.start() < te for ts, te in token_spans)
    ]
    bare_spans = [m.span() for m in _KANJI_BARE_RE.finditer(t)]
    for m in _MAG_NUM_RE.finditer(t):
        part, suf = m.group(1), m.group(2)
        if part[0].isdigit():
            suffixed.add(part)
        if any(cs <= m.start() < ce for cs, ce in chain_spans) or any(
            bs <= m.start() < be for bs, be in bare_spans
        ):
            continue
        pv = _part_value(part)
        if pv is None:
            continue
        v = pv * _MAG_SUFFIX[suf]
        r = round(v)
        if abs(v - r) < 1e-6:
            nums.add(str(r))
    for m in _MAG_CHAIN_RE.finditer(t):
        if any(ts <= m.start() < te for ts, te in token_spans):
            continue
        total = 0.0
        for p in _MAG_NUM_RE.finditer(m.group(0)):
            pv = _part_value(p.group(1))
            if pv is None:
                break
            total += pv * _MAG_SUFFIX[p.group(2)]
        else:
            r = round(total)
            if abs(total - r) < 1e-6:
                nums.add(str(r))
    for m, (bs, be) in zip(_KANJI_BARE_RE.finditer(t), bare_spans, strict=True):
        if any(ts <= bs and be <= te for ts, te in token_spans):
            continue
        kv = _kanji_value(m.group(1))
        if kv is not None and kv > 0:
            nums.add(str(kv))
    for m in _EN_NUM_RE.finditer(t):
        ev = _en_value(m.group(0))
        if ev is not None and ev > 0:
            nums.add(str(ev))
    for m in _ERA_NUM_RE.finditer(t):
        part = m.group(2)
        n = 1 if part == "元" else _part_value(part)
        if n is None:
            continue
        base, end = _ERA_BASE_END[m.group(1)]
        year = base + int(n) - 1
        if year <= end:
            nums.add(str(year))
    nums |= _wari_values(t)
    return nums - suffixed


def _canon(v: float) -> str:
    """Canonical string for a numeric value: integral floats print as ints."""
    r = round(v)
    return str(r) if abs(v - r) < 1e-6 else str(round(v, 10))


def _wari_values(t: str) -> set[str]:
    """Canonical percent values of 歩合 tokens in text (五割→50, 2割5分8厘→25.8)."""
    out: set[str] = set()
    for m in _WARI_RE.finditer(t):
        wari = _part_value(m.group(1))
        fun = _part_value(m.group(2)) if m.group(2) else 0.0
        rin = _part_value(m.group(3)) if m.group(3) else 0.0
        if wari is None or fun is None or rin is None:
            continue
        v = wari * 10 + fun + rin * 0.1
        # >100% is not a real 歩合 value ("十二割" is nonsense) — leave
        # inconclusive text unchecked rather than registering a phantom.
        if 0 < v <= 100:
            out.add(str(round(v)) if abs(v - round(v)) < 1e-6 else str(round(v, 1)))
    return out


# Rate-marked numerals (v0.2.214): a number immediately followed by %,
# パーセント, or "percent" asserts a rate — so does every wari value.
_RATE_NUM_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|パーセント|percent(?![a-zA-Z]))", re.IGNORECASE)


def _rate_values(t: str) -> set[str]:
    """Canonical value strings asserted as rates (50%→50, 五割→50) — the
    marking set used to bridge percent↔fraction restatements (0.5 ↔ 50%)
    asymmetrically: rate-marked numbers may stand in for their /100 fraction."""
    out = {_canon(float(m.group(1))) for m in _RATE_NUM_RE.finditer(t)}
    out |= _wari_values(t)
    return out


_ROUND_NUMBER_RE = re.compile(r"[+\-−]?\d+(?:\.\d+)?(?:(?:万|億)(?=円))?")
_ROUND_PREFIX_RE = re.compile(
    r"(?:\b(about|approximately|roughly|nearly|around)[ \t]+|(約|およそ|ほぼ)[ \t]*)$",
    re.IGNORECASE,
)
_ROUND_SUFFIX_RE = re.compile(
    r"([ \t]*(?:[a-zA-Z%°]+|[ァ-ヶー]+|時間|[分秒円人件台個])?)(程度|前後|強|弱)"
    r"(?![度力化調いさくめ])"
)
_ROUND_HEDGE_RE = re.compile(
    r"[約強弱]|およそ|ほぼ|程度|前後|\b(?:about|approximately|roughly|nearly|around)\b",
    re.IGNORECASE,
)


def _rounding_slots(
    sentence: str, *, claim: bool,
) -> Iterator[tuple[str, str, Fraction, Fraction, str]]:
    for match in _ROUND_NUMBER_RE.finditer(sentence):
        before, after = sentence[:match.start()], sentence[match.end():]
        prefix = _ROUND_PREFIX_RE.search(before) if claim else None
        suffix = _ROUND_SUFFIX_RE.match(after) if claim else None
        hedge = ""
        if prefix:
            before = before[:prefix.start()]
            hedge = (prefix.group(1) or prefix.group(2)).casefold()
        elif suffix:
            after = suffix.group(1) + after[suffix.end():]
            hedge = suffix.group(2)
        written = match.group()
        scale = _MAG_SUFFIX.get(written[-1], 1)
        numeral = written[:-1] if scale != 1 else written
        number = Decimal(numeral.replace("−", "-"))
        value = Fraction(number) * scale
        quantum = Fraction(scale, 10 ** len(numeral.partition(".")[2]))
        key = _digit_fold(numeral.lstrip("+-−")) if scale == 1 else str(abs(value))
        yield key, _quote_wording(before + " # " + after), value, quantum, hedge


def _numeric_precision_exemptions(
    claim: str, source: str, decimal_prefixes: set[str],
) -> set[str]:
    evidence: dict[str, list[tuple[str, Fraction]]] = {}
    for sentence in _sentence_parts(source):
        for key, context, value, _, _ in _rounding_slots(sentence, claim=False):
            evidence.setdefault(context, []).append((key, value))
    supported: set[str] = set()
    unsupported: set[str] = set()
    for key, context, value, quantum, hedge in _rounding_slots(claim, claim=True):
        for source_key, actual in evidence.get(context, ()):
            if not hedge:
                prefix = key if "." in key else key + "."
                if (
                    key in decimal_prefixes
                    and source_key.startswith(prefix)
                    and actual * value >= 0
                ):
                    break
                continue
            if _at_hedged_precision(actual, value, quantum, hedge):
                break
        else:
            unsupported.add(key)
            continue
        supported.add(key)
    return supported - unsupported


def _at_hedged_precision(
    actual: Fraction, value: Fraction, quantum: Fraction, hedge: str,
) -> bool:
    delta = actual - value
    if (hedge in ("nearly", "弱") and delta >= 0) or (hedge == "強" and delta <= 0):
        return False
    return abs(delta) < quantum / 2 or (abs(delta) == quantum / 2 and abs(value) > abs(actual))


def _conversion_slots(
    sentence: str, *, claim: bool, kilo_unit: str = "",
) -> Iterator[tuple[str, str, int, Fraction, Fraction, Fraction, str, bool]]:
    for match, family, value in _conversion_pairs(sentence, kilo_unit=kilo_unit):
        if kilo_unit and match.group(3) != "キロ":
            continue
        before, after = sentence[:match.start()], sentence[match.end():]
        prefix = _ROUND_PREFIX_RE.search(before) if claim else None
        suffix = _ROUND_SUFFIX_RE.match(after) if claim else None
        hedge = ""
        if prefix:
            before = before[:prefix.start()]
            hedge = (prefix.group(1) or prefix.group(2)).casefold()
        elif suffix and not suffix.group(1).strip():
            after = after[suffix.end():]
            hedge = suffix.group(2)
        number = match.group(2)
        unit = match.group(3)
        normalized = kilo_unit if unit == "キロ" else _CONV_WORD_UNITS.get(
            unit.casefold().removesuffix("s"), unit,
        )
        scale = Fraction(_UNIT_SCALE[normalized][1])
        quantum = scale / 10 ** len(number.partition(".")[2])
        context = _quote_wording(before + " # " + after)
        yield _digit_fold(number), context, family, scale, value, quantum, hedge, bool(kilo_unit)


def _converted_precision(
    claim: str, source: str, evidence: dict[str, dict[str, set[tuple[int, Fraction, Fraction]]]],
) -> tuple[set[str], set[str]]:
    """Exempt only fully matched hedged slots; report rejected contextual conversions."""
    slots = list(_conversion_slots(claim, claim=True))
    if "キロ" in claim:
        for kilo_unit in ("km", "kg"):
            slots.extend(_conversion_slots(claim, claim=True, kilo_unit=kilo_unit))
    if not slots:
        return set(), set()
    if source not in evidence:
        by_context: dict[str, set[tuple[int, Fraction, Fraction]]] = {}
        for sentence in _sentence_parts(source):
            source_slots = _conversion_slots(sentence, claim=False)
            for _, context, family, scale, value, _, _, _ in source_slots:
                by_context.setdefault(context, set()).add((family, scale, value))
        evidence[source] = by_context
    supported: dict[str, int] = {}
    rejected: set[str] = set()
    for number, context, family, scale, value, quantum, hedge, shorthand in slots:
        matches = evidence[source].get(context, set())
        if shorthand and {candidate for candidate, _, _ in matches} != {family}:
            continue
        if any(
            candidate == family and source_scale != scale and hedge
            and _at_hedged_precision(actual, value, quantum, hedge)
            for candidate, source_scale, actual in matches
        ):
            supported[number] = supported.get(number, 0) + 1
        elif (
            any(source_scale != scale and (candidate == family or hedge)
                for candidate, source_scale, _ in matches)
            and not any(
                actual / source_scale == value / scale
                or (candidate == family and (actual == value or source_scale == scale))
                for candidate, source_scale, actual in matches
            )
        ):
            rejected.add(number)
    for match in _ROUND_NUMBER_RE.finditer(claim):
        number = _digit_fold(match.group().lstrip("+-−"))
        if number in supported:
            supported[number] -= 1
    return {number for number, remaining in supported.items() if remaining == 0}, rejected


def numeric_mismatches(text: str, source_texts: dict[int, str]) -> list[int]:
    """S-numbers whose cited claim asserts a number absent from that source.

    verify_grounding() compares wording, which structurally misses the most
    common hallucination shape the citation literature documents — a correctly
    attributed sentence carrying a fabricated statistic (arXiv:2510.20303's
    audit of real RAG answers found numeric errors dominate the citation-failure
    taxonomy; ACL-industry CiteFix ships the same check). A claim citing [S1]
    that asserts a digit string S1 never contains is flagged.

    Same sentence- and clause-level attribution as verify_grounding (shared
    _segment_claims): each citation is judged against the clause it annotates,
    and a trailing "[S1]" fragment inherits the previous sentence's claim.

    Deliberately asymmetric like the bigram checks: a claim number FOUND in the
    source is no proof of correctness (rounding, derived arithmetic), and a
    spelled-out number (three, 三) is never checked (ambiguous). Only an absent
    digit string asserts anything — the module's "stay silent when inconclusive"
    principle applied to numerals.
    """
    src_norm = {
        n: _NUM_COMMA_RE.sub("", unicodedata.normalize("NFKC", t))
        for n, t in source_texts.items()
    }
    src_nums = {n: _numbers_expanded(t) for n, t in src_norm.items()}
    src_decimals = {n: [value for value in nums if "." in value] for n, nums in src_nums.items()}
    src_decimal_values = {
        n: {value.rstrip("0").rstrip(".") for value in decimals}
        for n, decimals in src_decimals.items()
    }
    src_conv = {n: _conv_values(t) for n, t in src_norm.items()}
    src_rate = {n: _rate_values(t) for n, t in src_norm.items()}
    conversion_evidence: dict[str, dict[str, set[tuple[int, Fraction, Fraction]]]] = {}
    out: set[int] = set()
    prev_claim = ""
    for raw, line_start in _citation_fragments(text):
        sentence = raw.strip()
        if not sentence:
            continue
        nums = [n for n in extract_citations(sentence) if n in source_texts]
        bare = _BRACKET_RE.sub(" ", unicodedata.normalize("NFKC", sentence)).strip()
        if not nums:
            if bare:
                prev_claim = bare
            continue
        claim_text = bare or prev_claim
        lead = _leading_markers(sentence, nums, line_start) if claim_text and prev_claim else set()
        lead_claim = prev_claim
        if bare:
            prev_claim = bare
        if not claim_text:
            continue
        segments = _segment_claims(unicodedata.normalize("NFKC", sentence), nums)
        for n in nums:
            claims_n = [lead_claim] if n in lead else []
            claims_n.extend(segments.get(n, []))
            if not claims_n:
                claims_n = [claim_text]
            for claim_n in claims_n:
                # Exact set membership catches expanded magnitudes (32000 ↔ 3.2万);
                # Dropping trailing decimal digits is allowed in matching context (63 vs 63.5),
                # but matching part of the integer isn't (25 vs 125). The conversion
                # check suppresses only when the claim's OWN unit pairs with the
                # same canonical value in the same family — "300円" against a
                # source saying "5時間" (→300min) stays flagged because 円 is
                # not a time unit.
                conv_by_num: dict[str, set[tuple[int, Fraction]]] = {}
                conv_text = _NUM_COMMA_RE.sub("", claim_n)
                for match, family, value in _conversion_pairs(conv_text):
                    conv_by_num.setdefault(_digit_fold(match.group(2)), set()).add((family, value))
                # Rate restatements (v0.2.214): a claim asserting "50%" matches a
                # source writing the same rate as the bare fraction "0.5", and a
                # bare-fraction claim "0.5" matches a source asserting "50%" — but
                # the reverse directions stay strict: an unmarked claim "50" does
                # NOT match a bare "0.5" (different magnitudes), and a fraction
                # claim only bridges to a RATE-marked source value (claim "0.5" vs
                # source "50個" keeps flagging — 50 was not asserted as a rate).
                claim_rate = _rate_values(claim_n)
                claim_nums = _numbers_expanded(claim_n)
                missing = claim_nums - src_nums[n]
                decimal_prefixes = {
                    num for num in missing
                    if any(
                        value.startswith(num if "." in num else num + ".")
                        for value in src_decimals[n]
                    )
                }
                precision_exemptions = (
                    _numeric_precision_exemptions(conv_text, src_norm[n], decimal_prefixes)
                    if missing and (decimal_prefixes or _ROUND_HEDGE_RE.search(conv_text))
                    else set()
                )
                converted, rejected = _converted_precision(
                    conv_text, src_norm[n], conversion_evidence,
                )
                precision_exemptions |= converted

                def _num_missing(
                    num: str,
                    n: int,
                    conv: dict[str, set[tuple[int, Fraction]]],
                    rate: set[str],
                ) -> bool:
                    if (
                        num in src_nums[n]
                        or num in src_decimal_values[n]
                        or (num in conv and conv[num] <= src_conv[n])
                    ):
                        return False
                    f = float(num)
                    if num in rate and _canon(f / 100) in src_nums[n]:
                        return False
                    if 0 < f < 1 and _canon(f * 100) in src_rate[n]:
                        return False
                    return True

                if any(
                    num in rejected or (
                        num not in precision_exemptions
                        and _num_missing(num, n, conv_by_num, claim_rate)
                    )
                    for num in claim_nums
                ):
                    out.add(n)
                    break
    return sorted(out)


# --- unit consistency (v0.2.190) ----------------------------------------------
# A significant number followed by a unit suffix. Three bounded suffix classes:
# - ASCII units/symbols: kg, km, GB, kWh, ppm, %, °C, μg — any letter run
#   (% and ° included since 25%, 25°C read as single tokens)
# - katakana units: キロ, メートル, ドル, パーセント — a >=1-char run
# - a fixed counter-kanji set (persons/items/machines/currency/orders):
#   calendar counters 年月日 and clock marker 時 are excluded.
_UNIT_ASCII = r"[a-zA-Zμµ°%]+"
_UNIT_KANA = r"[ァ-ヶー]+"
_UNIT_KANJI = (
    "人件台枚頭本冊回個歳才名位番号階話巻章節項目園校社国店軒棟戸"
    "席便着足組粒錠滴羽匹杯両円倍億万千"
)
_UNIT_NUM_RE = re.compile(
    rf"((?<!\d)[+\-−])?(\d+(?:\.\d+)?)([ \t]*)"
    rf"((?i:percentage[ \t]+points?)(?![a-zA-Z])|{_UNIT_ASCII}|{_UNIT_KANA}"
    rf"|時間|分|秒|[{_UNIT_KANJI}]+)"
)
_UNIT_WORDS = MappingProxyType({
    "dollar": "ドル", "euro": "ユーロ", "yen": "円", "percent": "%",
    "point": "ポイント", "percentage point": "ポイント",
})

# Same-unit spellings across scripts (v0.2.191). NFKC already folds the
# composed forms (㎞→km, ℓ→l, ％→%), so what remains are genuine aliases:
# katakana spellings of SI/imperial units, and counter kanji that name the
# same thing (歳/才, 名/人, 軒/棟/戸). ASCII units keep their
# case — MW vs mW and B vs b are real distinctions, so no case-folding.
# Directional on purpose: ambiguous colloquial tokens point at ALL their
# possible readings (キロ→{km,kg}, ミリ→{mm,ml}) while the precise readings
# never list each other — "100km" vs "100kg" still flags. The check is
# `a ∈ aliases(b) or b ∈ aliases(a)`, so a bare ambiguous token can only
# under-flag, never over-flag.
_UNIT_ALIASES: dict[str, frozenset[str]] = {
    "km": frozenset({"キロメートル"}),
    "キロメートル": frozenset({"km"}),
    "キロ": frozenset({"km", "kg", "キロメートル", "キログラム"}),
    "m": frozenset({"メートル"}),
    "メートル": frozenset({"m"}),
    "cm": frozenset({"センチ", "センチメートル"}),
    "センチ": frozenset({"cm"}),
    "センチメートル": frozenset({"cm"}),
    "mm": frozenset({"ミリメートル"}),
    "ミリメートル": frozenset({"mm"}),
    "ミリ": frozenset({"mm", "ml", "ミリメートル", "ミリリットル"}),
    "ml": frozenset({"ミリリットル"}),
    "ミリリットル": frozenset({"ml"}),
    "kg": frozenset({"キログラム"}),
    "キログラム": frozenset({"kg"}),
    "g": frozenset({"グラム"}),
    "グラム": frozenset({"g"}),
    "mg": frozenset({"ミリグラム"}),
    "ミリグラム": frozenset({"mg"}),
    "t": frozenset({"トン"}),
    "トン": frozenset({"t"}),
    "l": frozenset({"リットル"}),
    "リットル": frozenset({"l"}),
    "%": frozenset({"パーセント"}),
    "パーセント": frozenset({"%"}),
    "$": frozenset({"ドル"}),
    "ドル": frozenset({"$"}),
    "€": frozenset({"ユーロ"}),
    "ユーロ": frozenset({"€"}),
    "lb": frozenset({"ポンド"}),
    "ポンド": frozenset({"lb"}),
    "W": frozenset({"ワット"}),
    "ワット": frozenset({"W"}),
    "kW": frozenset({"キロワット"}),
    "キロワット": frozenset({"kW"}),
    "V": frozenset({"ボルト"}),
    "ボルト": frozenset({"V"}),
    "A": frozenset({"アンペア"}),
    "アンペア": frozenset({"A"}),
    "Hz": frozenset({"ヘルツ"}),
    "ヘルツ": frozenset({"Hz"}),
    "kHz": frozenset({"キロヘルツ"}),
    "キロヘルツ": frozenset({"kHz"}),
    "MHz": frozenset({"メガヘルツ"}),
    "メガヘルツ": frozenset({"MHz"}),
    "GHz": frozenset({"ギガヘルツ"}),
    "ギガヘルツ": frozenset({"GHz"}),
    "B": frozenset({"バイト"}),
    "バイト": frozenset({"B"}),
    "KB": frozenset({"キロバイト"}),
    "キロバイト": frozenset({"KB"}),
    "MB": frozenset({"メガバイト"}),
    "メガバイト": frozenset({"MB"}),
    "GB": frozenset({"ギガバイト"}),
    "ギガバイト": frozenset({"GB"}),
    "TB": frozenset({"テラバイト"}),
    "テラバイト": frozenset({"TB"}),
    "hp": frozenset({"馬力"}),
    "馬力": frozenset({"hp"}),
    "ha": frozenset({"ヘクタール"}),
    "ヘクタール": frozenset({"ha"}),
    # counter-kanji equivalents: same count, different spelling. Deliberately
    # excludes 本/冊 (long objects vs bound volumes — different semantics) and
    # 番/位 (serial position vs rank — can differ); only pairs that mean the
    # same count for every referent qualify.
    "歳": frozenset({"才"}),
    "才": frozenset({"歳"}),
    "名": frozenset({"人"}),
    "人": frozenset({"名"}),
    "軒": frozenset({"棟", "戸"}),
    "棟": frozenset({"軒", "戸"}),
    "戸": frozenset({"軒", "棟"}),
}


def _unit_pairs(text: str) -> list[tuple[str, str, bool]]:
    """Significant (number, unit, negative) triples."""
    t = _NUM_COMMA_RE.sub("", unicodedata.normalize("NFKC", text))
    pairs: list[tuple[str, str, bool]] = []
    for match in _UNIT_NUM_RE.finditer(t):
        sign, number, gap, raw_unit = match.groups()
        if "." not in number and len(number) < 2:
            continue
        word = " ".join(raw_unit.casefold().split()).removesuffix("s")
        unit = _CONV_WORD_UNITS.get(word, _UNIT_WORDS.get(word, raw_unit))
        if unit in ("分", "秒"):
            before = t[:match.start()].rstrip()
            after = t[match.end():].lstrip()
            if before.endswith(("時", "割", "分")) or (
                unit == "分" and re.match(r"の[ \t]*(?:\d|[一二三四五六七八九十百千万〇零])", after)
            ):
                continue
        if gap and unit not in _UNIT_SCALE and unit not in _UNIT_ALIASES and unit != "ポイント":
            if not all(c in _UNIT_KANJI for c in unit) or re.match(r"[一-龯]", t[match.end():]):
                continue
        pairs.append((_digit_fold(number), unit, sign in ("-", "−")))
    return pairs


def _unit_quantity(pair: tuple[str, str, bool]) -> tuple[int, Fraction] | None:
    num, unit, negative = pair
    entry = _UNIT_SCALE.get(unit)
    if entry is None:
        return None
    family, scale = entry
    value = Fraction(Decimal(num)) * scale
    return family, -value if negative else value


def _units_compat(a: str, b: str) -> bool:
    """Same unit, one extending the other ('1億' vs '1億円' are consistent
    elaboration, not a swap), or a known cross-script alias (km↔キロメートル,
    歳↔才) via _UNIT_ALIASES."""
    return (
        a == b
        or a in _UNIT_ALIASES.get(b, frozenset())
        or b in _UNIT_ALIASES.get(a, frozenset())
        or (
            not (a in _UNIT_SCALE and b in _UNIT_SCALE)
            and (a.startswith(b) or b.startswith(a))
        )
    )


def unit_mismatches(text: str, source_texts: dict[int, str]) -> list[int]:
    """S-numbers whose cited claim asserts a number with a DIFFERENT unit.

    numeric_mismatches() only asks whether a digit string exists in the
    source; a number that IS present but carries another unit is the same
    magnitude of fabrication and structurally invisible to it — '100km' vs
    '100m', '25%' vs '25ppm', '100億円' vs '100万円' all pass the
    presence check while being wrong. Here the cited claim's (number, unit)
    pairs are compared against the units the source attaches to that same
    number.

    Deliberately asymmetric like the other checks: only fires when the
    source attaches a *different, incompatible* unit to the same number —
    a source occurrence with no unit is inconclusive (the unit may live in
    the surrounding text), a claim number absent from the source is
    numeric_mismatches()' job, and prefix-extending units are elaboration.
    Same sentence- and clause-level attribution via _segment_claims.
    """
    src_norm = {
        n: _NUM_COMMA_RE.sub("", unicodedata.normalize("NFKC", t))
        for n, t in source_texts.items()
    }
    src_units = {n: _unit_pairs(t) for n, t in src_norm.items()}
    conversion_evidence: dict[str, dict[str, set[tuple[int, Fraction, Fraction]]]] = {}
    out: set[int] = set()
    prev_claim = ""
    for raw, line_start in _citation_fragments(text):
        sentence = raw.strip()
        if not sentence:
            continue
        nums = [n for n in extract_citations(sentence) if n in source_texts]
        bare = _BRACKET_RE.sub(" ", unicodedata.normalize("NFKC", sentence)).strip()
        if not nums:
            if bare:
                prev_claim = bare
            continue
        claim_text = bare or prev_claim
        lead = _leading_markers(sentence, nums, line_start) if claim_text and prev_claim else set()
        lead_claim = prev_claim
        if bare:
            prev_claim = bare
        if not claim_text:
            continue
        segments = _segment_claims(unicodedata.normalize("NFKC", sentence), nums)
        for n in nums:
            claims_n = [lead_claim] if n in lead else []
            claims_n.extend(segments.get(n, []))
            if not claims_n:
                claims_n = [claim_text]
            for claim_n in claims_n:
                flagged = False
                converted, _ = _converted_precision(
                    _NUM_COMMA_RE.sub("", claim_n), src_norm[n], conversion_evidence,
                ) if _ROUND_HEDGE_RE.search(claim_n) else (set(), set())
                for pair in _unit_pairs(claim_n):
                    num, unit, _ = pair
                    if num in converted:
                        continue
                    units_n = [v for num2, v, _ in src_units[n] if num2 == num]
                    if units_n and not any(_units_compat(unit, v) for v in units_n):
                        quantity = _unit_quantity(pair)
                        if quantity is not None and any(
                            _unit_quantity(other) == quantity
                            for other in src_units[n]
                            if other[1] != unit
                        ):
                            continue
                        out.add(n)
                        flagged = True
                        break
                if flagged:
                    break
    return sorted(out)


# --- verbatim-quote consistency (v0.2.187) ------------------------------------

_QUOTE_RE = re.compile(r"「([^」]+)」|\"([^\"]+)\"|“([^”]+)”")
# Minimum non-whitespace chars inside a quote marker for it to count as a
# verbatim-quotation claim. Shorter 「…」 spans are concept names/emphasis
# (「重要な点」), which never assert "this wording appears in the source".
_QUOTE_MIN = 8
# Near-verbatim (doctored-quote) bounds: a span ≥12 chars sharing ≥60% of its
# bigrams with some source while matching none verbatim derives from that
# source but asserts wording it never wrote — an error whether the overlap is
# with the cited source (paraphrase wearing quotes) or a different one
# (near-verbatim misattribution). Below 12 chars a topic-term emphasis could
# coincidentally share 60% of its bigrams; below 0.6 the text could be a
# legitimately loose quote-adjacent paraphrase — inconclusive, stays silent.
_DOCTORED_MIN_LEN = 12
_DOCTORED_MIN_OVERLAP = 0.6


def _quote_spans(text: str) -> list[str]:
    """Quoted spans ≥ _QUOTE_MIN, normalised for verbatim containment checks.

    Only 「…」, "…" and “…” count: 『…』 marks work titles (《書名》), and ASCII
    apostrophes are too ambiguous to be quotation marks.
    """
    out: list[str] = []
    for m in _QUOTE_RE.finditer(text):
        q = m.group(1) or m.group(2) or m.group(3)
        q = re.sub(r"\s+", "", unicodedata.normalize("NFKC", q)).casefold()
        if len(q) >= _QUOTE_MIN:
            out.append(q)
    return out


def quote_mismatches(
    text: str,
    source_texts: dict[int, str],
    *,
    suggested: dict[int, int] | None = None,
) -> list[int]:
    """S-numbers cited for a verbatim quote that lives in a *different* source.

    The same evidence shape as verify_grounding()'s misattributed flag, but
    on the exact-string signal only a direct quotation provides: a 「…」/"…"
    span whose characters appear verbatim in source m yet not in cited source
    n is unambiguous proof that n is the wrong number for that claim — no
    lexical-overlap margin needed. Quoted fabrication is a top entry in the
    citation-failure taxonomy (arXiv:2510.20303), and bigram checks can miss
    it entirely because a paraphrased surrounding sentence still scores
    overlap with the wrongly-cited source.

    A second, near-verbatim shape (v0.2.199): a span ≥ _DOCTORED_MIN_LEN
    whose bigram overlap with some source exceeds _DOCTORED_MIN_OVERLAP
    while matching NO source verbatim is a doctored quote — the assertive
    「…」 claims exact wording the source never wrote, yet the text clearly
    derives from that source (paraphrase wearing quotes, or near-verbatim
    of a different source — both are citation errors).

    Deliberately asymmetric like the other checks: a span found in NO source
    at any meaningful overlap could be fabricated, but it could equally be
    emphasis-「」 — inconclusive, so it stays silent. Same sentence- and
    clause-level attribution as verify_grounding()/numeric_mismatches() via
    the shared _segment_claims.
    """
    src_norm = {
        n: re.sub(r"\s+", "", unicodedata.normalize("NFKC", t)).casefold()
        for n, t in source_texts.items()
    }
    src_bg = {n: _bigrams(t) for n, t in src_norm.items()}
    out: set[int] = set()
    prev_claim = ""
    for raw, line_start in _citation_fragments(text):
        sentence = raw.strip()
        if not sentence:
            continue
        nums = [n for n in extract_citations(sentence) if n in source_texts]
        bare = _BRACKET_RE.sub(" ", unicodedata.normalize("NFKC", sentence)).strip()
        if not nums:
            if bare:
                prev_claim = bare
            continue
        claim_text = bare or prev_claim
        lead = _leading_markers(sentence, nums, line_start) if claim_text and prev_claim else set()
        lead_claim = prev_claim
        if bare:
            prev_claim = bare
        if not claim_text:
            continue
        segments = _segment_claims(unicodedata.normalize("NFKC", sentence), nums)
        for n in nums:
            claims_n = [lead_claim] if n in lead else []
            claims_n.extend(segments.get(n, []))
            if not claims_n:
                claims_n = [claim_text]
            for claim_n in claims_n:
                flagged = False
                for q in _quote_spans(claim_n):
                    if q in src_norm[n]:
                        continue
                    # Verbatim location of the quote, if any — a stronger provenance
                    # signal than bigram argmax, so this assignment wins when both
                    # checks flag the same number (make_report shares one dict).
                    hit_k = next(
                        (k for k in src_norm if k != n and q in src_norm[k]), None
                    )
                    if hit_k is not None:
                        out.add(n)
                        if suggested is not None:
                            suggested[n] = hit_k
                        flagged = True
                        break
                    if len(q) >= _DOCTORED_MIN_LEN:
                        # Doctored shape: argmax over ALL sources — a near-verbatim of
                        # the cited source itself flags too (paraphrase wearing
                        # quotes: the assertive 「…」 claims wording n never wrote).
                        # The suggestion only helps when it points elsewhere.
                        best_k, best_o = max(
                            ((k, _overlap(_bigrams(q), src_bg[k])) for k in src_bg),
                            key=lambda kv: kv[1],
                            default=(0, 0.0),
                        )
                        if best_o >= _DOCTORED_MIN_OVERLAP:
                            out.add(n)
                            if suggested is not None and best_k != n:
                                suggested[n] = best_k
                            flagged = True
                            break
                if flagged:
                    break
    return sorted(out)


# --- negation-polarity check (v0.2.201) ---------------------------------------

# Negation markers for parity counting (odd = the clause negates, even = it
# doesn't — "なくはない" counts 2 and reads positive). Japanese: ない/なかっ/
# なく/ません plus the single-kanji negative morphs 未/不/無, which only fire
# the parity check when the mirrored source sentence lacks them — "無料" vs
# "有料" is a real polarity flip worth flagging. English: word-bounded
# not/never/no/neither/nor + the n't contraction.
_NEG_JP_RUN = re.compile(r"ない|なかっ|なく|ません|未|不|無")
_NEG_EN_RE = re.compile(
    # n['’]t: straight AND curly apostrophes — NFKC does not fold U+2019, so
    # "can’t" (typographically correct LLM output) read as non-negated before
    # v0.2.547.  \bcannot\b: \bnot\b never fires inside the fused form.
    r"n['’]t|\bnot\b|\bnever\b|\bno\b|\bneither\b|\bnor\b|\bcannot\b",
    re.IGNORECASE,
)
# Contrastive-negation constructions are agreement, not contradiction:
# "AではなくB" explicitly asserts the same B the source asserts — exempt.
_NEG_SAFE_RE = re.compile(r"ではな|のではな|じゃな")
# The claim must mirror the source sentence symmetrically (each side covers
# >=50% of the other's bigrams): a claim that only restates one clause of a
# longer bipolar source sentence ("Aは効果があるがBはない") is a subset, not
# a flip.
_NEG_OVERLAP_MIN = 0.5

# Antonym/degree classes (v0.2.202): the second polarity-inversion shape —
# same mirror sentence, same negation parity, but a scale term swapped for
# its opposite ("効果は高い" citing "効果は低い", "sales increased" citing
# "sales decreased"). Each surface maps to (class, sign); a claim flags when
# a class present in BOTH sides nets a different sign. Entries are full
# inflected forms, longest first so 低下 (rise/fall) never feeds the 高/低
# adjective class.
_ANT: dict[str, tuple[str, int]] = {
    **dict.fromkeys(("上昇", "上が", "向上", "高ま"), ("rise", 1)),
    **dict.fromkeys(("低下", "下降", "下が", "下落"), ("rise", -1)),
    **dict.fromkeys(("増加", "増大", "増幅", "拡大", "増え"), ("inc", 1)),
    **dict.fromkeys(("減少", "縮小", "減量", "減っ", "減り"), ("inc", -1)),
    **dict.fromkeys(("改善", "改良", "好転"), ("better", 1)),
    **dict.fromkeys(("悪化",), ("better", -1)),
    **dict.fromkeys(("勝利", "勝ち", "勝つ", "勝った"), ("win", 1)),
    **dict.fromkeys(("敗北", "負け", "負けた"), ("win", -1)),
    **dict.fromkeys(("成功",), ("succeed", 1)),
    **dict.fromkeys(("失敗",), ("succeed", -1)),
    **dict.fromkeys(("安全",), ("safe", 1)),
    **dict.fromkeys(("危険",), ("safe", -1)),
    **dict.fromkeys(("簡単", "容易", "易しい"), ("easy", 1)),
    **dict.fromkeys(("困難", "難しい", "難しく", "難しかっ"), ("easy", -1)),
    **dict.fromkeys(("高い", "高く", "高さ", "最高", "高かっ"), ("high", 1)),
    **dict.fromkeys(("低い", "低く", "低さ", "最低", "低かっ"), ("high", -1)),
    **dict.fromkeys(("大きい", "大きく", "大きさ", "大きかっ"), ("big", 1)),
    **dict.fromkeys(("小さい", "小さく", "小ささ", "小さかっ"), ("big", -1)),
    **dict.fromkeys(("多い", "多く", "多さ", "多かっ"), ("many", 1)),
    **dict.fromkeys(("少ない", "少なく", "少なさ", "少なかっ"), ("many", -1)),
    **dict.fromkeys(("強い", "強く", "強かっ"), ("strong", 1)),
    **dict.fromkeys(("弱い", "弱く", "弱かっ"), ("strong", -1)),
    **dict.fromkeys(("長い", "長く", "長かっ"), ("long", 1)),
    **dict.fromkeys(("短い", "短く", "短かっ"), ("long", -1)),
    **dict.fromkeys(("広い", "広く", "広かっ"), ("wide", 1)),
    **dict.fromkeys(("狭い", "狭く", "狭かっ"), ("wide", -1)),
    **dict.fromkeys(("早い", "早く", "速い", "速く", "早かっ", "速かっ"), ("fast", 1)),
    **dict.fromkeys(("遅い", "遅く", "遅かっ"), ("fast", -1)),
    **dict.fromkeys(("新しい", "新しく", "新しかっ"), ("new", 1)),
    **dict.fromkeys(("古い", "古く", "古かっ"), ("new", -1)),
    **dict.fromkeys(("深い", "深く", "深かっ"), ("deep", 1)),
    **dict.fromkeys(("浅い", "浅く", "浅かっ"), ("deep", -1)),
    **dict.fromkeys(("重い", "重く", "重かっ"), ("heavy", 1)),
    **dict.fromkeys(("軽い", "軽く", "軽かっ"), ("heavy", -1)),
    **dict.fromkeys(("厚い", "厚く", "厚かっ"), ("thick", 1)),
    **dict.fromkeys(("薄い", "薄く", "薄かっ"), ("thick", -1)),
    **dict.fromkeys(
        ("increase", "increased", "increases", "increasing", "rose",
         "risen", "rises", "higher", "growth", "grew"),
        ("en_inc", 1),
    ),
    **dict.fromkeys(
        ("decrease", "decreased", "decreases", "decreasing", "decline",
         "declined", "declines", "dropped", "fell", "fallen", "falls",
         "lower", "shrank"),
        ("en_inc", -1),
    ),
    **dict.fromkeys(("better", "improved", "improves", "improvement"), ("en_bet", 1)),
    **dict.fromkeys(("worse", "worsened", "deteriorated"), ("en_bet", -1)),
    **dict.fromkeys(("more", "greater"), ("en_amt", 1)),
    **dict.fromkeys(("less", "fewer"), ("en_amt", -1)),
    **dict.fromkeys(("faster", "quicker"), ("en_spd", 1)),
    **dict.fromkeys(("slower",), ("en_spd", -1)),
    **dict.fromkeys(("stronger",), ("en_str", 1)),
    **dict.fromkeys(("weaker",), ("en_str", -1)),
    **dict.fromkeys(("larger", "bigger"), ("en_siz", 1)),
    **dict.fromkeys(("smaller",), ("en_siz", -1)),
    **dict.fromkeys(("longer",), ("en_len", 1)),
    **dict.fromkeys(("shorter",), ("en_len", -1)),
    **dict.fromkeys(("easier",), ("en_eas", 1)),
    **dict.fromkeys(("harder",), ("en_eas", -1)),
    **dict.fromkeys(("success", "succeeded", "successful"), ("en_win", 1)),
    **dict.fromkeys(("failed", "failure", "fails"), ("en_win", -1)),
}
_ANT_RE = re.compile(
    "|".join(
        rf"\b{s}\b" if s.isascii() else s
        for s in sorted(_ANT, key=len, reverse=True)
    )
)


def _ant_signs(norm: str) -> dict[str, int]:
    """Net sign per antonym class present in the text."""
    signs: dict[str, int] = {}
    for m in _ANT_RE.finditer(norm):
        cls, sign = _ANT[m.group(0)]
        signs[cls] = signs.get(cls, 0) + sign
    return signs


def _neg_parity(norm: str) -> int:
    """Negation parity of NFKC-normalised text with whitespace collapsed to
    single spaces (not stripped — English markers need the word boundaries)."""
    if _NEG_SAFE_RE.search(norm):
        return 0
    return (len(_NEG_JP_RUN.findall(norm)) + len(_NEG_EN_RE.findall(norm))) & 1


def _with_without_flip(a: str, b: str) -> bool:
    a, b = a.rstrip(" .!?。！？"), b.rstrip(" .!?。！？")
    if a == b:
        return False
    return re.sub(r"\bwithout\b", "with", a, count=1) == b or (
        re.sub(r"\bwithout\b", "with", b, count=1) == a
    )


def negation_mismatches(text: str, source_texts: dict[int, str]) -> list[int]:
    """S-numbers whose cited claim inverts the polarity of a mirrored sentence.

    The last uncovered cell of the citation-failure taxonomy: the claim is a
    near-verbatim mirror of a source sentence — except the negation is
    flipped ("効果はない" citing "効果はある"). Bigram checks CONFIRM such a
    claim (~0.5+ overlap) precisely because the wording matches; only a
    parity check catches the inversion (LLM polarity-flip is a documented
    faithfulness failure class).

    A claim flags when its bigrams cover >= _NEG_OVERLAP_MIN of a source
    sentence AND that sentence covers >= _NEG_OVERLAP_MIN of the claim's —
    both directions required so a claim restating only half of a bipolar
    source sentence stays silent — and the polarity inverts: either the
    negation parities differ, or an antonym class shared by both sides nets
    opposite signs ("効果は高い" citing "効果は低い"). Contrastive
    constructions ("AではなくB") are exempt: they assert the same B the
    source asserts.
    """
    src_sents = {
        n: [
            re.sub(r"\s+", " ", _match_fold(s)).strip()
            for s in _sentence_parts(t)
            if s.strip()
        ]
        for n, t in source_texts.items()
    }
    # _bigrams() strips whitespace itself, so the space-collapsed form serves
    # both the mirror check and the parity count.
    src_bg = {n: [_bigrams(s) for s in sents] for n, sents in src_sents.items()}
    src_par = {n: [_neg_parity(s) for s in sents] for n, sents in src_sents.items()}
    src_ant = {n: [_ant_signs(s) for s in sents] for n, sents in src_sents.items()}
    out: set[int] = set()
    prev_claim = ""
    for raw, line_start in _citation_fragments(text):
        sentence = raw.strip()
        if not sentence:
            continue
        nums = [n for n in extract_citations(sentence) if n in source_texts]
        bare = _BRACKET_RE.sub(" ", unicodedata.normalize("NFKC", sentence)).strip()
        if not nums:
            if bare:
                prev_claim = bare
            continue
        claim_text = bare or prev_claim
        lead = _leading_markers(sentence, nums, line_start) if claim_text and prev_claim else set()
        lead_claim = prev_claim
        if bare:
            prev_claim = bare
        if not claim_text:
            continue
        segments = _segment_claims(unicodedata.normalize("NFKC", sentence), nums)
        for n in nums:
            claims_n = [lead_claim] if n in lead else []
            claims_n.extend(segments.get(n, []))
            if not claims_n:
                claims_n = [claim_text]
            for claim_n in claims_n:
                claim_norm = re.sub(
                    r"\s+", " ", _match_fold(claim_n)
                ).strip()
                cb = _bigrams(claim_norm)
                if not cb:
                    continue
                best_i, best_o = -1, 0.0
                for i, sb in enumerate(src_bg[n]):
                    o = _overlap(cb, sb)
                    if o > best_o:
                        best_o, best_i = o, i
                if best_i < 0 or best_o < _NEG_OVERLAP_MIN:
                    continue
                sb = src_bg[n][best_i]
                if sb and len(cb & sb) / len(sb) < _NEG_OVERLAP_MIN:
                    continue  # claim is only a subset of a longer source sentence
                claim_ant = _ant_signs(claim_norm)
                if _with_without_flip(claim_norm, src_sents[n][best_i]) or (
                    _neg_parity(claim_norm) != src_par[n][best_i]
                ) or any(
                    claim_ant[c] != src_ant[n][best_i][c]
                    for c in claim_ant.keys() & src_ant[n][best_i].keys()
                ):
                    out.add(n)
                    break
    return sorted(out)


# --- self-contradiction signals (v0.2.204) ------------------------------------

# Leading list/bullet markers on a sentence line are layout, not content —
# strip them before comparing so a numbered list renumbering doesn't hide a
# flip ("1. 効果はある" vs "2. 効果はない"). Covers ・, -, *, digits with a
# closing marker, and numbered CJK parens.
_LIST_PREFIX_RE = re.compile(r"^\s*(?:[・•\-\*◦▪]|\d+[\.、\)）]|\([0-9]+\))\s*")


def _claim_sents(text: str) -> list[tuple[str, str]]:
    """(normalised, raw) sentence pairs for claim-vs-claim comparison."""
    sents: list[tuple[str, str]] = []
    prose = "\n".join(
        line for line in text.split("\n")
        if not _QUOTE_RE.fullmatch(line.strip().rstrip(" .!?。！？"))
    )
    for raw in _sentence_parts(prose):
        sentence = raw.strip()
        if not sentence:
            continue
        bare = _LIST_PREFIX_RE.sub(
            "", _BRACKET_RE.sub(" ", unicodedata.normalize("NFKC", sentence))
        )
        if _QUOTE_RE.fullmatch(bare.strip().rstrip(" .!?。！？")):
            continue
        norm = re.sub(r"\s+", " ", _match_fold(bare)).strip()
        if len(re.sub(r"\s+", "", norm)) < _MIN_CLAIM_CHARS:
            continue
        if looks_like_question(sentence):
            # The uncited_sentences exclusion, applied to the claim side
            # too (v0.2.548): a question asserts nothing, so a rhetorical-
            # lead pattern like "効果はあるのか？効果はない。" is a
            # single-diff flip ONLY on paper — flagging the answer as
            # contradicting its own question is a false positive, and
            # the faq/study_guide kinds emit question→answer pairs
            # systematically.
            continue
        sents.append((norm, sentence))
    return sents


_DO_SUPPORT_RE = re.compile(r"\b(do|does|did) not ([a-z]+)\b")


def _do_support_flip(negative: str, positive: str) -> bool:
    if " not " not in negative and "n't " not in negative and "n’t " not in negative:
        return False
    if _QUOTE_RE.search(negative) or _QUOTE_RE.search(positive):
        return False
    negative = _expand_english_contractions(negative)
    match = _DO_SUPPORT_RE.search(negative)
    if match is None or not match.start():
        return False
    auxiliary, verb = match.groups()
    consonant_y = len(verb) > 1 and verb.endswith("y") and verb[-2] not in "aeiou"
    if auxiliary == "does":
        if consonant_y:
            verb = verb[:-1] + "ies"
        elif verb.endswith(("s", "x", "z", "ch", "sh", "o")):
            verb += "es"
        else:
            verb += "s"
    elif auxiliary == "did":
        if consonant_y:
            verb = verb[:-1] + "ied"
        else:
            verb += "d" if verb.endswith("e") else "ed"
    return negative[:match.start()] + verb + negative[match.end():] == positive


_EN_POINT_DATE_RE = re.compile(
    r"^((?:the|this) [a-z][a-z -]* (?:is scheduled for|is on|is) )"
    r"(january|february|march|april|may|june|july|august|september|october|november|december)"
    r" ([1-9]|[12][0-9]|3[01])$"
)
_JA_POINT_DATE_RE = re.compile(
    r"^([^、,;]+(?:日|期限|締め切り|締切)は)"
    r"(1[0-2]|[1-9])月([1-9]|[12][0-9]|3[01])日(です|だ|である)$"
)
_EN_MONTHS = (
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
)
_MONTH_DAYS = (31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
_EN_COMPARATIVE_RE = re.compile(r"^(.+ (?:is|are|was|were) )([a-z]+)$")
_EXTRA_COMPARATIVE_OPPOSITES = frozenset({
    ("wider", "narrower"), ("taller", "shorter"),
})


def _date_slot(claim: str) -> tuple[tuple[str, str], tuple[int, int]] | None:
    english = _EN_POINT_DATE_RE.fullmatch(claim)
    if english:
        prefix, month_name, day_text = english.groups()
        month = next(i for i, name in enumerate(_EN_MONTHS, 1) if name == month_name)
        day = int(day_text)
        suffix = ""
    else:
        japanese = _JA_POINT_DATE_RE.fullmatch(claim)
        if japanese is None:
            return None
        prefix, month_text, day_text, suffix = japanese.groups()
        if re.search(r"[0-9]", prefix):
            return None
        month, day = int(month_text), int(day_text)
    if day > _MONTH_DAYS[month - 1]:
        return None
    return (prefix, suffix), (month, day)


def _structured_flip(a: str, b: str) -> bool:
    a, b = a.rstrip(" .。"), b.rstrip(" .。")
    if _QUOTE_RE.search(a) or _QUOTE_RE.search(b):
        return False
    if a and (a[-1] in "0123456789" or a.endswith(("です", "だ", "である"))):
        a_date, b_date = _date_slot(a), _date_slot(b)
        return a_date is not None and b_date is not None and (
            a_date[0] == b_date[0] and a_date[1] != b_date[1]
        )
    if not a.isascii() or not b.isascii():
        return False
    first, second = _EN_COMPARATIVE_RE.fullmatch(a), _EN_COMPARATIVE_RE.fullmatch(b)
    if first is None or second is None or first[1] != second[1]:
        return False
    x, y = first[2], second[2]
    if (x, y) in _EXTRA_COMPARATIVE_OPPOSITES or (y, x) in _EXTRA_COMPARATIVE_OPPOSITES:
        return True
    left, right = _ANT.get(x), _ANT.get(y)
    return bool(left and right and left[0] == right[0] and left[1] != right[1])


def _multispan_flip(a: str, b: str) -> bool:
    return _do_support_flip(a, b) or _do_support_flip(b, a) or _structured_flip(a, b)


def self_contradictions(text: str, *, history: str = "") -> list[str]:
    """Sentences contradicting an earlier sentence — in this answer or a
    prior assistant turn.

    The answer-internal counterpart of the polarity check: an LLM that
    asserts "効果はある" early and "効果はない" later contradicts itself
    regardless of sources. ``history`` (v0.2.215) carries prior assistant
    text so the same flip ACROSS turns is caught too — a small model that
    silently reverses last turn's claim shows one differing span exactly
    like the intra-turn case; the current answer's sentence is flagged
    (the later claim is the suspect, same convention as within a message).
    History sentences are never flagged — they are already emitted.

    Pairwise comparison normally requires the sentences to differ in
    EXACTLY ONE contiguous span (difflib opcodes: one non-equal
    block), so a different-subject contrast like
    "Aは効果がある。Bは効果がない。" (two differing spans: subject AND
    predicate) stays silent. Within that single difference a flag fires
    when the negation parity flips, a shared antonym class nets opposite
    signs, or the swapped digits assert different values. English do-support
    may change both the auxiliary and the regular verb ending; it counts as
    one predicate flip only if the rest of the sentence matches exactly.
    Single date slots and sentence-final English comparative predicates
    likewise count as one change when their surrounding text is identical.
    """
    sents = _claim_sents(_strip_fences(text))
    # reassigned values inside code aren't contradictions
    hist = [n for n, _ in _claim_sents(_strip_fences(history))] if history else []
    signs: dict[str, tuple[int, dict[str, int]]] = {}
    numbers: dict[str, set[str]] = {}
    matchers: dict[str, difflib.SequenceMatcher[str]] = {}

    def polarity(claim: str) -> tuple[int, dict[str, int]]:
        if claim not in signs:
            signs[claim] = _neg_parity(claim), _ant_signs(claim)
        return signs[claim]

    def values(claim: str) -> set[str]:
        if claim not in numbers:
            numbers[claim] = _numbers_expanded(claim)
        return numbers[claim]

    def flips(a: str, b: str) -> bool:
        if a == b:
            return False
        if ("without" in a or "without" in b) and _with_without_flip(a, b):
            return True
        # SequenceMatcher indexes its right-hand string; keep the original
        # comparison direction so ties in alignment are resolved as before.
        matcher = matchers.get(b)
        if matcher is None:
            matcher = matchers[b] = difflib.SequenceMatcher(None, b=b, autojunk=False)
        matcher.set_seq1(a)
        if sum(op[0] != "equal" for op in matcher.get_opcodes()) != 1:
            return _multispan_flip(a, b)
        neg_a, ant_a = polarity(a)
        neg_b, ant_b = polarity(b)
        if neg_a != neg_b or any(ant_a[c] != ant_b[c] for c in ant_a.keys() & ant_b.keys()):
            return True
        # Use whole-sentence numbers: a 50%→30% diff might expose only "5"→"3".
        num_a, num_b = values(a), values(b)
        return bool(num_a) and bool(num_b) and num_a != num_b

    out: list[str] = []
    flagged: set[int] = set()
    for i, (a, _) in enumerate(sents):
        for j in range(i + 1, len(sents)):
            b, raw_b = sents[j]
            if j in flagged:
                continue
            if flips(a, b):
                out.append(raw_b)
                flagged.add(j)
    for i, (a, raw_a) in enumerate(sents):
        if i in flagged:
            continue
        if any(flips(h, a) for h in hist):
            out.append(raw_a)
            flagged.add(i)
    return out


# --- generation-degeneration signals (v0.2.188) --------------------------------

# Minimum normalised length of a repeated unit for it to count as degeneration:
# short phrases recur legitimately ("である。", "for example"), while a ≥6-char
# span repeating ≥3 times consecutively — or a ≥10-char sentence appearing ≥3
# times in one answer — is the classic repeat-loop failure shape of small LLMs
# (the reason llama.cpp/Ollama ship repeat-penalty sampling guards).
_DEGEN_SPAN_MIN = 6
_DEGEN_SENT_MIN = 10
_DEGEN_REPEAT = 3
_DEGEN_SNIP = 40
_DEGEN_SPAN_RE = re.compile(rf"(.{{{_DEGEN_SPAN_MIN},}}?)\1{{{_DEGEN_REPEAT - 1},}}")
_DEGEN_FAST_SCAN_MIN = 512


def _consecutive_repeats(line: str) -> Iterator[str]:
    """Match the leftmost shortest span, consuming its whole consecutive run."""
    size = len(line)
    start = 0
    limit = size - _DEGEN_SPAN_MIN * _DEGEN_REPEAT
    while start <= limit:
        prefix = line[start:start + _DEGEN_SPAN_MIN]
        last = start + (size - start) // _DEGEN_REPEAT
        end = last + _DEGEN_SPAN_MIN
        second = line.find(prefix, start + _DEGEN_SPAN_MIN, end)
        while second != -1:
            period = second - start
            third = second + period
            if line.startswith(prefix, third):
                span = line[start:second]
                if line.startswith(span, second) and line.startswith(span, third):
                    yield span
                    start = third + period
                    while line.startswith(span, start):
                        start += period
                    break
            second = line.find(prefix, second + 1, end)
        else:
            start += 1


def degenerate_spans(text: str, *, history: str = "") -> list[str]:
    """Snippets of repeated content signalling an LLM degeneration loop.

    Two orthogonal shapes, both mechanical and dependency-free:
    - the same normalised sentence (≥10 chars) appearing ≥3 times in the
      answer — the "parroting" loop;
    - any ≥6-char span repeating ≥3 times *consecutively* anywhere in the
      text — the "stuck tail" loop sampling guards exist to prevent.

    ``history`` (v0.2.210) carries prior assistant text so a cross-turn loop
    is caught too: small models can get stuck re-emitting the SAME paragraph
    every turn, which a per-message check structurally cannot see (one
    occurrence per message). Sentences in ``history`` count toward the ≥3
    threshold; only the current answer's own repeated sentences are flagged.

    Repetition is counted on the _match_fold canonical form (v0.2.546): a
    loop alternating orthography — '要点はデータです。' then '要点はでーた
    です。' — is the same content repeated, but NFKC + casefold leaves the
    spellings byte-distinct so each variant starves below _DEGEN_REPEAT.

    Deliberately asymmetric like the other checks: nothing is flagged below
    these bounds — parallel structures ("Aである。Bである。") and honest
    emphasis repeat *differently*, never folded-normed ≥3 times.
    """
    text = _strip_fences(text)  # repeated statements inside code aren't degeneration
    low = _match_fold(re.sub(r"\s+", "", text))
    out: set[str] = set()
    counts: dict[str, int] = {}
    for raw in _sentence_parts(text):
        s = _match_fold(re.sub(r"\s+", "", raw))
        if len(s) >= _DEGEN_SENT_MIN:
            counts[s] = counts.get(s, 0) + 1
    for raw in _sentence_parts(history):
        s = _match_fold(re.sub(r"\s+", "", raw))
        if s in counts:
            counts[s] += 1
    for s, c in counts.items():
        if c >= _DEGEN_REPEAT:
            out.add(s[:_DEGEN_SNIP])
    if len(low) < _DEGEN_FAST_SCAN_MIN:
        out.update(m.group(1)[:_DEGEN_SNIP] for m in _DEGEN_SPAN_RE.finditer(low))
    else:
        for line in low.split("\n"):
            out.update(span[:_DEGEN_SNIP] for span in _consecutive_repeats(line))
    return sorted(out)


# Minimum non-whitespace character count in a sentence's citation-stripped body for
# it to count as a "claim" worth flagging. Filters trivial acknowledgments ("はい。",
# "そう。") without needing an LLM to classify sentence intent. Higher than the
# generic 2-char _bigrams() floor used elsewhere, which is too lenient for this
# purpose (a 3-char filler word already clears it).
_MIN_CLAIM_CHARS = 5
_NUMERIC_ANSWER_RE = re.compile(r"[+\-−]?\d+(?:,\d{3})*(?:\.\d+)?\s*%?")


def _is_numeric_answer(bare: str) -> bool:
    return _NUMERIC_ANSWER_RE.fullmatch(bare.rstrip(".。!！").rstrip()) is not None


def _has_claim(bare: str) -> bool:
    return len(re.sub(r"\s+", "", bare)) >= _MIN_CLAIM_CHARS or _is_numeric_answer(bare)

# A bracket run that OPENS a fragment trails the previous sentence
# ("claim. [S1] next.") — the same backward convention _segment_claims()
# uses for attribution — so it belongs to the pending claim, not the text
# after it. _FORWARD_BIND_RE covers the forward idiom ("[S1]によると…"),
# where the leading marker introduces its own fragment's claim instead.
# Bounds keep every inner quantifier out of an unbounded outer repeat —
# a citation bracket longer than 80 chars simply won't match and falls
# back to the mid-fragment path, which is the conservative direction.
_LEAD_CITE_RUN = re.compile(r"^(\[[^\[\]]{0,80}\](?:\s{0,4}\[[^\[\]]{0,80}\])*)")
_FORWARD_BIND_RE = re.compile(r"^\s*(?:によると|によれば|では)")


def _citation_fragments(text: str) -> Iterator[tuple[str, bool]]:
    line_start = True
    for fragment in _sentence_parts(text):
        yield fragment, line_start
        if fragment:
            line_start = fragment.endswith("\n")


def _binds_forward(sentence: str, end: int, line_start: bool) -> bool:
    tail = sentence[end:]
    return _FORWARD_BIND_RE.match(tail) is not None or (
        line_start and _has_claim(tail) and not extract_citations(tail)
    )


def _leading_markers(sentence: str, nums: list[int], line_start: bool) -> set[int]:
    """Citation numbers in a fragment's leading marker run.

    Every citation check must agree on which claim a marker annotates —
    the v0.2.77-79 duplicated-heuristic drift lesson — so the backward
    convention lives here once: a marker opening a fragment trails the
    PREVIOUS claim ("A. [S1] B."), unless a forward idiom binds it to its
    own fragment's text ("[S1]によると…" or a cited claim starting its
    own line)."""
    lm = _LEAD_CITE_RUN.match(sentence)
    if lm is None or _binds_forward(sentence, lm.end(), line_start):
        return set()
    return {int(x) for x in _SNUM_RE.findall(lm.group(1)) if int(x) in nums}


def uncited_sentences(text: str) -> list[str]:
    """Sentences that assert content with zero [S#] citations anywhere in them.

    verify_grounding() only ever looks at sentences that already carry a citation
    (checking whether *that* citation is well-grounded). A hallucinated or simply
    unsupported claim with no citation at all sails through untouched — this is
    the gap docs/product-review.md flagged as the top remaining priority item.

    The most common LLM citation placement is a *trailing* citation-only fragment
    after the sentence boundary split (e.g. "Sentence. [S1]" -> ["Sentence.", "[S1]"],
    the same pattern verify_grounding() resolves via prev_claim, v0.2.44). A sentence
    is only flagged once we've confirmed no such trailing citation resolves it —
    a sentence immediately followed by a citation-only fragment is NOT uncited.

    Trivial fragments (too short to carry a claim, e.g. "はい。"), sentences
    that explicitly say the fact is not in the sources (the *correct* response to
    missing information per the system prompt, not an unsupported assertion), and
    questions (a question asserts nothing — the faq/study_guide Studio kinds ask
    5-8 questions per output by design) are excluded so this stays a
    high-precision signal rather than flagging normal, honest "not in the
    source" disclaimers or well-formed FAQ/study-guide question lines.
    """
    out: list[str] = []
    pending: str | None = None  # most recent uncited sentence, awaiting a trailing citation
    prev_bare, prev_cited = "", False  # previous non-empty sentence's bare text / citation state
    list_scope = False  # inside a list block opened by a cited enumeration lead-in
    in_fence = False  # inside a fenced code block — its content is not prose
    in_code = False  # inside an indented code block (v0.2.217) — same rule
    # The splitter emits one ''/'\n' fragment per line ending, so a BLANK
    # line shows up as two consecutive separator fragments — that is what
    # `prev_blank` must detect for the CommonMark "indent after blank =
    # code, indent after content = lazy continuation" rule.
    nls = 0  # consecutive newline-separator fragments
    prev_blank = True  # file start counts as blank for the CommonMark rule
    for raw, line_start in _citation_fragments(text):
        sentence = raw.strip()
        if not sentence:
            if "\n" in raw:
                nls += 1
                if nls >= 2:
                    prev_blank = True  # a real blank line keeps in_code alive
            continue
        nls = 0
        nums = extract_citations(sentence)
        bare = _BRACKET_RE.sub(" ", unicodedata.normalize("NFKC", sentence)).strip()
        has_claim = _has_claim(bare)
        is_item = _LIST_PREFIX_RE.match(sentence) is not None
        # A cited enumeration lead-in ("…[S1]：" or "…の通り[S1]。") scopes the
        # contiguous list block it introduces — its citation covers every item.
        # Scope persists while items continue and ends at the first non-item line.
        list_scope = is_item and (
            list_scope or (prev_cited and _LIST_INTRO_RE.search(prev_bare) is not None)
        )
        prev_bare, prev_cited = bare, bool(nums)
        if _FENCE_RE.match(raw):
            in_fence = not in_fence
            in_code = False
            prev_blank = False
            continue
        if not in_fence and _INDENT_CODE_RE.match(raw) and (in_code or prev_blank):
            # Indented code line — code, not a prose sentence. Same
            # not-prose treatment as in_fence: skipped without flushing a
            # pending trailing citation. (`not in_fence` so indented lines
            # inside a ``` block don't leave a stale in_code behind.)
            in_code = True
            prev_blank = False
            continue
        in_code = False
        prev_blank = False
        if in_fence or _STRUCTURAL_LINE_RE.match(sentence):
            # Code, headings, table rows, rules, quotes — markdown structure,
            # not a sentence asserting source content. Invisible to the claim
            # check: skipped without flushing a pending trailing citation.
            continue
        if nums and not has_claim:
            # Citation-only fragment (e.g. the "[S1]" tail of "Sentence. [S1]") —
            # resolves whatever sentence it trails; that sentence is not uncited.
            pending = None
            continue
        if nums and has_claim:
            lm = _LEAD_CITE_RUN.match(sentence)
            # A forward idiom ("[S1]によると…") binds the text right after the
            # run, so that text is cited even though it follows the marker.
            forward = (
                lm is not None
                and _SNUM_RE.search(lm.group(1))
                and _binds_forward(sentence, lm.end(), line_start)
            )
            if (
                lm is not None
                and _SNUM_RE.search(lm.group(1))
                and not forward
            ):
                # "claim. [S1] next." splits into "claim." + "[S1] next." — the
                # leading marker resolves the pending claim, and the text after
                # it is a fresh claim evaluated on its own (still falls through
                # to `if nums` when a later marker covers it, e.g. "[S1] x [S2]").
                pending = None
                sentence = sentence[lm.end() :].strip()
                nums = extract_citations(sentence)
                bare = _BRACKET_RE.sub(" ", unicodedata.normalize("NFKC", sentence)).strip()
                has_claim = _has_claim(bare)
                lm = None
            if nums:
                # Every marker covers only the claim segment BEFORE it, so the
                # text after the LAST citation marker is an uncovered claim
                # surface — "claimA [S1] claimB" leaves claimB uncited even
                # though the fragment carries a marker. A forward-bound run is
                # the exception: when it is the last marker its bound text is
                # already covered, so only a later marker's tail is exposed.
                # The same bind can open mid-fragment ("A [S1]によると B") —
                # there the tail is cited too, and whether the marker then
                # also covers the pre-segment is ambiguous: stay silent.
                last_end = 0
                for m in _BRACKET_RE.finditer(sentence):
                    if _SNUM_RE.search(m.group(1)):
                        last_end = m.end()
                trailing = sentence[last_end :].strip() if last_end else ""
                if forward and lm is not None and last_end <= lm.end():
                    pass
                elif trailing and _FORWARD_BIND_RE.match(trailing) is None:
                    # A mid-fragment marker leaves its clause punctuation on
                    # the uncovered tail ("claimA [S1]、claimB") — joiners are
                    # not claim content, so strip them before the length gate.
                    sentence = trailing.lstrip("、，,.．・:：;；")
                    nums = []
                    bare = _BRACKET_RE.sub(
                        " ", unicodedata.normalize("NFKC", sentence)
                    ).strip()
                    has_claim = _has_claim(bare)
        # Not a pure citation trailer: any still-pending sentence was never resolved
        # by a trailing citation, so it truly has no citation attached — flag it.
        if pending is not None:
            out.append(pending)
            pending = None
        if nums:
            continue  # this fragment carries its own citation — not uncited
        if list_scope:
            continue  # enumeration item covered by the cited lead-in
        if not has_claim:
            continue  # too short/trivial to carry a claim worth flagging
        disclaimer_text = _expand_english_contractions(sentence.casefold())
        if any(marker in disclaimer_text for marker in _DISCLAIMER_MARKERS):
            continue  # explicit "not in source" — correct behavior, not a gap
        if _FRAMING_RE.match(bare):
            continue  # describes the answer's structure, not source content
        # A question asserts nothing; the faq/study_guide kinds ask 5-8 questions
        # per output (studio.py prompts), and each becomes its own citation-less
        # sentence at this split boundary — flagging them would violate this
        # module's own "stay silent unless certain" principle by systematically
        # false-positiving every well-formed, correctly-cited FAQ/study-guide output.
        if looks_like_question(sentence):
            continue
        pending = sentence  # wait to see if a trailing citation-only fragment resolves it
    if pending is not None:
        out.append(pending)
    return out


def found_bits(detail: dict[str, float] | None) -> list[tuple[str, float]]:
    """Ordered (channel, value) pairs from a retrieval-provenance detail map.

    `report["source_detail"]["S#"]` holds `Hit.detail` of the top hit — which
    RRF channel surfaced the source (rrf_bm25_rank / rrf_vec_rank, 1-based
    ranks) and whether its terms were present (`lex`). Every surface that
    explains "why this source was retrieved" (CLI [S#] line, export legend)
    shares this one extraction so they can't drift on key names or order.
    """
    if not detail:
        return []
    out: list[tuple[str, float]] = []
    for key in ("rrf_bm25_rank", "rrf_vec_rank", "lex"):
        v = detail.get(key)
        kind = {"rrf_bm25_rank": "fts", "rrf_vec_rank": "vec", "lex": "lex"}[key]
        if isinstance(v, (int, float)) and v:
            out.append((kind, float(v)))
    return out


def make_report(
    text: str,
    source_titles: list[str],
    source_ids: list[int] | None = None,
    source_bodies: list[str] | None = None,
    source_contexts: list[str] | None = None,
    source_chunk_ids: list[list[int]] | None = None,
    source_detail: list[dict[str, float]] | None = None,
    *,
    source_revisions: dict[str, int] | None = None,
    check_uncited: bool = True,
    history: str = "",
) -> CitationReport:
    """Build the citation_report attached to every generated answer/output.

    check_uncited=False skips uncited_sentences() — used for degraded-mode text
    (qa.degraded_context), which prepends a system meta-message ("LLM endpoint
    unreachable...") that carries no citation but is not a content claim about
    the sources; flagging it as an unsupported assertion would be a false positive.

    source_contexts (S1..Sn order, "" where a source has no section) surfaces the
    heading path each citation is grounded in; only non-empty entries are stored.
    """
    n = len(source_titles)
    valid, invalid = validate_citations(text, n)
    report = CitationReport(
        cited=valid,
        invalid=invalid,
        coverage=(len(set(valid)) / n) if n else 0.0,
        n_sources=n,
        source_map={f"S{i + 1}": t for i, t in enumerate(source_titles)},
    )
    if source_revisions:
        report["source_revisions"] = source_revisions
    if source_ids is not None:
        if len(source_ids) != n:
            raise ValueError(
                f"source_ids length {len(source_ids)} must match source_titles length {n}"
            )
        report["source_id_map"] = {f"S{i + 1}": sid for i, sid in enumerate(source_ids)}
    if source_bodies is not None:
        if len(source_bodies) != n:
            raise ValueError(
                f"source_bodies length {len(source_bodies)} must match source_titles length {n}"
            )
        sugg: dict[int, int] = {}
        src_bodies_map = {i + 1: body for i, body in enumerate(source_bodies)}
        confirmed, misattributed = verify_grounding(
            text, src_bodies_map, suggested=sugg, require_wording=True
        )
        report["misattributed"] = misattributed
        num_mis = numeric_mismatches(text, src_bodies_map)
        if num_mis:
            report["numeric_mismatch"] = num_mis
        quote_mis = quote_mismatches(text, src_bodies_map, suggested=sugg)
        if quote_mis:
            # Same evidence shape as misattributed — the claim's content lives
            # in a different source — so it merges into that flag, while
            # quote_mismatch records which numbers were flagged via quotes.
            report["misattributed"] = sorted(set(misattributed) | set(quote_mis))
            report["quote_mismatch"] = quote_mis
        if sugg:
            # "S#"-keyed so JSON round-trips keep string keys (persisted reports
            # are re-read via json.loads, which stringifies int keys anyway).
            report["misattributed_suggested"] = {
                f"S{n}": f"S{k}" for n, k in sorted(sugg.items())
            }
        unit_mis = unit_mismatches(text, {i + 1: body for i, body in enumerate(source_bodies)})
        if unit_mis:
            report["unit_mismatch"] = unit_mis
        neg_mis = negation_mismatches(text, {i + 1: body for i, body in enumerate(source_bodies)})
        if neg_mis:
            report["negation_mismatch"] = neg_mis
        warned = set(report["misattributed"]).union(num_mis, unit_mis, neg_mis)
        report["confirmed"] = [i for i in confirmed if i not in warned]
        # Each body is already bounded by the context token budget (~300–400 tokens
        # ≈ 1 200 chars max), so storing the full body is compact and safe.
        report["source_excerpts"] = {f"S{i + 1}": body for i, body in enumerate(source_bodies)}
    if source_contexts is not None:
        if len(source_contexts) != n:
            raise ValueError(
                f"source_contexts length {len(source_contexts)} must match"
                f" source_titles length {n}"
            )
        sc = {f"S{i + 1}": ctx for i, ctx in enumerate(source_contexts) if ctx}
        if sc:
            report["source_contexts"] = sc
    if source_chunk_ids is not None:
        if len(source_chunk_ids) != n:
            raise ValueError(
                f"source_chunk_ids length {len(source_chunk_ids)} must match"
                f" source_titles length {n}"
            )
        sci = {f"S{i + 1}": ids for i, ids in enumerate(source_chunk_ids) if ids}
        if sci:
            report["source_chunk_ids"] = sci
    if source_detail is not None:
        if len(source_detail) != n:
            raise ValueError(
                f"source_detail length {len(source_detail)} must match"
                f" source_titles length {n}"
            )
        sd = {f"S{i + 1}": d for i, d in enumerate(source_detail) if d}
        if sd:
            report["source_detail"] = sd
    if n and check_uncited:
        uncited = uncited_sentences(text)
        if uncited:
            report["uncited"] = uncited
            evidence = source_bodies or []
            bodies = [_evidence_text(b) for b in evidence]
            quote_bodies = [" ".join(_match_fold(b).split()) for b in evidence]
            light_sentences = [
                {_light_wording(_evidence_text(s)) for s in _sentence_parts(b)}
                for b in evidence
            ]
            supported: list[str] = []
            supported_src: dict[str, str] = {}
            for s in uncited:
                bare = _BRACKET_RE.sub(" ", unicodedata.normalize("NFKC", s)).strip()
                if _is_numeric_answer(bare):
                    continue  # The same value in a source may answer a different question.
                wording = _evidence_text(s)
                match = next(
                    (i for i, body in enumerate(bodies) if _contains_wording(wording, body)), None
                )
                if match is None and wording:
                    quote = _QUOTE_RE.fullmatch(wording)
                    if quote is not None:
                        payload = next(g for g in quote.groups() if g is not None)
                        if not _is_numeric_answer(payload.strip()):
                            match = next(
                                (i for i, body in enumerate(quote_bodies)
                                 if _contains_wording(payload, body)), None
                            )
                    else:
                        light = _light_wording(wording)
                        match = next(
                            (i for i, sentences in enumerate(light_sentences)
                             if light in sentences),
                            None,
                        )
                if match is not None:
                    supported.append(s)
                    # Name the best-matching source so the fix is "add [S#]",
                    # not "re-read every source" (v0.2.216).
                    supported_src[s] = f"S{match + 1}"
            if supported:
                report["uncited_supported"] = supported
                report["uncited_supported_source"] = supported_src
    deg = degenerate_spans(text, history=history)
    if deg:
        report["degenerate"] = deg
    contra = self_contradictions(text, history=history)
    if contra:
        report["self_contradiction"] = contra
    return report
