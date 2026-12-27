# Performance measurements

Measured performance record for Shoin's main user paths. Numbers are
medians from the benchmark harness described below; the harness itself
is reproducible from the method section. Absolute values come from a
throttled shared VM and are inflated by contention — treat ratios and
same-process A/B comparisons as the reliable signal, not the raw
milliseconds.

## Offline citation-verification accuracy

```sh
PYTHONPATH=. python scripts/eval_citation.py
```

The [citation fixtures](citation-fixtures/) contain 37 labeled Japanese and
English answers and four short source excerpts, frozen before measurement
(`b9d2841`). The script calls the production `make_report` with those
excerpts, without retrieval, an LLM, or network access. Each check is scored
once per answer, not once per sentence or citation number. An uncovered
claim is labeled `uncited_unsupported` if it is present in `uncited` and
absent from `uncited_supported`. The script prints false and missed labels
per answer, and true/false positives and false negatives per check.

| Check | Precision before → after | Recall before → after |
|---|---:|---:|
| Confirmed | 100% → 100% | 53.85% → 53.85% |
| Misattributed | 100% → 100% | 100% → 100% |
| Quote mismatch | 100% → 100% | 100% → 100% |
| Numeric mismatch | 66.67% → 66.67% | 100% → 100% |
| Unit mismatch | 100% → 100% | 50% → 50% |
| Negation mismatch | 100% → 100% | 100% → 100% |
| Supported but uncited | 100% → 100% | 40% → 100% |
| Unsupported and uncited | 50% → 100% | 100% → 100% |
| Self-contradiction | 100% → 100% | 50% → 50% |

On `416eccb`, six supported claims without citation markers were
classified as unsupported because only literal containment was checked.
The verifier now also accepts a whole sentence under the same narrow
contraction, date-comma, and Japanese register normalization used for
cited claims. It accepts a standalone quotation only if its wording is
present in the source, without applying the paraphrase normalization
inside the quote. The citation is still reported missing. All six
unsupported positives remain flagged. This fixture set guided the fix:
the numbers do not establish accuracy on unseen answers. Cited loose
paraphrases, unit conversion, and one English contradiction remain among
the uncorrected cases.

### Numeric restatements and fabricated values

```sh
PYTHONPATH=. python scripts/eval_citation.py --suite numeric
```

On top of the original citation evaluation, a separate batch of 29
Japanese and English answers against two fixture sources was frozen in
`7900509` before measuring. This batch labels only `numeric_mismatch`.
It covers separators, full-width digits, ranges, percentages, calendar
dates and era years, kanji numerals, unit conversions, explicit rounding,
and fabricated values. The numeric checker reads reports at answer level,
as in the original evaluation.

| Fixture set | TP / FP / FN before → after | Precision before → after | Recall before → after |
|---|---:|---:|---:|
| New numeric batch (29 answers) | 10 / 5 / 0 → 10 / 2 / 0 | 66.67% → 83.33% | 100% → 100% |
| Original citation batch (37 answers) | 2 / 1 / 0 → 2 / 0 / 0 | 66.67% → 100% | 100% → 100% |

The largest false-positive class on `eb6a4ac` was exact unit conversions:
the old parser missed spaced or spelled-out units such as `750 grams`,
and used floating-point products for equality. The numeric check now
recognizes common English unit names and optional spacing between the
number and unit, and compares exact rational values within each unit
family. All other check metrics on the original citation batch are
unchanged. The two remaining false positives are explicit upward rounding
(`28.76` to “about 29” or `約29`); this change does not broaden rounding
tolerance. The new batch guided the fix, so these results do not measure
accuracy on unseen answers.

### Explicitly hedged rounding

```sh
PYTHONPATH=. python scripts/eval_citation.py --suite rounding
```

This 31-answer Japanese and English batch was frozen in `3cbbc0e`
before measurement. It covers symmetric and directional hedges, decimals,
negative values, rates, and yen written with 万 or 億. Negative cases
include wrong units, excessive precision, wrong direction, and values
belonging to a different assertion or source.

| Fixture set | TP / FP / FN before → after | Precision before → after | Recall before → after |
|---|---:|---:|---:|
| New rounding batch (31 answers) | 10 / 9 / 5 → 15 / 0 / 0 | 52.63% → 100% | 66.67% → 100% |
| Numeric batch (29 answers) | 10 / 2 / 0 → 10 / 0 / 0 | 83.33% → 100% | 100% → 100% |
| Original citation batch (37 answers) | 2 / 0 / 0 → 2 / 0 / 0 | 100% → 100% | 100% → 100% |

On `79d95f5`, the check missed explicit rounding such as `28.76` →
“about 29” and also accepted some incorrect hedged values as decimal
prefixes. The exemption now requires matching source wording around the
quantity and exact agreement with rounding to the precision shown
(ties away from zero). “Nearly” and 弱 require a source value below the
claim, and 強 requires one above it. The existing unhedged decimal
truncation rule still applies when the surrounding wording matches, and
dropping trailing zeros remains an exact restatement. Rounding across
unit conversions or broader paraphrases is not inferred. On all six
fixture sets, no report field other than numeric mismatch changed. The
new batch guided the fix, so these scores do not measure unseen answers.

### Hedged rounding after unit conversion

```sh
PYTHONPATH=. python scripts/eval_citation.py --suite converted-rounding
```

The 34 Japanese and English cases were frozen in `57eac23` before
measuring baseline `a1532c9`. Fourteen of the 16 correct answers
previously raised a numeric or unit warning; none now do.

| Check | TP / FP / FN before → after | Precision before → after | Recall before → after |
|---|---:|---:|---:|
| Numeric mismatch | 9 / 10 / 5 → 14 / 0 / 0 | 47.37% → 100% | 64.29% → 100% |
| Unit mismatch | 4 / 9 / 0 → 4 / 5 / 0 | 30.77% → 44.44% | 100% → 100% |

The checks compare the source and claim in a common unit with exact
rational arithmetic. For an inexact conversion, the surrounding wording
must match, the dimensions must agree, and an explicit hedge must support
rounding at the claim's written precision. Bare キロ requires an unambiguous
dimension in the matching source wording. Five invalid answers still get
an additional unit warning because the same numeral appears with a
different unit elsewhere in the source; all five also get the expected
numeric warning. Full reports from the eight earlier suites are unchanged.
The rule does not infer broader paraphrases or compound quantities.

On a 2,047-character synthetic answer with 64 cited claims, the
median of 31 alternating runs was 3.67 → 5.45 ms for the numeric and
unit checks and 18.53 → 19.90 ms for the full citation report.

### Wrong units on otherwise matching numbers

```sh
PYTHONPATH=. python scripts/eval_citation.py --suite units
```

The unit batch contains 33 Japanese and English answers against two source
excerpts, frozen in `87cfcc9` before measurement. It labels only
`unit_mismatch` and covers swaps of length, mass, money, duration, percent
and points, Japanese counters and kanji magnitudes. Negatives cover aliases,
correct conversions, and inconclusive uses of the same number.

| Fixture set and check | TP / FP / FN before → after | Precision before → after | Recall before → after |
|---|---:|---:|---:|
| New unit batch (33 answers), unit | 2 / 0 / 15 → 17 / 0 / 0 | 100% → 100% | 11.76% → 100% |
| Original citation batch (37 answers), unit | 1 / 0 / 1 → 2 / 0 / 0 | 100% → 100% | 50% → 100% |
| Numeric batch (29 answers), numeric | 10 / 2 / 0 → 10 / 2 / 0 | 83.33% → 83.33% | 100% → 100% |

On `da6dc65`, the unit check missed most spaced forms: it dropped English
unit names and Japanese counters not already in the symbol and alias tables.
Those known forms are now recognized while arbitrary spaced words remain
inconclusive. Common duration names are recognized without treating clock
components as durations. An exact unit conversion can take precedence over
an unrelated occurrence of the same number in the source. Other original
citation metrics are unchanged. The new batch guided the fix; these scores
do not establish precision or recall on unseen answers.

### Self-contradictions within answers and across turns

```sh
PYTHONPATH=. python scripts/eval_citation.py --suite contradictions
```

The 36-case Japanese and English batch was frozen in `8f3082f` before
measurement. It labels only `self_contradiction` and tests polarity flips,
antonym swaps, conflicting numbers and dates, and prior assistant turns.
Negatives include different subjects, time periods and conditions, list
items, and quoted opposing views. For cross-turn cases the script passes the
prior text via `make_report(..., history=...)`; only current claims can
be flagged.

| Fixture set and check | TP / FP / FN before → after | Precision before → after | Recall before → after |
|---|---:|---:|---:|
| New contradiction batch (36 answers), contradiction | 10 / 1 / 11 → 18 / 0 / 3 | 90.91% → 100% | 47.62% → 85.71% |
| Original citation batch (37 answers), contradiction | 1 / 0 / 1 → 2 / 0 / 0 | 100% → 100% | 50% → 100% |
| Numeric batch (29 answers), numeric | 10 / 2 / 0 → 10 / 2 / 0 | 83.33% → 83.33% | 100% → 100% |
| Unit batch (33 answers), unit | 17 / 0 / 0 → 17 / 0 / 0 | 100% → 100% | 100% → 100% |

Eight misses on `3d3d444` came from English do-support: “accepts” versus
“does not accept” changes both the auxiliary and the verb ending, so the
old single-span diff rejected it. The comparator now treats that as one
change only when regular verb inflection reconstructs the entire opposite
sentence exactly. Standalone quotations are not treated as claims of the
assistant. Other original citation metrics are unchanged. One English
antonym swap and two dates that differ in several spans remain undetected.
These are results on the batch used to guide the fix, not on unseen answers.

### Grounding confirmation on cited claims

```sh
PYTHONPATH=. python scripts/eval_citation.py --suite grounding
```

This 37-answer Japanese and English batch uses three source excerpts and was
frozen in `46d82b5` before measurement. Unlike the original answer-level
suite, it scores each citation number separately, so confirming only one
of two supported citations counts as a miss on the other. Positives include
verbatim quotes, paraphrases, register and spelling changes, and partial-
and multi-source citations. Negatives include dropped qualifications,
wrong numbers, polarity changes, and wrong sources.

| Fixture set | TP / FP / FN before → after | Precision before → after | Recall before → after |
|---|---:|---:|---:|
| New grounding batch (37 answers), per citation | 8 / 1 / 16 → 16 / 0 / 8 | 88.89% → 100% | 33.33% → 66.67% |
| Original citation batch (37 answers), per answer | 7 / 0 / 6 → 9 / 0 / 4 | 100% → 100% | 53.85% → 69.23% |

On `21f5552`, the largest miss class was complete quotations whose
delimiters kept them from matching otherwise identical wording. A
standalone quote now needs a whole source sentence with matching wording;
a fragment that omits context is not enough. Confirmation also rejects
literal substrings if all their source occurrences drop an explicit
qualifier, such as “only when the partition is open.” A valid quote does not
rescue an unsupported second use of the same citation number. The other
report fields are unchanged on all five suites. Reordering, nominalization,
and other broader paraphrases are still often inconclusive; these scores
are for the fixtures used to guide the change, not unseen answers.

### Grounding confirmation for narrow paraphrases

```sh
PYTHONPATH=. python scripts/eval_citation.py --suite paraphrase-transfer
```

The new transfer suite contains 32 bilingual answers (16 supported and
16 unsupported), labeled in `e3682d2` before measuring baseline `95e60f0`.
It is reported separately from the earlier grounding suite.

| Suite | TP / FP / FN before → after | Precision before → after | Recall before → after |
|---|---:|---:|---:|
| Transfer (32), per citation | 0 / 1 / 16 → 13 / 0 / 3 | 0% → 100% | 0% → 81.25% |
| Earlier grounding (37), per citation | 16 / 0 / 8 → 17 / 0 / 7 | 100% → 100% | 66.67% → 70.83% |
| Original (37), per answer | 9 / 0 / 4 → 9 / 0 / 4 | 100% → 100% | 69.23% → 69.23% |

Confirmation compares whole sentences for two narrow constructions:
moving an English calendar-day phrase between sentence edges, and
Japanese action-noun endings such as `点検する` and `点検を行う`.
The remaining text must match. The weekday rule abstains on
subordinate clauses and conjunctions, and neither rule relaxes quotes.
The old sentence splitter treated `a.m.` as a sentence end and could
lose an immediately following condition; confirmation now checks that
scope with the condition attached. Free synonyms and arbitrary clause
reordering remain inconclusive. These synthetic results do not establish
precision on unseen prose.

On a 2,143-character synthetic answer with 64 citations and eight source
excerpts, 31 alternating runs gave a median of 2.16 → 2.55 ms for grounding
and 18.83 → 19.48 ms for the full citation report. Apart from confirmation,
all report fields matched across the seven suites (235 answers).

### Citation confirmation for action nouns

`PYTHONPATH=. python scripts/eval_citation.py --suite nominalization --fingerprints`
measures 20 Japanese and English cases written before the implementation:
eight supported paraphrases and twelve look-alikes. The check matches a
short list of action nouns to their predicates, such as English
“replacement of the battery is mandatory” to “the battery must be
replaced,” or Japanese `電池の交換を行う` to `電池を交換する`. It
requires the rewritten claim to match a complete source sentence. It
does not reorder phrases, remove qualifiers, infer an omitted actor, or
accept quotations and questions as instances of this rule.

| Suite | Correct confirmations before → after | False confirmations before → after |
|---|---:|---:|
| Original citation (per answer) | 9/13 → 9/13 | 0 → 0 |
| Grounding (per citation) | 17/24 → 17/24 | 0 → 0 |
| Paraphrase transfer (per citation) | 13/16 → 13/16 | 0 → 0 |
| Nominalization, English (per citation) | 0/4 → 4/4 | 0 → 0 |
| Nominalization, Japanese (per citation) | 0/4 → 4/4 | 0 → 0 |

The six suites labeled for numeric, unit, or contradiction warnings do
not have confirmation labels; their complete report fingerprints
matched. Across all ten suites, the only report change was the eight
supported confirmations above. The new controls cover dropped
conditions, changed polarity, numbers, units, entities, and modality.
The narrow synthetic set does not establish precision on arbitrary
paraphrases.

In 31 alternating measurements, full-report p50/p95 was
**0.5516/0.5674 → 0.5494/0.5592 ms per answer** across the 321 fixtures
(time per batch divided by its answer count). For a synthetic answer
repeating 64 citations, p50/p95 was **20.9027/23.6043 →
20.6659/23.4752 ms**. Offline end-to-end asks with fixed replies
produced the same eight additions and identical retrieval fingerprints
with Rust on or off, with and without embeddings.

### Self-contradiction: date slots and comparative predicates

```sh
PYTHONPATH=. python scripts/eval_citation.py --suite contradiction-transfer
```

The transfer suite has 32 Japanese and English answers (16 contradictory,
16 controls), frozen in `fba9463` before measuring baseline `45ab7a9`.
Controls include different subjects and comparison targets, ranges,
revisions, recurring events, and quoted opposing views.

| Suite | TP / FP / FN before → after | Precision | Recall before → after |
|---|---:|---:|---:|
| Transfer (32) | 4 / 0 / 12 → 16 / 0 / 0 | 100% | 25% → 100% |
| Earlier contradictions (36) | 18 / 0 / 3 → 21 / 0 / 0 | 100% | 85.71% → 100% |
| Original citation batch (37) | 2 / 0 / 0 → 2 / 0 / 0 | 100% | 100% → 100% |

Character diffs can split a single changed date or predicate at shared
characters. The new checks compare a valid month/day as one value in a
singular date assertion, or compare a sentence-final English opposite
after the same subject and copula. These rules do not infer conflicts
across ranges, successive revisions, or differently worded claims, and
the results do not establish performance on unseen answers.

On a 2,015-character synthetic answer with 64 non-conflicting claims,
the contradiction check took 69.71 → 72.32 ms (median of 31 alternating
runs per version). The six other citation suites were unchanged.

### Citation verification on long Studio outputs

On a synthetic 160-sentence English output with eight source excerpts,
`cProfile` attributed 0.61 of 1.14 seconds to repeated-span detection,
0.44 seconds to self-contradiction checks, and 0.05 seconds to grounding.
The repeated-span regex tried many possible lengths at each offset, even
when the next copy did not start with the same six characters.

For normalized outputs of at least 512 characters, the span scan finds
candidate copies by their six-character prefix and compares the entire
span only when all three prefixes match. It preserves the regex's
leftmost start, shortest qualifying span, and greedy consumption of
adjacent repeats. Short outputs and sentence-level repeat counts are
unchanged.

On the 50,000-chunk notebook with a fixed 160-sentence English model reply,
median Studio time fell from **849 to 333 ms (61% less)**. These are nine
interleaved runs per version after warm-up on a Mac under varying
background load; model inference was stubbed. In a separate five-pair
check with source bodies, median process CPU time for citation reports
went from 908 to 348 ms for English (160 sentences), 300 to 151 ms for
Japanese (160 sentences), and 211 to 210 ms for a repetitive bilingual
control (162 sentences). The control already consumed long repeat runs
quickly in the regex. Self-contradiction checks are unchanged and can
dominate workloads where the span scan was already cheap.

Serialized reports matched across 321 citation fixtures and three long
outputs. Studio results, retrieval ranks and scores, and offline answers
also matched with Rust and deterministic embeddings independently on
and off.

### Self-contradiction checks on long outputs

After optimizing repeat detection, profiling the same synthetic English
report (160 sentences, eight source excerpts) attributed 0.45 of 0.67
seconds to self-contradiction checks. Character alignment was the largest
cost; the check also extracted antonyms and expanded numbers over 3,000
times each, despite having only 160 sentences.

Each check now reuses sentence polarity and number features, and the
character index for the right side of a comparison, within that report
only. It still compares the same sentence pairs in the same direction
and order, including prior assistant turns. Numbers are still expanded
only after a pair qualifies for the single-difference numeric check.

Median wall time on a Mac, seven interleaved runs per version after
warm-up, with fixed model output and no model inference:

| Synthetic output | Contradiction check | Full citation report |
|---|---:|---:|
| English, 160 sentences | 316 → 93 ms | 389 → 184 ms (53% less) |
| Japanese, 160 sentences | 189 → 26 ms | 139 → 53 ms (62% less) |
| Mixed Japanese/English, 162 sentences | 153 → 19 ms | 162 → 35 ms (79% less) |
| English, 160 sentences plus 48 history sentences | 269 → 90 ms | 338 → 163 ms (52% less) |

The check and full report were timed separately. Results vary with
sentence composition and host load. The pair scan is still quadratic in
the number of sentences in the worst case.

All 321 fixture reports, four long reports, and 1,000 randomized
answer/history contradiction comparisons matched the baseline. Studio
results, retrieval ranks and scores, and answers also matched across
all four Rust and embedding configurations.

## Offline retrieval evidence quality

```sh
SHOIN_ACCEL=0 PYTHONPATH=. python scripts/eval_retrieval.py
```

The [fixture corpus](retrieval-fixtures/) contains three fictional Japanese
and English handover documents and 19 labeled queries. The script ingests
the documents normally, then runs the BM25-only retrieval pipeline (including
lexical reranking and diversity), with no LLM, embeddings, or network.
Unlike the built-in source-level `shoin eval`, it scores the exact chunks
containing the labeled excerpts: finding another passage in the same
document does not count. Recall@8 is the mean fraction of expected passages
found per query; MRR@8 is the mean reciprocal rank of the first expected
passage, with zero for a miss.

| Query class | Cases | Recall@8 before → after | MRR@8 before → after |
|---|---:|---:|---:|
| Paraphrase | 2 | 1.0000 → 1.0000 | 1.0000 → 1.0000 |
| Synonym | 7 | 0.7143 → 1.0000 | 0.7143 → 0.9286 |
| Script/width variants | 3 | 1.0000 → 1.0000 | 1.0000 → 1.0000 |
| Numbers/dates | 3 | 1.0000 → 1.0000 | 1.0000 → 1.0000 |
| Negation | 2 | 1.0000 → 1.0000 | 0.7500 → 0.7500 |
| Multiple sources | 2 | 1.0000 → 1.0000 | 1.0000 → 1.0000 |
| **Overall** | **19** | **0.8947 → 1.0000** | **0.8684 → 0.9474** |

The two misses on `ad63696` were unspaced Japanese questions whose
dictionary terms were attached to surrounding text. For example,
`記録のバックアップは何日間残る？` did not retrieve the English retention
passage. The new path checks complete runs separated by hiragana against
the existing synonym table, adds the matching synonyms for retrieval and
reranking, and retains the original term and its grams. The retention
passage is now first; the incident-log passage is second for
`障害の記録はどこに残す？`. No other labeled ranks changed. This is a small
regression corpus used to develop the fix, not a held-out accuracy benchmark.

### Separate evaluation on four document genres

```sh
SHOIN_ACCEL=0 PYTHONPATH=. python scripts/eval_retrieval.py --set all
```

The development set above is unchanged. The separate
[`heldout/`](retrieval-fixtures/heldout/) set contains 44 questions about a
Japanese equipment manual, English committee minutes, bilingual archive
regulations, and a CSV dispatch ledger. The questions and excerpts were
committed before the first evaluation (`e804cc5`). Each set has its own
notebook and index. The CSV labels identify row excerpts in retrieved chunks;
they do not measure whether an answer uses the correct row. Because these
results guided the fix below, this set is no longer an untouched test of it.

| Set | Cases | Recall@8 before → after | MRR@8 before → after |
|---|---:|---:|---:|
| Development | 19 | 1.0000 → 1.0000 | 0.9474 → 0.9737 |
| Held-out | 44 | 0.9773 → 0.9886 | 0.8214 → 0.9659 |
| Held-out, multiple sources | 4 | 0.7500 → 0.8750 | 0.8000 → 1.0000 |

On `1268076`, pseudo-relevance feedback (PRF) found extra chunks but
compared their scores from the expanded query to scores from the original
query. Repeated document breadcrumbs could then outrank direct matches.
PRF now keeps the original candidate order and appends only new results
in second-pass order; fusion, reranking, and diversity still run afterward.
For the ramps-and-projector question, both passages enter the top eight
(ranks 1 and 2), where previously only the ramps passage appeared (rank 5).
No labeled passage moved down in either set. The remaining miss is the
English entrance instruction in an all-Japanese multi-source question;
it was already absent from the lexical candidate pool.

### Cross-language lexical retrieval

The same `--set all` command now includes a separate
[`crosslingual/`](retrieval-fixtures/crosslingual/) notebook: eight Japanese
questions about an English gallery handbook and eight English questions
about a Japanese library guide. The documents and labels were committed
before the first run (`61a18cc`). No translation service or embeddings
were used.

| Set | Cases | Recall@8 before → after | MRR@8 before → after |
|---|---:|---:|---:|
| Development | 19 | 1.0000 → 1.0000 | 0.9737 → 0.9737 |
| Earlier held-out | 44 | 0.9886 → 1.0000 | 0.9659 → 0.9659 |
| Japanese → English | 8 | 0.0000 → 0.7500 | 0.0000 → 0.6875 |
| English → Japanese | 8 | 0.0000 → 0.8750 | 0.0000 → 0.5625 |
| Cross-language overall | 16 | 0.0000 → 0.8125 | 0.0000 → 0.6250 |

On `e11fcbd`, the earlier held-out entrance passage did not enter the
BM25 candidate pool. Adding the English search term manually recovered it;
repeating the Japanese term did not. The offline synonym table now covers
more vocabulary for public buildings and visitor services, and English
dictionary phrases such as `return box` are recognized as units. A single
word such as `box` does not trigger the phrase's Japanese equivalent.
The entrance passage now ranks second, alongside the original Japanese
power-outage passage at rank one. No previously retrieved labeled passage
moved down in any set.

This small corpus guided the dictionary update; it does not establish
accuracy on unseen documents or arbitrary languages. The three remaining
misses illustrate the limits: a paraphrase about a large-print guide, the
Japanese spelling of lost property embedded within a phrase, and a
library-card replacement question.

### Evidence coverage for compound questions

```sh
PYTHONPATH=. python scripts/eval_retrieval.py --set all
python scripts/benchmark_retrieval.py --chunks 50000 --repeats 11
```

The 32 Japanese, English, and bilingual compound questions and their
labeled passages were frozen in `e3e6cf1` before the first run. The cases
include comparisons, three-part questions, and repetitive distractors.
All-evidence Recall@8 counts a question only if every labeled chunk is
retrieved. Per-part recall is the mean fraction of labeled chunks retrieved
per question; MRR is the mean reciprocal rank of the first labeled chunk.
Retrieval uses BM25 without embeddings or an LLM.

| Set | All-evidence Recall@8 before → after | Per-part recall@8 before → after | MRR@8 before → after |
|---|---:|---:|---:|
| Development (19) | 1.0000 → 1.0000 | 1.0000 → 1.0000 | 0.9737 → 0.9737 |
| Earlier held-out (44) | 1.0000 → 1.0000 | 1.0000 → 1.0000 | 0.9659 → 0.9659 |
| Cross-language (16) | 0.8125 → 0.8125 | 0.8125 → 0.8125 | 0.6250 → 0.6250 |
| Compound (32) | 0.9375 → 0.9688 | 0.9740 → 0.9844 | 0.9844 → 0.9844 |

On `93d5b6c`, the English shuttle evidence for one three-part question
entered the candidate pool at rank 23 but missed the final eight. The
lexical path now reuses the existing pool to diversify across two or
three visibly separated questions (question marks or English “and”
followed by a question word). It uses lexical reranking and MMR per
part and makes room at the end of the original selection for missing
facet candidates. It does not issue additional database searches or
change embedding retrieval. The shuttle evidence is now eighth, with
the other two passages still first and fifth. One Japanese paraphrase
of an English shuttle question remains unresolved.

At 50,000 synthetic chunks on macOS arm64, the compound benchmark
retrieved both labeled chunks after the change, versus one before.
In 15 alternating measurements against the same notebook, the median
was 531.55 ms with whole-query selection and 532.86 ms with facet
selection (+0.25%, within run-to-run variability). In the standalone
11-repeat runs (556.32 → 473.20 ms), the three unchanged single-part
controls also ran faster, so the standalone decrease is not attributed
to the patch. These synthetic cases informed the change and do not
establish accuracy or latency on unseen notebooks.

### Bilingual matching at word boundaries

```sh
PYTHONPATH=. python scripts/eval_retrieval.py --set all
PYTHONPATH=. python scripts/eval_retrieval.py --set transfer
```

The ten transfer questions (five in each direction) and their evidence
were committed in `4b50702` before the baseline run on `508638f`.

| BM25 set | All-evidence Recall@8 | Per-part Recall@8 | MRR@8 |
|---|---:|---:|---:|
| Development (19) | 1.0000 → 1.0000 | 1.0000 → 1.0000 | 0.9737 → 0.9737 |
| Earlier held-out (44) | 1.0000 → 1.0000 | 1.0000 → 1.0000 | 0.9659 → 0.9659 |
| Cross-language (16) | 0.8125 → 1.0000 | 0.8125 → 1.0000 | 0.6250 → 0.8125 |
| Compound (32) | 0.9688 → 1.0000 | 0.9844 → 1.0000 | 0.9844 → 0.9844 |
| Transfer JA→EN (5) | 0.4000 → 1.0000 | 0.4000 → 1.0000 | 0.4000 → 0.9000 |
| Transfer EN→JA (5) | 0.6000 → 1.0000 | 0.6000 → 1.0000 | 0.3400 → 0.7000 |

The old hiragana split broke the existing 忘れ物 entry; the query had no
English bridge. The large-print booklet query also lacked one. For the
library card, the Japanese evidence was in the baseline candidate pool
but outside the final eight. In the remaining compound miss, replacing
シャトル便 with “harbor shuttle” put the English passage back into the
final eight. The new matcher preserves dictionary keys containing
hiragana at particle boundaries, looks up whole katakana runs within
mixed-script compounds, and recognizes existing English phrases when
their final word is inflected (e.g. “parking lots”). Three vocabulary
pairs cover shuttle, library card, and guide booklet without adding
whole question paraphrases. Previously retrieved evidence did not move
down. This remains dictionary-based, not arbitrary translation; the
small transfer set does not establish accuracy on real-world notebooks.

At 50,000 synthetic chunks, 11 alternating runs on the same notebook
gave these baseline → updated medians: 434.46 → 445.48 ms (fiscal year),
136.32 → 138.03 ms (short Japanese), 174.44 → 172.00 ms (English),
and 498.62 → 506.05 ms (compound). All controls kept their labeled
evidence. A separate lost-property query in the same notebook went
from a miss in 241.37 ms to a hit in 0.88 ms, where the new English
bridge avoids the broad fallback scan on this corpus.

### Sub-question evidence in hybrid retrieval

Both retrieval entry points now use the existing per-sub-question selection
after rank fusion. With embeddings, the candidate pool still combines BM25 and
vector hits; with or without embeddings, selection can reserve passages for
recognized two- or three-part questions. Single-question selection, BM25-only
selection, and the fused scores are unchanged.

`PYTHONPATH=. python scripts/eval_retrieval.py --set all --dimensions 384 --fingerprints`
uses deterministic synthetic vectors to exercise the hybrid path, not to
estimate recall with a real embedding model. On the 32 compound fixtures,
all-evidence Recall@8 went from **15/32 to 27/32**, per-part Recall@8 from
**0.7135 to 0.8906**, and binary-relevance nDCG@8 from **0.6188 to 0.6930**.
No question in that set lost labeled passages. The development (19), held-out
(44), cross-language (16), and transfer (10) sets were unchanged. With
`--dimensions 0`, all five sets were unchanged. Both native settings produced
identical results, and single-question hybrid results matched the baseline.

On a warmed 50,000-chunk local notebook with 384-dimensional synthetic
vectors, 31 interleaved baseline/branch pairs per query and entry point
showed no material hybrid latency regression. For compound `retrieve()`,
p50/p95 was **453.92/460.98 → 454.36/462.32 ms** with Rust off and
**124.78/128.40 → 125.82/128.40 ms** with Rust on. For compound
`retrieve_multi()` with one phrasing, it was
**479.03/488.56 → 479.60/487.02 ms** and
**124.86/128.77 → 125.50/128.79 ms**, respectively. The single-question
control had a paired median change below 1 ms in either direction for both
entry points. This measures retrieval, not HTTP latency or LLM inference.

## Large local sources: ingest, indexing, and re-extraction

```sh
SHOIN_ACCEL=0 python scripts/benchmark_ingest.py --rows 12000 --pages 360 --repeats 3 --profile
```

The script generates bilingual TXT, Markdown, and CSV files (about 2.9 MB
each) and a 360-page text PDF (0.94 MB) with the existing pypdf dependency.
It runs the production ingest path against on-disk SQLite, using a
deterministic fake 768-dimensional embedder. Then it calls the pipeline
behind `source refresh-all --reextract` twice: once with unchanged chunks
and once after editing the first indexed chunk of each source. The latter
rebuilds FTS and embeddings even though the local files haven't changed.
No network, embedding server, or OCR is needed.

On macOS arm64 with CPython 3.11.18, SQLite 3.53.1, and pypdf 4.3.1,
the four sources yielded 4,303 chunks. These are medians of three trials
before (`713f1ad`) and after, with a new database per trial. Wall time also
includes work outside the four instrumented stages; differences in
unmodified stages are not attributed to the chunker changes.

| Case | Wall ms | Extract ms | Chunk ms | Insert/FTS ms | Embed ms |
|---|---:|---:|---:|---:|---:|
| TXT | 450.7 → 388.4 | 6.4 → 6.2 | 116.6 → 100.9 | 169.1 → 135.9 | 164.2 → 145.8 |
| Markdown | 476.3 → 417.5 | 6.8 → 6.4 | 118.8 → 99.1 | 176.2 → 149.4 | 172.1 → 156.8 |
| CSV | 676.6 → 537.5 | 21.3 → 17.9 | 362.8 → 258.2 | 154.4 → 135.1 | 139.6 → 126.5 |
| PDF | 308.8 → 273.5 | 182.3 → 171.0 | 22.9 → 8.3 | 72.1 → 62.7 | 35.4 → 31.8 |
| Refresh unchanged | 933.2 → 746.0 | 216.4 → 202.2 | 615.0 → 465.5 | — | — |
| Refresh edited | 2393.2 → 2120.5 | 218.6 → 202.6 | 626.1 → 465.7 | 946.6 → 889.2 | 516.2 → 483.6 |

Peak incremental Python allocations (MiB), measured in a separate
`tracemalloc` trial without using its timings. Each cell is the largest
increase above live Python allocations at entry to any call of that stage;
these figures are not additive and exclude native allocations (e.g. SQLite).

| Case | Extract peak | Chunk peak | Insert/FTS peak | Embed peak |
|---|---:|---:|---:|---:|
| TXT | 11.54 → 11.54 | 11.36 → 11.10 | 3.24 → 3.24 | 0.22 → 0.22 |
| Markdown | 11.56 → 11.56 | 12.76 → 12.59 | 3.28 → 3.28 | 0.22 → 0.22 |
| CSV | 16.03 → 16.03 | 21.12 → 21.12 | 3.15 → 3.15 | 0.23 → 0.23 |
| PDF | 10.00 → 10.00 | 0.76 → 0.76 | 0.03 → 0.03 | 0.23 → 0.23 |
| Refresh unchanged | 16.04 → 16.03 | 21.12 → 21.12 | — | — |
| Refresh edited | 16.03 → 16.03 | 21.12 → 21.12 | 3.28 → 3.28 | 0.23 → 0.23 |

Chunking was the largest stage across the cases measured, and dominated
CSV ingest and unchanged refresh. In the unchanged-refresh profile,
token estimation accounted for 0.98 s of 1.41 s in chunking; after the
change it took 0.53 s of 0.92 s. The Python chunker counts ordinary word
runs without a per-word function call, skips the CJK pass for ASCII, and
yields sentence slices and merge pieces instead of collecting all of them
up front. The CSV peak was unchanged; the optimization primarily saves CPU.
FTS replacement remains the largest cost when a refresh rebuilds the
index, and PDF extraction remains the largest PDF-specific cost.

All chunk counts and both notebook fingerprints matched the baseline.
The fingerprints cover ordered chunk IDs, boundaries, text, heading/page
context, fake embeddings, and retrieved citation excerpts and provenance.
This is an equivalence check on synthetic sources, not a real-world
retrieval-accuracy or OCR benchmark.

### Large text PDFs: process-parallel extraction

For unencrypted PDFs of at least 1,000 pages, up to four local worker
processes open a private temporary copy and extract contiguous ranges.
Shoin merges them in page order before applying the existing page
cleanup and OCR-selection rules. Only one pool runs per Shoin process;
smaller or encrypted PDFs, pool failures, and ranges exceeding 4 Mi
characters use the serial extractor.

On a 12-logical-CPU macOS machine with Python 3.12 and pypdf 4.3.1,
three alternating runs per case gave the following medians. These are
synthetic text PDFs, with Rust, embeddings, and LLM inference disabled.
Concurrent load used four loopback HTTP clients asking against a
separate 49,000-chunk notebook during ingest.

| PDF / load | Ingest wall (ms), serial → thresholded | Peak total RSS (MiB), serial → thresholded | Ask p50 / p95 (ms), serial → thresholded |
|---|---:|---:|---:|
| 360 pages, alone | 229 → 227 | 56 → 55 | — |
| 360 pages, concurrent | 337 → 348 | 65 → 65 | 343 / 383 → 351 / 368 |
| 1,800 pages, alone | 2,869 → 1,826 | 107 → 299 | — |
| 1,800 pages, concurrent | 2,969 → 2,119 | 114 → 324 | 10 / 2,251 → 35 / 559 |

At 1,800 pages, ingest was 36% faster alone and 29% faster under
concurrent load. Peak total RSS is the sampled parent plus descendants;
the largest observed run reached 329 MiB. This leaves headroom on a
4 GiB machine for Shoin itself; it does not include a separately
running model or establish a bound for image-heavy PDFs. Ask counts
varied with ingest duration (medians 21 → 99 at 1,800 pages, including
in-flight completions), so latency percentiles describe this workload
only, not a fixed-rate load or a separate inference benchmark.

### Scanned PDFs: bounded parallel OCR

PDFs with at least four pages selected for OCR use up to
`min(4, cpu_count // 2)` workers, or run serially if fewer than two
workers are available. Each worker invokes the same local Poppler
and Tesseract commands, with `OMP_THREAD_LIMIT=1`. The 20-page OCR
cap, shared 60-second deadline, and 15-second per-command cap are
unchanged. Pool errors send unfinished jobs through the serial path
with the remaining time, and successful pages retain their original
text and page order. On timeout, Shoin returns pages that completed
within budget and reports the remaining pages as failed; it does not
promise the same partial page count as a separate serial run.

On a 12-logical-CPU macOS machine with Poppler 26.11 and Tesseract
5.5.5, a 20-page synthetic image-only PDF went from **14.63 s to
3.87 s** end to end (74% less wall time). These are medians of three
alternating baseline and branch runs with Rust, embeddings and LLM
inference disabled. Sampled peak parent-plus-child RSS went from
202 to 662 MiB (maximum 662 MiB rounded), including Tesseract;
this measures one scan and excludes any separate model process.

With an intentionally shortened 8-second deadline, serial OCR
completed 11 of 20 pages (9 failed), and parallel OCR completed all
20 (0 failed). A separate fault injection that slows overlapping
recognizers returned 3 of 4 pages in serial and no pages in parallel
(`INGEST_OCR_TIMEOUT`); a worker cap reduces contention risk but
cannot guarantee serial's partial count.

### Follow-up: skip FTS writes for identical rows on refresh

The same benchmark now also repairs the latest 1,108-chunk CSV source
after changing one indexed passage. The previous replacement deleted every
row and inserted it again, even when a row would get the same SQLite ID,
text, and heading. The new path retains only those exact matches at the
IDs a full replacement would allocate. Changed or moved rows still go
through the normal FTS triggers. All old rows are archived first, and
retained rows still have their embeddings cleared and regenerated.

On the same macOS arm64 / Python 3.11 / SQLite 3.53 setup, alternating
the old (`2f3f69b`) and new replacement logic in one process (four
trials each) gave these median wall times:

| Workload | Insert/FTS before → after | End-to-end before → after |
|---|---:|---:|
| Repair one passage in latest CSV | 244.7 → 75.6 ms | 736.9 → 551.4 ms |
| Repair all four sources in notebook order | 957.3 → 962.4 ms | 2260.1 → 2284.2 ms |

In the four-source case, preceding repairs moved each source's chunks to
new IDs. The FTS postings could not be reused, so there was no speedup.
In separate `tracemalloc` trials, the latest-CSV replacement stage's
incremental Python peak fell from 3.16 to 0.16 MiB; the subsequent embedding
stage increased from 0.23 to 3.25 MiB. These stage-local peaks are not
additive. All four chunk counts and all three notebook fingerprints matched.
The regression tests also compare the previous and current writers, check
the FTS index against the live rows, and inject a failure mid-replacement
to check that rows, vectors, postings, and revisions roll back together.

### Follow-up: avoid rescanning oversized blocks during re-extraction

The unchanged-refresh profile on `0618e04` spent 0.93 s of 1.63 s in
chunk preparation, including 0.54 s estimating tokens. An oversized
block, such as a CSV table, was counted in full before being scanned
again to find chunk boundaries. The chunker now checks a prefix first:
if it already exceeds the budget, the whole block cannot fit. A
fitting prefix still requires counting the complete block. Within each
oversized block, counts for repeated short sentences are cached
locally, and accumulated counts are reused to decide when a piece
needs character-window splitting. This does not skip source extraction
or compare a file digest in place of checking the live chunks.

The same 12,000-record/360-page fixture and fake embedder were run in
three alternating baseline/branch trials per configuration on macOS
arm64. The numbers below are median end-to-end wall times, including
disk I/O, FTS and embedding work, where applicable.

| Workload | Rust off, before → after (ms) | Rust on, before → after (ms) |
|---|---:|---:|
| CSV ingest | 627 → 467 | 416 → 402 |
| Repair one indexed passage in the latest CSV | 584 → 425 | 383 → 366 |
| Re-extract four unchanged local sources | 729 → 597 | 370 → 361 |
| Repair all four sources | 2,450 → 2,231 | 2,108 → 2,044 |

Without Rust, chunking for the latest CSV repair fell from 264 to 121
ms; the full repair was 27% faster. In three more alternating trials
using process CPU time instead of wall time, the same repair fell
from 515 to 369 ms (28% lower CPU). Peak process RSS across each wall
trial was 186.14 → 186.20 MiB with Rust off and 200.16 → 200.28 MiB
with Rust on. All four chunk counts and all three refresh fingerprints
matched; the latter cover ordered chunks, embeddings and retrieved
citation context. These are synthetic fixtures with repetitive records,
not estimates for arbitrary PDFs or non-repetitive content.

## Peak process memory on large offline notebooks

```sh
python scripts/benchmark_memory.py --chunks 50000 200000 --repeats 3
```

Use `--root` to select a volume with room for two copies of the benchmark
database (allow at least 3 GiB at 200,000 chunks). On macOS and Linux, each
operation runs in a fresh subprocess on file-backed SQLite, with fixture
creation excluded from both RSS and timing. The script reports the medians of
per-worker peak RSS (`ru_maxrss`, including imports and SQLite) and wall time
(excluding imports, DB open, and result hashing). It exercises local TXT
ingest, same-byte re-extraction that repairs a stale indexed chunk, BM25,
hybrid with deterministic 768-dimensional vectors, retrieval-only `ask` with
its citation report, and web notebook payload construction and JSON encoding
without starting an HTTP server. Native hybrid is reported only when the
optional extension is already built; no endpoint is contacted.

The notebook stress test doesn't raise Shoin's production cap. Only the
benchmark workers override the shipping 50,000-chunk limit to exercise
200,000 chunks. Both sizes use the same 8.8 MiB local source (6,333 chunks)
against an already populated notebook; `--chunks` counts the total after
ingest, not the size of the individual file.

Ingest and re-extraction were the largest memory consumers. The embedding
path now formats contextualized text one batch at a time, after checking
whether an embedding backend should run. Previously it built a second copy
of every chunk's text even in offline mode. Refresh also uses a SQL count and
compares old chunk text and context through a cursor instead of collecting
all old rows to detect a no-op. The extractors and chunk boundaries are
unchanged; a single large source still needs memory for the decoded text
and new chunks.

Measured against `62c2837` on macOS arm64 (16 GiB RAM, Python 3.11.18,
SQLite 3.53.1). Values are baseline → updated:

| Flow | 50k peak RSS (MiB) | 50k time (ms) | 200k peak RSS (MiB) | 200k time (ms) |
|---|---:|---:|---:|---:|
| Local ingest | 145.1 → 122.7 | 1496.3 → 1297.3 | 145.0 → 122.7 | 2219.1 → 1729.8 |
| Re-extraction with repair | 142.6 → 112.8 | 976.4 → 704.5 | 142.6 → 112.7 | 825.7 → 685.4 |
| BM25 | 41.7 → 41.8 | 437.2 → 360.4 | 42.8 → 42.8 | 10528.2 → 3705.3 |
| Hybrid (Python) | 41.9 → 41.9 | 951.9 → 871.4 | 43.0 → 43.0 | 4307.4 → 3592.7 |
| Hybrid (native) | 40.7 → 40.7 | 353.3 → 284.0 | 40.8 → 40.8 | 1377.4 → 1110.3 |
| Retrieval-only ask | 42.0 → 41.9 | 423.7 → 367.6 | 43.1 → 43.0 | 1617.0 → 1331.1 |
| Notebook JSON | 37.6 → 37.6 | 2.2 → 2.0 | 39.6 → 39.6 | 8.5 → 8.2 |

All 14 output fingerprints matched, including ordered hit contents and
scores, citation reports, and repaired chunks. No median increased in these
runs, but timings on unchanged search paths also moved substantially,
especially BM25 at 200k. These separate batches do not isolate disk/cache
or machine-load effects; they are not evidence that search became faster.
This single-worker synthetic benchmark does not measure OS cache, concurrent
requests, long-running server caches, document-specific parsers/OCR, or an
LLM/embedding backend's memory. It is not a system-wide memory estimate for
a 4–8 GB machine.

### Release the web upload buffer before indexing

Web uploads and file replacements stage the request body in a temporary file.
The indexer reads that file back independently. Dropping the original bytes
after staging keeps extraction and indexing from retaining both copies. The
10 MiB limit, request framing, temporary-file cleanup, and ingest path are
unchanged. CLI ingest and re-extraction do not have the extra HTTP buffer.

On macOS arm64 (CPython 3.12.15), three alternating baseline (`3284964`) and candidate runs
used fresh server processes, loopback HTTP, one 10 MiB TXT upload per client
in separate notebooks, and no Rust, embeddings, or LLM. The padded fixture
contains 250 repeated English paragraphs followed by
spaces; the dense fixture fills the same size with paragraphs. The sender
reuses one immutable body buffer. Peak RSS is for the benchmark process
(including that sender buffer); it excludes OS page cache.

| Fixture | Clients | Peak RSS (MiB), before → after | Median request (ms), before → after | Slowest request (ms), before → after |
|---|---:|---:|---:|---:|
| Padded TXT | 1 | 79.33 → 69.22 | 30.32 → 30.52 | 30.32 → 30.52 |
| Padded TXT | 8 | 182.86 → 122.58 | 151.23 → 141.83 | 204.03 → 193.51 |
| Dense TXT | 4 | 289.00 → 248.33 | 3112.53 → 3177.29 | 4231.03 → 4310.59 |

Each cell is the median of the three run-level measurements. These do not
establish a latency improvement or estimate production p95; the dense
fixture's median and slowest request were about 2% slower. The receive
phase can still hold a full request body.
Staging in smaller blocks also reduced peak RSS but increased eight-client
median request time in the padded fixture (136 → 153 ms with 1 MiB blocks),
so it was not used.

The before/after upload and replacement fingerprints matched with Rust and
deterministic 384-dimensional embeddings independently on and off. They cover
HTTP response payloads, live and archived chunks, embedding bytes, ranked
BM25/vector/hybrid scores, answers, and the citation report. This comparison
excludes the randomly named staging path and timing metrics.

## Offline web server soak

```sh
SHOIN_ACCEL=0 python scripts/soak_server.py --chunks 49000 --requests 2400 --seconds 480
```

On macOS and Linux this starts Shoin on loopback with a disposable SQLite
database and a no-LLM backend; there is no external network traffic. Each
12-request cycle fetches notebook JSON four times, searches, runs a saved
question in retrieval-only mode, reads an SSE answer, closes a second SSE
client after its metadata line, sends an invalid search, uploads local
text, refreshes a local source, and opens suggestions for another notebook.
The refresh cycle first forces a same-byte re-extraction via the local
pipeline because the HTTP refresh endpoint doesn't expose that switch.
The workload stops submitting requests at the request or time limit; setup,
the current operation, and shutdown aren't included in that time limit.
`--root` selects the parent directory for the disposable database.

One run per version on macOS arm64, with 49,000 initial chunks plus 200
one-chunk uploads. RSS is current process RSS from `ps`, FD counts are
directory samples (including measurement overhead), threads are live Python
threads, and SQLite connections are counted at open/close with a concurrent
high-water mark. The process includes the driver and server.

| Metric | Before: start → 2,400 requests | After: start → 2,400 requests |
|---|---:|---:|
| Current RSS (MiB) | 40.28 → 48.34 (+8.06) | 46.16 → 53.25 (+7.09) |
| Open file descriptors (sampled) | 6 → 6 | 6 → 6 |
| Live Python threads (sampled) | 2 → 2 | 2 → 2 |
| Live SQLite connections (sampled; peak) | 0 → 0; 2 | 0 → 0; 2 |
| Cached notebook suggestions | 0 → 200 | 0 → 32 |

Before the fix, the question cache gained one entry per visited notebook
even after its handler closed. After the fix, it stayed at 32 from the
600-request sample onward. The least recently used entry is evicted; opening
it again recomputes suggestions. The cache result demonstrates the bound,
not a reliable RSS saving: startup RSS varied between runs, and the
workload intentionally adds persistent sources, notebooks, and chat turns.
The run uses a repeated query and mostly sequential clients; it does not
characterize peak FDs or native threads, sustained concurrent throughput,
or external model memory. Client-side early close alone does not prove a
server write failed; the server tests also exercise that failure directly.

An independent warning trace found sockets being finalized after an HTTP
response was left open. With a connection-close response, Python's
`getresponse()` can detach the response from the connection; closing the
connection alone then leaves the response's socket file open. URL ingest now
closes the response on every exit, including redirects and errors. The LLM
client's HTTP error responses also now close after the bounded diagnostic
read (or immediately for a failed health probe). Warning-focused loopback
tests cover these paths separately from the offline soak.

### Concurrent offline web requests

```sh
for clients in 4 8 16; do
  SHOIN_ACCEL=0 python scripts/soak_server.py --clients "$clients" \
    --chunks 49000 --requests 160 --seconds 240
done
```

Each process seeds the same notebook and mixes JSON loads, searches,
retrieval-only saved questions, complete SSE answers, one-chunk uploads,
re-extraction via source replacement, and note creation/deletion. The note
operation makes two HTTP requests when creation succeeds. The JSON output
reports total attempts, failures (including timeouts and response validation
errors), HTTP 5xx responses, and SQLite busy/locked errors reported on server
stderr. Per-endpoint p50/p95/p99 are nearest-rank wall-clock latencies in ms,
including failed attempts. RSS is the process high-water mark including
fixture setup; threads are sampled every 5 ms. Both include the loopback
driver, so neither is a server-only measurement.

The search query has an FTS hit but expands `evacuation` to `避難`, which
cannot fit a trigram. The HTTP search and both no-LLM answer routes reach the
BM25 fallback to cover short variants. With the native accelerator disabled,
the fallback previously scanned the normalized view, invoking Python through
SQLite for the body, heading, and score of each row. Native stack samples
during the mixed workload showed SQLite callbacks waiting for Python's GIL,
as well as database reads. The fallback now reads raw chunks and performs
the same NFKC normalization inside the scoring callback, removing two
SQLite-to-Python transitions per scored row. The candidate score, tie-break,
cap, source scope, and negation rules remain the same. Indexing, FTS, and
the optional native path do not change.

A read-only control on the same initial fixture removed HTTP handling,
generation locking, and concurrent writes. At eight workers, the baseline
median for the fallback query was 13,977 ms, versus 6.37 ms for
`generator`, which is completely covered by FTS. With the change those
medians were 6,750 ms and 5.59 ms, respectively. At one worker they were
75.71 → 64.71 ms and 0.50 → 0.48 ms. Both queries returned the same ordered
hit IDs and BM25 scores before and after. This control isolates the fallback
from HTTP and write contention; it does not assign all its cost to the GIL
or distinguish the cost of the underlying SQLite scan from normalization.

One before/after pair per client count on macOS arm64 (M4 Pro VM, 16 GiB,
Python 3.11.18, SQLite 3.53.1). Baseline product code: `52dca77`; both
versions used the same driver.

| Clients | HTTP attempts | Client errors | HTTP 5xx | SQLite busy/locked | Load time (s) | Peak RSS (MiB) | Peak Python threads |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 4 | 192 each | 0% → 0% | 0 → 0 | 0 → 0 | 29.25 → 18.42 | 55.86 → 56.05 | 12 → 12 |
| 8 | 192 each | 0% → 0% | 0 → 0 | 0 → 0 | 71.63 → 28.32 | 71.89 → 71.47 | 20 → 20 |
| 16 | 192 each | 16.67% → 0% | 0 → 0 | 0 → 0 | 84.92 → 25.26 | 119.36 → 100.17 | 52 → 37 |

| Endpoint | 4 clients: p50/p95/p99 (ms) | 8 clients: p50/p95/p99 (ms) | 16 clients: p50/p95/p99 (ms) |
|---|---:|---:|---:|
| Saved-question ask | 709/3010/3010 → 616/1859/1859 | 4370/16335/16335 → 2721/8458/8458 | 19805/30012/30012 → 5207/16800/16800 |
| Note add | 6/29/46 → 6/16/113 | 13/42/88 → 8/32/42 | 12/61/67 → 7/138/139 |
| Note delete | 7/12/18 → 7/10/25 | 15/34/40 → 9/24/24 | 11/140/169 → 6/48/151 |
| Notebook JSON | 19/38/39 → 20/34/37 | 77/171/174 → 55/164/200 | 295/554/604 → 37/331/336 |
| Re-extract | 12/41/41 → 12/24/24 | 29/113/113 → 25/97/97 | 19/115/115 → 12/178/178 |
| Search | 2989/3235/3252 → 1695/1763/1802 | 13382/16620/16648 → 4318/5408/5493 | 30006/30016/30040 → 7419/9403/9461 |
| SSE ask | 758/2827/2827 → 610/1413/1413 | 4387/19626/19626 → 3486/9939/9939 | 5468/30009/30009 → 4301/16812/16812 |
| Upload | 15/35/35 → 14/62/62 | 31/107/107 → 25/135/135 | 11/132/132 → 24/113/113 |

At 16 clients the baseline had 24 search, four saved-question, and four
SSE socket timeouts (30 s). Several server handlers logged broken pipes
after clients had timed out, so HTTP 5xx counts do not capture those
failures. Outstanding handlers can also briefly outlive a timed-out client.
No SQLite lock error was logged; the read-only control reproduced the slow
path without concurrent writes. The change does not eliminate the full
fallback scan or the saved-question generation lock. There are only 16 or
32 observations per endpoint per run, so p95/p99 are not stable tail
estimates. Write tails were mixed, replacement shares one small source, and
the driver exercised neither native acceleration nor real documents, larger
writes, or model inference.

### Concurrent large-source writes

```sh
SHOIN_ACCEL=0 python scripts/soak_server.py --clients 8 --chunks 33000 \
  --large-source-chunks 2000 --requests 160
SHOIN_ACCEL=0 python scripts/soak_server.py --clients 16 --chunks 49000 --requests 160
```

The large-source run starts with 41,000 chunks, including four 2,000-chunk
Markdown sources. Four clients each upload one new 2,000-chunk source, then
replace their own preseeded source 19 times with new content. Two other
clients create and delete notes, and two search the notebook until the last
large writer finishes. The search query (`generator`) uses FTS without the
short-term fallback, so it does not reproduce the read bottleneck above.
The small-source comparison repeats the 16-client mix above unchanged.
All requests are loopback and use no LLM.

An instrumented baseline run timed the wait for `BEGIN IMMEDIATE` separately
from the time through commit. Note-add transactions took a median 0.43 ms
after admission, but waited a median 106 ms and up to 1,793 ms to begin.
Note deletion held the writer slot for at most 1.28 ms but waited up to
1,049 ms. A source replacement held it for a median 125 ms, including a
median 87 ms executing the chunk INSERTs and their FTS triggers, and 25 ms
committing. The archive, live chunks, FTS changes and revision metadata
have to commit together; breaking them into separate commits would expose
inconsistent source and citation snapshots. A control skipped all HTTP
searches but kept the concurrent writes: note creation and deletion still
waited up to 1,687 ms and 2,364 ms for `BEGIN IMMEDIATE`, respectively.

Initially each request competed independently for SQLite's one writer slot.
With the busy handler retrying on separate connections, a short write could
wait through multiple source transactions. FIFO for all these writes reduced
some tails but forced even notes to wait behind the whole bulk backlog.
The revised queue only admits chunk additions and replacements with at least
128 incoming chunks, in arrival order per database file within one process.
Other writes, including notes and one-chunk updates, contend directly for
SQLite and can finish ahead of queued bulk work. To keep a short writer
already waiting on SQLite from losing repeatedly to queued bulk work,
the head bulk writer lets the short writes already in progress finish
before it attempts to acquire the SQLite writer lock. It only waits for
that snapshot, not for newly arriving short writes. Short writes can still
wait for the active transaction. Extraction, embedding, and WAL snapshot
reads do not join the queue.

The in-transaction chunk-cap check now sums indexed per-source counts and
skips the source being replaced, instead of counting distinct sources and
scanning the replacement's old rows twice. The check still runs under the
same write lock. The SQLite busy timeout, source/revision/FTS atomicity,
note transaction boundaries and schema are unchanged.

Both comparisons use the same driver and report the median of three
per-run nearest-rank percentiles (macOS arm64, Python 3.11.18, SQLite
3.53.1). Baseline is `9c6c512`; all-write FIFO is `aec693c`.

| 8 clients, 2,000-chunk updates | Baseline p50/p95/p99 (ms) | All-write FIFO p50/p95/p99 (ms) | Bulk-only FIFO p50/p95/p99 (ms) |
|---|---:|---:|---:|
| Upload | 166.32 / 1912.17 / 1912.17 | 283.38 / 291.46 / 291.46 | 180.43 / 342.57 / 342.57 |
| Re-extract | 205.40 / 1141.32 / 2571.75 | 495.93 / 762.79 / 768.93 | 528.16 / 752.58 / 805.77 |
| Note add | 108.75 / 1577.36 / 1939.49 | 470.26 / 719.49 / 722.60 | 91.25 / 176.74 / 282.93 |
| Note delete | 2.04 / 1652.19 / 2133.03 | 368.76 / 456.30 / 456.46 | 3.27 / 158.82 / 281.63 |
| Search | 3.03 / 7.98 / 13.03 | 3.47 / 8.28 / 14.75 | 3.15 / 7.93 / 15.24 |

The 8-client runs made 2,167 / 2,311 / 3,084 HTTP attempts, with median
elapsed time 9.06 / 10.43 / 10.93 s, median peak RSS 53.56 / 57.66 /
54.23 MiB, and maximum sampled Python thread count 20 / 21 / 20. Note
and search clients run until the last bulk writer finishes, so request
counts vary. The re-extract median rose even though its tail fell.
There were only four upload observations per run; p95 and p99 are both
the maximum.

| 16 clients, one-chunk updates | Baseline p50/p95/p99 (ms) | All-write FIFO p50/p95/p99 (ms) | Bulk-only FIFO p50/p95/p99 (ms) |
|---|---:|---:|---:|
| Upload | 20.19 / 175.29 / 175.29 | 51.83 / 70.27 / 70.27 | 11.65 / 123.31 / 123.31 |
| Re-extract | 11.57 / 95.37 / 95.37 | 20.43 / 108.40 / 108.40 | 11.50 / 88.58 / 88.58 |
| Note add | 7.71 / 104.41 / 136.93 | 12.06 / 55.14 / 75.98 | 6.60 / 93.28 / 100.59 |
| Note delete | 6.68 / 44.89 / 106.21 | 11.58 / 46.90 / 62.85 | 5.77 / 43.09 / 79.02 |
| Search | 7317.57 / 9253.44 / 9463.31 | 7018.58 / 9398.01 / 9483.39 | 6873.45 / 8721.84 / 8921.11 |
| Notebook JSON | 43.05 / 315.18 / 342.32 | 42.61 / 337.26 / 344.67 | 30.24 / 330.30 / 333.45 |
| Saved-question ask | 5438.05 / 16509.53 / 16509.53 | 5351.60 / 16513.48 / 16513.48 | 5091.62 / 15393.05 / 15393.05 |
| SSE ask | 3789.03 / 16581.70 / 16581.70 | 3233.81 / 17012.66 / 17012.66 | 4353.70 / 16447.88 / 16447.88 |

Each 16-client version made 576 HTTP attempts. Median elapsed time was
25.40 / 24.31 / 23.99 s, median peak RSS 99.97 / 99.83 / 100.11 MiB,
and maximum sampled Python thread count 37 in all three. The revised
small-write p50/p95/p99 values are all lower than baseline in this
sample; some tails are higher than with all-write FIFO.

Neither workload produced failed requests, HTTP 5xx responses, or logged
SQLite busy/locked errors in any version. These single-process loopback
runs use synthetic sources and small samples, not contention from other
processes, production-scale load, native acceleration, or model inference.

## Large-notebook vector and hybrid retrieval

At the same three scales, add deterministic dense 768-dimensional fake
embeddings through `Store.set_embedding`. This runs the full in-process
cosine scan and the hybrid BM25/vector → RRF → rerank → MMR path at k=8;
it does not start or contact an embedding service.

```sh
SHOIN_ACCEL=0 python scripts/benchmark_retrieval.py --embeddings \
    --chunks 5000 20000 50000 --repeats 3 --profile
# With the optional Rust extension installed, repeat using SHOIN_ACCEL=1.
```

The pure-Python 50,000-chunk profile for `令和6年の予算` spent 504 ms
in cosine scoring out of 607 ms in the vector scan. Hybrid spent 613 ms in
the vector scan and 560 ms in lexical candidate selection. The native vector
scan now decodes sequentially, accumulates like the running Python version
(plain on 3.11, compensated on 3.12), and keeps only the best k scores,
preserving scan order on ties. The native lexical scan streams SQLite tuples
instead of holding a notebook-wide list of text and headings. Neither change
requires the accelerator or changes the pure-Python fallback.

macOS arm64, CPython 3.11.18, SQLite 3.53.1. Medians of three warm searches
for `令和6年の予算`; the first two columns are separate runs of `ea795b9`:

| Chunks | Path | Pure Python | Previous optional native | Updated optional native |
|---|---|---:|---:|---:|
| 5,000 | Vector | 48.36 ms | 11.11 ms | 7.23 ms |
| 5,000 | Hybrid | 132.76 ms | 85.99 ms | 72.44 ms |
| 20,000 | Vector | 204.78 ms | 43.72 ms | 28.71 ms |
| 20,000 | Hybrid | 422.74 ms | 196.46 ms | 157.26 ms |
| 50,000 | Vector | 540.24 ms | 108.12 ms | 73.34 ms |
| 50,000 | Hybrid | 1183.97 ms | 410.40 ms | 325.33 ms |

The native hybrid query's traced Python allocation peak fell from **86.1 to
1.76 MiB** at 50,000 chunks. Vector-only traced peak was 10.8 KiB before and
after; this does not count the Rust heap, whose vector ranking storage now
scales with k instead of the number of positive rows. For the other
50,000-chunk hybrid queries, `免疫` went from 305.55 to 229.45 ms and
`evacuation generator` from 108.50 to 72.15 ms.

All 18 combinations (three queries, three sizes, both paths) retained their
expected chunk in the top eight. Updated native fingerprints matched the
pure-Python baseline exactly for ordered hits, evidence text and provenance,
cosine and final scores. The old native 3.11 scores could differ in their
last bits due to applying 3.12 summation on 3.11. Fake embeddings are a
correctness and performance fixture, not a measure of real model recall.

## Large notebook import

Import already wrote the notebook and its children in one SQLite transaction.
On a 50,000-chunk synthetic notebook, profiling attributed 2.82 of 3.31
seconds to SQLite execute calls and another 0.37 seconds to commit.
An exploratory run took 3.10–3.17 seconds with the existing inserts,
3.07 seconds with `executemany`, 2.87 seconds with `executemany` and
deferred creation of the chunk source index, and 1.83 seconds with
`executemany` and an FTS rebuild. A rebuild would also reindex every other
notebook in the destination.

Instead, imports of at least 1,000 chunks defer only the standard FTS insert
trigger and index just the new chunk rows in one ordered INSERT. The original
trigger is restored before commit. The existing transaction and automatic
row ID allocation are unchanged; other notebook writers and small imports
still use the per-row trigger.

On a 12-logical-CPU Mac (Python 3.12, SQLite 3.54.1), the median of three
interleaved 50,000-chunk imports into fresh files with 15,000 pre-existing
chunks fell from **3.04 to 1.72 seconds (43% less wall time)**. Median
process CPU time fell from 2.89 to 1.57 seconds. The timing covers store
validation, database writes, indexing, and commit, not reading or parsing
the export file. These are synthetic, single-import measurements.

In a separate bilingual 50,000-chunk fixture, imported rows, ranked FTS
matches and scores, retrieval ranks and scores, offline answers, and
citation reports matched the baseline with Rust and deterministic
embeddings independently on and off. An injected failure on the second
chunk left no partial rows or FTS changes and restored the trigger.

## Startup with a legacy database

Opening a synthetic 50,000-chunk database on the PR #537 baseline took
4.94 s at schema 4, 3.64 s at schema 15, and 1.79 s at schema 18.
Reopening an already migrated file took about 1 ms. A per-migration
profile of the schema-4 upgrade attributed nearly all elapsed time
to the intermediate FTS backfill (v5), normalized FTS rebuild (v16),
and normalized search-field backfill (v19).

A direct schema-4 upgrade now applies v5–v16 in one write transaction
and builds only the final FTS index. Intermediate-version upgrades still
build the index appropriate to their target schema. If the combined
transaction fails, it rolls back and retries with the original
per-version upgrades, which keep the intermediate indexes usable.
The v19 backfill also computes each normalized field once per row
and stores only fields that differ from the originals.

The medians below are from three interleaved opens per version, using
fresh copies of the same database with English and full-width Japanese
search terms. Timings include migration and commit but not copying the
database or closing the connection. Measured on a shared Mac with
Python 3.12 and SQLite 3.54.1:

| Starting schema | Wall time before → after | Process CPU before → after |
|---|---:|---:|
| 4 | 4.98 → 3.05 s (39% less) | 4.08 → 2.33 s |
| 15 | 3.27 → 2.63 s (20% less) | 2.75 → 2.27 s |
| 18 | 1.45 → 0.90 s (38% less) | 1.30 → 0.78 s |

The final schema and data, ranked FTS matches and scores, retrieval,
answers, and citation reports matched for upgrades from schemas 4, 6,
15, and 18 with Rust and deterministic embeddings independently enabled
and disabled. SQLite's internal FTS pages and random cache revision
tokens are not application outputs.

## Large-notebook lexical retrieval

Run the offline benchmark from the repository root:

```sh
SHOIN_ACCEL=0 python scripts/benchmark_retrieval.py --chunks 5000 20000 50000
```

The script builds deterministic Japanese/English notebooks through Store,
warms each query once, and reports the median of five searches. It checks the
known evidence chunk in the top eight and fingerprints ordered hit IDs, text,
context, sequence and scores. Python allocation peaks are measured in a separate
traced search, not during latency sampling. Use `--profile` for a breakdown.

On macOS arm64 (Python 3.11.18, SQLite 3.53.1), against `027c369`:

| Query | 5,000 chunks | 20,000 chunks | 50,000 chunks |
|---|---:|---:|---:|
| 令和6年の予算 | 165.88 → 86.67 ms | 601.17 → 200.56 ms | 1688.57 → 420.46 ms |
| 免疫 | 13.49 → 12.78 ms | 68.33 → 56.14 ms | 175.09 → 143.95 ms |
| evacuation generator | 0.37 → 0.52 ms | 0.36 → 0.50 ms | 0.35 → 0.33 ms |

The fallback pool took 587 ms of the profiled 20,000-chunk era query before
the change. Each row used to evaluate a correlated SQL aggregate over 65
needles. The fallback now scores a row in a single callback, skips non-ASCII
needles whose first character occurs in neither field, and materializes only
IDs and scores. It keeps the same literal counting, heading bonus, scope,
tie-break and cap. The FTS and optional native paths are unchanged.

Recall@8 was 1 in all nine query/size combinations before and after, and all
nine ordered-hit fingerprints matched. At 50,000 chunks the era query's
traced Python peak was effectively unchanged (1800.0 → 1799.3 KiB); macOS
process peak RSS across the entire three-size run including fixture creation
was 122.7 → 121.0 MiB. These are synthetic lexical results, not a measurement
of real-document recall, embeddings, or the optional native accelerator.

### Short-term BM25 candidate prefilter

FTS5 trigram cannot index terms such as `避難` by themselves. Before this
change, the fallback called the Python scorer on every in-scope chunk, or
streamed every normalized row into Rust. In a 50,000-chunk probe, a single
match for `避難` took 50,000 Python scorer calls before and one after. The
FTS-only control (`inspection`) took zero scorer calls on both versions.

Migration 19 stores only fields that differ under NFKC, leaving the citation
text and trigram index untouched. For up to four needles, SQLite scans the
normalized fields for literal substrings and sends only possible matches to
the existing scorers. The match check may admit extra rows (e.g. past a NUL
on the Python path); it does not change the score, tie-break, or pool cap.
The prefilter still scans scoped rows and helps less on frequent substrings.
Queries with more than four needles keep the original scan: applying the SQL
filter to the 66-needle era query in a trial was slower than scoring directly.

On macOS arm64, Python 3.11.18 / SQLite 3.53.1, versus `c724038`:

```sh
SHOIN_ACCEL=0 python scripts/benchmark_retrieval.py --chunks 50000 --repeats 7 --profile
for clients in 4 8 16; do
  SHOIN_ACCEL=0 python scripts/soak_server.py --clients "$clients" --chunks 49000 --requests 160
done
```

| 50,000 chunks, one client (median ms) | Before | After |
|---|---:|---:|
| Short Japanese (`免疫`) | 104.54 | 33.17 |
| English (`evacuation generator`, expands to `避難`) | 148.12 | 80.93 |
| Era/budget (66 needles) | 388.05 | 389.42 |
| Compound | 473.22 | 468.69 |

| Concurrent clients, 49,000 starting chunks | Search p50 / p95 / p99 before (ms) | After (ms) | Peak RSS before → after (MiB) |
|---:|---:|---:|---:|
| 4 | 1538.34 / 1691.68 / 1693.67 | 476.39 / 489.52 / 491.47 | 63.47 → 56.52 |
| 8 | 4843.75 / 5277.53 / 5380.79 | 767.44 / 875.21 / 886.82 | 71.95 → 64.03 |
| 16 | 6912.61 / 9079.59 / 9141.58 | 860.15 / 1091.68 / 1137.81 | 99.95 → 85.38 |

The mixed HTTP runs used one run per configuration (32 searches and 192
total requests each), with zero request errors, HTTP 5xx, or logged busy
errors. Treat p99 as an observed tail, not a stable percentile estimate.
Latency measurements used the Python fallback, not Rust.

In three separate Store trials per version, adding a 2,000-section Markdown
document to 48,000 synthetic chunks took 51.37 → 46.74 ms median; replacing
it with changed text via re-extraction took 84.38 → 81.10 ms. These small
timing differences do not establish a write speedup. The checkpointed DB
grew from 18,432,000 to 18,923,520 bytes (+2.7%); 4,800 seed rows contained
width variants. Size overhead depends on how much text NFKC changes.

`PYTHONPATH=. python scripts/eval_retrieval.py --set all --fingerprints`
hashes ordered retrieval results including hit text, provenance, and scores.
All 121 cases matched before and after with both `SHOIN_ACCEL=0` and
`SHOIN_ACCEL=1`. Matching SHA-256 prefixes:

| Set | Cases | Digest prefix |
|---|---:|---|
| dev | 19 | `5203cee926363c22` |
| heldout | 44 | `5cf5d5ae3e4b88987` |
| crosslingual | 16 | `4e90e3c0f552db5c` |
| compound | 32 | `7f928730403289e9` |
| transfer | 10 | `25e56ffd10440d84` |

The four ordered-hit fingerprints in the single-client benchmark matched
as well. These measurements use synthetic data and do not measure real
document migration time or native-accelerator latency.

### Offline ask: end-to-end stage profile

```sh
for clients in 1 8; do
  PYTHONPATH=. SHOIN_ACCEL=0 python scripts/benchmark_ask.py --clients "$clients" --repeats 6
done
```

The driver serves a 50,000-chunk SQLite notebook through loopback HTTP with
no LLM or embedding backend. It indexes checked-in retrieval documents and
pads with Japanese/English inspection records. The seven queries include
English, both directions of cross-language retrieval, a Japanese compound
question, a number query, `免疫`, and the frequent FTS control `equipment`.
Each run warms up both routes then times 84 requests: 42 streamed asks with
normal conversation history and 42 saved-question JSON runs. A separate
pass times full post-answer citation checks on the citation eval examples
with sources; no generation is timed in that pass.

Server stage timings are exclusive elapsed times inside each handler
(including time waiting on SQLite or the GIL), not CPU time. FTS measures
statement execution through SQLite's first result; candidate hydration and
other small overheads are not separately attributed. Serialization includes
response writes. Total HTTP latency also includes request scheduling,
history, persistence, and waits on the saved-question generation lock.
Stage percentiles do not sum to the HTTP percentile.

The largest measured stage was the BM25 fallback. In `6d58fd6`, the Python
scorer checked every scoped row whenever the expanded query exceeded the
four-needle filter. With no embedding backend this is on the path of both
offline ask routes. The Python path now uses one flat SQL OR over escaped,
bound LIKE patterns for up to 16 needles, letting SQLite discard rows
without any match before invoking Python. The prefilter works over the
existing normalized fields; score calculation, ordering, pool cap, FTS,
and the Rust path are unchanged. Larger queries keep the old scan: applying
more substring predicates increased the tail in a wider-filter trial.

In a no-history control through `qa.ask` on the same notebook, the English
east-exit question went from 50,000 to 7 scorer calls. The FTS-only
`equipment` question called the scorer zero times in both versions; the
wide compound query still called it 50,000 times. All seven complete
answers, including their ordered hits and reports, hashed identically.

macOS arm64, Python 3.11.18 and SQLite 3.53.1; one run per configuration.
Values are **p50 / p95 in ms**, baseline → new:

| Stage or endpoint | 1 client | 8 clients |
|---|---:|---:|
| Query expansion / PRF terms | 0.37 / 1.34 → 0.36 / 1.40 | 0.45 / 1.72 → 0.42 / 1.52 |
| FTS | 5.86 / 20.85 → 5.69 / 17.75 | 15.03 / 55.27 → 15.26 / 60.38 |
| BM25 fallback | 101.16 / 156.04 → 65.28 / 149.90 | 420.43 / 1184.97 → 301.15 / 1486.37 |
| Vector (disabled) | 0 / 0 → 0 / 0 | 0 / 0 → 0 / 0 |
| Fusion / source weights | 0.08 / 0.12 → 0.08 / 0.11 | 0.41 / 6.11 → 0.48 / 6.37 |
| Rerank | 0.27 / 1.05 → 0.26 / 1.02 | 0.26 / 0.92 → 0.26 / 0.91 |
| MMR / facet selection | 0.17 / 0.25 → 0.16 / 0.25 | 0.16 / 0.23 → 0.16 / 0.23 |
| Context build / degraded excerpts | 0.26 / 0.71 → 0.25 / 0.75 | 0.47 / 2.11 → 0.48 / 2.42 |
| Degraded citation report | 2.86 / 7.18 → 2.68 / 6.92 | 2.75 / 6.02 → 2.70 / 6.18 |
| Full post-answer citation report | 0.68 / 1.27 → 0.67 / 1.15 | 0.70 / 17.80 → 0.69 / 11.12 |
| JSON / SSE serialization and writes | 0.09 / 0.23 → 0.08 / 0.19 | 0.44 / 6.77 → 0.42 / 10.21 |
| HTTP saved-question JSON | 103.88 / 182.28 → 52.72 / 174.46 | 1565.85 / 2436.35 → 1092.01 / 2026.43 |
| HTTP streamed ask | 128.26 / 170.16 → 121.13 / 162.75 | 1734.18 / 2879.86 → 1531.63 / 2169.32 |
| **HTTP combined** | **112.96 / 180.47 → 78.13 / 173.76** | **1628.31 / 2440.66 → 1286.75 / 2118.00** |

At eight clients the measured HTTP p95 improved, but the fallback p95
increased. Broad queries still scan and score scoped rows, concurrent asks
can expand against different conversation histories, and each endpoint
has only 42 samples. The driver uses synthetic background text and does
not measure model inference, embeddings, or Rust performance. Citation
checking is unchanged, so the timing variation there is not a speedup claim.

`scripts/eval_retrieval.py --set all --fingerprints` produced identical
ordered-hit and score fingerprints on all five sets (121 queries), with
both `SHOIN_ACCEL=0` and `SHOIN_ACCEL=1`. Running
`scripts/eval_citation.py --suite <suite> --fingerprints` on all nine suites
produced identical complete report fingerprints (301 answers).

### Offline ask: fallback under concurrent load

The non-native fallback used to enter Python from SQLite once per scored
row. The ≤16-needle `LIKE` filter still helps selective queries, but cannot
avoid those crossings for frequent matches. At ≥17 needles it was disabled
entirely, even when very few rows could match. The Python fallback now
reads up to 128 candidates per SQLite result, scores them outside SQLite
with the same scorer, and keeps only the best IDs (score descending, ID
ascending). For ≥17 needles it also uses a single first-character filter
when the literals can safely form a SQLite `GLOB` character class. Rows
that pass still require an exact score. Reads share a snapshot so a
concurrent update cannot change the scored rows between pages or hydration.
There is no schema change; the optional Rust path is unchanged.

The earlier 1,185 → 1,486 ms fallback p95 regression did **not** reproduce:
at eight clients the median of three run p95s was 3,649 ms before the
original change and 1,823 ms at `2b52a6f` after it. Concurrent timings
varied substantially. In a separate eight-worker control without HTTP,
replacing only the scorer with a constant callback (so the SQLite/Python
crossings remain) dropped frequent-term p95 from 2,793 to 1,847 ms and
42-needle p95 from 6,561 to 5,869 ms. Disabling only the `LIKE` filter
made a selective seven-needle query slower (58 → 6,227 ms p95); it also
made a dense eight-needle query slower (3,806 → 7,966 ms). These controls
show that scoring work and per-row dispatch matter, but do not isolate
GIL wait time or attribute the previous one-off regression to `LIKE`.

On macOS arm64, with 50,000 chunks, no LLM, embeddings, or accelerator:
three separately seeded runs per version and client count, 84 HTTP
samples per run. Each cell is the median of the three run p50s / p95s
(ms); the baseline is `2b52a6f`.

| Stage | 1 client: before → after | 8 clients: before → after |
|---|---:|---:|
| Expansion | 0.48 / 1.91 → 0.47 / 1.91 | 0.57 / 2.07 → 0.54 / 2.10 |
| FTS | 8.18 / 23.72 → 7.86 / 23.43 | 16.17 / 62.82 → 16.51 / 164.32 |
| **BM25 fallback** | **85.97 / 200.03 → 95.41 / 383.53** | **284.35 / 1823.21 → 137.33 / 655.86** |
| Vector (disabled) | 0 / 0 → 0 / 0 | 0 / 0 → 0 / 0 |
| Fusion / source weights | 0.09 / 0.12 → 0.09 / 0.12 | 0.34 / 8.21 → 0.40 / 5.86 |
| Rerank | 0.35 / 1.31 → 0.36 / 1.36 | 0.35 / 1.10 → 0.36 / 0.97 |
| MMR / facet selection | 0.22 / 0.35 → 0.23 / 0.36 | 0.21 / 0.25 → 0.22 / 0.34 |
| Context | 0.32 / 0.86 → 0.32 / 0.86 | 0.68 / 3.50 → 0.91 / 7.14 |
| Degraded citation report | 3.68 / 9.29 → 3.66 / 9.30 | 3.20 / 7.82 → 3.16 / 9.48 |
| Full post-answer citation report | 0.94 / 1.62 → 0.97 / 1.62 | 0.97 / 23.22 → 0.97 / 10.32 |
| Serialization | 0.13 / 0.27 → 0.13 / 0.26 | 0.52 / 8.29 → 0.47 / 11.23 |
| HTTP saved-question JSON | 64.53 / 234.31 → 64.09 / 288.73 | 1241.94 / 2411.86 → 611.06 / 1093.38 |
| HTTP streamed ask | 165.18 / 218.47 → 242.41 / 401.78 | 1573.50 / 2837.45 → 987.70 / 1641.32 |
| **HTTP combined** | **99.03 / 231.44 → 110.02 / 399.75** | **1495.62 / 2471.57 → 962.40 / 1485.64** |

Run `PYTHONPATH=. SHOIN_ACCEL=0 python scripts/benchmark_ask.py --clients
<1|8> --repeats 6` three times per condition. For the targeted sets use
`--query-set frequent` or `--query-set wide` with `--repeats 8`.
The wide set uses two fixture questions with 42 and 55 raw fallback
needles; retrieval expands them before dispatch.

Targeted sets, one run per condition (32 HTTP samples; p50 / p95, ms):

| Query set / stage | 1 client: before → after | 8 clients: before → after |
|---|---:|---:|
| Frequent short terms / fallback | 45.10 / 58.58 → 58.18 / 75.52 | 520.48 / 2649.75 → 114.71 / 370.86 |
| Frequent short terms / HTTP | 63.28 / 82.20 → 75.83 / 94.38 | 1113.25 / 2988.17 → 444.52 / 782.71 |
| Wide / fallback | 120.65 / 158.42 → 252.16 / 301.40 | 700.66 / 2794.22 → 325.99 / 568.32 |
| Wide / HTTP | 131.19 / 181.60 → 264.67 / 312.47 | 2723.49 / 3809.02 → 1220.47 / 1604.75 |

The initial always-batched implementation had higher single-client tail
latency in this workload. See the follow-up below for the current policy.
The bounded Python pages introduce conversion work, and the first-character
filter may still admit most rows if the needle initials are frequent.
These are synthetic, partly overlapping runs on one host, not production
latencies or a controlled measurement of scheduling overhead. No native
latency, embedding latency, ingest, or peak RSS was measured.

Ordered retrieval hits and scores matched on all five fixture sets
(121 queries) independently with and without the built Rust extension.
Complete citation reports matched on nine suites (301 answers).
`benchmark_ask.py --query-set <set> --fingerprints` also matched whole
history-free ask results (answer, hits, report) on all three sets.

#### Follow-up: keep the single-user path fast

The two wide questions reached the batched scorer and its first-character
`GLOB` filter in the initial implementation. Keeping the same 128 rows per
page but disabling only that filter reduced single-client wide fallback
p50/p95 from **240.08 / 288.77 to 111.93 / 151.25 ms**. With the filter
still off, raising the page size to 2,048 gave **111.79 / 156.48 ms**.
Thus the speculative character-class scan was the main measured cost on
these wide queries, not SQLite round trips at 128 rows. This control did
not measure the filter's selectivity on other notebooks.

The non-native path now allows at most one fallback at a time to use the
same in-SQL scorer as `main`. With no overlapping fallback, this avoids
both the wide-query `GLOB` and page serialization. If the scorer is
already in use, the next fallback does not wait: it uses bounded batch
scoring, retaining the previous optimization for concurrent work.
The scorer slot is process-local, and native dispatch remains unchanged.

Re-measured against `main` (`2b52a6f`) using the same 50k-chunk driver
and alternating which version ran first. Runs were sequential. Each cell
is the median of three run p50s / p95s (ms):

| Mixed query stage | 1 client: main → adaptive | 8 clients: main → adaptive |
|---|---:|---:|
| Expansion | 0.35 / 1.35 → 0.35 / 1.32 | 0.43 / 1.53 → 0.44 / 1.80 |
| FTS | 5.60 / 17.76 → 5.62 / 19.62 | 14.56 / 63.16 → 14.70 / 110.39 |
| **BM25 fallback** | **65.98 / 152.63 → 65.43 / 153.74** | **279.52 / 1466.79 → 123.30 / 753.81** |
| Vector (disabled) | 0 / 0 → 0 / 0 | 0 / 0 → 0 / 0 |
| Fusion / source weights | 0.08 / 0.10 → 0.08 / 0.11 | 0.40 / 6.70 → 0.42 / 7.83 |
| Rerank | 0.27 / 1.01 → 0.26 / 1.06 | 0.26 / 0.92 → 0.28 / 0.71 |
| MMR / facet selection | 0.16 / 0.25 → 0.16 / 0.25 | 0.16 / 0.23 → 0.17 / 0.24 |
| Context | 0.24 / 0.65 → 0.25 / 0.64 | 0.48 / 2.51 → 0.63 / 4.37 |
| Degraded citation report | 2.72 / 7.15 → 2.70 / 6.69 | 2.62 / 5.67 → 2.72 / 6.27 |
| Full post-answer citation report | 0.70 / 1.18 → 0.68 / 1.23 | 0.68 / 16.30 → 0.70 / 10.05 |
| Serialization | 0.08 / 0.21 → 0.09 / 0.18 | 0.38 / 6.90 → 0.47 / 8.83 |
| HTTP saved-question JSON | 48.49 / 175.25 → 47.08 / 179.01 | 1076.37 / 2023.70 → 435.16 / 947.95 |
| HTTP streamed ask | 124.04 / 170.90 → 122.65 / 165.18 | 1522.41 / 2158.71 → 836.65 / 1348.09 |
| **HTTP combined** | **77.91 / 174.19 → 75.68 / 175.99** | **1164.70 / 2111.89 → 689.92 / 1238.14** |

At one client, baseline mixed HTTP p95 ranged from 173.54 to 183.54 ms,
and fallback p95 from 152.01 to 159.39 ms. Both adaptive medians are
within baseline run-to-run variation.

Targeted sets were also run three times per version and client count
(32 HTTP samples per run):

| Targeted query stage | 1 client: main → adaptive | 8 clients: main → adaptive |
|---|---:|---:|
| Frequent short terms / fallback | 45.70 / 56.08 → 43.96 / 56.70 | 206.39 / 2405.94 → 95.17 / 680.56 |
| Frequent short terms / HTTP | 62.41 / 75.20 → 61.43 / 75.96 | 834.07 / 2910.60 → 382.06 / 957.51 |
| Wide / fallback | 118.20 / 154.57 → 118.13 / 153.56 | 478.76 / 2841.19 → 330.87 / 614.92 |
| Wide / HTTP | 128.45 / 178.12 → 128.83 / 176.15 | 1972.85 / 3821.47 → 1121.29 / 1630.22 |

The mixed HTTP p95 retains a 41% improvement at eight clients. At that
load, FTS p95 rose even though the FTS code is unchanged; stage wall times
include thread scheduling and are not independent. The first-character
filter still runs on the batched path, so concurrent costs can depend on
the corpus. The experiment does not measure native performance or RSS.

All five retrieval and nine citation fingerprints still matched
`main`. Retrieval and all three ask fingerprints also matched with the
batched path forced and the native accelerator disabled.

### Native Rust follow-up

This first measurement isolated repeated normalization. See the next
section for the replacement of row-at-a-time native scans.

Measured `14d447b` and the stored-normalization change on an Apple M4 Pro
arm64 VM (macOS 26.6.2, Python 3.11.18, SQLite 3.53.1). The benchmark
seeds 50,000 synthetic chunks per run, warms both saved-question JSON and
ask SSE endpoints, and uses no LLM or embeddings. Run each query set and
client count three times with `SHOIN_ACCEL=0` and `SHOIN_ACCEL=1`:

```sh
PYTHONPATH=. SHOIN_ACCEL=1 /usr/bin/time -l python scripts/benchmark_ask.py \
    --chunks 50000 --query-set mixed --clients 1 --repeats 4
```

Use `--clients 1` or `8` and `--query-set mixed`, `frequent`, or `wide`.
On macOS, `time -l` reports maximum resident set size in bytes for the
whole process (database seed, HTTP benchmark, and citation fixture pass),
not the server alone. Each run measures 56 HTTP requests for mixed and
16 each for frequent and wide; tail estimates for the latter are noisy.
Stage timings include scheduling delays, and stage percentiles do not
add up to the HTTP percentile.

At the time of this measurement on macOS, Cargo needed dynamic symbol
lookup for Python and the build script did not install the resulting
`.dylib`. The current script handles both details. From the repo root:

```sh
PYO3_PYTHON="$(command -v python)" rust/shoin-accel/build.sh
SHOIN_ACCEL=1 PYTHONPATH=. python -c 'from shoin import accel; assert accel.available()'
```

For wide queries the prefilter is off, so the Rust selector scans all
eligible rows. The old source was the FTS content view, which crossed
from SQLite into Python for NFKC normalization on both fields of every
row. The existing normalized pool view already supplies the same fields
from database-maintained overrides. Reusing it leaves candidate scoring,
ordering, scope and filtering unchanged; survivors still hydrate from
the raw chunks for final scoring and citations.

A single-client control measured the native candidate pool directly,
without HTTP or FTS. For the 42- and 55-needle queries, swapping only the
view removed 100,000 normalization callbacks per query and changed the
median from 54.05 / 56.79 ms to 37.75 / 41.84 ms, preserving ordered IDs.
Replacing Rust scoring with a consumer that only drained the cursor
still took 32.54 / 33.61 ms with the old view and 16.63 / 16.66 ms with
the stored view. Normalization was therefore a substantial part of
row-production cost but not the only cost: row fetching, Python-to-Rust
conversion and scoring remain, and this control does not separate those
last two costs. Queries with at most four needles already used the stored
view, so they do not benefit directly from this change.

With eight workers, reusing the stored view cut the direct pool median
from 34.42 to 23.29 s (42 needles) and from 35.84 to 27.52 s (55 needles);
both sets of ordered IDs still matched. The cursor-only control also
got faster (25.83 to 7.20 s and 29.80 to 19.77 s, respectively).
A stack sample of the original native scan showed
`needle_pool → pysqlite_cursor_iternext → sqlite3_step → func_callback`,
as well as cursor iteration waiting for the GIL. The change removes the
normalization callback; it does not eliminate row-by-row SQLite/Python
handoffs or their contention.

All five retrieval sets (121 queries), nine citation suites (301 answers),
and three history-free ask fingerprints matched across the original and
updated code, with Rust both enabled and disabled.

Results below are the median of the three run-level p50/p95 values (ms),
or the median of the three peak RSS readings (MiB). All 72 runs finished;
no HTTP benchmark assertions failed. Runs were sequential with baseline
and updated order reversed on the second run.

<details>
<summary>Mixed, 1 client</summary>

| Stage | Baseline Python | Baseline Rust | Updated Python | Updated Rust |
|---|---:|---:|---:|---:|
| citation_answer | 0.74 / 1.31 | 0.75 / 1.35 | 0.78 / 1.35 | 0.74 / 1.35 |
| citation_degraded | 3.15 / 7.58 | 3.08 / 8.63 | 3.28 / 7.78 | 3.05 / 8.24 |
| context | 0.27 / 0.78 | 0.29 / 0.69 | 0.29 / 0.78 | 0.29 / 0.72 |
| expansion | 0.42 / 1.69 | 0.45 / 1.59 | 0.45 / 1.61 | 0.41 / 1.60 |
| fallback | 73.04 / 165.11 | 49.92 / 73.45 | 73.14 / 168.92 | 39.61 / 57.78 |
| final_selection | 0.18 / 0.31 | 0.18 / 0.31 | 0.18 / 0.29 | 0.17 / 0.28 |
| fts | 6.02 / 19.59 | 6.20 / 20.40 | 6.42 / 19.87 | 6.20 / 19.99 |
| fusion | 0.09 / 0.15 | 0.08 / 0.15 | 0.09 / 0.14 | 0.08 / 0.11 |
| http_all | 83.79 / 194.92 | 68.99 / 104.49 | 86.17 / 423.61 | 56.07 / 142.46 |
| http_json | 53.17 / 197.11 | 59.00 / 101.65 | 56.44 / 299.57 | 46.53 / 291.50 |
| http_sse | 134.57 / 260.60 | 75.67 / 465.62 | 140.70 / 692.03 | 67.02 / 78.67 |
| rerank | 0.28 / 1.18 | 0.30 / 1.15 | 0.30 / 1.13 | 0.28 / 1.15 |
| Peak RSS (MiB) | 46.50 | 46.05 | 46.53 | 46.02 |
| serialization | 0.12 / 0.29 | 0.12 / 0.28 | 0.13 / 0.29 | 0.11 / 0.24 |
| vector | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 |

</details>

<details>
<summary>Mixed, 8 clients</summary>

| Stage | Baseline Python | Baseline Rust | Updated Python | Updated Rust |
|---|---:|---:|---:|---:|
| citation_answer | 0.74 / 7.39 | 0.78 / 8.61 | 0.77 / 11.85 | 0.76 / 10.50 |
| citation_degraded | 2.83 / 9.06 | 2.92 / 7.75 | 3.00 / 7.34 | 3.00 / 6.67 |
| context | 0.59 / 4.87 | 0.54 / 2.32 | 0.59 / 3.98 | 0.50 / 4.12 |
| expansion | 0.51 / 1.92 | 0.51 / 1.93 | 0.50 / 1.96 | 0.46 / 1.91 |
| fallback | 133.35 / 604.79 | 294.08 / 3557.18 | 127.04 / 539.59 | 214.21 / 2267.90 |
| final_selection | 0.18 / 0.28 | 0.18 / 0.28 | 0.19 / 0.29 | 0.18 / 0.26 |
| fts | 18.36 / 147.33 | 15.99 / 83.83 | 16.47 / 214.31 | 15.14 / 107.66 |
| fusion | 0.39 / 4.79 | 0.31 / 4.54 | 0.40 / 3.69 | 0.29 / 4.61 |
| http_all | 831.68 / 1350.72 | 1827.98 / 4794.05 | 754.97 / 1396.05 | 1420.57 / 2874.07 |
| http_json | 411.15 / 944.93 | 1737.36 / 4664.94 | 547.29 / 1182.40 | 1204.67 / 2691.49 |
| http_sse | 948.38 / 1379.19 | 2051.54 / 4852.78 | 890.12 / 1482.06 | 1640.98 / 2955.41 |
| rerank | 0.29 / 0.96 | 0.30 / 0.97 | 0.30 / 0.77 | 0.29 / 0.80 |
| Peak RSS (MiB) | 61.61 | 61.47 | 61.81 | 60.58 |
| serialization | 0.50 / 9.62 | 0.52 / 8.70 | 0.59 / 7.67 | 0.49 / 8.23 |
| vector | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 |

</details>

<details>
<summary>Frequent, 1 client</summary>

| Stage | Baseline Python | Baseline Rust | Updated Python | Updated Rust |
|---|---:|---:|---:|---:|
| citation_answer | 0.76 / 1.39 | 0.77 / 1.37 | 0.78 / 1.38 | 0.76 / 1.38 |
| citation_degraded | 2.18 / 4.32 | 2.35 / 3.88 | 2.19 / 3.97 | 1.99 / 3.69 |
| context | 0.14 / 0.22 | 0.13 / 0.21 | 0.14 / 0.23 | 0.13 / 0.24 |
| expansion | 0.18 / 0.26 | 0.20 / 0.36 | 0.18 / 0.26 | 0.18 / 0.26 |
| fallback | 48.18 / 60.75 | 46.50 / 55.81 | 48.87 / 63.10 | 46.91 / 55.86 |
| final_selection | 0.17 / 0.21 | 0.18 / 0.22 | 0.17 / 0.21 | 0.17 / 0.33 |
| fts | 11.20 / 13.09 | 11.27 / 14.28 | 10.76 / 13.75 | 11.21 / 12.74 |
| fusion | 0.09 / 0.13 | 0.07 / 0.12 | 0.09 / 0.14 | 0.08 / 0.19 |
| http_all | 68.50 / 84.52 | 67.48 / 447.20 | 71.63 / 132.56 | 67.24 / 78.57 |
| http_json | 39.75 / 59.91 | 45.16 / 62.33 | 41.32 / 64.62 | 45.82 / 63.51 |
| http_sse | 81.42 / 85.13 | 76.59 / 576.30 | 80.79 / 149.81 | 76.91 / 78.84 |
| rerank | 0.06 / 0.13 | 0.06 / 0.13 | 0.06 / 0.13 | 0.06 / 0.12 |
| Peak RSS (MiB) | 44.80 | 44.41 | 44.66 | 44.42 |
| serialization | 0.10 / 0.27 | 0.11 / 0.25 | 0.10 / 0.30 | 0.13 / 0.28 |
| vector | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 |

</details>

<details>
<summary>Frequent, 8 clients</summary>

| Stage | Baseline Python | Baseline Rust | Updated Python | Updated Rust |
|---|---:|---:|---:|---:|
| citation_answer | 0.76 / 10.10 | 0.75 / 11.68 | 0.75 / 9.79 | 0.75 / 10.89 |
| citation_degraded | 1.76 / 2.70 | 1.59 / 2.59 | 1.90 / 2.75 | 1.52 / 2.85 |
| context | 0.19 / 3.89 | 0.21 / 2.11 | 0.31 / 3.81 | 0.22 / 3.16 |
| expansion | 0.20 / 0.34 | 0.23 / 0.60 | 0.22 / 0.27 | 0.22 / 0.50 |
| fallback | 96.37 / 473.34 | 939.81 / 7361.32 | 115.91 / 855.36 | 1151.02 / 7526.23 |
| final_selection | 0.16 / 0.20 | 0.16 / 0.26 | 0.18 / 0.25 | 0.17 / 0.23 |
| fts | 30.58 / 164.26 | 32.57 / 155.42 | 60.59 / 166.43 | 39.98 / 146.39 |
| fusion | 0.19 / 21.07 | 0.33 / 16.94 | 0.32 / 21.50 | 0.34 / 11.06 |
| http_all | 609.87 / 1110.70 | 3899.38 / 7823.09 | 651.17 / 1114.94 | 4141.99 / 9046.18 |
| http_json | 303.96 / 1009.20 | 1716.61 / 7907.01 | 310.89 / 1076.14 | 1488.79 / 7948.17 |
| http_sse | 1043.18 / 1110.85 | 6946.03 / 7828.91 | 1040.24 / 1115.29 | 7448.51 / 9443.29 |
| rerank | 0.03 / 0.11 | 0.03 / 0.18 | 0.03 / 0.12 | 0.03 / 0.14 |
| Peak RSS (MiB) | 64.44 | 63.86 | 64.95 | 64.75 |
| serialization | 0.29 / 3.14 | 0.37 / 5.71 | 0.29 / 5.64 | 0.35 / 4.91 |
| vector | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 |

</details>

<details>
<summary>Wide, 1 client</summary>

| Stage | Baseline Python | Baseline Rust | Updated Python | Updated Rust |
|---|---:|---:|---:|---:|
| citation_answer | 0.70 / 1.24 | 0.67 / 1.27 | 0.68 / 1.14 | 0.69 / 1.20 |
| citation_degraded | 2.62 / 4.24 | 2.83 / 4.47 | 2.83 / 4.09 | 2.61 / 3.34 |
| context | 0.42 / 0.54 | 0.38 / 0.56 | 0.39 / 0.56 | 0.38 / 0.48 |
| expansion | 0.71 / 1.65 | 0.68 / 1.65 | 0.75 / 1.44 | 0.71 / 1.49 |
| fallback | 121.21 / 159.44 | 53.68 / 64.88 | 114.24 / 149.08 | 43.48 / 52.17 |
| final_selection | 0.16 / 0.25 | 0.16 / 0.21 | 0.16 / 0.26 | 0.16 / 0.26 |
| fts | 1.23 / 15.77 | 1.13 / 16.37 | 1.16 / 17.50 | 1.36 / 17.35 |
| fusion | 0.09 / 0.14 | 0.07 / 0.15 | 0.08 / 0.12 | 0.05 / 0.10 |
| http_all | 134.35 / 185.66 | 64.07 / 89.80 | 127.52 / 174.69 | 54.80 / 79.37 |
| http_json | 138.34 / 188.35 | 69.65 / 91.55 | 133.88 / 176.63 | 60.43 / 80.63 |
| http_sse | 134.35 / 143.65 | 64.07 / 68.80 | 127.52 / 131.18 | 54.80 / 56.87 |
| rerank | 0.67 / 1.32 | 0.65 / 1.30 | 0.68 / 1.40 | 0.70 / 0.97 |
| Peak RSS (MiB) | 45.72 | 45.09 | 45.81 | 44.95 |
| serialization | 0.10 / 0.20 | 0.09 / 0.25 | 0.09 / 0.21 | 0.08 / 0.22 |
| vector | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 |

</details>

<details>
<summary>Wide, 8 clients</summary>

| Stage | Baseline Python | Baseline Rust | Updated Python | Updated Rust |
|---|---:|---:|---:|---:|
| citation_answer | 0.68 / 6.04 | 0.71 / 8.44 | 0.69 / 8.92 | 0.68 / 8.59 |
| citation_degraded | 1.83 / 3.91 | 2.07 / 5.00 | 1.84 / 4.38 | 1.79 / 3.77 |
| context | 0.55 / 1.81 | 0.46 / 7.38 | 0.57 / 2.60 | 0.43 / 2.81 |
| expansion | 0.73 / 1.86 | 0.72 / 1.82 | 0.73 / 1.78 | 0.70 / 1.66 |
| fallback | 387.04 / 739.38 | 686.31 / 9737.59 | 374.67 / 712.25 | 529.50 / 6823.60 |
| final_selection | 0.16 / 0.18 | 0.16 / 0.23 | 0.16 / 0.23 | 0.16 / 0.22 |
| fts | 9.97 / 68.95 | 11.78 / 34.68 | 7.69 / 47.94 | 9.81 / 34.65 |
| fusion | 0.42 / 5.35 | 0.13 / 14.43 | 0.56 / 3.88 | 0.20 / 6.23 |
| http_all | 1012.22 / 1199.70 | 5700.09 / 10449.80 | 1003.32 / 1233.13 | 4027.29 / 7382.67 |
| http_json | 885.75 / 1272.60 | 5637.01 / 10582.41 | 907.47 / 1318.95 | 4013.93 / 7465.55 |
| http_sse | 1177.12 / 1201.68 | 6028.94 / 10450.06 | 1204.83 / 1242.81 | 4249.06 / 7390.29 |
| rerank | 0.32 / 1.17 | 0.36 / 1.00 | 0.35 / 1.05 | 0.40 / 1.04 |
| Peak RSS (MiB) | 59.88 | 59.89 | 59.33 | 58.94 |
| serialization | 0.43 / 5.36 | 0.24 / 5.95 | 0.32 / 4.78 | 0.28 / 4.10 |
| vector | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 |

</details>

For wide queries, Rust reduced single-client HTTP p50/p95 after the
change (64.07/89.80 → 54.80/79.37 ms). At eight clients, the same
change reduced wide HTTP p95 by 29% and mixed HTTP p95 by 40%; the
updated Rust path was still slower at eight clients than Python in
all three workloads. Frequent-term fallback did not materially improve
at one client and remained expensive with concurrent Rust scans.
Mixed single-client fallback improved, but HTTP p95 rose in this
three-run sample; the unchanged paths also show substantial HTTP tail
variation. Peak RSS tracked client count more than the normalization
change. This does not measure vector search, real LLM latency, or
non-synthetic notebooks.

### Native BM25 under concurrent asks

The original native path ran before the non-blocking SQL scorer gate,
so it also intercepted overlapping fallback requests that would otherwise
use the Python batch scorer. Rust's scan did not explicitly release the
GIL for scoring; nevertheless, it did not hold it uninterrupted for the
whole scan. Its Python SQLite cursor released and reacquired it inside
iteration. The stack sample above puts `take_gil` under
`pysqlite_cursor_iternext` and, with the old view, under the normalization
callback in `sqlite3_step`. Removing that callback reduced the cost but
did not remove the cursor's per-row handoffs. No application lock
serialized these native scans.

A control left the Rust kernel unchanged and replaced the per-row cursor
with 512-row SQLite JSON pages. For wide queries at eight clients, the
control's HTTP p95 was 586 ms, versus 880 ms using a single admitted
native scan plus overlapping Python batches, and 1,209 ms with Rust off.
These are single runs; the same batching experiment on frequent short
terms was slower than Rust off (1,483 vs 1,106 ms). The wide-query result
isolates the handoff change without changing Rust scoring or suppressing
concurrent native scans.

The production path uses that paged Rust scan only above the existing
16-needle SQL LIKE prefilter limit. With 16 or fewer needles, both
configurations use SQL when uncontended and the existing Python batches
when overlapping. Native paging and hydration share one read snapshot,
and citations still receive original text. Candidate selection also
honors the SQL scorer's NUL boundary for both indexed fields.

Reran all 72 trials from the previous protocol on the same host, using
fresh `origin/main` (`14d447b`) and the paged implementation. Each cell
is the median of three run-level p50/p95 values (ms) or peak RSS values
(MiB). No HTTP benchmark assertions failed. The five retrieval sets,
nine citation suites and three serial ask fingerprints matched both
versions and both Rust settings, as well as the previous commit.

| Set | Clients | Main Rust off | Main Rust on | Updated Rust off | Updated Rust on |
|---|---:|---:|---:|---:|---:|
| Mixed | 1 | 74.69 / 173.93 | 57.74 / 80.01 | 72.30 / 172.54 | 61.52 / 78.20 |
| Mixed | 8 | 567.16 / 926.47 | 1760.89 / 5269.23 | 641.07 / 1088.71 | 307.36 / 519.34 |
| Frequent | 1 | 62.02 / 74.66 | 60.67 / 70.28 | 62.74 / 74.29 | 61.11 / 73.37 |
| Frequent | 8 | 431.33 / 709.97 | 3965.43 / 7940.40 | 578.95 / 1061.97 | 525.30 / 1060.67 |
| Wide | 1 | 124.91 / 169.91 | 59.75 / 83.92 | 125.71 / 174.53 | 58.56 / 81.56 |
| Wide | 8 | 946.35 / 1260.21 | 5765.13 / 10555.22 | 974.62 / 1250.08 | 381.11 / 562.93 |

The table above is end-to-end HTTP. Mixed and wide p95 at eight clients
are now lower with Rust on than off. Frequent queries run the same
selector with Rust on and off and their updated p95s are almost identical
in this matrix. The main Rust-off frequent eight-client p95 ranged from
708 to 1,212 ms. A separate three-run repeat with the order alternated
among main Rust-off, updated Rust-off and updated Rust-on gave HTTP
p50/p95 of 600/1,073, 564/1,027 and 404/771 ms, respectively; the higher
updated latency relative to main Rust-off did not reproduce.
Mixed one-client median and frequent one-client p95
were a few milliseconds higher than main with Rust enabled. RSS rose
by at most about 1.5 MiB versus the equivalent main Rust configurations.
This does not test vector/LLM work, corpus variation, or high-frequency
write workloads. The 16-request targeted sets give noisy tail estimates.

Per-stage results:

<details>
<summary>Mixed, 1 client</summary>

| Stage | Main Python | Main Rust | Updated Python | Updated Rust |
|---|---:|---:|---:|---:|
| citation_answer | 0.67 / 1.15 | 0.67 / 1.13 | 0.68 / 1.19 | 0.68 / 1.12 |
| citation_degraded | 2.63 / 6.76 | 2.61 / 6.59 | 2.63 / 6.66 | 2.62 / 6.46 |
| context | 0.23 / 0.63 | 0.22 / 0.58 | 0.22 / 0.62 | 0.22 / 0.56 |
| expansion | 0.34 / 1.37 | 0.33 / 1.29 | 0.33 / 1.34 | 0.33 / 1.27 |
| fallback | 64.34 / 151.24 | 43.44 / 61.33 | 63.52 / 149.65 | 41.82 / 63.76 |
| final_selection | 0.16 / 0.25 | 0.16 / 0.25 | 0.16 / 0.25 | 0.16 / 0.25 |
| fts | 5.32 / 17.73 | 5.46 / 17.26 | 5.33 / 17.76 | 5.31 / 16.99 |
| fusion | 0.08 / 0.11 | 0.05 / 0.11 | 0.07 / 0.11 | 0.06 / 0.11 |
| http_all | 74.69 / 173.93 | 57.74 / 80.01 | 72.30 / 172.54 | 61.52 / 78.20 |
| http_json | 48.87 / 176.34 | 50.03 / 83.45 | 47.37 / 173.88 | 45.22 / 80.25 |
| http_sse | 121.50 / 164.00 | 62.92 / 75.05 | 121.86 / 163.00 | 64.98 / 75.37 |
| rerank | 0.25 / 0.98 | 0.26 / 0.97 | 0.25 / 0.95 | 0.25 / 0.94 |
| Peak RSS (MiB) | 46.58 | 46.03 | 46.58 | 47.22 |
| serialization | 0.08 / 0.18 | 0.08 / 0.16 | 0.08 / 0.18 | 0.08 / 0.15 |
| vector | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 |

</details>

<details>
<summary>Mixed, 8 clients</summary>

| Stage | Main Python | Main Rust | Updated Python | Updated Rust |
|---|---:|---:|---:|---:|
| citation_answer | 0.67 / 8.14 | 0.68 / 6.66 | 0.68 / 8.58 | 0.67 / 5.80 |
| citation_degraded | 2.49 / 5.88 | 2.52 / 5.98 | 2.63 / 6.06 | 2.55 / 5.60 |
| context | 0.51 / 2.60 | 0.47 / 2.48 | 0.56 / 3.49 | 0.47 / 3.34 |
| expansion | 0.39 / 1.69 | 0.40 / 1.55 | 0.41 / 1.77 | 0.43 / 1.60 |
| fallback | 70.19 / 478.06 | 284.24 / 4255.52 | 111.12 / 569.60 | 70.76 / 233.68 |
| final_selection | 0.16 / 0.22 | 0.16 / 0.23 | 0.16 / 0.23 | 0.16 / 0.23 |
| fts | 15.23 / 142.90 | 15.52 / 84.29 | 16.32 / 159.56 | 15.18 / 205.42 |
| fusion | 0.39 / 6.27 | 0.29 / 6.19 | 0.32 / 4.65 | 0.45 / 3.76 |
| http_all | 567.16 / 926.47 | 1760.89 / 5269.23 | 641.07 / 1088.71 | 307.36 / 519.34 |
| http_json | 478.49 / 826.93 | 1551.17 / 5004.20 | 369.30 / 834.89 | 265.43 / 431.54 |
| http_sse | 641.30 / 1046.06 | 1766.00 / 5357.39 | 771.24 / 1184.59 | 400.62 / 634.72 |
| rerank | 0.25 / 0.78 | 0.26 / 0.77 | 0.28 / 0.85 | 0.26 / 0.66 |
| Peak RSS (MiB) | 61.25 | 61.95 | 62.50 | 61.95 |
| serialization | 0.38 / 6.85 | 0.37 / 6.58 | 0.42 / 7.22 | 0.30 / 5.73 |
| vector | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 |

</details>

<details>
<summary>Frequent, 1 client</summary>

| Stage | Main Python | Main Rust | Updated Python | Updated Rust |
|---|---:|---:|---:|---:|
| citation_answer | 0.68 / 1.14 | 0.70 / 1.17 | 0.68 / 1.17 | 0.68 / 1.16 |
| citation_degraded | 1.92 / 3.72 | 1.74 / 3.32 | 1.88 / 3.09 | 1.72 / 3.99 |
| context | 0.13 / 0.16 | 0.12 / 0.16 | 0.13 / 0.17 | 0.11 / 0.17 |
| expansion | 0.14 / 0.20 | 0.14 / 0.28 | 0.15 / 0.20 | 0.15 / 0.21 |
| fallback | 44.65 / 54.98 | 42.22 / 52.51 | 44.68 / 55.03 | 43.92 / 55.25 |
| final_selection | 0.15 / 0.21 | 0.15 / 0.20 | 0.15 / 0.21 | 0.15 / 0.20 |
| fts | 9.83 / 12.04 | 9.70 / 12.94 | 9.67 / 12.95 | 9.59 / 11.76 |
| fusion | 0.07 / 0.12 | 0.06 / 0.10 | 0.07 / 0.11 | 0.07 / 0.10 |
| http_all | 62.02 / 74.66 | 60.67 / 70.28 | 62.74 / 74.29 | 61.11 / 73.37 |
| http_json | 37.22 / 52.76 | 39.21 / 56.52 | 36.66 / 54.04 | 35.89 / 53.30 |
| http_sse | 72.19 / 75.28 | 66.52 / 70.35 | 71.56 / 74.68 | 72.12 / 73.43 |
| rerank | 0.06 / 0.13 | 0.06 / 0.12 | 0.05 / 0.12 | 0.05 / 0.11 |
| Peak RSS (MiB) | 44.80 | 44.39 | 44.75 | 44.70 |
| serialization | 0.07 / 0.19 | 0.07 / 0.16 | 0.07 / 0.20 | 0.07 / 0.24 |
| vector | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 |

</details>

<details>
<summary>Frequent, 8 clients</summary>

| Stage | Main Python | Main Rust | Updated Python | Updated Rust |
|---|---:|---:|---:|---:|
| citation_answer | 0.68 / 6.57 | 0.67 / 3.80 | 0.67 / 6.53 | 0.67 / 3.13 |
| citation_degraded | 1.35 / 2.10 | 1.30 / 2.36 | 1.30 / 2.14 | 1.30 / 2.16 |
| context | 0.14 / 3.06 | 0.18 / 2.35 | 0.18 / 2.54 | 0.19 / 1.70 |
| expansion | 0.15 / 0.30 | 0.18 / 0.24 | 0.16 / 0.28 | 0.17 / 0.28 |
| fallback | 117.07 / 390.59 | 359.69 / 7382.56 | 97.78 / 798.62 | 113.84 / 774.73 |
| final_selection | 0.15 / 0.20 | 0.15 / 0.21 | 0.15 / 0.21 | 0.15 / 0.21 |
| fts | 25.06 / 137.14 | 29.84 / 149.13 | 26.55 / 154.72 | 26.47 / 151.20 |
| fusion | 0.23 / 7.53 | 0.23 / 20.00 | 0.24 / 18.75 | 0.25 / 12.23 |
| http_all | 431.33 / 709.97 | 3965.43 / 7940.40 | 578.95 / 1061.97 | 525.30 / 1060.67 |
| http_json | 386.81 / 714.55 | 1088.47 / 7944.57 | 217.02 / 1045.47 | 268.89 / 1000.27 |
| http_sse | 523.42 / 714.32 | 7071.24 / 7944.62 | 1009.81 / 1062.80 | 975.87 / 1063.75 |
| rerank | 0.02 / 0.09 | 0.03 / 0.11 | 0.02 / 0.12 | 0.03 / 0.12 |
| Peak RSS (MiB) | 61.11 | 64.91 | 65.22 | 64.61 |
| serialization | 0.22 / 7.20 | 0.28 / 3.20 | 0.27 / 7.04 | 0.48 / 3.06 |
| vector | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 |

</details>

<details>
<summary>Wide, 1 client</summary>

| Stage | Main Python | Main Rust | Updated Python | Updated Rust |
|---|---:|---:|---:|---:|
| citation_answer | 0.67 / 1.16 | 0.67 / 1.15 | 0.68 / 1.23 | 0.69 / 1.16 |
| citation_degraded | 2.50 / 3.63 | 2.48 / 3.56 | 2.49 / 3.67 | 2.53 / 4.46 |
| context | 0.39 / 0.54 | 0.36 / 0.45 | 0.39 / 0.56 | 0.37 / 0.48 |
| expansion | 0.69 / 1.42 | 0.63 / 1.33 | 0.66 / 1.51 | 0.64 / 1.50 |
| fallback | 114.33 / 147.00 | 49.39 / 62.64 | 114.78 / 152.30 | 47.93 / 59.65 |
| final_selection | 0.16 / 0.21 | 0.15 / 0.18 | 0.16 / 0.23 | 0.16 / 0.22 |
| fts | 1.14 / 15.22 | 1.12 / 16.80 | 1.14 / 15.51 | 1.11 / 15.18 |
| fusion | 0.08 / 0.12 | 0.05 / 0.10 | 0.08 / 0.11 | 0.05 / 0.10 |
| http_all | 124.91 / 169.91 | 59.75 / 83.92 | 125.71 / 174.53 | 58.56 / 81.56 |
| http_json | 132.30 / 170.24 | 67.61 / 84.81 | 131.46 / 175.35 | 63.54 / 82.39 |
| http_sse | 124.91 / 127.22 | 59.51 / 64.28 | 125.71 / 134.75 | 58.56 / 63.40 |
| rerank | 0.64 / 1.30 | 0.62 / 1.00 | 0.63 / 1.35 | 0.63 / 1.27 |
| Peak RSS (MiB) | 45.69 | 45.12 | 45.78 | 45.61 |
| serialization | 0.09 / 0.17 | 0.08 / 0.14 | 0.08 / 0.11 | 0.08 / 0.18 |
| vector | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 |

</details>

<details>
<summary>Wide, 8 clients</summary>

| Stage | Main Python | Main Rust | Updated Python | Updated Rust |
|---|---:|---:|---:|---:|
| citation_answer | 0.68 / 6.68 | 0.67 / 5.69 | 0.67 / 6.91 | 0.67 / 3.37 |
| citation_degraded | 1.82 / 3.73 | 1.79 / 3.69 | 1.80 / 3.69 | 1.81 / 3.70 |
| context | 0.45 / 1.97 | 0.37 / 4.06 | 0.48 / 2.13 | 0.41 / 4.35 |
| expansion | 0.71 / 1.75 | 0.71 / 1.76 | 0.75 / 1.72 | 0.72 / 1.75 |
| fallback | 365.69 / 713.34 | 712.00 / 9906.76 | 378.95 / 731.97 | 99.47 / 238.18 |
| final_selection | 0.16 / 0.19 | 0.15 / 0.24 | 0.16 / 0.23 | 0.15 / 0.23 |
| fts | 7.89 / 56.32 | 8.44 / 36.96 | 5.50 / 56.69 | 9.19 / 114.70 |
| fusion | 0.35 / 5.74 | 0.14 / 9.51 | 0.53 / 5.54 | 0.44 / 16.52 |
| http_all | 946.35 / 1260.21 | 5765.13 / 10555.22 | 974.62 / 1250.08 | 381.11 / 562.93 |
| http_json | 852.78 / 1410.36 | 5765.13 / 10695.23 | 866.52 / 1385.46 | 350.15 / 617.81 |
| http_sse | 1209.63 / 1261.71 | 6030.01 / 10557.31 | 1180.11 / 1256.30 | 495.72 / 564.59 |
| rerank | 0.32 / 1.10 | 0.32 / 1.28 | 0.33 / 1.00 | 0.32 / 1.05 |
| Peak RSS (MiB) | 58.94 | 58.84 | 59.34 | 60.33 |
| serialization | 0.25 / 4.49 | 0.24 / 4.54 | 0.31 / 8.47 | 0.22 / 7.27 |
| vector | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 |

</details>


### Offline hybrid ask: vector scan contention

The hybrid benchmark uses the mixed question set over 50,000 chunks and a
deterministic 384-dimensional pseudo-embedding for each chunk and question.
The fake backend never generates text or calls an endpoint. Both SSE and
saved-question JSON go through the HTTP server on loopback and generate
retrieval-backed, citation-checked degraded answers. Each run first warms all
14 query/endpoint pairs; the recorded run has 28 HTTP requests. The stage
timings are exclusive where instrumented stages nest. Vector timing includes
waiting for admission, scanning and scoring, and hydrating the selected hits.

```sh
PYO3_PYTHON="$PWD/.venv/bin/python" rust/shoin-accel/build.sh
SHOIN_ACCEL=1 PYTHONPATH=. /usr/bin/time -l .venv/bin/python \
  scripts/benchmark_ask.py --dimensions 384 --clients 8 --repeats 2
SHOIN_ACCEL=1 PYTHONPATH=. .venv/bin/python \
  scripts/benchmark_ask.py --dimensions 384 --fingerprints
SHOIN_ACCEL=1 PYTHONPATH=. .venv/bin/python \
  scripts/eval_retrieval.py --set all --dimensions 384 --fingerprints
```

Repeat with `SHOIN_ACCEL=0`, at 1 and 8 clients, and with
`--dimensions 0` for BM25-only. The RSS values include DB creation and
are the process peak, not an isolated measure of retrieval memory.

On the original hybrid route, ranking streams one SQLite row at a time.
Python scores each decoded float32 vector with its cached norm; the Rust
kernel instead scores the same BLOB after pulling it through a Python cursor
iterator. SQLite gives up the GIL for each step and needs it back to deliver
the next row. Concurrent scans compete at that boundary, even with the
native dot product. The new process-local gate admits one vector scan at a
time, for either scorer, while leaving the BM25 leg and hydration outside the
gate. Ranking and hydration still use the caller's one read snapshot. There
is no vector cache, migration, extra retained corpus copy, or change to
embeddings, cosine accumulation, or tie ordering.

In a separate eight-way vector-only control on the same-sized corpus, the
original scanner took 26.78 s median. Replacing cosine and top-k with a
drain of the same Python cursor iterator still took 28.09 s. Serializing
the unchanged native scan dropped the median to 0.22 s and returned the
same top-k scores and order. Stack samples in an exploratory HTTP run
showed `pysqlite_cursor_iternext` dropping and reacquiring the GIL around
SQLite steps. The control isolates concurrent cursor delivery as a major
cost; it does not partition GIL wait from database read time.

#### Results

Baseline: `aa4c4b2` (merged PR #523). macOS arm64, CPython 3.12.15,
SQLite 3.54.1; three serial runs per condition, alternating version order.
The table entries are the medians of the run-level p50 / p95 in ms, or
the median process peak in MiB. All 48 timed runs completed successfully.

| Workload | Clients | Metric | Main Rust off | Main Rust on | Gated Rust off | Gated Rust on |
|---|---:|---|---:|---:|---:|---:|
| Hybrid | 1 | HTTP | 413.44 / 544.32 | 136.16 / 165.16 | 411.81 / 525.05 | 137.54 / 166.59 |
| Hybrid | 1 | Vector | 304.14 / 313.16 | 50.84 / 54.32 | 296.85 / 311.81 | 51.41 / 53.29 |
| Hybrid | 1 | Peak RSS | 47.31 | 47.81 | 47.39 | 47.75 |
| Hybrid | 8 | HTTP | 6179.74 / 14615.52 | 3996.87 / 11949.29 | 3401.88 / 4425.18 | 968.79 / 1466.96 |
| Hybrid | 8 | Vector | 1259.69 / 11058.20 | 946.32 / 10837.68 | 616.54 / 1839.86 | 133.46 / 411.47 |
| Hybrid | 8 | Peak RSS | 76.48 | 77.52 | 73.77 | 73.05 |
| BM25 only | 1 | HTTP | 88.30 / 204.04 | 68.44 / 92.46 | 88.32 / 203.27 | 65.72 / 90.74 |
| BM25 only | 1 | Peak RSS | 47.00 | 47.38 | 46.97 | 47.31 |
| BM25 only | 8 | HTTP | 555.73 / 1013.23 | 351.07 / 630.57 | 561.20 / 909.28 | 372.17 / 667.38 |
| BM25 only | 8 | Peak RSS | 63.30 | 65.75 | 62.58 | 66.14 |

The eight-client hybrid HTTP p95 improved by 88% (Rust on) and 70%
(Rust off). The gated Rust path was faster than the gated Python path at
both client counts. The hybrid single-client Rust-on HTTP p95 was 1.43 ms
higher than the baseline median, inside the baseline run range of
161.75–168.75 ms. The BM25-only vector stage was 0.00 ms in every run; it
does not acquire the gate. Its eight-client Rust-on HTTP p95 was 6% higher
in this sample while Rust-off p95 was 10% lower; the lexical path is
unchanged.

<details>
<summary>Other hybrid stages (p50 / p95 in ms)</summary>

| 1 client | Main Rust off | Main Rust on | Gated Rust off | Gated Rust on |
|---|---:|---:|---:|---:|
| HTTP SSE | 450.64 / 530.75 | 139.28 / 164.73 | 450.80 / 511.62 | 141.22 / 163.18 |
| HTTP JSON | 392.82 / 555.14 | 116.85 / 166.33 | 379.91 / 528.25 | 117.60 / 167.76 |
| Query embedding | 0.00 / 0.01 | 0.00 / 0.00 | 0.00 / 0.01 | 0.00 / 0.00 |
| Expansion | 0.39 / 1.66 | 0.37 / 1.51 | 0.39 / 1.46 | 0.39 / 1.53 |
| FTS | 13.38 / 36.82 | 13.26 / 35.23 | 13.25 / 34.42 | 13.17 / 36.02 |
| BM25 fallback | 94.82 / 200.06 | 60.41 / 94.93 | 95.76 / 192.65 | 61.22 / 97.13 |
| RRF and source weights | 0.08 / 0.10 | 0.07 / 0.09 | 0.07 / 0.10 | 0.07 / 0.10 |
| Rerank | 0.46 / 0.89 | 0.46 / 0.90 | 0.47 / 0.85 | 0.46 / 0.97 |
| Final selection | 0.57 / 0.81 | 0.56 / 0.77 | 0.54 / 0.85 | 0.58 / 0.80 |
| Context | 0.30 / 0.59 | 0.27 / 0.54 | 0.28 / 0.53 | 0.34 / 0.55 |
| Degraded-answer report | 3.43 / 6.58 | 3.32 / 7.22 | 3.28 / 7.50 | 3.74 / 6.49 |
| Fixture-answer report | 0.69 / 1.17 | 0.68 / 1.17 | 0.70 / 1.25 | 0.71 / 1.21 |
| Serialization | 0.09 / 0.13 | 0.09 / 0.22 | 0.09 / 0.16 | 0.09 / 0.21 |

| 8 clients | Main Rust off | Main Rust on | Gated Rust off | Gated Rust on |
|---|---:|---:|---:|---:|
| HTTP SSE | 7043.13 / 14621.52 | 4000.54 / 11954.69 | 3684.73 / 4682.69 | 1219.92 / 1468.07 |
| HTTP JSON | 5527.80 / 14894.45 | 3894.75 / 12030.72 | 2940.66 / 4317.79 | 891.93 / 1505.22 |
| Query embedding | 0.00 / 0.05 | 0.00 / 0.05 | 0.00 / 0.05 | 0.00 / 0.05 |
| Expansion | 0.44 / 1.76 | 0.44 / 1.51 | 0.42 / 1.57 | 0.43 / 1.59 |
| FTS | 55.45 / 408.34 | 34.68 / 378.95 | 48.57 / 373.56 | 47.14 / 404.47 |
| BM25 fallback | 114.21 / 1833.02 | 88.27 / 515.07 | 103.93 / 825.57 | 93.07 / 339.61 |
| RRF and source weights | 0.29 / 9.82 | 0.18 / 10.24 | 0.30 / 0.99 | 0.15 / 0.30 |
| Rerank | 0.39 / 0.81 | 0.38 / 0.75 | 0.37 / 0.75 | 0.37 / 0.79 |
| Final selection | 0.62 / 0.86 | 0.60 / 0.85 | 0.56 / 0.76 | 0.58 / 0.86 |
| Context | 0.62 / 3.22 | 0.51 / 5.51 | 0.46 / 1.07 | 0.37 / 1.28 |
| Degraded-answer report | 3.06 / 7.91 | 3.03 / 6.73 | 3.07 / 6.82 | 3.02 / 5.88 |
| Fixture-answer report | 0.69 / 4.04 | 0.69 / 4.66 | 0.69 / 7.29 | 0.69 / 6.85 |
| Serialization | 0.39 / 8.38 | 0.37 / 6.85 | 0.29 / 7.52 | 0.25 / 6.98 |

</details>

Ranked-hit fingerprints matched across both revisions and acceleration
modes for all five retrieval sets (121 queries) in both hybrid and BM25-only
modes. The seven history-free asks on the 50,000-chunk notebook matched in
both modes, including their citation reports. The hybrid ask fingerprint
was `297450f26015385d4f9aa04ccdab348a89a6047d33cd74816771ea11e28d1088`;
the associated ordered vector and hybrid hit fingerprint was
`f2a6c65724cd158ba7204102a6da749feb2045c077cfd3fe7878aa6493fd945c`.
All nine standalone citation suites (301 answers) also matched.

The tradeoff is that vector scans in different notebooks also queue within
one process. The optimization does not reduce the number of rows examined,
speed up a single dot product, or coordinate separate processes. This
measures a synthetic workload on one host, not learned semantic embeddings,
real inference, cold disks, or concurrent writes. With repeated questions
the query-embedding stage mostly measures cache hits.

### Offline ask: avoid repeated fallback scoring work

The mixed workload below uses the seven questions from
`scripts/benchmark_ask.py`, a 50,000-chunk notebook and either no
embeddings or deterministic 384-dimensional embeddings. A separate
single-client `cProfile` pass warmed the questions and profiled three
passes of history-free, non-persisted `qa.ask` with Rust enabled. Times
below are cumulative profile milliseconds divided by 21 asks.
Rows nest and are not additive; cProfile's overhead is not included
in the HTTP timings.

| Profiled function or stage | Hybrid before → after | BM25-only before → after |
|---|---:|---:|
| Whole ask | 151.81 → 140.15 | 70.72 → 56.69 |
| BM25 including FTS and fallback | 81.20 → 67.80 | 63.81 → 49.45 |
| SQL candidate scorer (`_search_pool_score`) | 12.66 → 6.62 | 12.62 → 6.54 |
| Final fallback rescoring (`_needle_score`) | 11.97 → 1.74 | 12.09 → 1.77 |
| Vector rank (includes SQL cursor iteration) | 60.71 → 61.59 | — |
| Vector hit hydration | 0.14 → 0.15 | — |
| FTS query construction | 0.32 → 0.34 | 0.34 → 0.34 |
| Rerank | 0.99 → 1.09 | 0.73 → 0.77 |
| MMR | 1.68 → 1.79 | 0.36 → 0.36 |
| Context assembly | 0.44 → 0.48 | 0.43 → 0.48 |
| Citation report | 5.19 → 5.64 | 3.97 → 4.13 |

The native vector row generator included the cost of pulling one
million rows from SQLite in the profile. The largest shared Python
work that remained in both profiles was scoring fallback matches.
The final scorer now folds each needle once per query rather than
twice per needle per candidate. It preserves duplicate folded matches,
non-overlapping body counts, and the flat per-needle heading bonus.
The candidate scorer skips heading work when there is no heading
(including after SQLite's NUL truncation). The nonempty-heading scorer
retains the same accumulation order. There is no new cache or
admission queue. The generation lock and the vector scan lock are still
timed separately.

To run the HTTP benchmark, build the optional accelerator and execute
the local driver:

```sh
PYO3_PYTHON="$PWD/.venv/bin/python" rust/shoin-accel/build.sh
SHOIN_ACCEL=1 PYTHONPATH=. /usr/bin/time -l .venv/bin/python \
  scripts/benchmark_ask.py --dimensions 384 --chunks 50000 --clients 8 \
  --notebooks 2 --repeats 2
```

Use one notebook and `--dimensions 0` for BM25-only, or
`SHOIN_ACCEL=0` for the pure-Python path. The two-notebook trial has
two 50,000-chunk notebooks in one database; requests alternate
notebooks after each pair of endpoints. Recorded trials copied a common
seeded database, performed a warm-up, then timed 28 requests with one
notebook or 56 with two. Peak RSS includes the copy and benchmark
driver but not fixture generation. No LLM inference is measured.

HTTP latency and peak RSS below are medians of three runs per condition.
The baseline is `b91c3b7`, with the same benchmark instrumentation and
without the experimental hybrid admission queue.

| Workload | Clients | Rust | HTTP p50 / p95 before → after (ms) | Peak RSS before → after (MiB) |
|---|---:|:---:|---:|---:|
| Hybrid, one notebook | 1 | On | 137.74 / 168.45 → 135.85 / 159.72 | 50.98 → 51.17 |
| Hybrid, one notebook | 1 | Off | 411.28 / 538.75 → 398.90 / 474.18 | 50.56 → 50.45 |
| Hybrid, one notebook | 8 | On | 961.78 / 1469.77 → 1082.49 / 1627.56 | 76.42 → 78.05 |
| Hybrid, one notebook | 8 | Off | 3544.23 / 4665.73 → 3726.89 / 4377.67 | 78.75 → 79.69 |
| Hybrid, two notebooks | 8 | On | 1422.85 / 1957.75 → 1366.78 / 1971.25 | 82.91 → 82.72 |
| Hybrid, two notebooks | 8 | Off | 3920.46 / 5476.33 → 3737.40 / 5440.72 | 84.12 → 84.00 |
| BM25-only | 1 | On | 66.31 / 92.47 → 63.07 / 80.90 | 50.53 → 50.50 |
| BM25-only | 1 | Off | 89.69 / 204.25 → 73.33 / 138.90 | 50.19 → 50.12 |
| BM25-only | 8 | On | 366.63 / 607.66 → 368.13 / 609.20 | 69.28 → 68.84 |
| BM25-only | 8 | Off | 548.63 / 906.74 → 413.95 / 842.26 | 66.03 → 66.34 |

The optimization helped single-client latency; it did not improve all
eight-client results. In the one-notebook Rust-on hybrid runs, fallback
p50/p95 was 93.34/331.84 → 86.75/400.03 ms, vector rank was
55.22/259.81 → 58.52/337.77 ms, vector lock wait was
31.19/330.40 → 50.44/314.18 ms, and generation lock wait was
655.47/1101.86 → 634.55/1069.01 ms. These marginal stage percentiles
are not additive. Individual Rust-on hybrid HTTP p95s at eight clients
ranged from 1342–1528 ms before and 1505–1628 ms after. The change
does not optimize vector scans, and the benchmark does not isolate a
cause for that concurrent slowdown. The Python vector arithmetic is
unchanged: a faster `math.sumprod` probe changed 20,986 of 50,000 dot
products, with some differences surviving cosine normalization.

### Offline hybrid ask: native vector matrix cache

An eligible vector query builds a contiguous float32 matrix for its notebook
and embedding dimension on first use. The Rust kernel scores it directly,
avoiding a fresh SQLite scan on each request. Ranking still uses the existing
vector lock, and the top hits are hydrated from the same SQLite snapshot.
The cache requires an enabled native extension with the matrix kernel.
`SHOIN_ACCEL=0` or a missing kernel leaves the original streaming scan in
place and allocates no matrices. Queries without a notebook, queries with
exclusions, and matrices that cannot fit also use the streaming scan.

The process-wide LRU defaults to **192 MiB**. Set `SHOIN_VECTOR_MATRIX_MIB`
before startup to change the budget, or set it to `0` to disable the cache.
With 50,000 384-dimensional vectors, a matrix takes **74.4 MiB per notebook**,
including chunk IDs, source IDs, and stored norms. Source and chunk writes
invalidate the affected notebook(s), even from another connection or process.
An embedding-model change still invalidates the whole database; the ingest
path's re-stamp of the same model and ordinary message and note writes do not.
A pinned reader can still use its old revision. Old and new entries can
coexist within the same LRU budget until evicted.
Version-20 readers opening the upgraded database fall back to streaming.

The native prototype was benchmarked against `bf1a360` with 50,000 chunks per
notebook, deterministic offline 384-dimensional embeddings, and no LLM
inference. Each row is the median of three warmed runs, with 28 HTTP requests
for one notebook or 56 for two. The final availability gate leaves this native
scoring path enabled and removes the prototype's Rust-off matrix path.

| Notebooks | Clients | Hybrid HTTP p50 / p95 before → after (ms) | Vector rank p50 / p95 before → after (ms) | Peak RSS before → after (MiB) |
|---:|---:|---:|---:|---:|
| 1 | 1 | 143 / 169 → 103 / 130 | 54 / 57 → 15 / 18 | 51.1 → 126.8 |
| 1 | 8 | 1,015 / 1,479 → 569 / 909 | 56 / 279 → 16 / 23 | 77.1 → 155.1 |
| 2 | 1 | 190 / 231 → 136 / 176 | 71 / 75 → 15 / 18 | 51.5 → 201.5 |
| 2 | 8 | 1,396 / 1,873 → 822 / 1,339 | 90 / 290 → 16 / 19 | 81.2 → 230.5 |

At eight clients, native HTTP p95 fell **39%** with one notebook and **29%**
with two. Peak RSS increased by **76–78 MiB** for one notebook and **149–150
MiB** for two. The runs warmed the cache before timing; they do not measure
first-query latency, write-heavy workloads, or real model inference.

The initial one-notebook, eight-client Rust-on BM25-only control measured
667 → 758 ms HTTP p95. Five subsequent alternating baseline/final runs
(28 requests each) measured **412/651 → 371/652 ms** HTTP p50/p95 and
**70.5 → 70.4 MiB** peak RSS. Individual p95s ranged from 606–681 ms on
baseline and 591–673 ms on the final branch. The earlier increase did not
reproduce; BM25-only does not build or score a matrix.

Ordered retrieval and score fingerprints, history-free ask results, and
complete citation reports matched baseline with Rust on and off, with and
without embeddings. The Rust-off checks used the original streaming path.

#### Concurrent writes and cold rebuilds

Compared with the database-wide revision at `55d439b`, the notebook revision
eliminated every rebuild triggered solely by a different notebook's writes.
With two warm 50,000-vector notebooks, the first vector query after updating
one embedding from a second connection took **96 → 16 ms** when the update
was in the other notebook (matrix lookup/build **81 → <1 ms**; peak RSS
**196 → 196 MiB**). Updating the queried notebook still took **97 → 98 ms**
(matrix build **81 → 83 ms**; peak RSS **196 → 196 MiB**). With only one
notebook cached, a same-notebook rebuild raised peak RSS from about **121 to
196 MiB** in both versions: the old and new matrices fit in the 192 MiB
matrix budget. With two notebooks already cached, the budget instead evicts
an entry before allocation.

The mixed-write runs used the large-source soak's local HTTP client and
Markdown generator. One writer performed four 500-chunk replacements or
source deletions, or added 16 notes, while 1 or 8 clients asked questions in
one notebook. Source replacement includes offline re-embedding. Both
50,000-chunk notebooks were warmed up; replacement rather than addition
keeps the ingest workload within the notebook chunk limit. The reader used
both SSE and saved-question requests, with 384-dimensional offline embeddings
and no LLM. Each cell is the median of three fresh process runs. Latencies
cover all 16 or 24 asks in each burst, not only those overlapping a write;
typically 1–3 single-client or 8–11 eight-client requests overlapped writes.

| Write | Notebook | Clients | Ask p50/p95 before → after (ms) | Rebuilds before → after | Peak RSS before → after (MiB) |
|---|---|---:|---:|---:|---:|
| Replace | Same | 1 | 160/277 → 161/280 | 2 → 2 | 209 → 208 |
| Replace | Other | 1 | 164/283 → 158/227 | 2 → 0 | 209 → 209 |
| Add note | Same | 1 | 152/173 → 160/179 | 0 → 0 | 202 → 202 |
| Add note | Other | 1 | 154/171 → 157/181 | 0 → 0 | 202 → 201 |
| Delete source | Same | 1 | 146/182 → 155/188 | 1 → 1 | 216 → 216 |
| Delete source | Other | 1 | 150/184 → 158/193 | 1 → 0 | 218 → 218 |
| Replace | Same | 8 | 1,044/1,870 → 985/1,945 | 2 → 2 | 305 → 234 |
| Replace | Other | 8 | 1,092/1,761 → 1,105/1,616 | 2 → 0 | 233 → 232 |
| Add note | Same | 8 | 915/1,406 → 990/1,256 | 0 → 0 | 229 → 229 |
| Add note | Other | 8 | 949/1,510 → 976/1,256 | 0 → 0 | 229 → 228 |
| Delete source | Same | 8 | 988/1,338 → 906/1,455 | 1 → 1 | 244 → 246 |
| Delete source | Other | 8 | 990/1,705 → 910/1,288 | 1 → 0 | 246 → 246 |

At eight clients, other-notebook replacements previously spent a median
**216 ms** per burst rebuilding the queried notebook, and deletions spent
**152 ms**; both now spend zero. The small bursts do not establish an
across-the-board latency or RSS gain: same-notebook replacement and deletion
still rebuilt, their eight-client ask p95 rose, and writer replacement p95
also rose (same notebook **432 → 563 ms**, other notebook **445 → 571 ms**).
The note runs changed no cache revisions on either build.
In three alternating eight-client read-only controls (28 asks each),
Rust-on BM25-only HTTP p50/p95 was **404/686 → 463/669 ms**, while
Rust-off hybrid was **3,702/4,855 → 3,585/4,689 ms**. Neither uses the
matrix; the control does not establish equal wall-clock latency.

#### Reducing same-notebook matrix rebuild time

On `cb0eeb1`, cProfile over 21 single-client Rust-off hybrid asks (50,000
chunks, 384 dimensions) measured **478 ms/ask**, of which vector ranking used
**360 ms**, BM25 (including fallback) **106 ms**, citation reporting **6 ms**
and vector hydration **0.15 ms**. The sums, dominated by Python's dot products,
used **262 ms/ask** of exclusive time. The previous 50,000-vector microbenchmark
found no faster exact layout (array **254 ms**, memoryview **281 ms**, list
**327 ms**, struct **357 ms**); `math.sumprod` took **145 ms** but changed
**20,986** dot products. The Rust-off scoring and memory path are unchanged.

For the native cache, a fresh build previously counted matching embedding BLOBs
before scanning chunk rows across the database. The build now gets an upper
bound and chunk-ID range from the covering source/chunk indexes, then fetches
that range in chunk-ID order so tied results keep their original order. If the
upper bound exceeds the matrix budget it still counts valid BLOBs exactly
before allocating; otherwise it can reserve more than it ultimately keeps
when a notebook contains missing or mismatched embeddings and evict entries
earlier. The resulting buffer is trimmed to the actual vectors. The budget,
cache-hit path, and snapshot rules are unchanged.

| Cached notebooks | First vector query after write p50/p95 before → after (ms) | Median rebuild (ms) | Peak RSS before → after (MiB) |
|---:|---:|---:|---:|
| 1 | 82 / 85 → 66 / 68 | 65 → 50 | 198 → 198 |
| 2 | 99 / 101 → 63 / 64 | 83 → 49 | 198 → 198 |

Medians of three alternating runs, 20 first queries per run. Each query
followed a committed same-notebook embedding write from a second connection,
using the same embedding bytes to isolate the forced rebuild. Both notebooks
were warmed before each two-notebook run. These timings exclude the write,
BM25, and HTTP; they are not improvements to Rust-off hybrid p95 or to warm
asks. Widely interleaved notebook chunk IDs can still require scanning a
large row-ID range.

Eight-client read-only HTTP controls (one notebook, p50/p95 in ms):

| Mode | Before → after | Peak RSS before → after (MiB) |
|---|---:|---:|
| Hybrid, Rust on | 591 / 951 → 616 / 969 | 156.2 → 154.9 |
| Hybrid, Rust off | 4,051 / 4,663 → 3,735 / 4,849 | 79.3 → 79.9 |
| BM25-only, Rust on | 395 / 625 → 404 / 624 | 71.3 → 71.4 |

The hybrid controls are medians of three pairs of 28 asks; the Rust-off path
cannot enter the matrix builder. The BM25-only numbers are medians of four
112-ask pairs with alternating run order and the matrix builder set to
fail if reached. An earlier five-pair 28-ask BM25-only control measured
406/641 → 398/687 ms; its p95 increase did not reproduce in the longer runs.

## Method

- **Paths measured**: startup (`import shoin.cli`), ingest
  (`pipeline.index_source`, embeddings off), chunking (inside ingest),
  search (`search.bm25_search`, `bm25_prf_search`, `vector_search`,
  `retrieve` in BM25-only and hybrid modes), citation verification
  (`citation.make_report`).
- **Corpus**: synthetic Japanese paragraphs (~400 chars per chunk,
  headings, topic vocabulary, numeric and era-name expressions),
  ingested through the real pipeline at the default 512-token chunk
  size. Embeddings are deterministic pseudo-vectors (768-dim) written
  through `store.set_embedding`, so vector timings measure the scan
  itself, not an embedder.
- **Scales**: 510 / 5,101 / 20,405 / 48,974 chunks in one notebook
  (the product cap is 50,000 chunks per notebook).
- **Protocol**: 1 warmup + 5 repetitions per query, median reported.
  "Before" is `main` at v0.2.746; "after" is v0.2.747.
- **Environment**: shared VM, 1.5 vCPU cap, 6 GB RAM, Python 3.12.3,
  SQLite 3.45.1. Other tenants compete for the same CPUs, so repeated
  runs of unchanged code vary by tens of percent.

## Findings (before the fix)

| Path | 510 chunks | 5,101 | 20,405 | 48,974 |
|---|---|---|---|---|
| ingest (total) | 0.81 s | 3.75 s | 25.6 s | 37.4 s |
| bm25, era/numeric query 「令和6年の予算」 | **990 ms** | **5,267 ms** | **12,062 ms** | **22,604 ms** |
| bm25, 2-char query 「経済」 (LIKE path) | 11 ms | 200 ms | 635 ms | ~750 ms |
| bm25, FTS-covered long query | 3–7 ms | 13–33 ms | 23–95 ms | 77–214 ms |
| vector_search (any query) | ~40 ms | ~450 ms | ~900 ms | ~2,000 ms |
| citation report (8 sources) | — | 24.5 ms | — | — |
| startup `import shoin.cli` | 0.2–0.5 s (all scales; store-independent) | | | |

One path dominated everything else by an order of magnitude:
**numeric / era-name queries in the BM25 LIKE fallback**.

Root cause, decomposed at 510 chunks (query 「令和6年の予算」): the era
bridge expands the query to ~75 substring needles (the era year plus
its digit-script variants). The fallback SQL evaluated the density
score in `ORDER BY`, recomputing `LOWER(c.text)` and
`LENGTH(LOWER(c.text))` for every (row × needle) pair:

| Component | Time |
|---|---|
| FTS query alone | 8 ms |
| LIKE `WHERE` only | 30 ms |
| LIKE + `ORDER BY` score expression | 884 ms |
| Python-side `_needle_score` over the same rows | 84 ms |

## Fix (v0.2.747)

`shoin/search.py`, `bm25_search` only; the score expression, weights,
2,000-row cap, and tie-break are unchanged:

1. The candidate scan is wrapped in a `WITH m AS MATERIALIZED (...)`
   CTE that computes `LOWER(text)` / `LOWER(context)` and their
   lengths **once per row**.
2. Each needle's occurrence-count term is guarded by
   `instr(lt, needle) > 0`, skipping the `REPLACE`-based count when
   the needle is absent (the count is definitionally 0 there).

**Equivalence**: pre-change and post-change code return identical
(chunk_id, score) lists for 22 queries × k ∈ {8, 24} on the 510- and
5,101-chunk stores, and for the numeric query on the 48,974-chunk
store. A regression test pins the cap's observable contract (past
2,000 candidates, the densest rows still win).

## Results (medians, ms)

bm25_search, 「令和6年の予算」:

| Chunks | Before | After | Speedup |
|---|---|---|---|
| 510 | 990 | 117 | 8.5× |
| 5,101 | 5,267 | 1,049 | 5.0× |
| 20,405 | 12,062 | 3,858 | 3.1× |
| 48,974 | 22,604* | 9,160 | 2.5× |

\* single-call measurement in a shared process (the full before-grid
at this scale was aborted for cost); after is the grid median.

`retrieve()` (hybrid) on the same query: 838 → 147 ms (510),
5,806 → 1,299 ms (5,101), 12,928 → 4,697 ms (20,405),
11,030 ms after at 48,974 (no before-grid value).

Other queries did not regress: 「経済」 bm25 200 → 98 ms (5,101),
635 → 358 ms (20,405); FTS-covered queries unchanged within noise.

## Measured and deliberately not changed

- **vector_search linear scan** (~40–100 µs/chunk): a two-phase
  prototype that defers text fetches to the top-k gained only ~3% in
  A/B — the dot product itself dominates. Beating it needs an index
  or a storage-format change, not a local tweak.
- **Ingest** (~1 ms/chunk at small scales): tokenization + FTS
  insert; not on any interactive critical path.
- **Startup** (~0.2–0.5 s on this VM): import-graph bound, flat
  across store sizes.
- **Citation verification** (~25 ms for 8 sources): negligible next
  to retrieval.

## Residual known cost

At the 50,000-chunk notebook cap, the needle-rich LIKE path still
takes ~9 s on this throttled VM (expect several× faster on a desktop
CPU). The residue is inherent to substring occurrence counting over
~41k candidate rows × ~75 needles. Removing it needs an n-gram
index — a storage-format change, deliberately not bundled into this
fix and left for a separate decision.

## Follow-up (v0.2.750): optional Rust kernels

The two residues named above — the vector scan's dot product and the
needle-rich LIKE path's substring counting — are arithmetic, and a
Python-level restructure could not move them (the v0.2.747 two-phase
vector prototype gained ~3%). v0.2.750 moves exactly that arithmetic
into an optional Rust extension (`rust/shoin-accel/`, PyO3); semantics
stay in Python, the module is never required, and any absence, opt-out
(`SHOIN_ACCEL=0`), or native failure falls back to the pure-Python path
with identical results.

Method: same harness and corpus as above; "before" is v0.2.749 code and
"after" the accelerated path, measured back-to-back in one session on
the same throttled VM (absolute values inflate vs the v0.2.747 table;
ratios are the signal). Equivalence was verified before timing:
identical (chunk_id, score) lists for 6 queries × k ∈ {8, 24} across
bm25 / vector / hybrid at 510 / 5,101 / 48,974 chunks for original code,
new pure-Python code, and the accelerated path; chunking byte-identical
over the full corpus (74,990 chunks, SHA-256 compared).

Results at 48,974 chunks (medians, ms):

| Path | Before | After | Speedup |
|---|---|---|---|
| vector_search (any query) | 2,954–7,766 | 956–1,000 | 3.0–8.0× |
| bm25 「令和6年の予算」 (71 needles) | 15,686 | 1,932 | 8.1× |
| retrieve hybrid, same query | 18,893 | 2,918 | 6.5× |
| bm25 「経済」 (LIKE path) | 15,835 | 1,395 | 11.4× |
| bm25 「免疫」 (LIKE path) | 1,700 | 1,378 | 1.2× |
| bm25, FTS-covered queries | 95–340 | 99–472 | ~1.0× (unchanged) |
| chunk splitting (19.7M chars) | 4.80 s | 2.00 s | 2.4× |
| ingest end-to-end | — | — | insert-bound, unchanged within noise |

Kernel design notes:

- The vector kernel consumes a narrowed (id, blob, norm) projection and
  hydrates only the top-k; scores are bit-identical because the f64
  accumulation replicates CPython 3.12 `sum()`'s Neumaier compensation
  operation-for-operation.
- The LIKE pool kernel is a single Aho-Corasick pass per row. A naive
  per-needle substring scan measured 24.4 s on the 71-needle query —
  *slower* than the SQL it replaces (~11 s of scan time), because the
  SQL's instr/LIKE guard is a real existence filter; the AC pass takes
  0.72 s on the same input. Final per-chunk scoring (`_needle_score`,
  with its Unicode casefold semantics) deliberately stays in Python.
- Residual at this scale: the accelerated bm25 paths are now bounded
  by row fetch + `_needle_score` + the FTS leg (~1.4–1.9 s), not by
  candidate selection or vector arithmetic.
