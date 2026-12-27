"""Retrieval pipeline: BM25 + vector, RRF fusion, rerank, MMR.

Design (Plan.md / Hako v0.10.2 lineage):
- BM25 via SQLite FTS5 trigram (CJK-capable). LIKE fallback for short queries.
- Vector scores computed in-process over notebook chunks (local scale).
- Fusion: Reciprocal Rank Fusion (Cormack et al. SIGIR 2009, k=60) replaces
  the previous min-max-normalized convex combination. RRF is robust to
  scale incompatibility between BM25 (TF-IDF-like) and cosine ([0,1]) scores.
- Zero-dependency lexical reranker + MMR diversity (arXiv:2305.14499 lineage).
- Without embeddings the pipeline degrades to pure BM25 (first-class mode).
"""

from __future__ import annotations

import array
import heapq
import json
import math
import operator
import os
import re
import sqlite3
import sys
import threading
import unicodedata
from collections import OrderedDict
from collections.abc import Iterator, Sequence
from collections.abc import Set as AbstractSet
from contextlib import nullcontext
from dataclasses import dataclass, field
from io import BytesIO

from . import accel
from .chunk import (
    _CJK_RANGES,
    _KYU_TO_SHIN,
    _SHIN_TO_KYU,
    _ascii_fold,
    _match_fold,
    is_cjk,
)
from .citation import _ERAS, _KANJI_DIGIT, _numbers_expanded
from .config import BIGRAM_CACHE_SIZE, TOP_K, vector_matrix_budget_bytes
from .store import Store, _search_pool_score, normalize_search

_WORD_RE = re.compile(r"[A-Za-z0-9_]+")
# Built from chunk._CJK_RANGES (the same table is_cjk()/query_terms()/fts_query()
# already use) instead of a second hand-picked range literal \u2014 the original
# hardcoded [\u3041-\u30FF\u4E00-\u9FFF] only covered hiragana/katakana/CJK
# ideographs, silently failing (and inverting into a positive match) for
# Hangul, Thai, Lao, Myanmar, Khmer, CJK ext A-H, and fullwidth digits/letters.
_CJK_NEG_CLASS = "".join(f"\\U{lo:08X}-\\U{hi:08X}" for lo, hi in _CJK_RANGES)
# Lookbehind class for "this hyphen is attached to a preceding word, so it's an
# ordinary hyphen, not negation syntax" (e.g. "state-of-the-art"). This must
# exclude CJK Symbols and Punctuation (U+3000-U+303F, \u3002\u3001\u3000 etc.) the same way
# _is_cjk_word() does below \u2014 those are word BOUNDARIES, not word characters,
# so a hyphen right after one (e.g. a full-width space) should still be able to
# introduce negation. v0.2.118 extended the POSITIVE match side (_CJK_NEG_CLASS,
# what CAN be negated) to cover every _CJK_RANGES script, but never extended
# this lookbehind (what precedes a hyphen that DISQUALIFIES it from being
# negation) to match \u2014 so a hyphen tightly glued to a preceding CJK word
# character (e.g.
# "\u30A2\u30EB\u30B4\u30EA\u30BA\u30E0\u306E-\u6700\u9069\u5316",
# hiragana \u306E directly before the hyphen) was misparsed as
# `-\u6700\u9069\u5316` negation syntax instead of an ordinary in-sentence
# hyphen, silently discarding real query content.
_CJK_WORD_NEG_CLASS = "".join(
    f"\\U{lo:08X}-\\U{hi:08X}" for lo, hi in _CJK_RANGES if (lo, hi) != (0x3000, 0x303F)
)
# Every dash a keyboard or IME can emit, not just ASCII '-': the
# U+2010-2015 dash family (hyphen, non-breaking hyphen, figure/en/em
# dashes, horizontal bar), U+2212 minus sign, U+FE63 small
# hyphen-minus and U+FF0D fullwidth hyphen-minus — the two most
# common fullwidth-IME outputs for '-'. 'ー'/'ｰ' are deliberately
# absent: prolonged-sound marks are CJK word characters (スーパー,
# ｼﾞｰｸ), so treating them as negation syntax would misparse real
# terms.  Before this, '猫 −犬' negated nothing and POSITIVELY
# searched 犬 — the exact opposite of the user's exclusion.
_NEG_DASHES = "\\-‐-―−﹣－"
_NEG_RE = re.compile(
    rf"(?<![A-Za-z0-9_])(?<![{_CJK_WORD_NEG_CLASS}])"
    rf"[{_NEG_DASHES}]([A-Za-z0-9_]+|[{_CJK_NEG_CLASS}]+)"
)


def neg_terms(query: str) -> list[str]:
    """Extract negated terms from a query (`-word`, `-日本語`).

    A leading minus not preceded by a word character introduces a negative
    filter.  The matched tokens are lower-cased for case-insensitive matching.
    Example: "Python -2.7 -legacy" → ["2.7", "legacy"] (note: "2.7" contains
    a dot that _NEG_RE does not capture across; the caller strips the raw hit).
    """
    return [m.group(1).casefold() for m in _NEG_RE.finditer(query)]


def strip_neg_terms(query: str) -> str:
    """Return query with all `-term` tokens removed (for FTS5/LIKE processing)."""
    return _NEG_RE.sub("", query).strip()


@dataclass
class Hit:
    chunk_id: int
    source_id: int
    text: str
    score: float
    bm25: float = 0.0
    vec: float = 0.0
    detail: dict[str, float] = field(default_factory=dict)
    # The chunk's indexed context breadcrumb ("title > heading > …", v0.2.123).
    # Retrieval-only until now; carried on the Hit so build_context() can surface
    # the section a citation came from in the UI. Defaults to "" so every existing
    # positional Hit(...) construction in tests stays valid.
    context: str = ""
    # The chunk's sequence index within its source (v0.2.207). -1 = unknown
    # (test-constructed hits); build_context() merges hits with consecutive
    # known seqs instead of inserting a false "…" discontinuity.
    seq: int = -1


# --- query helpers --------------------------------------------------------


def _is_cjk_word(ch: str) -> bool:
    """CJK content character (letter/syllable), excluding CJK Symbols and Punctuation.

    CJK Symbols and Punctuation (U+3000–U+303F) includes 。、　 etc. which
    act as word-boundary characters in query tokenisation. is_cjk() includes
    that block (for token-budget estimation) so we need a separate predicate.

    Exception: 々 (U+3005, ideographic iteration mark) appears inside words
    (人々, 様々) and must stay part of CJK word runs, not break them.

    The halfwidth block (U+FF61–FF65) gets the mirror-image treatment, so a
    halfwidth string tokenises exactly like its fullwidth equivalent: ｡｢｣､ are
    boundaries like 。「」、, while ･ (U+FF65) stays a word character because its
    NFKC target ・ (U+30FB) already is one.  Without this, ｿﾌﾄｳｪｱ･ｱｰｷﾃｸﾁｬ and
    ソフトウェア・アーキテクチャ would split into different numbers of terms.
    """
    # Letters, digits and combining marks of every script are word characters
    # (v0.2.529): Unicode alnum covers the alphabetic blocks _CJK_RANGES now
    # contains (accented Latin, Cyrillic, Greek, Hebrew, Arabic, Indic...)
    # without enumerating each letter subrange, and the mark categories
    # (Mn/Mc/Me) continue a run so decomposed spellings (e+◌́, Devanagari
    # matras) stay whole.  Punctuation inside those blocks (Hebrew ־,
    # Arabic ؛؟, danda, Armenian stops) drops out by not being alnum — no
    # per-block punct tables.  ASCII stays on _WORD_RE's side: 'café' still
    # splits 'caf' + 'é' so a glued 'Python入門' query keeps two terms
    # rather than narrowing to one contiguous-match term.
    if ch.isascii():
        return False
    if ch.isalnum() or unicodedata.category(ch) in ("Mn", "Mc", "Me"):
        return True
    cp = ord(ch)
    if not is_cjk(ch):
        return False
    # Punctuation category inside any block is a boundary — the alphabetic
    # blocks taken near-whole carry their own stops (، ؛ ؟ ־ । ፣՝ etc.)
    # and must not glue runs.  ・ and ･ stay word characters: they join
    # kana terms exactly like the existing block-exclusion handles them.
    if unicodedata.category(ch).startswith("P"):
        return ch in "・･"
    if 0x3000 <= cp <= 0x303F:
        # 々/〆 exited via the alnum path and the block's punctuation died
        # at the P-check; what remains is the ideographic space and the
        # symbol marks 〠〶〷 — the marks are words, the space is a boundary.
        return unicodedata.category(ch) == "So"
    # Every other char in a content block is a symbol/glue character — a
    # word char unless it is itself a space (Ogham's U+1680 must not merge
    # the words either side of it).  The ｡｢｣､ chars this test used to
    # list are all Po and exit at the P-check above.
    return not ch.isspace()


def query_terms(query: str) -> list[str]:
    """Split a query into terms: ascii words plus contiguous CJK runs."""
    terms = _WORD_RE.findall(query)
    run = ""
    for ch in query:
        if _is_cjk_word(ch):
            run += ch
        elif run:
            terms.append(run)
            run = ""
    if run:
        terms.append(run)
    return [t for t in terms if t]


def _kana_alt(term: str) -> str:
    """Return the hiragana↔katakana alternate of a kana run, or the original term.

    Converts katakana (U+30A1–U+30F6) ↔ hiragana (U+3041–U+3096) character by
    character.  Pure kanji or mixed kanji/kana strings are converted on the kana
    characters only.  Returns the original string unchanged when no conversion
    occurred (e.g. pure kanji terms like 書院).

    Rationale: documents indexed with katakana (コード) are missed by hiragana
    queries (こーど) and vice-versa, because SQLite FTS5 trigram tokeniser is
    not kana-aware.  Adding alternate-script trigrams to the OR expression
    bridges the gap without a language detection dependency.
    """
    result = []
    changed = False
    for c in term:
        cp = ord(c)
        if 0x30A1 <= cp <= 0x30F6:  # full-width katakana → hiragana
            result.append(chr(cp - 0x60))
            changed = True
        elif 0x3041 <= cp <= 0x3096:  # hiragana → katakana
            result.append(chr(cp + 0x60))
            changed = True
        else:
            result.append(c)
    return "".join(result) if changed else term


def _build_fw_to_hw() -> dict[str, str]:
    """Fullwidth-kana → halfwidth map, derived from NFKC rather than hand-written.

    NFKC folds halfwidth to fullwidth (ﾃﾞ → デ), so inverting its own output is
    the only way to get the reverse direction without maintaining a second table
    that can silently drift out of sync — the same "derive it from the shared
    source" discipline v0.2.118 applied to _NEG_RE's character classes.

    Voiced morae need the two-codepoint sequences (ﾃ + ﾞ) as well as the singles,
    because NFKC composes them into one fullwidth character.
    """
    table: dict[str, str] = {}
    for cp in range(0xFF61, 0xFFA0):
        table.setdefault(unicodedata.normalize("NFKC", chr(cp)), chr(cp))
    for base in range(0xFF66, 0xFF9E):
        for mark in ("ﾞ", "ﾟ"):
            composed = unicodedata.normalize("NFKC", chr(base) + mark)
            if len(composed) == 1:
                table.setdefault(composed, chr(base) + mark)
    return table


_FW_TO_HW = _build_fw_to_hw()


def _to_katakana(s: str) -> str:
    """Hiragana → katakana (one-directional, unlike _kana_alt's swap)."""
    return "".join(chr(ord(c) + 0x60) if 0x3041 <= ord(c) <= 0x3096 else c for c in s)


def _to_hiragana(s: str) -> str:
    """Katakana → hiragana (one-directional, unlike _kana_alt's swap)."""
    return "".join(chr(ord(c) - 0x60) if 0x30A1 <= ord(c) <= 0x30F6 else c for c in s)


def _kanji_skeleton(s: str) -> str:
    """*s* with every hiragana character removed (v0.2.224).

    Japanese conjugation and okurigana variance hide the shared kanji stem:
    a query "走った" shares ZERO trigrams with a document saying "走る", and
    "切り替える" vs "切替える" differ inside the word. Both collapse to the
    same skeleton ("走", "切替"), which LIKE needles and FTS grams then match
    — a dictionary-free stem bridge (Sudachi/Kuromoji solve this by inflecting
    to dictionary form; we cannot afford a morphological dictionary, and the
    skeleton covers the *vocabulary-level* mismatch without one).

    Returns "" unless the skeleton still contains a kanji — a pure-kana
    residue ("みーつ" → "ー") would emit a '%ー%' needle that LIKE-matches
    every long-vowel word in the notebook.  Also "" when nothing was removed
    (no hiragana in *s*); the term_variants dedup then drops it.
    """
    skel = "".join(c for c in s if not (0x3041 <= ord(c) <= 0x3096))
    if not any(0x3400 <= ord(c) <= 0x9FFF for c in skel):
        return ""
    return skel


def _to_halfwidth(s: str) -> str:
    """Fullwidth katakana → halfwidth, via the inverted-NFKC table."""
    return "".join(_FW_TO_HW.get(c, c) for c in s)


# Tōyō-era simplified-form → traditional-form pairs (新字体 → 旧字体), the
# common jōyō simplifications. A query or source written in pre-reform
# orthography shares ZERO trigrams with the modern spelling — the same
# all-or-nothing gap the kanji skeleton fixes for inflections (v0.2.224).
def _kyujitai_variants(s: str) -> list[str]:
    """Fully-traditional and fully-simplified spellings of *s*.

    Both directions are emitted because the notebook may mix eras: a modern
    query ("学校") must find a pre-war quotation ("學校") and vice versa.
    Partial conversions are unnecessary — LIKE needles and trigram grams both
    match the whole converted string as a substring/word."""
    out: list[str] = []
    for table in (_SHIN_TO_KYU, _KYU_TO_SHIN):
        v = "".join(table.get(c, c) for c in s)
        if v != s:
            out.append(v)
    return out


def _to_fullwidth_ascii(s: str) -> str:
    """ASCII → fullwidth forms (Ａ-Ｚ ０-９ …), the U+FEE0 offset block."""
    return "".join(chr(ord(c) + 0xFEE0) if 0x21 <= ord(c) <= 0x7E else c for c in s)


_KANJI_DIGIT_REV = {v: k for k, v in _KANJI_DIGIT.items()}


def _kanji_group(n: int, omit_one: bool) -> str:
    """Sub-10000 kanji numeral: place chars 千/百/十 with optional 一-omission."""
    out: list[str] = []
    for place, ch in ((1000, "千"), (100, "百"), (10, "十")):
        d, n = divmod(n, place)
        if d:
            out.append(ch if d == 1 and omit_one else _KANJI_DIGIT_REV[d] + ch)
    if n:
        out.append(_KANJI_DIGIT_REV[n])
    return "".join(out)


def _int_to_kanji(v: int) -> str:
    """Positional kanji numeral for 0 < v < 1e8 — the inverse of
    citation._kanji_value (1000 → 千, 32000 → 三万二千, 12000000 → 千二百万).

    一 is omitted inside the trailing sub-10000 group (1000 = 千, not 一千)
    but kept on magnitude groups (一万, 一億 are the standard spellings)."""
    parts: list[str] = []
    for mag, suf in ((100_000_000, "億"), (10_000, "万")):
        q, v = divmod(v, mag)
        if q:
            parts.append(_kanji_group(q, omit_one=False) + suf)
    if v:
        parts.append(_kanji_group(v, omit_one=True))
    return "".join(parts)


# Live decimal-digit blocks (each Nd row is contiguous 0-9).  NFKC folds
# only the fullwidth row, so Arabic-Indic ٣٤٥, Persian ۳۴۵, Devanagari
# ३४५, Bengali ৩৪৫, Thai ๓๔๕ and friends are byte-distinct spellings
# of the same number with nothing bridging them — query "345" could not
# reach a document writing "٣٤٥", and vice versa, even though Python's
# own \d and int() both treat them as digits.  Unlike the accent-fold
# bridge (open-ended, unenumerable) the digit space is closed: each row
# is a fixed 10-glyph permutation, so the fold enumerates in both
# directions — the script term gains its ASCII fold (which then feeds
# _numeric_variants for 万/億/kanji spellings) and the ASCII term gains
# every script row.
_DIGIT_ROWS: tuple[tuple[str, ...], ...] = (
    tuple("0123456789"),           # ASCII (also the fold target)
    tuple(chr(0x0660 + d) for d in range(10)),   # Arabic-Indic ٠-٩
    tuple(chr(0x06F0 + d) for d in range(10)),   # Extended (Persian/Urdu) ۰-۹
    tuple(chr(0x0966 + d) for d in range(10)),   # Devanagari ०-९
    tuple(chr(0x09E6 + d) for d in range(10)),   # Bengali ০-৯
    tuple(chr(0x0A66 + d) for d in range(10)),   # Gurmukhi ੦-੯
    tuple(chr(0x0AE6 + d) for d in range(10)),   # Gujarati ૦-૯
    tuple(chr(0x0B66 + d) for d in range(10)),   # Oriya ୦-୯
    tuple(chr(0x0BE6 + d) for d in range(10)),   # Tamil ௦-௯
    tuple(chr(0x0C66 + d) for d in range(10)),   # Telugu ౦-౯
    tuple(chr(0x0CE6 + d) for d in range(10)),   # Kannada ೦-೯
    tuple(chr(0x0D66 + d) for d in range(10)),   # Malayalam ൦-൯
    tuple(chr(0x0E50 + d) for d in range(10)),   # Thai ๐-๙
    tuple(chr(0x0ED0 + d) for d in range(10)),   # Lao ໐-໙
    tuple(chr(0x1040 + d) for d in range(10)),   # Myanmar ၀-၉
    tuple(chr(0x17E0 + d) for d in range(10)),   # Khmer ០-៩
    tuple(chr(0x0F20 + d) for d in range(10)),   # Tibetan ༠-༩
    tuple(chr(0x1810 + d) for d in range(10)),   # Mongolian ᠐-᠙
)


# Mass nouns whose final -s is not a plural: the -s drop would emit a live
# unrelated word ('news' -> 'new') that injects high-frequency noise into
# the OR'd variant set — not a cheap dead spelling.
_STEM_INVARIANT = frozenset({"news"})


# Meaning-level synonyms the BM25 leg cannot otherwise reach (v0.2.662,
# product-review #14).  term_variants bridges spelling (width, script,
# kyujitai, inflection); this table bridges *words* — a source that says
# 自動車 is invisible to a 車 query only in the degenerate substring sense,
# but 価格↔値段 and エラー↔error share no characters at all, so without a
# vocabulary bridge such pairs retrieve only through the vector leg, which
# is absent whenever embeddings are off.  The table is deliberately small
# and curated to high-precision pairs: every member of a group is OR'd as
# an extra needle for a query term equal to any other member, so a wrong
# pair would inject live noise rather than a dead pattern — when a pairing
# is debatable it is left out.  English members are lowercase canonical
# forms; the inflection/stem bridges in term_variants cover their
# inflected spellings, and the lookup below also stems the query side.
_SYNONYM_GROUPS: tuple[tuple[str, ...], ...] = (
    # Katakana loanwords ↔ their English words (bilingual corpora).
    ("エラー", "error"), ("サーバ", "サーバー", "server"),
    ("データ", "data"), ("モデル", "model"), ("ネットワーク", "network"),
    ("セキュリティ", "security"), ("パスワード", "password"),
    ("ユーザー", "user"), ("ファイル", "file"), ("システム", "system"),
    ("テスト", "test"), ("ライブラリ", "library"),
    ("データベース", "database"), ("キャッシュ", "cache"),
    ("メモリ", "memory"), ("バックアップ", "backup"),
    ("トークン", "token"), ("プロンプト", "prompt"),
    ("ベクトル", "vector"), ("ログ", "log"), ("スキーマ", "schema"),
    ("バージョン", "version"), ("タグ", "tag"), ("キー", "key"),
    ("ビルド", "build"), ("リリース", "release"), ("レビュー", "review"),
    ("マージ", "merge"), ("ブランチ", "branch"), ("コミット", "commit"),
    ("デプロイ", "deploy"), ("コンテナ", "container"),
    ("インスタンス", "instance"), ("プロセス", "process"),
    ("スレッド", "thread"), ("キュー", "queue"), ("バッファ", "buffer"),
    ("エンコーディング", "encoding"), ("フィールド", "field"),
    ("ハンドラ", "handler"), ("パーサ", "parser"), ("エクスポート", "export"),
    ("インポート", "import"),
    # Japanese terms ↔ English words (non-loanword pairs).
    ("検索", "search"), ("索引", "index"), ("質問", "question"),
    ("回答", "answer"), ("引用", "citation"), ("要約", "summary"),
    ("翻訳", "translation"), ("推論", "inference"),
    ("埋め込み", "embedding"), ("評価", "evaluation"),
    ("性能", "performance"),
    ("暗号", "encryption"), ("署名", "signature"),
    ("証明書", "certificate"), ("脆弱性", "vulnerability"),
    ("脅威", "threat"), ("監査", "audit"),
    ("障害", "outage", "incident"), ("復旧", "recovery"),
    ("圧縮", "compression"), ("更新", "update"), ("変換", "conversion"),
    ("重複", "duplicate"), ("同期", "synchronization"),
    ("並列", "parallel"), ("遅延", "latency"), ("要求", "request"),
    ("応答", "response"), ("入力", "input"), ("出力", "output"),
    ("実行", "execution"), ("権限", "permission"),
    ("設定", "config", "configuration", "settings"), ("管理", "management"),
    ("開発", "development"), ("設計", "design"),
    ("実装", "implementation"), ("仕様", "specification"),
    ("要件", "requirement"), ("方法", "method"), ("手順", "procedure"),
    ("方針", "policy"), ("品質", "quality"), ("保守", "maintenance"),
    ("改善", "improvement"), ("最適化", "optimization"),
    ("効率", "efficiency"), ("予算", "budget"), ("契約", "contract"),
    ("顧客", "customer"), ("市場", "market"), ("機能", "feature"),
    ("保存", "save"), ("送信", "send"), ("受信", "receive"),
    ("登録", "registration"), ("警告", "warning"),
    ("通知", "notification"), ("承認", "approval"),
    ("必須", "required"), ("任意", "optional"), ("初期", "initial"),
    ("最大", "maximum"), ("最小", "minimum"), ("平均", "average"),
    ("合計", "total"), ("画面", "screen"), ("印刷", "print"),
    ("起動", "startup"), ("停止", "shutdown"), ("共有", "shared"),
    ("論文", "paper"), ("書籍", "book"),
    ("記事", "article"), ("画像", "image"), ("音声", "audio"),
    ("動画", "video"), ("地図", "map"), ("住所", "address"),
    ("時刻", "time"), ("場所", "location"), ("会社", "company"),
    ("仕事", "work"), ("言語", "language"), ("数値", "numeric"),
    ("文字列", "string"), ("配列", "array"), ("辞書", "dictionary"),
    ("関数", "function"), ("変数", "variable"),
    ("定数", "constant"), ("例外", "exception"), ("接続", "connection"),
    ("再試行", "retry"), ("永続", "persistent"), ("明示", "explicit"),
    ("暗黙", "implicit"), ("内部", "internal"), ("外部", "external"),
    ("公開", "public"), ("秘密", "secret"), ("正常", "normal"),
    ("異常", "abnormal"), ("成功", "success"),
    ("失敗", "failure", "fail"), ("完了", "completion"),
    ("中断", "abort"), ("再開", "resume"), ("詳細", "detail"),
    ("概要", "overview"), ("目的", "purpose"), ("対象", "target"),
    ("範囲", "range"), ("条件", "condition"), ("結果", "result"),
    ("原因", "cause"), ("理由", "reason"), ("変更", "change"),
    ("追加", "addition"), ("削除", "deletion"), ("作成", "create"),
    ("生成", "generation"), ("取得", "fetch"), ("利用", "usage"),
    ("提供", "provision"), ("確認", "check"), ("拒否", "deny"),
    ("許可", "permit"), ("禁止", "prohibit"),
    ("既定", "デフォルト", "default"), ("価格", "値段", "price"),
    ("費用", "コスト", "cost"), ("製品", "商品", "product"),
    ("資料", "doc", "ドキュメント", "document"), ("会議", "ミーティング", "meeting"),
    ("認証", "auth", "authentication"), ("運用", "ops", "operations"),
    ("引数", "arg", "argument"),
    # English abbreviations whose expansion is not a substring match.
    ("repo", "repository"), ("param", "parameter"),
    ("env", "environment"), ("info", "information"),
    ("stats", "statistics"), ("admin", "administrator"),
    ("bug", "defect"), ("dir", "directory"),
    # Public buildings and visitor services.
    ("入口", "entrance"), ("出口", "exit"), ("非常口", "emergency exit"),
    ("階段", "staircase", "stairway"), ("エレベーター", "elevator"),
    ("避難", "evacuation"), ("トイレ", "restroom"),
    ("受付窓口", "reception desk"), ("案内所", "information desk"),
    ("クローク", "cloakroom"), ("忘れ物", "lost property", "lost item"),
    ("駐車場", "car park", "parking lot"), ("駐輪場", "bicycle parking"),
    ("連絡先", "contact details", "contact number"),
    ("閲覧室", "reading room"), ("返却箱", "return box"),
    ("清掃", "cleaning"), ("授乳室", "nursing room"),
    ("シャトル", "shuttle"), ("利用証", "library card"),
    ("案内冊子", "guide"),
)


def _build_synonyms() -> dict[str, tuple[str, ...]]:
    """term -> other members of its meaning group (v0.2.662).

    A member listed in two groups unions both co-member sets rather than
    the later group silently replacing the earlier mapping.
    """
    out: dict[str, tuple[str, ...]] = {}
    for group in _SYNONYM_GROUPS:
        for member in group:
            others = list(out.get(member, ()))
            for co in group:
                if co != member and co not in others:
                    others.append(co)
            out[member] = tuple(others)
    return out


_SYNONYMS = _build_synonyms()


def _synonym_variants(norm: str) -> list[str]:
    """Meaning-level spellings of *norm* from the curated synonym table.

    *norm* is the query term's NFKC form (term_variants already computed it).
    Lookup keys: the NFKC form itself, its casefold (so 'ERROR' reaches the
    lowercase English members), its katakana spelling (hiragana query ->
    loanword row), and the English stems _stem_variants emits (so 'errors'
    reaches 'error' -> エラー).  Members are emitted verbatim — they are not
    re-expanded, so a synonym's own width/stem spellings do not join in:
    the FTS trigram folds case anyway, and the LIKE fallback shares the
    same case-fold limit every other variant does.  Each synonym is an
    OR'd extra needle — a dead spelling costs one pattern, a wrong pairing
    is excluded from the table rather than tolerated.
    """
    keys = [norm, norm.casefold(), _to_katakana(norm)]
    keys.extend(_stem_variants(norm))
    out: list[str] = []
    for key in keys:
        for member in _SYNONYMS.get(key, ()):
            if member != norm and member not in out:
                out.append(member)
    return out


def _stem_variants(term: str) -> list[str]:
    """Singular/base spellings of an English ASCII term (v0.2.536).

    Neither FTS5's trigram tokeniser nor SQL LIKE stems, so 'documents'
    cannot reach a document that wrote 'document' — the English half of the
    same inflection gap _kanji_skeleton bridges for Japanese conjugation.
    The rule set is deliberately the small, closed BM25-lite family (final
    -s/-es/-ies, -ing/-ed with double-consonant and silent-e handling, -ly):
    every emitted stem keeps a ≥3-char alphabetic base, inflection-lookalike
    endings that aren't ('this', 'status', 'hiss') are excluded by shape,
    and each candidate is an OR'd extra term — a dead spelling costs one
    pattern but can never hide a real hit.  Casing follows the term's own
    first letter so 'Documents' yields 'Document'.  Non-ASCII and mixed
    alphanumeric terms are untouched."""
    if not (term.isascii() and term.isalpha() and len(term) >= 4):
        return []
    low = term.lower()
    stems: list[str] = []

    def add(stem: str) -> None:
        if len(stem) >= 3 and stem != low and stem not in stems:
            stems.append(stem)

    if low.endswith("ies"):
        add(low[:-3] + "y")                    # queries -> query
    if low.endswith(("sses", "shes", "ches", "xes", "zes")):
        add(low[:-2])                          # classes/wishes/watches/boxes
    if low.endswith("s") and not low.endswith(("ss", "us", "is")) and low not in _STEM_INVARIANT:
        add(low[:-1])                          # documents -> document
    if low.endswith("ing"):
        add(low[:-3])                          # hunting -> hunt
        if len(low) >= 7 and low[-4] == low[-5]:
            add(low[:-4])                      # running -> run
        else:
            add(low[:-3] + "e")                # making -> make
    if low.endswith("ed"):
        add(low[:-2])                          # walked -> walk
        add(low[:-2] + "e")                    # achieved -> achieve
        if len(low) >= 6 and low[-3] == low[-4]:
            add(low[:-3])                      # dropped -> drop
    if low.endswith("ly") and len(low) >= 5:
        add(low[:-2])                          # quickly -> quick
    if term[:1].isupper():
        stems = [s[:1].upper() + s[1:] for s in stems]
    return stems


def _digit_variants(term: str) -> list[str]:
    """Script-row spellings of an all-decimal-digit term (v0.2.534).

    Only fires when every char is a decimal digit — decimal() also
    rejects kanji numerals (四 is Lo, not Nd), letters, and mixed
    terms like 'a3', so letter-digit terms never explode into a
    per-script cartesian product of nonsense needles."""
    vals: list[int] = []
    for ch in term:
        if not ch.isdecimal():   # deliberately Unicode-wide: every Nd row
            return []
        vals.append(unicodedata.decimal(ch))
    if not vals:
        return []
    return ["".join(row[d] for d in vals) for row in _DIGIT_ROWS]


def _numeric_variants(term: str) -> list[str]:
    """Magnitude/kanji spellings an all-digit term should also retrieve.

    FTS5 and LIKE match literal characters, so "32000" cannot find a source
    that wrote the value as "3.2万", "32,000", or "三万二千" — the same
    vocabulary-mismatch class term_variants already bridges for kana/width,
    for numeric shorthand this time.  Emitted spellings: comma grouping,
    千/万/億/兆 shorthand (exact and 1-2 decimals), the X万Y split form, and
    the positional kanji numeral (< 1e8 — 億 numerals are rare enough as
    queries that emitting them stays out of scope).
    """
    if not (term.isascii() and term.isdigit()):
        return []
    v = int(term)
    out: list[str] = []
    grouped = f"{v:,}"
    if grouped != term:
        out.append(grouped)
    for mag, suf in ((10**12, "兆"), (10**8, "億"), (10**4, "万"), (10**3, "千")):
        q = v / mag
        if q >= 1 and v % (mag // 100) == 0:
            out.append(f"{q:g}{suf}")
    if v and v < 100_000_000:
        out.append(_int_to_kanji(v))
    # Gregorian year → era-name spellings (v0.2.225): a query "2024" cannot
    # match "令和6年" literally — the same vocabulary-mismatch class as the
    # magnitude shorthand above.  Emit every era whose range covers the year
    # (1989/2019 boundary years belong to two), both ASCII and fullwidth
    # digits, plus the 元年 spelling.  No 年 suffix: '%令和6%' already
    # substring-matches "令和6年", and the 3-char trigram "令和6" matches
    # the FTS gram of it too.
    for name, base, end in _ERAS:
        if base <= v <= end:
            y = v - base + 1
            out.append(f"{name}{y}")
            out.append(f"{name}{_to_fullwidth_ascii(str(y))}")
            if y == 1:
                out.append(f"{name}元")
    if 10_000 <= v < 100_000_000 and v % 10_000:
        out.append(f"{v // 10_000}万{v % 10_000}")
    return [o for o in out if o]


def _numeric_query_terms(query: str) -> list[str]:
    """Digit values the query's shorthand numerals assert — the reverse
    direction of _numeric_variants.

    Resolved at raw-query level because suffix and punctuation characters
    fragment "3.2万" into the meaningless term pieces "3", "2", "万" before
    term_variants can see it.  citation._numbers_expanded already knows every
    equivalence the citation checks use (3.2万→32000, 三万二千→32000,
    1億2000万→120000000, 五割→50, three million→3000000), so the query bridge
    reuses the same canonical values rather than a second table that could
    drift.  Raw digit terms the query already carries come along too —
    fts_query's `seen` dedups the grams they would emit twice.
    """
    return sorted(n for n in _numbers_expanded(query) if n.isascii() and n.isdigit())


def term_variants(term: str) -> list[str]:
    """Width/script spellings of *term* that should all retrieve each other.

    Japanese text encodes the same word three ways — fullwidth kana (データ),
    halfwidth JIS X 0201 kana (ﾃﾞｰﾀ, ubiquitous in cp932 exports, which
    ingest._decode() actively prefers), and fullwidth ASCII (ＧＰＵ, ２０２４,
    ordinary in JA prose). Candidate generation collapses equivalent forms
    to NFKC before matching the index; the variant list also retains literal
    spellings for callers such as phrase matching.

    Conversions are deliberately one-directional and composed off the NFKC form
    rather than iterated to a fixed point: a naive closure over _kana_alt's swap
    emits mixed-width nonsense (でーた → でｰた) because the swap flips fullwidth
    kana while leaving an already-halfwidth ｰ alone.  Only variants that actually
    differ are emitted, so a pure-kanji or plain-ASCII-lowercase term whose forms
    all coincide yields just itself.
    """
    norm = normalize_search(term)
    katakana = _to_katakana(norm)
    candidates = [
        term,
        norm,
        # NFD is the one-directional inverse of NFKC's composition: a
        # canonically-spelled query (한 syllable, 亀 ideograph) must
        # still reach a document whose text is compatibility-decomposed —
        # macOS writes filenames in NFD, and those filenames land in
        # chunk contexts.  For terms with nothing to decompose this is
        # identity and dedups away.
        unicodedata.normalize("NFD", norm),
        _to_hiragana(norm),
        katakana,
        _to_halfwidth(katakana),
    ]
    candidates.append(_kanji_skeleton(norm))
    if norm.isascii():
        candidates.append(_to_fullwidth_ascii(norm))
    candidates.extend(_numeric_variants(norm))
    digits = _digit_variants(norm)
    candidates.extend(digits)
    if digits and not norm.isascii():
        # The ASCII fold of script digits is itself a numeral whose
        # shorthand family must bridge too ('٣٢٠٠٠' → '3.2万' path).
        candidates.extend(_numeric_variants(digits[0]))
    candidates.extend(_kyujitai_variants(norm))
    ascii_folded = _ascii_fold(norm)
    if ascii_folded != norm and ascii_folded.isascii():
        candidates.append(ascii_folded)
    candidates.extend(_stem_variants(norm))
    candidates.extend(_synonym_variants(norm))
    out: list[str] = []
    for v in candidates:
        if v and v not in out:
            out.append(v)
    return out


def _fts_escape(term: str) -> str:
    """Escape a term for inclusion in a double-quoted FTS5 MATCH string.

    Must run per variant at emission time, never once before term_variants():
    NFKC *creates* a double quote out of ＂ (U+FF02), so a term escaped only in
    its raw form can still carry an unescaped quote into the MATCH expression
    through one of its variants.
    """
    return term.replace("\x00", "").replace('"', '""')


def _search_terms(query: str) -> list[str]:
    normalized = normalize_search(query)
    return query_terms(normalized) + _synonym_phrases(normalized) + _numeric_query_terms(query)


def _search_variants(term: str) -> list[str]:
    variants = [*term_variants(term), *_embedded_synonyms(term)]
    return list(dict.fromkeys(map(normalize_search, variants)))


def fts_query(query: str) -> str:
    """Build a recall-oriented FTS5 MATCH expression.

    ASCII words become quoted terms; CJK runs are decomposed into their
    trigrams. Kana/script variants contribute their own grams, but equivalent
    width and compatibility spellings share the same normalized grams.
    Everything is OR-joined: BM25 ranks denser matches higher and precision is
    restored downstream by the lexical reranker + MMR.
    """
    groups: list[str] = []
    seen: set[str] = set()
    for raw_term in _search_terms(query):
        cjk_term = is_cjk(raw_term[0])
        # Synonym members are whole different words, not spellings of the
        # term — exploding one into trigrams would OR each gram as an
        # independent needle ('kata' in a context hits the 'ata' gram of
        # 'database'), so they emit whole only, like an ASCII term.
        synonyms = {*_synonym_variants(raw_term), *_embedded_synonyms(raw_term)}
        for variant in _search_variants(raw_term):
            # Shorter-than-trigram variants contribute nothing here (the gram
            # comprehension below is simply empty); bm25_search's coverage check
            # knows this and keeps the LIKE fallback alive for them.
            if len(variant) < 3:
                continue
            if cjk_term and variant not in synonyms:
                grams = _trigrams(variant)
            else:
                grams = [variant]
            for g in grams:
                if g not in seen:
                    seen.add(g)
                    groups.append(f'"{_fts_escape(g)}"')
    return " OR ".join(groups)


# The standard Lucene/Elasticsearch English stop list — the minimal,
# widely-deployed set; no bespoke additions (a bespoke list is an
# unverifiable knob). _needle_score counts RAW occurrences, so a ubiquitous
# term like "the" or "of" contributes unbounded noise to LIKE-path ranking
# that the FTS path never sees: FTS5's bm25 deweights high-DF terms via IDF
# automatically. Filtering them from the needles — not from the FTS query —
# mirrors that deweighting on exactly the path where it was missing.
_ASCII_STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "but", "by", "for", "if", "in",
    "into", "is", "it", "no", "not", "of", "on", "or", "such", "that", "the",
    "their", "then", "there", "these", "they", "to", "was", "will", "with",
})


def _fallback_needles(query: str) -> list[str]:
    """Substring needles for the LIKE-scan fallback (CJK bigrams + words ≥ 2 chars).

    Single-character ASCII terms (A, I, …) are excluded: '%A%' matches almost
    every English chunk and floods results with irrelevant hits.  Single-char CJK
    terms (猫, 木, …) are kept because they can be meaningful content words and
    a LIKE like '%猫%' is still a selective filter.

    Needles use the same NFKC-normalized forms as the trigram path, including
    kana alternates for short queries that never reach the trigram index.
    """
    terms = _search_terms(query)
    # Filter stopwords only when a content term remains: a query made entirely
    # of stopwords ("to be") keeps its needles — noisy recall beats zero recall.
    keep_stopwords = not any(t.lower() not in _ASCII_STOPWORDS for t in terms)
    needles: list[str] = []
    for raw_term in terms:
        if not is_cjk(raw_term[0]) and len(raw_term) < 2:
            continue
        if not keep_stopwords and raw_term.lower() in _ASCII_STOPWORDS:
            continue
        synonyms = {*_synonym_variants(raw_term), *_embedded_synonyms(raw_term)}
        for term in _search_variants(raw_term):
            if term in synonyms:
                # Whole-word needles only: a synonym's bigrams would substring-
                # collide with unrelated words ('コード' contains 'ード', one
                # bigram of 'パスワード').
                needles.append(term)
            elif is_cjk(term[0]):
                if len(term) >= 2:
                    needles.extend(term[i : i + 2] for i in range(len(term) - 1))
                else:
                    needles.append(term)  # 1-char CJK content word: keep
            elif len(term) >= 2:  # skip single ASCII chars like "A", "I"
                needles.append(term)
    return list(dict.fromkeys(needles))


# --- candidate generation -------------------------------------------------


def _source_scope_params(source_ids: list[int] | None) -> list[str]:
    """Bind values for the scope clause embedded in every retrieval query:
    `` AND (json_array_length(?) = 0 OR s.id IN (SELECT value FROM json_each(?)))``

    ``source_ids`` is serialized once to a JSON array and bound twice — the
    empty array short-circuits on ``json_array_length = 0`` (absent/empty
    scope means the whole notebook), otherwise the ``json_each`` subquery
    restricts hits to the named source ids.  Ids travel as bound JSON
    parameters, never interpolated into SQL text, so the fragment adds no
    injection surface and stays constant across query shapes.
    """
    ids_json = json.dumps([int(i) for i in source_ids or []])
    return [ids_json, ids_json]


def bm25_search(
    store: Store,
    notebook_id: int | None,
    query: str,
    k: int,
    source_ids: list[int] | None = None,
) -> list[Hit]:
    # notebook_id=None is the cross-notebook form (v0.2.649, product-review
    # #7): `? IS NULL` makes the scoping clause vacuous so one SQL text
    # serves both call shapes — no interpolated branching, same bound params.
    # Strip negated tokens before building FTS5/LIKE queries.
    negs = neg_terms(query)
    clean_query = strip_neg_terms(query) if negs else query
    scope_params = _source_scope_params(source_ids)
    pattern = _negative_pattern(negs)
    exclusion = pattern.pattern if pattern is not None else None

    expr = fts_query(clean_query)
    fts_hits: list[Hit] = []
    if expr:
        rows = store.conn.execute(
            "SELECT c.id, c.source_id, c.text, c.context, c.seq,"
            f" bm25(chunks_fts, {_CTX_BM25_WEIGHT}, 1.0) AS rank"
            " FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid"
            " JOIN sources s ON s.id = c.source_id"
            " WHERE chunks_fts MATCH ? AND (? IS NULL OR s.notebook_id = ?)"
            " AND (json_array_length(?) = 0"
            " OR s.id IN (SELECT value FROM json_each(?)))"
            " AND (? IS NULL OR NOT (shoin_search_matches(?, c.text)"
            " OR shoin_search_matches(?, c.context)))"
            " ORDER BY rank, c.id LIMIT ?",
            (expr, notebook_id, notebook_id, *scope_params, exclusion, exclusion, exclusion, k),
        ).fetchall()
        fts_hits.extend(
            Hit(
                r["id"], r["source_id"], r["text"], 0.0,
                bm25=-float(r["rank"]), context=str(r["context"] or ""),
                seq=int(r["seq"]),
            )
            for r in rows
        )
        # Return early only when fts_query covered every query term (no terms with
        # len < 3 were silently skipped).  Short terms still need the LIKE path.
        #
        # Check the same normalized variants sent to FTS5, including short
        # forms such as ｶﾞｽ → ガス and numeric expansions such as 五割 → 50.
        if fts_hits and all(
            len(v) >= 3
            for t in _search_terms(clean_query)
            for v in _search_variants(t)
        ):
            return fts_hits
    # LIKE-scan fallback: covers short queries and any terms with len < 3 that
    # fts_query skips.  Pushing the filter into SQL means every chunk in the notebook
    # is searched regardless of insertion order — no silent truncation for recently-
    # added sources.  SQLite LIKE is case-insensitive for ASCII and case-exact for CJK
    # (correct in both cases since CJK has no case).  Special LIKE characters in
    # the needle ('|', '%', '_') are escaped with '|' as the sentinel.
    #
    # The scan covers c.context as well as c.text.  A bare-term FTS5 MATCH searches
    # every column of chunks_fts, so the FTS path has matched the contextual
    # breadcrumb (source title > heading path, v0.2.123) since that column existed —
    # but this path only ever looked at c.text, so the same term found a
    # heading-only match through one branch and nothing through the other, purely
    # by term length.  That is not a corner case for a JA-first tool: the trigram
    # tokeniser needs >= 3 characters, so EVERY two-character Japanese compound
    # (総説, 経済, 免疫 …) — the most common query shape in Japanese — skips FTS5
    # entirely and lands here, which meant contextual retrieval's headline recall
    # win was silently absent for exactly those queries.
    needles = _fallback_needles(clean_query)
    if not needles:
        if fts_hits or not negs or _search_terms(clean_query):
            # fts_hits or negs-only: same early return as before.  A positive
            # term that produced no needle ('a -cd') is an unmatchable
            # positive, not a negation-only query — keep the empty answer.
            return fts_hits
        # Negation-only query ('-dogs'): no positive term to match, but the
        # corpus is bounded — "everything except X" is a meaningful scan here
        # even though web-scale engines refuse it.  Silently returning []
        # read as "every chunk contains X", the opposite of the truth.
        # All scores are 0; take the first k eligible chunks in ID order.
        rows = store.conn.execute(
            "SELECT c.id, c.source_id, c.text, c.context, c.seq FROM chunks c"
            " JOIN sources s ON s.id = c.source_id"
            " WHERE (? IS NULL OR s.notebook_id = ?)"
            " AND (json_array_length(?) = 0"
            " OR s.id IN (SELECT value FROM json_each(?)))"
            " AND (? IS NULL OR NOT (shoin_search_matches(?, c.text)"
            " OR shoin_search_matches(?, c.context)))"
            " ORDER BY c.id LIMIT ?",
            (notebook_id, notebook_id, *scope_params, exclusion, exclusion, exclusion, k),
        ).fetchall()
        return [
            Hit(r["id"], r["source_id"], str(r["text"]), 0.0,
                context=str(r["context"] or ""), seq=int(r["seq"]))
            for r in rows
        ]
    rows = _like_pool_rows(store, notebook_id, scope_params, needles, k, exclusion)
    folded_needles = tuple(n.casefold() for n in needles)
    like_hits: list[Hit] = []
    for r in rows:
        text = str(r["text"])
        score = _needle_score(text, str(r["context"] or ""), folded_needles)
        if score > 0:
            like_hits.append(
                Hit(r["id"], r["source_id"], text, 0.0, bm25=score,
                    context=str(r["context"] or ""), seq=int(r["seq"]))
            )
    like_hits.sort(key=lambda h: h.bm25, reverse=True)
    if fts_hits:
        # FTS5 found results for long terms; add LIKE score to FTS5 hits so they
        # compare fairly against LIKE-only hits.  Raw FTS5 BM25 is near-zero for
        # small corpora (~2e-6), while LIKE scores are integers (1, 2, …).
        # Without this, the min-max rescale before rerank makes LIKE-only hits
        # dominate even when the FTS5 hit matches more query terms.
        fts_ids = {h.chunk_id for h in fts_hits}
        for h in fts_hits:
            h.bm25 += _needle_score(h.text, h.context, folded_needles)
        fts_hits.extend(h for h in like_hits if h.chunk_id not in fts_ids)
        # Re-sort the combined list after extending with LIKE-only hits.  The
        # previous sort ran before the extend, leaving LIKE-only hits appended
        # after FTS5 hits regardless of score — a LIKE-only chunk with bm25=50
        # would rank behind an FTS5 chunk with bm25=5.  rrf_fuse() uses rank
        # position (1/(k+rank+1)), so a wrong order here gives wrong RRF scores.
        fts_hits.sort(key=lambda h: h.bm25, reverse=True)
        # The LIKE-only path caps at k; cap the merge path for consistency so
        # callers can rely on the k parameter being respected on all code paths.
        return fts_hits[:k]
    return like_hits[:k]


_POOL_LIKE_MAX_NEEDLES = 16
_POOL_SQL_SCORER = threading.Lock()


def _pool_candidates(
    notebook_id: int | None,
    scope_params: list[str],
    needles: list[str],
    exclusion: str | None,
    *,
    native: bool = False,
    batched: bool = False,
) -> tuple[str, list[int | str | None]]:
    source = "chunks_pool_fields" if native else "chunks"
    prefilter = ""
    patterns: list[str] = []
    params: list[int | str | None] = []
    if not native and len(needles) <= _POOL_LIKE_MAX_NEEDLES:
        source = "chunks_pool_fields"
        clauses = " OR ".join(
            "n.text LIKE ? ESCAPE '|' OR n.context LIKE ? ESCAPE '|'" for _ in needles
        )
        prefilter = "".join((" AND (", clauses, ")"))  # ASCII-folded like the Python scorer.
        for needle in needles:
            literal = needle.replace("|", "||").replace("%", "|%").replace("_", "|_")
            pattern = "%" + literal + "%"
            patterns.extend((pattern, pattern))
    elif batched:
        initials = {needle[0] for needle in needles}
        initials |= {c.swapcase() for c in initials if c.isascii()}
        # A hit must contain a needle's first character. Bind a single class
        # instead of scanning both fields independently for every needle.
        if not initials.intersection("]^-\0"):
            source = "chunks_pool_fields"
            prefilter = " AND (n.text GLOB ? OR n.context GLOB ?)"
            pattern = "*[" + "".join(sorted(initials)) + "]*"
            patterns.extend((pattern, pattern))
    where = (
        " FROM " + source + " n JOIN sources s ON s.id = n.source_id"
        " WHERE (? IS NULL OR s.notebook_id = ?)"
        " AND (json_array_length(?) = 0 OR s.id IN (SELECT value FROM json_each(?)))"
        + prefilter
        + " AND (? IS NULL OR NOT (shoin_search_matches(?, n.text)"
        " OR shoin_search_matches(?, n.context)))"
    )
    params.extend((notebook_id, notebook_id, *scope_params, *patterns,
                   exclusion, exclusion, exclusion))
    return where, params


def _pool_pages(
    store: Store, where: str, params: list[int | str | None], page_size: int,
) -> Iterator[list[tuple[int, str, str]]]:
    query = "".join(("SELECT json_group_array(json_array(id, text, context))"
                     " FROM (SELECT n.id, n.text, n.context", where,
                     " AND n.id >= ? ORDER BY n.id LIMIT ?)"))
    # Bundle rows so SQLite doesn't have to reacquire the GIL per chunk.
    after = -(1 << 63)
    while after < 1 << 63:
        payload = store.conn.execute(query, [*params, after, page_size]).fetchone()[0]
        page: list[tuple[int, str, str]] = json.loads(payload)
        yield page
        if len(page) < page_size:
            return
        after = page[-1][0] + 1


def _hydrate_pool(store: Store, ordered: list[int]) -> list[sqlite3.Row]:
    return store.conn.execute(
        "SELECT c.id, c.source_id, c.text, c.context, c.seq"
        " FROM json_each(?) r JOIN chunks c ON c.id=r.value ORDER BY r.key",
        (json.dumps(ordered),),
    ).fetchall()


def _like_pool_accel(
    store: Store,
    notebook_id: int | None,
    scope_params: list[str],
    needles: list[str],
    like_cap: int,
    exclusion: str | None,
) -> list[sqlite3.Row] | None:
    """The LIKE-fallback candidate pool via the Rust kernel, or None.

    The kernel re-implements the SQL selector's *selection* only: the
    same candidate set (score > 0 under the SQL's own formula — ASCII-
    folded non-overlapping occurrence counts in text plus the flat
    context bonus), the same order (score DESC, id ASC), the same cap.
    It streams pages of (id, text, context) into Rust and hydrates only the <=cap
    survivors. _needle_score still computes every pooled chunk's final
    score in Python, exactly as on the SQL path.
    """
    where, params = _pool_candidates(notebook_id, scope_params, needles, exclusion, native=True)
    snapshot = nullcontext() if store.conn.in_transaction else store.read_snapshot()
    with snapshot:
        pages = _pool_pages(store, where, params, page_size=512)
        rows = ((cid, body, context) for page in pages for cid, body, context in page)
        pool = accel.needle_pool(rows, needles, like_cap, _CTX_BM25_WEIGHT)
        return _hydrate_pool(store, pool) if pool is not None else None


def _like_pool_rows(
    store: Store,
    notebook_id: int | None,
    scope_params: list[str],
    needles: list[str],
    k: int,
    exclusion: str | None,
) -> list[sqlite3.Row]:
    """Candidate rows for bm25_search's LIKE fallback, best first.

    Rust is useful when too many terms prevent the SQL LIKE prefilter.
    Otherwise (or if Rust fails), use SQL unless the scorer is busy.
    """
    like_cap = max(k * 10, 2000)
    if len(needles) > _POOL_LIKE_MAX_NEEDLES and accel.available():
        pooled = _like_pool_accel(store, notebook_id, scope_params, needles, like_cap, exclusion)
        if pooled is not None:
            return pooled
    if _POOL_SQL_SCORER.acquire(blocking=False):
        try:
            return _sql_pool_rows(store, notebook_id, scope_params, needles, like_cap, exclusion)
        finally:
            _POOL_SQL_SCORER.release()
    return _batched_pool_rows(store, notebook_id, scope_params, needles, like_cap, exclusion)


def _sql_pool_rows(
    store: Store,
    notebook_id: int | None,
    scope_params: list[str],
    needles: list[str],
    like_cap: int,
    exclusion: str | None,
) -> list[sqlite3.Row]:
    where, params = _pool_candidates(notebook_id, scope_params, needles, exclusion)
    return store.conn.execute(
        "".join(("WITH scored AS MATERIALIZED ("
                 " SELECT n.id, shoin_pool_score(n.text, n.context, ?, ?) AS score", where, ")"
                 ", ranked AS (SELECT id, score FROM scored WHERE score > 0"
                 " ORDER BY score DESC, id LIMIT ?)"
                 " SELECT c.id, c.source_id, c.text, c.context, c.seq"
                 " FROM ranked JOIN chunks c ON c.id = ranked.id"
                 " ORDER BY ranked.score DESC, c.id")),
        [json.dumps(needles), _CTX_BM25_WEIGHT, *params, like_cap],
    ).fetchall()


def _batched_pool_rows(
    store: Store,
    notebook_id: int | None,
    scope_params: list[str],
    needles: list[str],
    like_cap: int,
    exclusion: str | None,
) -> list[sqlite3.Row]:
    where, params = _pool_candidates(notebook_id, scope_params, needles, exclusion, batched=True)
    encoded = json.dumps(needles)

    def scores() -> Iterator[tuple[float, int]]:
        for page in _pool_pages(store, where, params, page_size=128):
            for cid, body, context in page:
                score = _search_pool_score(body, context, encoded, _CTX_BM25_WEIGHT)
                if score > 0:
                    yield score, -cid

    snapshot = nullcontext() if store.conn.in_transaction else store.read_snapshot()
    with snapshot:
        return _hydrate_pool(store, [-cid for _, cid in heapq.nlargest(like_cap, scores())])


# Field weight for the context breadcrumb column, applied identically in the
# FTS path (bm25 column weights — column order is (context, text)) and the
# LIKE path (_needle_score).  A query term appearing in a chunk's section
# breadcrumb is a stronger topicality signal than a body occurrence — the
# standard field-weighting result (BM25F titles get 2-4x); without it the
# v0.2.123 contextual-retrieval investment pays off in recall only, never in
# ranking.  2.0 is the conservative end of the literature range.
# _needle_score must use the SAME weight: the LIKE path's whole point is to
# rank identically to the FTS path for the terms it covers, and an equal-1.0
# fallback would quietly un-rank exactly the heading-matched chunks this
# weight exists to surface (the v0.2.77-79 duplicated-heuristic drift lesson).
_CTX_BM25_WEIGHT = 2.0


def _needle_score(text: str, context: str, folded_needles: tuple[str, ...]) -> float:
    """Count LIKE-fallback needle occurrences across a chunk's text and context.

    The breadcrumb answers a binary question — "does this section's heading
    name the term?" — so its contribution is per-term PRESENCE
    (_CTX_BM25_WEIGHT when present, else 0), not a linear count.  That both
    mirrors FTS5's bm25 saturation (repeated occurrences in the same column
    yield diminishing returns) and keeps the intended ordering: a chunk whose
    body discusses the term three times still outranks one whose breadcrumb
    merely names it once.  The weight itself is deliberately identical to the
    FTS path's bm25(chunks_fts, w, 1.0): the point of scoring context here is
    to remove divergence between the two branches, not to introduce a new
    knob on one of them.  A section's breadcrumb is identical across all of
    that section's chunks, so a context match lifts the whole section
    uniformly and never reorders chunks within it.
    """
    low_text = normalize_search(text).casefold()
    count = sum(map(low_text.count, folded_needles))
    if not context:
        return float(count)
    low_ctx = normalize_search(context).casefold()
    return count + _CTX_BM25_WEIGHT * sum(n in low_ctx for n in folded_needles)


def _negative_pattern(negs: list[str]) -> re.Pattern[str] | None:
    """Match any negated spelling in normalized, case-folded text or context.

    Context is checked for the same reason it is now searched and scored: a chunk
    can be retrieved *because of* its breadcrumb, so `-term` must be able to
    exclude it on that same basis.  Otherwise `legacy` surfaces a source whose only
    mention of it is in its title while `-legacy` cannot suppress it — the filter
    would be blind to exactly the signal that produced the hit.

    Both sides are NFKC-folded for that same reason, one dimension over: now that
    a halfwidth-spelled chunk is retrievable by a fullwidth query, `-データ` has to
    be able to suppress a ﾃﾞｰﾀ-only document.  This does widen `-term` slightly —
    `-GPU` now also excludes a ＧＰＵ-only chunk — which is the intended reading of
    an exclusion, and the symmetric counterpart of the widened positive match.

    ASCII negated terms match as whole WORDS, not substrings: exclusion is
    irreversible, so its overreach is the asymmetric harm of positive-match
    overreach (which broad recall absorbs downstream).  `-api` must drop an
    "api design" chunk but keep a "capital" one; `-ai` must keep "train" and
    "email".  CJK-containing terms keep substring semantics — CJK text has no
    word boundaries and `-儒学` is meant to suppress every chunk containing
    those characters.  The word-char set mirrors query_terms' [0-9A-Za-z_]
    tokenization so the exclusion boundary is the same boundary that produced
    the term.

    The needle side runs through term_variants() for the same reason the
    positive side does (v0.2.537): every spelling a term would *retrieve* it
    must also *exclude*.  `-documents` that cannot drop a 'document' chunk is
    the same silent gap as a 'documents' query that cannot reach it — and now
    visibly asymmetric since stems/accents/digits/kana all bridge positively.
    The widened set stays inside this filter's own discipline: ASCII-spelled
    variants keep whole-word boundaries (a `-documents` stem still spares
    'documentation'), everything else keeps substring semantics.
    """
    ascii_words: set[str] = set()
    substrings: set[str] = set()
    for n in (normalize_search(neg).casefold() for neg in negs):
        for v in term_variants(n):
            fv = normalize_search(v).casefold()
            if re.fullmatch(r"[0-9A-Za-z_]+", fv):
                ascii_words.add(fv)
            else:
                substrings.add(fv)
    if not ascii_words and not substrings:
        return None
    branches = [re.escape(s) for s in sorted(substrings)]
    if ascii_words:
        words = "|".join(re.escape(w) for w in sorted(ascii_words))
        branches.append(rf"(?<![0-9A-Za-z_])(?:{words})(?![0-9A-Za-z_])")
    return re.compile("|".join(branches))


def _apply_neg_filter(hits: list[Hit], negs: list[str]) -> list[Hit]:
    pattern = _negative_pattern(negs)
    if pattern is None:
        return hits
    return [
        h for h in hits
        if not pattern.search(normalize_search(h.text).casefold())
        and not pattern.search(normalize_search(h.context).casefold())
    ]


# --- pseudo-relevance feedback (PRF) --------------------------------------
#
# BM25's residual weakness is vocabulary mismatch: a chunk that shares no
# query term's spelling (even via term_variants) is invisible to the index.
# Classical PRF (Lavrenko & Croft, SIGIR 2001 "Relevance-based language
# models"; Abdul-Jaleel et al., TREC 2004; revisited for BM25 by Jedidi & Lin,
# SIGIR 2026) treats the top-ranked documents as relevant and expands the
# query with their shared distinctive terms.  Unlike multi-query RAG-Fusion
# (SHOIN_MULTI_QUERY), this costs no LLM call and works offline.

PRF_DOCS = 3  # feedback docs: bottom of the classic 3-10 range — least drift
PRF_MIN_DOCS = 2  # a term in >=2 of the top docs is topical, not one doc's noise
PRF_TERMS = 8  # bounded expansion: noise and OR-list size both stay small
_PRF_NGRAMS = (2, 3)  # CJK grams: 2-char compounds + the FTS trigram itself


def _prf_terms(hits: list[Hit], query: str) -> list[str]:
    """Distinctive terms shared by the top feedback hits, minus query vocabulary.

    A candidate must appear in at least PRF_MIN_DOCS of the PRF_DOCS feedback
    hits — the cheapest available evidence it is topical rather than one
    document's idiosyncrasy — and must not already be in the query (a term the
    user already typed adds nothing).  CJK candidates are 2- and 3-char grams
    (the codebase's existing LIKE/FTS granularity); ASCII candidates are whole
    words >= 3 chars, matching fts_query's whole-term threshold.  Exclusion
    uses each gram's full spelling-variant set, so a katakana gram in the docs
    is not re-added against a hiragana query (and vice-versa).  Doc-frequency
    counts by the FOLDED gram (v0.2.544): データベース in one feedback hit
    and でーたべーす in another is one topical term — literal keys split the
    evidence across spellings, dropping a term both docs share below
    PRF_MIN_DOCS and listing variant grams of it twice.
    """
    docs = hits[:PRF_DOCS]
    if len(docs) < PRF_MIN_DOCS:
        return []
    norm_q = normalize_search(query).casefold()
    query_vocab = {v.casefold() for t in _search_terms(query) for v in _search_variants(t)}
    counts: dict[str, int] = {}
    reps: dict[str, str] = {}
    for h in docs:
        seen_in_doc: set[str] = set()
        for term in query_terms(normalize_search(f"{h.text} {h.context}")):
            if is_cjk(term[0]):
                for n in _PRF_NGRAMS:
                    seen_in_doc.update(term[i : i + n] for i in range(len(term) - n + 1))
            elif len(term) >= 3:
                seen_in_doc.add(term.casefold())
        for g in seen_in_doc:
            kf = _match_fold(g)
            counts[kf] = counts.get(kf, 0) + 1
            reps.setdefault(kf, g)
    cands = [
        reps[kf]
        for kf, c in counts.items()
        if c >= PRF_MIN_DOCS
        and all(
            v.casefold() not in query_vocab and v.casefold() not in norm_q
            for v in _search_variants(reps[kf])
        )
    ]
    # df desc, longer grams first (more specific), then text — deterministic.
    cands.sort(key=lambda g: (-counts[_match_fold(g)], -len(g), g))
    return cands[:PRF_TERMS]


def bm25_prf_search(
    store: Store,
    notebook_id: int | None,
    query: str,
    k: int,
    source_ids: list[int] | None = None,
) -> list[Hit]:
    """bm25_search plus one pseudo-relevance-feedback pass (see _prf_terms).

    The expanded second pass runs only when the first left the result list
    under-filled (< k): a pool already at capacity has no recall head-room for
    expansion to add, so the extra search would be pure cost.  The expanded
    query appends PRF terms AFTER the original text, so `-term` negations keep
    parsing identically and still filter both passes.  Expanded-only hits can
    only add recall here: keep first-pass ranks and append expansion-only
    hits in second-pass order. Scores from different query expressions
    are not comparable.
    """
    hits = bm25_search(store, notebook_id, query, k, source_ids)
    if len(hits) >= k:
        return hits
    terms = _prf_terms(hits, query)
    if not terms:
        return hits
    extra = bm25_search(store, notebook_id, f"{query} {' '.join(terms)}", k, source_ids)
    seen = {h.chunk_id for h in hits}
    # Expansion-surfaced chunks match a SYSTEM-proposed term, not the user's
    # vocabulary — detail["exp"] lets _tail_cut tell them apart from hits that
    # reached the pool sharing no retrieval term at all (the real clip class).
    extras = [h for h in extra if h.chunk_id not in seen]
    for h in extras:
        h.detail["exp"] = 1.0
    # The second pass can match entirely different terms and even switch from
    # FTS to LIKE. Comparing its scores to the original scores can put a hit
    # that only matches a repeated breadcrumb ahead of actual query evidence.
    # Keep the first-pass order before RRF reads these positions. Expansion
    # candidates still have normal relative ranks within their own pass and
    # remain available to downstream reranking and diversity selection.
    remaining = k - len(hits)
    return hits + extras[:remaining]


_MUL = operator.mul  # bound once: map(operator.mul, ...) beats a generator expression
# Concurrent scans contend for the GIL at every SQLite cursor step.
_VECTOR_SCORER = threading.Lock()


def _vec_norm(v: Sequence[float]) -> float:
    return math.sqrt(sum(map(_MUL, v, v)))


def _cosine_prepared(query: Sequence[float], query_norm: float, vec: Sequence[float]) -> float:
    """cosine() with the QUERY's norm already computed.

    vector_search compares one query against every chunk in the notebook, so the
    query's norm is loop-invariant — recomputing it per chunk spent len(query)
    multiply-adds per row for a value that never changes (768 * 50,000 = 38.4M
    wasted operations at the documented MAX_CHUNKS_PER_NOTEBOOK). Same
    hoist-the-invariant fix as v0.2.145 did for the NFKC folds in rerank().

    Results are bit-identical to cosine(): the same dot / (|q| * |v|), only with
    |q| supplied. Accepts any float Sequence so callers can pass an array('f')
    straight from the BLOB instead of materializing a 768-element list per chunk.
    """
    if len(query) != len(vec):
        return 0.0
    return _cosine_with_norms(query, query_norm, vec, _vec_norm(vec))


def _cosine_with_norms(
    query: Sequence[float], query_norm: float, vec: Sequence[float], vec_norm: float
) -> float:
    """cosine() with BOTH norms supplied.

    A chunk's own norm does not change between queries either, so migration 7
    stores it beside the BLOB (set_embedding is its only writer, and writes both
    in one UPDATE, so they cannot drift). That removed the larger half of the
    remaining per-chunk cost: 16.9 us of norm vs 14.1 us of dot product, measured.
    """
    if not query_norm or not vec_norm:
        return 0.0
    # map() stops at the shorter vector: a query/stored dimension mismatch
    # (e.g. SHOIN_EMBED_MODEL switched without reindexing, or a corrupt blob)
    # would fabricate a score from the leading dims. Match cosine()'s
    # len-mismatch -> 0.0 semantics so the hit simply carries no vector signal.
    if len(query) != len(vec):
        return 0.0
    result = sum(map(_MUL, query, vec)) / (query_norm * vec_norm)
    return result if math.isfinite(result) else 0.0


def cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    return _cosine_prepared(a, _vec_norm(a), b)


def _rank_vector_rows(
    store: Store,
    notebook_id: int | None,
    query_vec: list[float],
    k: int,
    scope_params: list[str],
    exclusion: str | None,
) -> list[tuple[int, float]]:
    if (
        notebook_id is not None and exclusion is None and _VECTOR_MATRIX_BUDGET
        and accel.vector_matrix_available()
    ):
        matrix = _vector_matrix(store, notebook_id, len(query_vec))
        if matrix is not None:
            return matrix.rank(query_vec, k, json.loads(scope_params[0]))

    def _scan() -> sqlite3.Cursor:
        cur = store.conn.cursor()
        cur.row_factory = None
        return cur.execute(
            "SELECT c.id, c.embedding, c.embedding_norm FROM chunks c"
            " JOIN sources s ON s.id = c.source_id"
            " WHERE (? IS NULL OR s.notebook_id = ?) AND c.embedding IS NOT NULL"
            " AND (json_array_length(?) = 0"
            " OR s.id IN (SELECT value FROM json_each(?)))"
            " AND (? IS NULL OR NOT (shoin_search_matches(?, c.text)"
            " OR shoin_search_matches(?, c.context)))",
            (notebook_id, notebook_id, *scope_params, exclusion, exclusion, exclusion),
        )

    def _native_rows() -> Iterator[tuple[int, bytes, float | None]]:
        for cid, blob, norm in _scan():
            if isinstance(blob, bytes) and (norm is None or isinstance(norm, (int, float))):
                yield cid, blob, norm

    ranked = accel.vector_topk(query_vec, _native_rows(), k)
    if ranked is not None:
        return ranked

    query_norm = _vec_norm(query_vec)

    def _positive_scores() -> Iterator[tuple[int, float]]:
        for cid, blob, norm in _scan():
            vec = array.array("f")
            try:
                vec.frombytes(blob)
                vec_norm = _vec_norm(vec) if norm is None else float(norm)
            except (ValueError, TypeError):
                continue  # Corrupt embedding or norm; BM25 still covers this row.
            score = _cosine_with_norms(query_vec, query_norm, vec, vec_norm)
            if score > 0.0:
                yield cid, score

    return heapq.nlargest(k, _positive_scores(), key=lambda candidate: candidate[1])


def _hydrate_vector_hits(store: Store, ranked: list[tuple[int, float]]) -> list[Hit]:
    if not ranked:
        return []
    fetched = store.conn.execute(
        "SELECT c.id, c.source_id, c.text, c.context, c.seq FROM chunks c"
        " WHERE c.id IN (SELECT value FROM json_each(?))",
        (json.dumps([cid for cid, _score in ranked]),),
    ).fetchall()
    by_id = {int(r["id"]): r for r in fetched}
    hits: list[Hit] = []
    for cid, score in ranked:
        r = by_id.get(cid)
        if r is None:
            continue
        hits.append(
            Hit(
                r["id"],
                r["source_id"],
                r["text"],
                0.0,
                vec=score,
                context=str(r["context"] or ""),
                seq=int(r["seq"]),
            )
        )
    return hits


def vector_search(
    store: Store,
    notebook_id: int | None,
    query_vec: list[float] | None,
    k: int,
    source_ids: list[int] | None = None,
    *,
    exclusion: str | None = None,
) -> list[Hit]:
    if not query_vec or k <= 0:
        return []
    # Filter before ranking; hydrate only the top-k text from the same snapshot.
    # The bounded heap keeps ties in scan order and excludes non-positive scores.
    scope_params = _source_scope_params(source_ids)
    snapshot = nullcontext() if store.conn.in_transaction else store.read_snapshot()
    with snapshot:
        with _VECTOR_SCORER:
            ranked = _rank_vector_rows(store, notebook_id, query_vec, k, scope_params, exclusion)
        return _hydrate_vector_hits(store, ranked)


# --- fusion ---------------------------------------------------------------


def _minmax(values: list[float]) -> list[float]:
    if not values:
        return []
    lo, hi = min(values), max(values)
    if hi - lo < 1e-12:
        # All values are essentially equal. Near-zero means no signal → 0.0.
        # Equal and non-zero means undifferentiated relevance → 1.0 (tie).
        return [0.0 if lo < 1e-12 else 1.0 for _ in values]
    return [(v - lo) / (hi - lo) for v in values]


def rrf_fuse(bm25_hits: list[Hit], vec_hits: list[Hit], k: int = 60) -> list[Hit]:
    """Reciprocal Rank Fusion over BM25 and vector rank lists.

    RRF score for a chunk: sum of 1/(k + rank + 1) across all rank lists it
    appears in.  rank is 0-based within each sorted list (rank 0 = highest
    relevance).  k=60 is the empirically optimal constant from Cormack et al.
    SIGIR 2009, confirmed across TREC, WANDS, and hybrid-search benchmarks.

    Advantages over the previous min-max convex combination (removed v0.2.150):
    1. No score-scale normalization required — BM25 raw values and cosine
       similarity [0,1] are on completely incompatible scales; min-max is
       per-query, misbehaves on single-hit result sets (v0.1.45 bug), and
       compresses the BM25 dynamic range so any single vector hit dominates.
    2. No alpha tuning required — the old adaptive-alpha heuristics disappear.
    3. A chunk that ranks well in BOTH lists scores higher than one that only
       ranks well in one, which is the correct semantic for hybrid retrieval.

    retrieve() has used rrf_fuse() exclusively since v0.2.56.
    """
    return rrf_fuse_lists(
        [bm25_hits, vec_hits], k, detail_names=["rrf_bm25_rank", "rrf_vec_rank"]
    )


def rrf_fuse_lists(
    lists: list[list[Hit]], k: int = 60, detail_names: list[str] | None = None
) -> list[Hit]:
    """Reciprocal Rank Fusion over an arbitrary number of ranked hit lists.

    Generalization of rrf_fuse() for multi-query retrieval (RAG-Fusion /
    DMQR-RAG lineage): each query's BM25 and vector result lists all contribute
    1/(k + rank + 1) per appearance, so a chunk found by several query
    rewrites naturally outranks one found by a single phrasing. The same RRF
    constant and rank semantics as the two-list case apply.

    detail_names labels each list's rank in Hit.detail (defaults to
    "rrf_rank_{i}"); rrf_fuse() passes its legacy two-list names so existing
    detail consumers are unaffected.
    """
    names = detail_names or [f"rrf_rank_{i}" for i in range(len(lists))]
    scores: dict[int, float] = {}
    all_hits: dict[int, Hit] = {}

    for li, hits in enumerate(lists):
        for rank, h in enumerate(hits):
            scores[h.chunk_id] = scores.get(h.chunk_id, 0.0) + 1.0 / (k + rank + 1)
            cur = all_hits.setdefault(h.chunk_id, h)
            if cur is not h:
                # Merge signal fields onto the canonical Hit: a chunk seen by a
                # vector list carries vec, by a BM25 list carries bm25 — keep both.
                # First writer wins on each field: callers order their lists
                # primary-query first, so the user's own phrasing defines the
                # merged signal (a rewrite's cosine never overwrites it).
                if h.vec and not cur.vec:
                    cur.vec = h.vec
                if h.bm25 and not cur.bm25:
                    cur.bm25 = h.bm25
            cur.detail[names[li]] = float(rank + 1)

    for cid, rrf in scores.items():
        all_hits[cid].score = rrf

    return sorted(all_hits.values(), key=lambda h: h.score, reverse=True)


# --- rerank + diversity ---------------------------------------------------


def _char_bigrams(text: str) -> set[str]:
    # _match_fold, not casefold alone: MMR redundancy must see the spellings
    # retrieval itself bridges.  A chunk that is another modulo kana/accent/
    # digit-row/kyujitai orthography is the same content — counting it as
    # diverse spent a selection slot on a duplicate (v0.2.543).
    t = _match_fold(text)
    if len(t) < 2:
        return set()
    return {t[i : i + 2] for i in range(len(t) - 1)}


# v0.2.745: the MMR pool is redrawn from the same stable chunk set on every
# query, so retrieve() rebuilt the same ~24 folded bigram sets per call —
# ~3.9ms of retrieve()'s time at pool=24 on a 100-document notebook, measured
# post-v0.2.744 (the _match_fold char memo made each build cheaper, not free:
# 600-char fold + ~600 slice/insert per candidate). Memoize the set per
# 600-char window. Chunk text is immutable once indexed, so entries never go
# stale; the LRU bound (BIGRAM_CACHE_SIZE, ~25KB/entry measured) keeps memory
# fixed rather than corpus-proportional. ThreadingHTTPServer serves asks
# concurrently, so check-and-evict is serialized like qa._QUERY_VEC_CACHE.
_BIGRAM_CACHE: OrderedDict[str, frozenset[str]] = OrderedDict()
_BIGRAM_CACHE_LOCK = threading.Lock()


def _char_bigrams_cached(text: str) -> frozenset[str]:
    """_char_bigrams with a bounded LRU — identical sets, computed once."""
    with _BIGRAM_CACHE_LOCK:
        cached = _BIGRAM_CACHE.get(text)
        if cached is not None:
            _BIGRAM_CACHE.move_to_end(text)
            return cached
    result = frozenset(_char_bigrams(text))
    with _BIGRAM_CACHE_LOCK:
        _BIGRAM_CACHE[text] = result
        _BIGRAM_CACHE.move_to_end(text)
        while len(_BIGRAM_CACHE) > BIGRAM_CACHE_SIZE:
            _BIGRAM_CACHE.popitem(last=False)
    return result


def _norm_query_terms(query: str) -> list[list[str]]:
    """Query terms as variant GROUPS, NFKC-folded and lower-cased.

    Every spelling a term is retrieved by must also count as that term when
    the hit is scored (v0.2.539): without the group a stem/accent/digit/
    kana-bridged chunk read lex=0.0 — demoted by rerank() and eligible for
    _tail_cut clipping as "term-free", the same retrieval-vs-scoring
    blindness the width fold fixed one dimension earlier.  The numeric
    expansion terms count too (v0.2.574): a chunk surfaced only by the
    '五割'->'50' bridge shares no literal query term, so it read lex=0.0
    and _tail_cut clipped exactly the hit the bridge exists to find.
    """
    groups: list[tuple[str, ...]] = []
    for t in _search_terms(query):
        variants = tuple(
            dict.fromkeys(
                v.casefold() for v in _search_variants(t)
            )
        )
        if variants and variants not in groups:
            groups.append(variants)
    return [list(g) for g in groups]


def _trigrams(term: str) -> list[str]:
    return [term[i : i + 3] for i in range(len(term) - 2)]


def _cjk_fallback_grams(query: str) -> set[str]:
    grams: set[str] = set()
    for term in query_terms(normalize_search(query)):
        if not is_cjk(term[0]):
            continue
        synonyms = {*_synonym_variants(term), *_embedded_synonyms(term)}
        for variant in _search_variants(term):
            if len(variant) > 3 and variant not in synonyms:
                grams.update(_trigrams(variant.casefold()))
    return grams


def _overlap_from_norm(
    norm_terms: list[list[str]], text: str, idf: dict[str, float] | None = None,
    *, fallback_grams: AbstractSet[str] = frozenset(),
) -> float:
    """lexical_overlap's core, given already-normalised terms (see rerank()).

    With ``idf`` the uniform mean becomes a weighted one: each term's
    saturated tf is scaled by its pool-local IDF, normalised by the sum of
    weights so the result stays in [0,1] — and, because equal weights reduce
    the weighted mean to the plain mean, identical to the uniform score
    whenever every query term is equally (un)informative across the pool.
    """
    if not norm_terms:
        return 0.0
    low = unicodedata.normalize("NFKC", text).casefold()
    if idf is None:
        score = 0.0
        for group in norm_terms:
            tf = sum(low.count(v) for v in group)
            score += tf / (tf + 1.0)  # saturate repeated occurrences
        if not score and fallback_grams:
            # Partial matches count once per gram and cannot replace whole
            # terms in IDF or turn adjacent trigrams into proximity evidence.
            return sum(g in low for g in fallback_grams) / (2 * len(fallback_grams))
        return score / len(norm_terms)
    num = den = 0.0
    for group in norm_terms:
        w = idf.get(group[0], 0.0)
        tf = sum(low.count(v) for v in group)
        num += w * (tf / (tf + 1.0))
        den += w
    return num / den if den else 0.0


def _pool_idf(norm_terms: list[list[str]], texts: list[str]) -> dict[str, float]:
    """BM25-style IDF of each query term over the candidate pool itself.

    A term present in every candidate got them all retrieved in the first
    place — it carries no discriminative power for the rerank — while a term
    appearing in only a few hits is decisive (Robertson & Zaragoza 2009's IDF
    rationale, applied to the retrieved set the way PRF statistics are).
    idf = ln(1 + (N - df + 0.5)/(df + 0.5)) stays positive and finite even
    when a term is absent from every hit (df=0): its saturated tf is 0
    everywhere then, so the large weight is multiplied by zero.
    """
    n = len(texts)
    lows = [unicodedata.normalize("NFKC", t).casefold() for t in texts]
    out: dict[str, float] = {}
    for group in dict.fromkeys(tuple(g) for g in norm_terms):
        df = sum(1 for s in lows if any(v in s for v in group))
        out[group[0]] = math.log(1.0 + (n - df + 0.5) / (df + 0.5))
    return out


# --- term proximity (SDM-style unordered window) ----------------------------

PROX_SPAN = 32  # chars: ~one compact CJK phrase — tight enough to mean co-occurrence
PROX_WEIGHT = 0.35  # of rerank's lexical budget: effective ~0.10, SDM's canon


def _occurrences(low: str, term: str) -> Iterator[int]:
    """Start offsets of every (possibly overlapping) occurrence of term in low."""
    start = 0
    while True:
        p = low.find(term, start)
        if p < 0:
            return
        yield p
        start = p + 1


def _proximity_from_norm(norm_terms: list[list[str]], text: str) -> float:
    """0..1 unordered-window term-dependency score (Metzler & Croft, SIGIR 2005).

    BM25 and lexical_overlap both treat the query as a bag of words: a chunk
    where every term co-occurs inside one phrase scores identically to one
    where the same terms scatter a paragraph apart.  The term-dependency line
    (Metzler & Croft 2005's unordered-window feature; Rasolofo & Savoy 2003)
    is one of the strongest cheap precision signals in IR — and FTS5's trigram
    index stores no positions, so the window is measured on the text itself.

    Score = distinct-coverage x tightness of the smallest window containing the
    most distinct query terms: (covered / len(terms)) x (PROX_SPAN /
    (span + PROX_SPAN)).  Fewer than two distinct present terms returns 0.0 —
    there is no pair to be near — which keeps every single-term scoring path
    byte-identical to before this signal existed.
    """
    terms = list(dict.fromkeys(tuple(g) for g in norm_terms))
    if len(terms) < 2:
        return 0.0
    low = unicodedata.normalize("NFKC", text).casefold()
    # Occurrences carry (offset, group index, variant length): every spelling
    # in a group counts as that term, and the span closes on the variant's
    # own end, not a representative's.
    pts = sorted(
        (p, gi, len(v))
        for gi, g in enumerate(terms)
        for v in g
        for p in _occurrences(low, v)
    )
    if len({gi for _, gi, _ in pts}) < 2:
        return 0.0
    # Sliding window over the sorted occurrence list: contract left while the
    # leftmost term still occurs again inside the window, so each residual
    # window is the tightest covering of its distinct set for that right edge.
    counts: dict[int, int] = {}
    best_cover, best_span = 0, len(low) + 1
    left = 0
    for right in range(len(pts)):
        pos, gi, vlen = pts[right]
        counts[gi] = counts.get(gi, 0) + 1
        while counts[pts[left][1]] > 1:
            counts[pts[left][1]] -= 1
            left += 1
        span = pos + vlen - pts[left][0]
        cover = len(counts)
        if cover > best_cover or (cover == best_cover and span < best_span):
            best_cover, best_span = cover, span
    return (best_cover / len(terms)) * (PROX_SPAN / (best_span + PROX_SPAN))


def lexical_overlap(query: str, text: str) -> float:
    """Saturating term-frequency overlap between query terms and text.

    Both sides are NFKC-folded so width spellings count as the same term, for the
    same reason bm25_search matches them and _apply_neg_filter excludes on them:
    a chunk retrieved through one spelling must not be scored as though it
    contained none of the query.  Left width-blind, rerank() handed every
    halfwidth-matched hit lex=0.0 and then pushed it back down — the v0.2.143
    failure shape, one spelling dimension over.
    """
    return _overlap_from_norm(
        _norm_query_terms(query), text, fallback_grams=_cjk_fallback_grams(query)
    )


def rerank(query: str, hits: list[Hit], weight: float = 0.3) -> list[Hit]:
    """Blend retrieval score with a zero-dependency lexical signal.

    The lexical signal reads the chunk's context breadcrumb alongside its text,
    for the same reason bm25_search() scores both and _apply_neg_filter() excludes
    on both: every field retrieval can *find* a chunk by must also be visible to
    the stage that re-scores it.  Scoring text only meant a chunk retrieved via its
    breadcrumb was handed lex=0.0 and then actively pushed back down by the very
    reranker that ran on it — so a document whose title names the topic lost to one
    that merely name-drops it in passing.

    Concatenating (rather than max-ing) the two fields keeps the equal 1.0
    weighting _needle_score() and SQLite's bm25(chunks_fts) already use, and
    lexical_overlap()'s per-term tf/(tf+1) saturation bounds what the breadcrumb
    can contribute.  A breadcrumb is identical across all chunks of a section, so
    this lifts a section uniformly and never reorders chunks within it.

    The query is tokenised and NFKC-folded once here, not once per hit inside
    lexical_overlap: the term set is identical across the whole hit list, only the
    text being scored changes.

    For multi-term queries two extra signals refine the lexical side.  An
    unordered-window term-proximity bonus (_proximity_from_norm) is added
    inside the same lexical weight — BM25 has no positional signal at all, so
    without this a chunk where the terms sit a paragraph apart ranks
    identically to one where they co-occur in a phrase.  And the overlap
    itself is weighted by pool-local IDF (_pool_idf): a term present in every
    candidate is what got them retrieved, so it carries no discriminative
    power here, while a rare term is decisive.  detail["lex"] stays the pure
    uniform overlap measure (existing consumers and the hoisted-terms
    contract pin that), detail["lexw"] records the weighted signal, and prox
    is additive: a bonus on top of the blend, never a replacement for it.
    Equal-IDF pools make lexw == lex exactly, and single-term queries skip
    the machinery entirely — every such scoring path is identical to before.
    """
    norm_terms = _norm_query_terms(query)
    fallback_grams = _cjk_fallback_grams(query)
    multi = len(norm_terms) >= 2
    scored_texts = [f"{h.text}\n{h.context}" if h.context else h.text for h in hits]
    idf = _pool_idf(norm_terms, scored_texts) if multi else None
    for h, scored in zip(hits, scored_texts, strict=True):
        lex = _overlap_from_norm(norm_terms, scored, fallback_grams=fallback_grams)
        h.detail["lex"] = lex
        lexw = (_overlap_from_norm(norm_terms, scored, idf) or lex) if multi else lex
        if multi:
            h.detail["lexw"] = lexw
        prox = _proximity_from_norm(norm_terms, scored) if multi else 0.0
        if multi:
            h.detail["prox"] = prox
        h.score = (1 - weight) * h.score + weight * lexw + weight * PROX_WEIGHT * prox
    return sorted(hits, key=lambda h: h.score, reverse=True)


def _jaccard(ga: AbstractSet[str], gb: AbstractSet[str]) -> float:
    if not ga and not gb:
        return 0.0
    # v0.2.744: derive the union size from the intersection instead of
    # computing `ga | gb` as a second set pass — |A ∪ B| = |A| + |B| − |A ∩ B|
    # is exact integer math, so the float result is bit-identical to the
    # two-pass form. One-empty cases still yield 0.0 (empty intersection,
    # denominator = len of the non-empty side); both-empty stays guarded.
    inter = ga & gb
    return len(inter) / (len(ga) + len(gb) - len(inter))


def _sim(a: Hit, b: Hit) -> float:
    return _jaccard(_char_bigrams(a.text[:600]), _char_bigrams(b.text[:600]))


def mmr(hits: list[Hit], k: int, lam: float = 0.7) -> list[Hit]:
    """REQ-106 — Maximal Marginal Relevance: relevance vs. redundancy trade-off."""
    pool = list(hits)
    # v0.2.742: fold each candidate's char-bigram set AT MOST once, and only
    # when a similarity is actually needed. The selection loop compares every
    # pool member against every already-selected hit on every round —
    # O(k^2 * n) similarity evaluations — and each one used to re-derive both
    # sets from scratch via _match_fold (per-character Unicode normalization
    # over 600 chars), so a 24-hit pool at k=8 spent ~1,064 fold passes
    # (measured ≈65% of ask()'s wall time on a 100-document BM25-only
    # notebook) recomputing sets that never change. Laziness keeps the k=1
    # path at zero folds: the first round has no selected hits, so no
    # similarity is ever computed (an eager precompute would fold all n
    # candidates for a search that never looks at a second one).
    # Keyed by id(): pool and selected hold the same objects for the whole
    # call (pool.pop only moves an object between the two lists, never drops
    # it), so identity stays valid and unique until return.
    bigrams: dict[int, frozenset[str]] = {}

    def fold(h: Hit) -> frozenset[str]:
        key = id(h)
        s = bigrams.get(key)
        if s is None:
            # v0.2.745: the LRU makes repeat queries over the same chunks free.
            s = _char_bigrams_cached(h.text[:600])
            bigrams[key] = s
        return s

    selected: list[Hit] = []
    # v0.2.744: track each pool member's max similarity to the selected set
    # INCREMENTALLY. max is associative and commutative, so
    # max(jaccard(c, s1..sr)) == max(running_max, jaccard(c, s_new)) — the
    # values feeding the argmax are bit-identical to recomputing the whole
    # max every round, but each (candidate, selected) pair is scored exactly
    # once instead of once per remaining round: O(k*n) jaccard calls
    # instead of O(k^2*n/2) — measured 532 -> 140 per retrieve() at
    # pool=24, k=8, where _jaccard alone was 41% of retrieve()'s time.
    # Keyed by id() for the same reason as bigrams above; entries are never
    # read after their hit leaves the pool, so staleness is impossible.
    redundancy: dict[int, float] = {}
    while pool and len(selected) < k:
        best_idx, best_val = 0, -math.inf
        for i, cand in enumerate(pool):
            val = lam * cand.score - (1 - lam) * redundancy.get(id(cand), 0.0)
            if val > best_val:
                best_idx, best_val = i, val
        chosen = pool.pop(best_idx)
        selected.append(chosen)
        if pool and len(selected) < k:
            fs = fold(chosen)
            for cand in pool:
                key = id(cand)
                sim = _jaccard(fold(cand), fs)
                if sim > redundancy.get(key, 0.0):
                    redundancy[key] = sim
    return selected


# Score-gap (elbow) cutoff for the MMR candidate pool (v0.2.189).  Vector
# search ranks semantically-near chunks that may share ZERO query terms, and
# RRF hands that flat tail to MMR — which then pads it into the prompt
# context and the [S#] source list whenever the genuinely-relevant set is
# smaller than k.  Score-distributional thresholding (the "elbow" /
# largest-gap heuristic behind vector stores' score_threshold options)
# detects the cliff where relevance ends — but only alongside a lexical
# zero: _minmax stretches RRF scores over [0,1] for ANY pool, so a large
# blended-score gap alone is routine even between two legitimate hits, and
# must never cut a chunk that actually carries query terms (detail["lex"]).
# Both conditions required = the same "stay silent when inconclusive"
# asymmetry the citation checks use.
ADAPTIVE_GAP = 0.25


def _tail_cut(hits: list[Hit]) -> list[Hit]:
    """Drop the pool tail at the first score cliff into term-free chunks.

    Input must be rerank() output (score-sorted, detail["lex"] populated).
    Fires only when an >= ADAPTIVE_GAP adjacent drop lands on a chunk with
    zero lexical overlap — a hit that reached the pool without sharing any
    query term.  Never reorders; a pool with no cliff or whose tail still
    carries terms passes through untouched.

    detail["exp"] marks a hit surfaced by a system-proposed term (a PRF
    expansion term, or a RAG-Fusion rewrite phrasing): lex==0 against the
    user's query is expected for those, so they count as term-carrying —
    clipping them would undo the recall the expansion machinery added.
    """
    for i in range(len(hits) - 1):
        nxt = hits[i + 1]
        if (
            hits[i].score - nxt.score >= ADAPTIVE_GAP
            and nxt.detail.get("lex", 0.0) == 0.0
            and not nxt.detail.get("exp")
        ):
            return hits[: i + 1]
    return hits


# --- debugging aid ---------------------------------------------------------


def _debug_enabled() -> bool:
    """SHOIN_DEBUG=1 prints retrieval diagnostics to stderr (CLAUDE.md's own
    documented "Debugging Aid" — long claimed under the bare name `DEBUG`,
    but until now never actually read anywhere in the source; `DEBUG` alone
    would also collide with the many unrelated tools/CI systems that already
    use that generic name, unlike every other Shoin setting's `SHOIN_`
    namespace).

    A raw os.environ check, not routed through config._get()'s config.json-
    aware machinery: this is a one-off toggle for an interactive debugging
    session, not a persistent user preference like SHOIN_MULTI_QUERY/
    SHOIN_EMBED_BATCH, so it has no config.json equivalent.
    """
    return os.environ.get("SHOIN_DEBUG", "").strip().lower() not in ("", "0", "false")


def _debug_print(
    label: str, query: str, negs: list[str], bm25_n: int, vec_n: int,
    final: list[Hit],
) -> None:
    print(
        f"[DEBUG {label}] query={query!r} negs={negs} bm25_hits={bm25_n}"
        f" vec_hits={vec_n} final={len(final)}",
        file=sys.stderr,
    )
    for i, h in enumerate(final, start=1):
        print(
            f"[DEBUG {label}]   #{i} chunk={h.chunk_id} source={h.source_id}"
            f" score={h.score:.4f} bm25={h.bm25:.4f} vec={h.vec:.4f} detail={h.detail}",
            file=sys.stderr,
        )


# --- top-level ------------------------------------------------------------


def _apply_source_weights(
    store: Store, notebook_id: int | None, hits: list[Hit]
) -> None:
    """Multiply each fused hit's raw score by its source's weight (v0.2.657).

    Called BEFORE _minmax — the weighted ordering must be the one min-max
    normalization sees. Applied after normalization it could only demote
    (x×w stays ≤1 for w≤1) and could never promote: the pool floor is always
    stretched to exactly 0.0, so a barely-retrieved chunk of a weight-8
    source would stay pinned at 0×8=0 forever. Pre-normalization, a weight-8
    source's low-rank chunk outscores an unweighted top hit — promotion and
    demotion both work, and the [0,1] blend calibration is preserved because
    _minmax still runs last. One indexed lookup covers the whole notebook
    (per-hit cost is a dict read); a hit whose source row was deleted
    mid-request falls back to neutral 1.0 via .get() — a racing delete must
    neither re-weight nor drop surviving hits. Same `(? IS NULL OR …)`
    scoping idiom as the retrieval queries, so a cross-notebook (None) call
    reads every notebook's weights in one pass.
    """
    weights = {
        int(r["id"]): float(r["weight"])
        for r in store.conn.execute(
            "SELECT s.id, s.weight FROM sources s"
            " WHERE (? IS NULL OR s.notebook_id = ?)",
            (notebook_id, notebook_id),
        ).fetchall()
    }
    if not weights:
        return
    for h in hits:
        h.score *= weights.get(h.source_id, 1.0)


_FACET_BOUNDARY_RE = re.compile(
    r"[?？]\s*|\band\s+(?=(?:what|where|when|which|who|how|why)\b)", re.IGNORECASE,
)


def _facet_coverage(query: str, ranked: list[Hit], k: int) -> list[Hit]:
    selected = mmr(_tail_cut(ranked), k)
    if k < 4 or not _FACET_BOUNDARY_RE.search(query):
        return selected
    facets = [part.strip() for part in _FACET_BOUNDARY_RE.split(query) if part.strip()]
    if not 2 <= len(facets) <= 3:
        return selected

    # Reserve up to two distinct candidates per facet. The second can carry
    # the answer when the first is a heading or a repetitive overview.
    lanes: list[list[int]] = []
    by_id = {hit.chunk_id: hit for hit in ranked}
    for facet in facets:
        candidates = [
            Hit(h.chunk_id, h.source_id, h.text, 0.0, context=h.context) for h in ranked
        ]
        matching = [hit for hit in rerank(facet, candidates, weight=1.0) if hit.score > 0]
        lanes.append([hit.chunk_id for hit in mmr(matching, 2)])
    if sum(bool(lane) for lane in lanes) < 2:
        return selected
    protected = {cid for lane in lanes for cid in lane}
    selected_ids = {hit.chunk_id for hit in selected}
    missing = list(dict.fromkeys(
        cid for lane in lanes for cid in lane if cid not in selected_ids
    ))
    if not missing:
        return selected
    keep = max(1, k - len(missing))
    removable = [h.chunk_id for h in reversed(selected[1:]) if h.chunk_id not in protected]
    drop = set(removable[:max(0, len(selected) - keep)])
    retained = [h for h in selected if h.chunk_id not in drop]
    return (retained + [by_id[cid] for cid in missing])[:k]


def retrieve(
    store: Store,
    notebook_id: int | None,
    query: str,
    query_vec: list[float] | None = None,
    k: int = TOP_K,
    source_ids: list[int] | None = None,
) -> list[Hit]:
    """Full pipeline: candidates -> RRF fusion -> lexical rerank -> MMR.

    This single-query path is behaviourally identical to retrieve_multi() called
    with one query (verified by a 400-case fuzz over BM25-only and vector modes,
    ranking AND score). It is deliberately NOT collapsed into that delegation:
    retrieve() is the default, hot path and fuses exactly two lists via the
    two-arg rrf_fuse() primitive, which carries its own RRF-scoring test suite;
    retrieve_multi() exists only for the opt-in multi-query feature and fuses N
    lists via rrf_fuse_lists(). Keeping the arity-matched primitives means the
    common case reads without an inert N-query loop and the tested rrf_fuse()
    primitive keeps a production caller.
    """
    pool = max(k * 3, 12)
    negs = neg_terms(query)
    clean = strip_neg_terms(query) if negs else query
    # bm25_prf_search, not bare bm25_search: the pseudo-relevance-feedback pass
    # costs nothing when the first pass already fills the pool, and adds recall
    # for vocabulary-mismatch queries when it does not.
    bm25_hits = bm25_prf_search(store, notebook_id, query, pool, source_ids)
    pattern = _negative_pattern(negs) if query_vec and negs else None
    vec_hits = (
        vector_search(
            store, notebook_id, query_vec, pool, source_ids,
            exclusion=pattern.pattern if pattern is not None else None,
        )
        if query_vec
        else []
    )
    fused = rrf_fuse(bm25_hits, vec_hits)
    # Normalize RRF scores to [0,1] before lexical rerank so the weight=0.3
    # blend ratio is calibrated correctly. Without this, RRF scores (~0.01-0.03)
    # are overwhelmed by lexical_overlap values in [0,1]: lex contributes ~10×
    # more than the RRF signal, making the reranker effectively ignore hybrid
    # retrieval. rrf_fuse() emits raw rank-reciprocal values, so _minmax here
    # rescales them to [0,1] before the lexical blend.
    if fused:
        _apply_source_weights(store, notebook_id, fused)
        normed = _minmax([h.score for h in fused])
        for h, n in zip(fused, normed, strict=True):
            h.score = n
    # _tail_cut between rerank and MMR: the reranked, blended-score list is
    # where the relevance cliff is measurable.  Cutting the pool before MMR
    # (not the final k results) preserves MMR's own relevance/diversity
    # trade-off on the surviving candidates — and lets the final list end
    # below k when fewer than k chunks are actually relevant, instead of
    # padding context with the tail.
    ranked = rerank(clean, fused)
    result = mmr(_tail_cut(ranked), k) if query_vec else _facet_coverage(clean, ranked, k)
    if _debug_enabled():
        _debug_print("retrieve", query, negs, len(bm25_hits), len(vec_hits), result)
    return result


def retrieve_multi(
    store: Store,
    notebook_id: int | None,
    queries: list[str],
    query_vecs: list[list[float] | None] | None = None,
    k: int = TOP_K,
    source_ids: list[int] | None = None,
) -> list[Hit]:
    """Multi-query RAG-Fusion retrieval: fuse ranked lists from several phrasings.

    queries[0] is the user's ORIGINAL query — it alone defines the negative-term
    filter (`-word`) and the lexical-rerank reference, so LLM rewrites can never
    weaken an explicit user exclusion or hijack the rerank signal. Rewrites are
    stripped of any `-token` of their own (a rewrite is not a place to introduce
    filters). The original negs filter every vector lane before top-k selection
    and every BM25 list before fusion.
    """
    if not queries:
        return []
    pool = max(k * 3, 12)
    primary = queries[0]
    negs = neg_terms(primary)
    clean = strip_neg_terms(primary) if negs else primary
    vecs: list[list[float] | None] = list(query_vecs or [])
    vecs += [None] * (len(queries) - len(vecs))
    pattern = _negative_pattern(negs) if negs and any(vecs) else None
    exclusion = pattern.pattern if pattern is not None else None

    lists: list[list[Hit]] = []
    total_bm25 = 0
    total_vec = 0
    for i, (q, qv) in enumerate(zip(queries, vecs, strict=True)):
        q_search = q if i == 0 else strip_neg_terms(q)
        # Same PRF-wrapped search as retrieve(): every phrasing expands on its
        # own feedback evidence — original and rewrite queries alike.
        bm25_hits = bm25_prf_search(store, notebook_id, q_search, pool, source_ids)
        if i > 0:
            # A hit surfaced only by a rewrite's vocabulary still matched a
            # retrieval term — mark it so _tail_cut's term-free test (built on
            # the primary query only, as the docstring above prescribes) does
            # not clip the recall multi-query fusion exists to add.
            for h in bm25_hits:
                h.detail["exp"] = 1.0
        if negs and i > 0:
            # bm25_search() already applied the primary query's own negs (i==0);
            # rewrite lists were searched without them and need the filter here.
            bm25_hits = _apply_neg_filter(bm25_hits, negs)
        lists.append(bm25_hits)
        total_bm25 += len(bm25_hits)
        if qv:
            vec_hits = vector_search(store, notebook_id, qv, pool, source_ids, exclusion=exclusion)
            if i > 0:
                # A rewrite's vector phrasing is system-proposed just like its
                # BM25 vocabulary — mark the lane so _tail_cut does not read
                # lex==0 against the primary query as term-free.
                for h in vec_hits:
                    h.detail["exp"] = 1.0
            lists.append(vec_hits)
            total_vec += len(vec_hits)

    fused = rrf_fuse_lists(lists)
    if fused:
        _apply_source_weights(store, notebook_id, fused)
        normed = _minmax([h.score for h in fused])
        for h, n in zip(fused, normed, strict=True):
            h.score = n
    # Same pool cut as retrieve(): multi-query fusion produces a deeper pool,
    # so the tail is longer and the clip more valuable.
    ranked = rerank(clean, fused)
    result = mmr(_tail_cut(ranked), k) if any(vecs) else _facet_coverage(clean, ranked, k)
    if _debug_enabled():
        _debug_print(
            f"retrieve_multi({len(queries)} queries)",
            primary, negs, total_bm25, total_vec, result,
        )
    return result


# --- zero-hit spelling suggestions (v0.2.650) -------------------------------


_SUGGEST_SCAN_LIMIT = 20_000
_SUGGEST_MIN_TERMLEN = 3
_SUGGEST_MAX = 3
_CJK_RUN_RE = re.compile(rf"[{_CJK_WORD_NEG_CLASS}]+")


def _lev_within(a: str, b: str, cap: int) -> int | None:
    """Levenshtein distance with early exit; None once it provably exceeds cap."""
    if abs(len(a) - len(b)) > cap:
        return None
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        row = [i]
        best = i
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            v = min(prev[j] + 1, row[j - 1] + 1, prev[j - 1] + cost)
            row.append(v)
            if v < best:
                best = v
        if best > cap:
            return None
        prev = row
    return prev[-1] if prev[-1] <= cap else None


def _corpus_strings(store: Store, notebook_id: int | None) -> list[str]:
    """Corpus carrier strings for the suggestion oracle: source titles plus
    chunk contexts (section breadcrumbs) — the corpus's salient vocabulary
    without scanning every chunk's full text. Bounded at _SUGGEST_SCAN_LIMIT
    context rows. notebook_id=None is the cross-notebook form — the same
    `(? IS NULL OR …)` scoping idiom the retrieval queries use."""
    strings = [
        str(r["title"])
        for r in store.conn.execute(
            "SELECT s.title FROM sources s"
            " WHERE (? IS NULL OR s.notebook_id = ?)",
            (notebook_id, notebook_id),
        ).fetchall()
    ]
    strings += [
        str(r["context"])
        for r in store.conn.execute(
            "SELECT c.context FROM chunks c"
            " JOIN sources s ON s.id = c.source_id"
            " WHERE (? IS NULL OR s.notebook_id = ?) AND c.context != ''"
            " ORDER BY c.id LIMIT ?",
            (notebook_id, notebook_id, _SUGGEST_SCAN_LIMIT),
        ).fetchall()
    ]
    return strings


def _nearest_corpus_term(
    term: str, strings_low: list[str], vocab_words: set[str], cap: int
) -> str | None:
    """The closest corpus surface form within `cap` edits of `term`.

    Candidates are discrete vocabulary words (ASCII tokens, title/context
    terms) plus every CJK substring of length len(term)±cap inside a corpus
    CJK run — contiguous-CJK runs tokenize as one long term, so the word-level
    vocabulary alone can never name the fragment a typo actually aimed at.
    """
    best: tuple[int, int, str] | None = None
    for w in vocab_words:
        d = _lev_within(term, w, cap)
        if d is not None and (best is None or (d, -len(w), w) < best):
            best = (d, -len(w), w)
    n = len(term)
    for s in strings_low:
        for m in _CJK_RUN_RE.finditer(s):
            run = m.group(0)
            for ln in range(max(_SUGGEST_MIN_TERMLEN, n - cap), n + cap + 1):
                for i in range(len(run) - ln + 1):
                    cand = run[i : i + ln]
                    d = _lev_within(term, cand, cap)
                    if d is not None and (best is None or (d, -ln, cand) < best):
                        # Equal distance prefers the longer surface form: the
                        # whole term the typo aimed at over its own prefix
                        # fragment ("気象衛星" over "気象衛").
                        best = (d, -ln, cand)
    return best[2] if best is not None else None


def suggest_corrections(
    store: Store,
    notebook_id: int | None,
    question: str,
    limit: int = _SUGGEST_MAX,
) -> list[str]:
    """Did-you-mean corpus terms for a zero-hit query (product-review #42).

    Only terms *absent* from the corpus (no substring match anywhere) are
    rewritten — a term the corpus contains cannot be the miss, and rewriting
    it would hallucinate a different intent. Terms shorter than
    _SUGGEST_MIN_TERMLEN are skipped: edit distance on 1-2 characters is
    noise. A genuinely out-of-domain query yields [] — never a forced,
    unrelated suggestion."""
    strings = _corpus_strings(store, notebook_id)
    if not strings:
        return []
    strings_low = [s.casefold() for s in strings]
    vocab_words: set[str] = set()
    for s in strings_low:
        vocab_words.update(t.casefold() for t in query_terms(s))
    out: list[str] = []
    for term in query_terms(question):
        t = term.casefold()
        if len(t) < _SUGGEST_MIN_TERMLEN:
            continue
        if any(t in s for s in strings_low):
            continue  # present in the corpus — cannot be the miss
        cap = max(1, min(3, len(t) // 2))
        near = _nearest_corpus_term(t, strings_low, vocab_words, cap)
        if near is not None and near not in out:
            out.append(near)
    return out[:limit]


_HIRAGANA_TO_SPACE = dict.fromkeys(range(0x3041, 0x3097), " ")
_KATAKANA_RUN_RE = re.compile(r"[ァ-ヺー]+")
_MIXED_JA_SYNONYMS = tuple(
    key for key in _SYNONYMS if is_cjk(key[0]) and key.translate(_HIRAGANA_TO_SPACE) != key
)
_JA_PARTICLES = ("は", "が", "を", "の", "に", "で", "へ", "と", "も", "から", "まで")


def _embedded_synonyms(term: str) -> list[str]:
    """Look up intact runs and particle-delimited terms in unspaced Japanese.

    This is not a word segmenter: hiragana often surrounds key terms in
    questions, but a shorter dictionary key inside a longer compound is
    not evidence of the same meaning. A script boundary can end a katakana
    loanword; words containing hiragana must match an entire dictionary key
    and end at a particle or term boundary. Keep the original term and grams.
    """
    if not is_cjk(term[0]):
        return []
    runs = term.translate(_HIRAGANA_TO_SPACE)
    keys = runs.split() if runs != term else []
    keys.extend(_KATAKANA_RUN_RE.findall(term))
    for key in _MIXED_JA_SYNONYMS:
        before, match, after = term.partition(key)
        if not match or term == key:
            continue
        if (not before or before.endswith(_JA_PARTICLES)) and (
            not after or after.startswith(_JA_PARTICLES)
        ):
            keys.append(key)
    return list(dict.fromkeys(v for key in keys if key != term for v in _SYNONYMS.get(key, ())))


_SYNONYM_PHRASES = frozenset(term for term in _SYNONYMS if " " in term)
_MAX_SYNONYM_WORDS = max((len(term.split()) for term in _SYNONYM_PHRASES), default=0)


def _synonym_phrases(query: str) -> list[str]:
    """Recognize whole dictionary phrases, including inflections of the final word."""
    recent: list[str] = []
    found: dict[str, None] = {}
    end = 0
    for word in _WORD_RE.finditer(query):
        if not query[end:word.start()].isspace():
            recent.clear()
        recent.append(word[0].casefold())
        if len(recent) > _MAX_SYNONYM_WORDS:
            recent.pop(0)
        heads = (recent[-1], *_stem_variants(recent[-1])) if len(recent) > 1 else ()
        for size in range(2, len(recent) + 1):
            prefix = " ".join(recent[-size:-1])
            for head in heads:
                phrase = f"{prefix} {head}"
                if phrase in _SYNONYM_PHRASES:
                    found[phrase] = None
        end = word.end()
    return list(found)


_VECTOR_MATRIX_BUDGET = vector_matrix_budget_bytes()


@dataclass(frozen=True, slots=True)
class _VectorMatrix:
    vectors: bytes
    ids: bytes
    sources: bytes
    norms: bytes

    @property
    def size(self) -> int:
        return len(self.vectors) + len(self.ids) + len(self.sources) + len(self.norms) + 1024

    def rank(
        self, query: list[float], k: int, source_ids: list[int],
    ) -> list[tuple[int, float]]:
        ranked = accel.vector_matrix_topk(
            query, self.vectors, self.ids, self.sources, self.norms, source_ids, k,
        )
        if ranked is not None:
            return ranked
        vecs = memoryview(self.vectors).cast("f")
        ids = memoryview(self.ids).cast("q")
        sources = memoryview(self.sources).cast("q")
        norms = memoryview(self.norms).cast("d")
        dim = len(query)
        qn = _vec_norm(query)
        allowed = set(source_ids)

        def positive() -> Iterator[tuple[int, float]]:
            for offset, (cid, sid, norm) in enumerate(zip(ids, sources, norms, strict=True)):
                if allowed and sid not in allowed:
                    continue
                vec = vecs[offset * dim:(offset + 1) * dim]
                vn = _vec_norm(vec) if math.isnan(norm) else norm
                score = _cosine_with_norms(query, qn, vec, vn)
                if score > 0.0:
                    yield cid, score

        return heapq.nlargest(k, positive(), key=lambda hit: hit[1])


# Cache lookups, builds and eviction all run under _VECTOR_SCORER.
_VECTOR_MATRICES: OrderedDict[tuple[bytes, int, int], _VectorMatrix] = OrderedDict()


def _vector_matrix(store: Store, notebook_id: int, dim: int) -> _VectorMatrix | None:
    # The revision SELECT is in the same WAL snapshot as the corpus and hydration,
    # including when the caller pinned that snapshot before entering vector_search.
    token = store.vector_matrix_token(notebook_id)
    if token is None:
        return None
    key = (token, notebook_id, dim)
    existing = _VECTOR_MATRICES.get(key)
    if existing is not None:
        _VECTOR_MATRICES.move_to_end(key)
        return existing
    stride = dim * 4
    # The source index covers chunk IDs; no need to read any embeddings
    # unless the upper bound cannot fit and we need an exact count.
    count, first, last = store.conn.execute(
        "SELECT count(*), min(c.id), max(c.id) FROM chunks c"
        " JOIN sources s ON s.id = c.source_id WHERE s.notebook_id = ?",
        (notebook_id,),
    ).fetchone()
    if not count:
        return None
    size = count * (stride + 24) + 1024
    if size > _VECTOR_MATRIX_BUDGET:
        count = store.conn.execute(
            "SELECT count(*) FROM chunks c JOIN sources s ON s.id = c.source_id"
            " WHERE s.notebook_id = ? AND typeof(c.embedding) = 'blob' AND length(c.embedding) = ?",
            (notebook_id, stride),
        ).fetchone()[0]
        size = count * (stride + 24) + 1024
        if not count or size > _VECTOR_MATRIX_BUDGET:
            return None
    total = sum(matrix.size for matrix in _VECTOR_MATRICES.values())
    while total + size > _VECTOR_MATRIX_BUDGET:
        total -= _VECTOR_MATRICES.popitem(last=False)[1].size
    vectors = BytesIO()
    vectors.seek(count * stride - 1)
    vectors.write(b"\0")
    vectors.seek(0)
    ids = array.array("q")
    sources = array.array("q")
    norms = array.array("d")
    cursor = store.conn.cursor()
    cursor.row_factory = None
    cursor.execute(
        "SELECT c.id, c.embedding, c.embedding_norm, c.source_id FROM chunks c"
        " CROSS JOIN sources s ON s.id = c.source_id"
        " WHERE s.notebook_id = ? AND c.embedding IS NOT NULL"
        " AND c.id BETWEEN ? AND ? ORDER BY c.id",
        (notebook_id, first, last),
    )
    for cid, blob, norm, sid in cursor:
        if not isinstance(blob, bytes) or len(blob) != stride:
            continue
        if norm is not None and not isinstance(norm, (int, float)):
            return None
        vectors.write(blob)
        ids.append(cid)
        sources.append(sid)
        norms.append(math.nan if norm is None else norm)
    if not ids:
        return None
    vectors.truncate(vectors.tell())
    matrix = _VectorMatrix(vectors.getvalue(), ids.tobytes(), sources.tobytes(), norms.tobytes())
    _VECTOR_MATRICES[key] = matrix
    return matrix
