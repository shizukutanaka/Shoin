# Shoin (書院)

**Language**: [日本語](README.md) | English

Your own private study, kept on your machine. A NotebookLM alternative that shelves your documents and answers with citations — and never sends any data outside.

## Features

- **Notebooks**: Bundle PDF / Word (.docx) / PowerPoint (.pptx) / Excel (.xlsx) / EPUB / Markdown / TXT / CSV / HTML / WebVTT / URL sources and get answers grounded strictly in that set
- **Cited answers + mechanical citation verification**: Click a `[S1]` / `[S2]` in an answer to jump to the original passage — the cited chunk itself is highlighted, with its section name and detection path (full-text / semantic). The checks cover (1) source numbers that don't exist, (2) a "grounding confirmed" mark from lexical support, (3) wrong-number detection via a strong match to a *different* source (with the likely correct source suggested), and (4) uncited assertions (a sentence that matches a source is distinguished as a missing citation, again with the likely source). Numbers (magnitude shorthand / kanji numerals / spelled-out English / 歩合 / rate notation / era-name years), units, negation flips, tampered verbatim quotes, self-contradictions inside an answer, and repetition degeneration are also machine-checked. Knowing the limits of lexical signals (a synonym paraphrase cannot be judged), the checks only speak up when they are confident, so a correct answer is never falsely accused. No LLM required, zero dependencies
- **Studio outputs**: Generate briefings / study guides / FAQs / timelines / mind maps from your sources. Each output can be saved as a note in one click
- **Notes**: Free-form memos per notebook. Studio outputs can also be turned into notes
- **Export**: A whole notebook as Markdown (notes, Studio outputs, and chat history included); bibliographies as BibTeX / RIS
- **Fully local**: Documents, questions, and generated content are never sent to an external service. Works offline
- **Lightweight**: Designed for small local LLMs (Qwen3-4B class, ≤8B) on machines with around 8 GB of RAM. No Docker, single process

## Installation

```bash
# From source (currently the only method; verified to work)
git clone https://github.com/shizukutanaka/Shoin.git && cd Shoin
pip install .

shoin serve              # then open http://localhost:7440 in your browser
```

Without `pip install`, you can also run it straight from the source tree as `python -m shoin serve` (since v0.2.459 both delegate to the same entry point).

```bash
# Single-file .pyz (no install; only Python 3.11+ required)
# A prebuilt shoin.pyz is attached to GitHub Releases (v0.2.746)
# To build it from source:
python3 scripts/build_pyz.py        # produces dist/shoin.pyz
python3 dist/shoin.pyz serve        # the full feature set in one file
```

> **Not on PyPI yet.** `pip install shoin` does not work yet (publishing
> requires the maintainer's credentials). When installing directly from the
> repository, **name the ref explicitly** — the default branch may point at
> an older version:
>
> ```bash
> pip install "git+https://github.com/shizukutanaka/Shoin.git@main"
> ```

Prerequisite: an OpenAI-compatible local endpoint — [Ollama](https://ollama.com), llama.cpp, or LM Studio.

```bash
ollama pull qwen3:4b              # for generation (recommended)
ollama pull nomic-embed-text      # for embeddings (optional; BM25 search works without it)
```

If you are not sure whether a local LLM is ready, the first-time setup wizard will guide you:

```bash
shoin setup                       # detect an LLM → save the config → try a cited answer on a sample document
```

The wizard probes, in order, your current configuration, Ollama, LM Studio, and llama.cpp for a local endpoint, and saves the one that responds to `~/.config/shoin/config.json`. If none is found, it prints the reason and platform-specific install steps and exits (it never starts a download or installation on its own). Once connected, it prepares a notebook called "Shoin sample" containing only a sample document, so you can experience a cited answer on the spot. `--url` specifies any OpenAI-compatible endpoint, `--no-save` skips saving, and `--skip-demo` skips the trial. If you start `shoin serve` with no configuration file, a one-line pointer to the wizard is printed before startup as well.

## Usage

```bash
shoin setup                           # First-time setup (detect LLM → save config → sample trial)
shoin serve                           # Start the Web UI
shoin notebook new "Research notes"   # The CLI can do everything too
shoin notebook duplicate 1            # Duplicate a notebook (sources/chunks/notes all copied)
shoin notebook merge 1 2              # Merge nb2 into nb1 (nb2 is archived to trash)
shoin notebook settings 1 top_k=4 source_text_tokens=512  # Per-notebook retrieval overrides (unset = global default)
shoin add 1 ./paper.pdf https://example.com/article
shoin add 1 ~/papers/                 # add a whole folder (re-run: adds new files, refreshes changed ones)
shoin source missing 1 ~/papers/      # review source IDs and paths for missing originals
shoin ask 1 "What is this paper's main contribution?"
shoin studio 1 study_guide
shoin health                          # Check configuration and LLM reachability (headless diagnostics)
shoin eval 1 cases.json               # Measure retrieval quality on your own documents (recall/MRR)
# Also: search / questions / messages / note / source (rename/refresh/refresh-all/weight/meta/delete) / chunk edit / reindex
#       stats (usage metrics; the same counters are served at GET /api/metrics) / trash (list|restore|purge|empty — undo for deleted notebooks) / backup
#       vacuum (explicitly merge the FTS index and return deleted space to the OS — physically shrinks the DB) / check (DB diagnostics — physical integrity + missing embeddings, rc=1 when corrupt)
#       export --format tree → shoin import moves a notebook to another machine/DB (shoin-nb-tree-v1)
```

The Web UI has three panes: left = sources, center = chat, right = Studio and notes.
Studio mind maps display a diagram when the generated list has a valid hierarchy. The original text and clickable citations stay below the diagram.

To read a saved note, find its ID with `shoin note list 1`, then use
`shoin note show 3` to display the title and body. To edit it, provide the new
title and body, for example: `shoin note edit 3 "Night contacts" "Use the security desk."`.
The note keeps its ID and creation time. Future Markdown exports include the revised note.

`shoin source list 1` shows source IDs, formats, titles, and recorded absolute
paths for local files in the selected notebook. It reads the index even if an
original file has moved or is missing, and does not fetch URLs.

`source missing` checks original paths under the selected folder without changing the index.
If you moved an original file, run `shoin source relink <source_id> <new_path>`.
Shoin checks that the file is byte-identical and in the same format, then updates
only the path. Existing citations, index edits, and revision history are preserved,
and future `source refresh` commands read the new path.
If you moved a whole folder, use
`shoin source relink-all <notebook_id> <old_directory> <new_directory>`.
Shoin matches files by their paths relative to the old folder, so keep the same
subfolder structure. Missing or changed files are left untouched while matching
files are relinked. If any file fails, the command exits with status 1.
Check that any external drive is connected before moving an unwanted source to trash with
`shoin source delete <source_id>`. To undo, find its trash ID with `shoin trash list` and run
`shoin trash restore <trash_id>`.

Run `shoin watch 1 ~/my-vault` to import new and edited files from a local
folder such as an Obsidian vault. It checks about every two seconds; press
Ctrl-C to stop or pass `--once` for a single scan. It uses the usual import
formats and limits, and skips hidden entries such as `.obsidian` and `.trash`
as well as symlinks. Deleted or renamed files stay indexed at their old paths,
which `source missing` can list. A rename is considered a new path, but the
usual deduplication rule skips it if its content is already in the notebook.

### Source revisions and changes

Re-importing the same local path with `shoin add` or `shoin watch` updates
the source and keeps its previous text. In the Web UI, open a source and use
**Choose revised file** to replace it with a file of the same format. Open
**Versions and changes** to read a saved revision or see which passages were
added or removed in the current version.

`shoin source diff <source_id>` compares the previous version to the
current one; add `--from-rev <revision>` to compare a specific saved version.

After upgrading Shoin, use `shoin source refresh <source_id> --reextract` to
run the current extractor even if the original bytes have not changed. The
source ID stays the same. If the extracted passages differ, they replace the
current text, including manual index edits, and the previous version is saved.

To re-extract local files across a notebook, run
`shoin source refresh-all <notebook_id> --reextract`. It skips URL sources
and missing originals, and replaces manual index edits just like single-source
re-extraction.

New answers search only current text. Their citations open the version used
to answer. Text lost before this feature cannot be recovered. For citations
without a version number, use the saved excerpt and browse the source's history.

Restoring a source or notebook from Trash also restores its saved revisions.
Items already in Trash before this change do not regain lost revisions.

To move a notebook with its source history and revision-linked citations, use
`shoin export <notebook_id> --format tree` and load the JSON with `shoin import <file>`.
Older JSON exports that did not include the history cannot recover it.
Duplicating a notebook also keeps its source history and links to cited revisions.
Merging notebooks preserves these links and their revision history in the
destination. Sources with revision history stay separate even if their current
text matches.

### Save recurring questions

Type a question in the chat box and choose **Save question**. Under **Saved
questions**, choose **Run again** to get a fresh answer from the notebook's
current sources. Shoin reports changes to answer wording and to the cited
excerpts or sections separately. A paraphrase counts as a wording change.
Retrieval-only or truncated answers do not replace the comparison baseline.
Exporting and importing a notebook as a JSON tree also carries over its saved
questions and their comparison baselines.
Merging notebooks carries them over too. If both notebooks have the same
question, the destination keeps its own baseline.
Duplicating a notebook copies its saved questions and baselines, which then
update independently of the original.

```sh
shoin saved-questions add 1 "What is the travel allowance?"
shoin saved-questions list 1
shoin saved-questions run 1 3    # 3 is the saved question ID
shoin saved-questions run-all 1 # every saved question in notebook 1
```

`run-all` shows each answer, its citations, and changes since the previous
run in question ID order. If the LLM is unavailable, it still shows retrieved
passages without updating the comparison baselines.

### Encrypt the index (CLI)

Install the optional extra with `pip install 'shoin[encrypt]'`.

```sh
shoin --db ./plain.db encrypt ./index.shoin    # consistent snapshot of an existing DB
shoin encrypt ./new.shoin --empty              # start with an empty encrypted DB
shoin --db ./index.shoin notebook list         # enter the passphrase in the terminal
shoin --db ./index.shoin backup ./copy.shoin   # encrypted backup, same passphrase
```

Shoin authenticates and encrypts the entire database with AES-256-GCM. It
derives the key from the passphrase and a stored random salt using scrypt.
Decrypted SQLite pages and temporary storage stay in memory; Shoin creates
no plaintext DB, WAL, or SHM for the encrypted index. This mode is for
single-run CLI commands (128 MiB limit; `watch --once` works, but the Web UI
and continuous watch do not). Changes are encrypted and saved when a
command returns normally. An interruption before then loses that command's
changes. After a forced exit, remove a leftover `.lock` directory only after
checking that no Shoin process is using the index.

Migration leaves the original plaintext database, its sidecars, and existing
backups in place. Original documents, CLI output (including redirected
exports), generated WAV files, OS swap, and crash dumps are not protected.
Neither are data in use against an attacker who can read process memory,
or weak passphrases against offline guessing.

### Import CSV files

Shoin replaces line breaks inside quoted fields with spaces so that each
comma-separated record is indexed as one line instead of breaking at cell line breaks.
If the CSV cannot be parsed, it is imported as plain text. To update an
existing index, run `shoin source refresh <source_id> --reextract`.

### Import Word documents

Use the Web UI file picker or `shoin add 1 ./report.docx` to search and cite body text, headings, table cells, footnotes, endnotes, and text from headers and footers referenced by document sections offline. Ruby keeps the base text without pronunciation annotations. Images, legacy `.doc` files, and password-protected files are not supported.

Tracked table-row deletions are excluded; inserted rows are included.
For rows without nested tables, cells from the same row are indexed together,
for example `Meeting point | Central plaza`. To update an existing index, run
`shoin source refresh <source_id> --reextract`.

Word, Markdown, and local HTML are indexed separately at heading changes so
each citation excerpt shows the heading it belongs to. Re-extract existing
sources to update their indexes.

Local HTML tables keep non-empty cells from the same row together, for example
`Equipment failure | Security desk, ext. 317`. Rows containing nested tables,
headings, or preformatted text are not joined. For an already indexed HTML file,
run `shoin source refresh <source_id> --reextract`.

The same offline import handles PPTX slide text and speaker notes, XLSX sheet names and cell values, and EPUB chapter text. XLSX formulas are never evaluated; only saved results are indexed. EPUB follows reading order and keeps ruby base text without pronunciation annotations. Images and DRM- or password-protected documents are not supported.

XLSX import joins cells from the same row with ` | ` and retains their addresses, as in `A1: Backup power supply | C1: 9`. Citations identify the worksheet, for example `Sheet: Inventory`. To update an existing index, run `shoin source refresh <source_id> --reextract`.

PPTX slide tables are extracted row by row, with cells separated by ` | `.
PPTX citations, including speaker notes, show slide numbers in presentation order.
For an already indexed presentation, run `shoin source refresh <source_id> --reextract`.

XLSX cells using common date-only formats are indexed as calendar dates, such as `2026年6月20日`, and can be searched in that form. Existing indexes are not updated automatically; importing a changed workbook applies the conversion to the new version.

EPUBs with only obfuscated embedded fonts can be imported without reading the fonts. DRM-protected text remains unsupported.
EPUB citations show the position in the book's reading order (spine), such as `Section 2`. This is not a printed chapter or page number. For an already indexed EPUB, run `shoin source refresh <source_id> --reextract`.

### Import scans and images (optional)

Shoin indexes local PDF text page by page and shows the original page number in citations, such as `Page 2`. Existing indexes and answers do not gain page numbers automatically.

With local Tesseract and its Japanese and English traineddata (`jpn`, `eng`), Shoin can OCR PNG/JPEG images and PDF pages without a text layer. Put Tesseract on PATH or set `SHOIN_TESSERACT` to its executable path. PDFs also need Poppler's `pdftoppm` on PATH. For example, on macOS, set up the tools with `brew install tesseract tesseract-lang poppler`. Shoin does not download tools or language data.

Use the file picker or `shoin add 1 ./scan.pdf`. Existing PDF text is not run through OCR. OCR is limited to 20 pages and 60 seconds per file; cited OCR excerpts carry the original page number, such as `Page 2 (OCR)`. Check recognized text and numbers against the original. Shoin warns when pages were skipped.

### Import YouTube captions

Add a WebVTT (`.vtt`) export from YouTube Studio or another caption editor using the
Web UI file picker or `shoin add 1 ./captions.vtt`. The caption text is searchable
and citable without timestamps or formatting tags. Shoin does not fetch captions
from a video URL.

### Audio overview (CLI)

Install [Piper](https://github.com/OHF-Voice/piper1-gpl) so `piper` is on PATH, and
place a voice matching the briefing language (`.onnx` and its matching `.onnx.json`) on your machine.

```bash
shoin studio 1 briefing
shoin audio 1 --model ./voice.onnx --output ./briefing.wav
```

For Japanese narration with [VOICEVOX](https://voicevox.hiroshiba.jp/), start its
engine at `127.0.0.1:50021` and pass a style ID from its `/speakers` response
(the example uses style 3):

```bash
shoin audio 1 --voicevox-speaker 3 --output ./briefing-ja.wav
```

The VOICEVOX engine may include briefing text in its own local HTTP access log.

`audio` narrates the latest saved briefing offline without calling the LLM again.
Citation labels are omitted from the narration but remain in the original Studio output.
Shoin does not download the voice or overwrite an existing output file.

To download a briefing as WAV from Studio in the Web UI, start Shoin with a
local voice, for example `shoin serve --piper-model ./voice.onnx` or
`shoin serve --voicevox-speaker 3`. Open a notebook with a saved briefing and
select **Download audio (WAV)**. The button is hidden unless audio is enabled.

### Save an answer with citations

Use the links below a Web UI answer to save just that answer as **Markdown** or **Word (.docx)**. The report includes the question, answer, verification results, and references keyed to the original labels (`[S1]`, etc.), with source titles, pages or sections, and evidence excerpts. Excerpts come from the saved answer, not the current version of a source. Older answers use the immediately preceding question if available, and missing data is marked as not recorded. The Word report uses simple text formatting.

```sh
shoin messages list 1                              # Find the assistant message ID
shoin messages export 1 12 > report.md
shoin messages export 1 12 --format docx > report.docx
```

### Search behavior (Japanese text)

Use **Search** in the Web UI header to look for passages across all notebooks, not just the one you have open. Results show the notebook, source, and matching passage. Open the excerpt or go to the owning notebook from any result. The search does not add to chat history and works without a model.

In the CLI, use `shoin search "night reception" --notebook 1` to search only that notebook.
Omit `--notebook` to search all notebooks. Neither mode generates an answer or adds to chat history.

Hybrid search: BM25 (FTS5 trigram) + vectors. Variations in Japanese orthography are absorbed automatically at search time:

- **Width and glyph variants match each other**: full-width kana (データベース) / half-width kana (ﾃﾞｰﾀﾍﾞｰｽ, common in legacy cp932 data) / full-width alphanumerics (ＧＰＵ, ２０２４) / ASCII (GPU) all match. The indexed text is kept verbatim; the query side is expanded into variants (v0.2.144).
- **Katakana ↔ hiragana**: bridges the same word written in different scripts, e.g. コード / こーど (v0.2.42).
- **Exclusion search**: prefix a term with `-` to exclude chunks containing it (e.g. `Python -legacy`). Applies to both body text and section headings.
- With no embedding model configured, it runs on BM25 alone (a first-class mode, not a fallback).

## Configuration

Environment variables, or `~/.config/shoin/config.json` (environment variables win):

| Variable | Default | Description |
|----------|---------|-------------|
| `SHOIN_LLM_URL` | `http://localhost:11434/v1` | OpenAI-compatible endpoint. When a non-local endpoint is set, a warning is shown at startup / in `shoin health` / in `/api/health` (`llm_external`) — your documents will be sent externally. Credentials embedded in the URL (user:pass@) are rejected with a coded error (they are never sent on the wire and could leak through a proxy) — use SHOIN_LLM_API_KEY instead. They are also stripped on every display path, so secrets never appear |
| `SHOIN_LLM_MODEL` | `qwen3:4b` | Generation model |
| `SHOIN_LLM_API_KEY` | (disabled) | When set, adds `Authorization: Bearer <key>` to every LLM request. For gateways that require authentication (vLLM + proxy, hosted OpenAI-compatible endpoints). When unset, the header itself is not sent. Combined with an `http://` external endpoint, a plaintext-transfer warning is shown at startup (https:// recommended) |
| `SHOIN_EMBED_MODEL` | `nomic-embed-text` | Embedding model (empty = BM25 only) |
| `SHOIN_DATA_DIR` | `~/.local/share/shoin` | Where the SQLite data lives |
| `SHOIN_PORT` | `7440` | Listen port (bound to 127.0.0.1 only) |
| `SHOIN_LANG` | `ja` | UI language (ja/en). Applies to the CLI, exports, and the Web UI. For the Web UI it is only the default on first display — once you press the language toggle in the header, the browser remembers your choice and it takes precedence from then on (v0.2.177) |
| `SHOIN_MULTI_QUERY` | (disabled) | `1` enables multi-query RAG-Fusion search. The question is expanded by the LLM into several paraphrases and the results are fused with RRF (better recall; one extra LLM call per ask) |
| `SHOIN_EMBED_BATCH` | `16` | Batch size for embedding requests (tune to your endpoint's capacity) |
| `SHOIN_LLM_RETRIES` | `2` | Extra retries for chat/embed calls (0–5). Only transient transport failures (connection refused, timeouts, …) are retried with exponential backoff; HTTP errors and malformed responses are not. After retries are exhausted by a connection failure, only one attempt is made until the endpoint recovers, then the normal budget is restored. 0 disables; invalid values fall back to the default |
| `SHOIN_CHUNK_TOKENS` | `512` | Target tokens per chunk. Change it and measure the effect on your own documents with `shoin eval` (takes effect from the next ingest/reindex) |
| `SHOIN_CHUNK_OVERLAP` | `64` | Overlap tokens between chunks (must be below the chunk size; negative or oversized values fall back to the default). The benefit of overlap depends on the document, so measuring is recommended |
| `SHOIN_DEBUG` | (disabled) | `1` prints retrieval diagnostics (BM25/vector hit counts, RRF ranks, final scores) to stderr |
| `SHOIN_LOG_JSON` | (disabled) | `1` emits ingest/answer events as JSON Lines to stderr (`{"ts","event",…}`; `source_indexed` / `ask_completed` — IDs, counts, and ms only, never body text) |
| `SHOIN_EXPORT_CREDIT` | `1` (enabled) | `0` omits the one-line credit appended to Markdown/BibTeX exports ("Exported with Shoin — repository URL"). The line is plain text, so you may also delete it from the output. Machine-readable formats such as RIS and the JSON tree do not carry it |
| `SHOIN_THEME_CSS` | `~/.config/shoin/theme.css` | Path to a user theme CSS. All colors are CSS variables, so overriding `:root{--washi:…}` is enough to restyle. The Web UI loads it via `/api/theme.css` (a missing file or one over 256 KiB degrades to an empty stylesheet) |
| `SHOIN_ACCEL` | `1` (enabled) | Whether to use the optional Rust accelerator (`shoin/_shoin_accel.so`, built from `rust/shoin-accel/`). Without the module Shoin always runs the pure-Python path with identical results; `0` disables the module even when present |
| `SHOIN_VECTOR_MATRIX_MIB` | `192` | Process-wide vector matrix cache budget (MiB) when Rust is enabled. Set to `0` to disable the cache |

Example `cases.json` for `shoin eval` — run it before and after a configuration change (e.g. `SHOIN_MULTI_QUERY=1`) to compare the effect **on your own documents**, not on literature numbers:

```json
[
  {"q": "How is washi made?", "sources": [1]},
  {"q": "How does letterpress printing work?", "sources": [2, 3]}
]
```

Baseline comparison: save a reference run with `--save`, then show the diff with `--diff`.
The diff is aggregated over the questions common to both runs; added and removed questions are listed separately
(questions are matched by their text, so reordering or editing the cases file produces no false regressions).
Duplicate questions are paired in order of appearance.

`--gen` generates a case template from a notebook (one case per source that has chunks,
with the real `sources` ids — a template meant to be hand-edited):

```bash
shoin eval 1 --gen > cases.json                # generate a template, then edit it
shoin eval 1 cases.json --save before.json     # before the configuration change
shoin eval 1 cases.json --diff before.json     # after the change: shows recall/MRR deltas
```

Example `config.json`:

```json
{
  "SHOIN_LLM_MODEL": "qwen3:8b",
  "SHOIN_EMBED_MODEL": "ruri-v3"
}
```

## Performance

Measured values (768-dimension embeddings, development machine. LLM generation time is extra and usually larger):

| Notebook size | One search | Notes |
|---------------|-----------|-------|
| 1,000 chunks | ~20 ms | |
| 5,000 chunks | ~120 ms | |
| 20,000 chunks | ~380 ms | |
| 50,000 chunks (limit) | ~0.94 s | `MAX_CHUNKS_PER_NOTEBOOK` |

| Ingest (1 source) | Time |
|---|---|
| 1 MB of Markdown | ~0.3 s |
| 5 MB | ~1.5 s |
| 9.4 MB (just under the 10 MB limit) | ~3.0 s |

- Search time is roughly proportional to the chunk count. **To keep responses conversational (under 100 ms), split notebooks at around 5,000 chunks** — several smaller notebooks by topic are faster, and citations are easier to follow, than one large book.
- Citation verification takes under 15 ms even for 130k characters and 8 sources, and loading a notebook takes about 9 ms with 300 sources and 200 messages. Neither is perceptible.
- Memory does not depend on the query's chunk count (only the top-k are materialized).

## Supported Models

Any local model that speaks an OpenAI-compatible API. Verified recommendations:

| Use | Model | RAM guide |
|-----|-------|-----------|
| Generation (recommended) | Qwen3 4B / 8B | 4–6 GB |
| Generation (lightweight) | Gemma 3 4B / Phi-4-mini 3.8B | 3–4 GB |
| Embeddings | nomic-embed-text | 0.3 GB |
| Embeddings (Japanese-specialized) | ruri-v3 | 0.5 GB |

## Development

```bash
pip install -e . && pip install -r requirements-dev.txt    # dependencies (pinned versions)
./scripts/verify.sh                                    # all gates (lint/types/tests+coverage/secret scan)
git config core.hooksPath .githooks                    # run automatically before push (once)
```

`scripts/verify.sh` runs the same checks as `ci/ci.yml` in one command.
Enabling `.githooks/pre-push` runs it before every push and stops the push on failure
(`git push --no-verify` in an emergency). This satisfies the requirement that
"everything is verified automatically before it lands" even in an environment
without GitHub Actions permissions — see `ci/README.md` for details.

### Versioning and releases

- The source of truth for the version is `project.version` in `pyproject.toml`;
  the current version is **v0.2.746**. `shoin.config.VERSION` and the
  `Current version` in `CLAUDE.md` point at the same value (pinned by the
  `test_version_markers_agree` test).
- Release tags are `v<version from pyproject.toml>` (e.g. `v0.2.746`).
- Tags are cut at release time. The current version (v0.2.746) is tagged, and
  the prebuilt shoin.pyz is published on GitHub Releases. Older tags
  (`v0.2.474` and the like) do not indicate the current version — install the
  latest from the Release's shoin.pyz or from source (see Installation).

## Support / Commercial support

Shoin is MIT-licensed and free forever, with no feature gating.
Do not paste document contents or confidential company information into public issues.

## License

MIT
