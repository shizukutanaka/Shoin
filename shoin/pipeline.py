"""Ingestion pipeline: extract -> chunk -> index -> (optional) embed.

Embedding is best-effort: any LLMError leaves the source indexed for BM25-only
retrieval (degradation is a first-class mode, see spec REQ-004/008).
"""

from __future__ import annotations

import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from .chunk import _MAX_CONTEXT_CHARS, split_text_with_context
from .config import (
    EMBED_MODEL_SETTING_KEY,
    MAX_CHUNKS_PER_NOTEBOOK,
    MAX_TITLE_LEN,
    chunk_overlap,
    chunk_tokens,
    embed_batch,
    is_http_url,
)
from .ingest import Extracted, IngestError, extract_file, extract_url, local_file_fingerprint
from .llm import LLMError
from .log import emit
from .qa import ChatBackend
from .store import Source, Store, StoreError, section_chunk_context

EMBED_BATCH = 16


def _embed_input(context: str, text: str) -> str:
    """The string handed to the embedding model for a chunk.

    Prepending the heading breadcrumb lets the vector capture which section a
    chunk belongs to (the deterministic, LLM-free half of contextual retrieval).
    Chunks with no breadcrumb (context='') embed exactly their text, so notebooks
    indexed before migration 5 produce byte-identical embedding inputs and need
    no re-index for correctness. index_source and reindex_notebook MUST both route
    through here so a notebook never mixes context-aware and text-only vectors.
    """
    return f"{context}\n\n{text}" if context else text


def _chunk_context(title: str, breadcrumb: str) -> str:
    """Combine the source title with a chunk's heading breadcrumb into one context.

    The title is shared by every chunk of a source (it discriminates across
    sources — a query naming the document lifts all its chunks); the breadcrumb
    discriminates within a source. Capped to the same bound split_text_with_context
    applies to breadcrumbs so a long title can't unbalance the index or embedding.
    """
    parts = [p for p in (title.strip(), breadcrumb.strip()) if p]
    return " > ".join(parts)[:_MAX_CONTEXT_CHARS]


@dataclass
class IndexResult:
    source: Source
    n_chunks: int
    n_embedded: int
    # PDF pages whose extraction failed — surfaced so callers can warn that
    # the index holds less than the document contains.
    pages_failed: int = 0


class _NoEmbed:
    """Null backend used when no LLM is supplied."""

    embedding_model = ""

    def chat(self, messages: list[dict[str, str]], temperature: float = 0.2) -> str:
        raise LLMError("SYSTEM_SERVICE_UNAVAILABLE", "no LLM configured")

    def embed_one(self, text: str) -> list[float]:
        raise LLMError("SYSTEM_EMBED_DISABLED", "no embedding backend")


def _embed_chunks(
    store: Store,
    llm: ChatBackend,
    chunk_ids: list[int],
    texts: list[str],
    *,
    force: bool = False,
    expected_texts: list[str] | None = None,
) -> int:
    """Best-effort batch embedding. Returns the number of embedded chunks.

    force=True skips the model-mismatch guard. Pass it only from reindex_notebook,
    which is specifically designed to rebuild embeddings after a model change.

    expected_texts parallels chunk_ids with each row's raw text — the write is
    then guarded (`WHERE id=? AND text=?`) so a concurrent replace that deleted
    the row and recycled its rowid under different text cannot receive a vector
    computed for the old content (v0.2.729).
    """
    current_model = (llm.embedding_model or "").strip()
    if not current_model:
        return 0
    # Prefer the batch method; fall back to embed_one so any ChatBackend conforming
    # to the protocol (which only requires embed_one) gets full embedding support.
    embed = getattr(llm, "embed", None)
    if embed is None:
        embed_one = getattr(llm, "embed_one", None)
        if embed_one is None:
            return 0
        embed = lambda batch: [embed_one(t) for t in batch]  # noqa: E731
    stored_model = (store.get_setting(EMBED_MODEL_SETTING_KEY) or "").strip()
    if not force and stored_model and stored_model != current_model:
        # Vectors in the DB were produced by a different model; cosine scores
        # between old and new embeddings are meaningless. Skip embedding so the
        # DB stays coherent; the user should re-index to rebuild all embeddings.
        print(
            f"Warning: embedding model changed from {stored_model!r} to"
            f" {current_model!r}. Re-index sources to rebuild embeddings.",
            file=sys.stderr,
        )
        return 0
    done = 0
    expected_dim: int | None = None
    # SHOIN_EMBED_BATCH overrides the module default when set; the module
    # constant stays the fallback so existing callers (and tests that patch
    # shoin.pipeline.EMBED_BATCH) keep their behavior when the env is unset.
    batch_size = embed_batch() or EMBED_BATCH
    try:
        for i in range(0, len(texts), batch_size):
            batch_ids = chunk_ids[i : i + batch_size]
            vectors = embed(texts[i : i + batch_size])
            if len(vectors) != len(batch_ids):
                # Vectors pair positionally with texts, so a short list
                # still pairs correctly — but a count mismatch was
                # previously silent: the backend under-delivered and
                # nobody saw. Warn on stderr (stdout purity is pinned).
                print(
                    f"Warning: embed returned {len(vectors)} vectors for "
                    f"{len(batch_ids)} texts; only "
                    f"{min(len(vectors), len(batch_ids))} chunk(s) get "
                    "embeddings.",
                    file=sys.stderr,
                )
            count = 0
            n_pair = min(len(vectors), len(batch_ids))
            exp_batch = (
                expected_texts[i : i + batch_size]
                if expected_texts is not None
                else None
            )
            for j, (cid, vec) in enumerate(
                zip(batch_ids[:n_pair], vectors[:n_pair], strict=True)
            ):
                # Establish expected dimension from the first vector and validate all
                # subsequent vectors against it.  A mismatched dimension (e.g. from a
                # restarting endpoint momentarily returning truncated vectors) would
                # silently corrupt the embedding index; treat it as a non-fatal LLMError
                # so BM25-only retrieval remains intact.
                if expected_dim is None:
                    expected_dim = len(vec)
                elif len(vec) != expected_dim:
                    raise LLMError(
                        "SYSTEM_LLM_BAD_RESPONSE",
                        f"embedding dimension mismatch: expected {expected_dim}, got {len(vec)}",
                    )
                store.set_embedding(
                    cid,
                    vec,
                    commit=False,
                    expected_text=None if exp_batch is None else exp_batch[j],
                )
                count += 1
            store.conn.commit()  # one commit per batch, not per chunk
            done += count
    except LLMError:
        # Same rollback the generic branch needs: the dim check raises INSIDE
        # the write loop, after earlier set_embedding(commit=False) calls in
        # the same batch — set_setting()'s commit below would silently flush
        # them (the failed batch half-persisted while done understates it).
        try:
            store.conn.rollback()
        except Exception:
            pass
    except Exception:
        # StoreError (concurrent chunk delete) or sqlite3.OperationalError
        # (busy_timeout on conn.commit()). Roll back the partial uncommitted
        # batch so its embeddings aren't silently committed later
        # (set_setting() below issues conn.commit(), which would flush them).
        try:
            store.conn.rollback()
        except Exception:
            pass
    # Only record the model as "current" when every chunk in this call actually
    # got a fresh vector, OR this is the non-force (index_source) path where an
    # un-embedded chunk is simply NULL — safely excluded by vector_search()'s
    # `WHERE embedding IS NOT NULL`, not a corrupting wrong-model vector.
    # force=True (reindex_notebook) OVERWRITES existing vectors in place: a
    # partial failure there leaves some chunks with fresh current_model vectors
    # and others with their OLD, untouched, different-model vectors — both
    # non-NULL, both included in cosine comparisons. Recording embed_model as
    # fully consistent in that case (done > 0 but done < len(texts)) would make
    # _check_embed_model_ok() report no mismatch over a DB that is provably
    # still mixed, silently defeating the exact guard this exists to protect.
    # Leaving the setting untouched instead means it still reflects the OLD
    # model, so the mismatch guard correctly disables vector search until a
    # subsequent reindex fully succeeds.
    if done and (not force or done == len(texts)):
        store.set_setting(EMBED_MODEL_SETTING_KEY, current_model)
    return done


def _rollback_index_source(store: Store, source: Source | None) -> None:
    if source is not None:
        try:
            store.delete_source(source.id)
        except Exception:
            pass
    store.bump_metrics({"index.fail": 1.0})


def _source_chunks(extracted: Extracted) -> list[tuple[str, str]]:
    tokens, overlap = chunk_tokens(), chunk_overlap()
    if not extracted.sections:
        return split_text_with_context(
            extracted.text, chunk_tokens=tokens, overlap_tokens=overlap,
            respect_headings=extracted.kind in ("docx", "html", "md"),
        )
    return [
        (label, text)
        for label, body in extracted.sections
        for _, text in split_text_with_context(body, chunk_tokens=tokens, overlap_tokens=overlap)
    ]


def index_source(
    store: Store,
    notebook_id: int,
    target: str,
    llm: ChatBackend | None = None,
    *,
    title: str | None = None,
) -> IndexResult:
    """Ingest a local file path or public URL into a notebook.

    title overrides the title inferred from the file/URL (useful when the caller
    knows the user-supplied name, e.g. an upload's original filename vs. a tmpfile
    path), so the source row is committed with the correct title in a single
    transaction — no second update_source_title commit needed.
    """
    t0 = time.monotonic()
    # v0.2.722: add_source commits before add_chunks — a failure in between
    # leaves a committed source row with zero chunks: invisible to every
    # retrieval path (empty sources never rank) yet still listed as a
    # source, and a re-add hits the sha256 dedupe against the orphan. Roll
    # the row back on any failure after it was committed.
    source: Source | None = None
    try:
        if is_http_url(target):
            extracted = extract_url(target)
        else:
            extracted = extract_file(target)
        # Guard before add_source so that zero-text documents don't leave an
        # orphaned source row (no chunks → permanently invisible to all
        # retrieval queries).
        pairs = _source_chunks(extracted)
        contexts = [c for c, _ in pairs]
        texts = [t for _, t in pairs]
        if not texts:
            raise IngestError(
                "INGEST_EMPTY", "no text content could be extracted from source"
            )
        # spec.md STRIDE DoS control: cap total chunks per notebook. Checked
        # before add_source so an over-limit ingest never commits an orphaned
        # source row.
        existing_chunks = store.counts(notebook_id)["chunks"]
        if existing_chunks + len(texts) > MAX_CHUNKS_PER_NOTEBOOK:
            raise IngestError(
                "INGEST_NOTEBOOK_FULL",
                f"notebook chunk limit exceeded: {existing_chunks} existing +"
                f" {len(texts)} new > {MAX_CHUNKS_PER_NOTEBOOK}",
            )
        title_used = title or extracted.title
        source = store.add_source(
            notebook_id, extracted.kind, title_used, extracted.origin, extracted.sha256
        )
        context_for = section_chunk_context if extracted.sections else _chunk_context
        full_contexts = [context_for(source.title, c) for c in contexts]
        chunk_ids = store.add_chunks(source.id, texts, full_contexts)
        embed_texts = [
            _embed_input(fc, t) for fc, t in zip(full_contexts, texts, strict=True)
        ]
        n_embedded = _embed_chunks(
            store, llm or _NoEmbed(), chunk_ids, embed_texts,
            expected_texts=texts,
        )
    except KeyboardInterrupt:
        _rollback_index_source(store, source)
        raise
    except Exception:
        # Catch-all by contract, not by accident: every ingest/index failure —
        # coded or not — is a real usage failure worth one counter tick, then
        # the original exception propagates unchanged. The rollback delete is
        # best-effort: a cleanup failure must not mask the original error.
        _rollback_index_source(store, source)
        raise
    ms = round((time.monotonic() - t0) * 1000)
    store.bump_metrics(
        {
            "index.ok": 1.0,
            "index.ms": float(ms),
            "index.embed_skip": float(len(chunk_ids) - n_embedded),
        }
    )
    emit(
        "source_indexed",
        nb=notebook_id,
        id=source.id,
        kind=extracted.kind,
        chunks=len(chunk_ids),
        embedded=n_embedded,
        pages_failed=extracted.pages_failed,
        ms=ms,
    )
    return IndexResult(
        source, len(chunk_ids), n_embedded, pages_failed=extracted.pages_failed
    )


def rename_source(
    store: Store,
    source_id: int,
    title: str,
    origin: str,
    llm: ChatBackend | None = None,
) -> int:
    """Rename a source and refresh the embeddings its old title is baked into.

    Returns the number of chunks re-embedded (0 when nothing needed doing).

    _embed_input() prepends each chunk's context breadcrumb — which begins with
    the SOURCE TITLE — to the text handed to the embedding model. update_source_title()
    rewrites chunks.context in its own transaction (v0.2.124), so FTS/BM25 sees the
    new title immediately, but the stored vectors keep encoding the OLD one until a
    full reindex. That left exactly half the index repaired: measured on a real Store,
    a source renamed to "免疫レポート" scored cosine 0.0 for that very query and ranked
    BELOW an off-topic document that merely name-drops the word.

    force=False is deliberate: it keeps the embedding-model mismatch guard in
    _embed_chunks() intact, so a DB whose vectors came from a different model is
    never given a few new-model vectors on a rename (only a full reindex may do
    that). Embedding failures stay non-fatal — the rename itself always commits,
    and BM25 already covers the new title.
    """
    src = store.get_source(source_id)
    new_title = title.strip()[:MAX_TITLE_LEN]
    store.update_source_title(source_id, title, origin)
    if new_title == src.title:
        # Nothing about the embedding input changed; don't spend an LLM round trip.
        return 0
    rows = store.id_context_text_chunks_for_source(source_id)
    if not rows:
        return 0
    chunk_ids = [r[0] for r in rows]
    # The context column now holds the rewritten title prefix, so this reproduces
    # exactly the string index_source would have embedded for the new title.
    texts = [_embed_input(r[1], r[2]) for r in rows]
    return _embed_chunks(
        store, llm or _NoEmbed(), chunk_ids, texts,
        expected_texts=[r[2] for r in rows],
    )


def relink_source(store: Store, source_id: int, path: str) -> str:
    return _relink_source(store, store.get_source(source_id), path)


def _relink_source(store: Store, src: Source, path: str) -> str:
    if src.kind == "url" or is_http_url(src.origin):
        raise StoreError(
            "VALIDATION_FIELD_FORMAT_INVALID", "relink requires a local file source",
        )
    origin, kind, digest = local_file_fingerprint(path)
    if kind != src.kind or digest != src.sha256:
        raise StoreError(
            "VALIDATION_FIELD_FORMAT_INVALID",
            "the new path must point to a byte-identical original of the same file format",
        )
    store.relink_source(src, origin)
    return origin


def relink_all_sources(
    store: Store, notebook_id: int, old_root: Path, new_root: Path,
) -> Iterator[tuple[Source, Path, str | None]]:
    with store.read_snapshot():
        store.get_notebook(notebook_id)
        sources = store.sources_for_notebook(notebook_id)
    for src in sources:
        path = Path(src.origin)
        if src.kind == "url" or not path.is_absolute() or not path.is_relative_to(old_root):
            continue
        relative = path.relative_to(old_root)
        if not relative.parts:
            continue
        target = new_root / relative
        if ".." in relative.parts or "\x00" in src.origin:
            yield src, target, "VALIDATION_FIELD_FORMAT_INVALID"
            continue
        try:
            _relink_source(store, src, str(target))
        except (IngestError, StoreError) as exc:
            yield src, target, exc.code
        else:
            yield src, target, None


def refresh_source(
    store: Store,
    source_id: int,
    llm: ChatBackend | None = None,
    *,
    reextract: bool = False,
) -> IndexResult:
    """Re-read a source's origin in-place, replacing chunks while keeping the source ID.

    The source ID is preserved so that citation references in stored messages
    remain resolvable after the content update. URL origins are re-fetched;
    file origins are re-read from the recorded path — a source whose file has
    moved or been deleted (e.g. an upload's cleaned-up tmp copy) raises the
    ordinary extract_file failure INGEST_FETCH_FAILED rather than a refresh-
    specific code, since it is the same "origin can no longer be read" shape.
    With reextract=True, replace stale chunks even if the origin bytes match.
    """
    src = store.get_source(source_id)
    if is_http_url(src.origin):
        extracted = extract_url(src.origin)
    else:
        extracted = extract_file(src.origin)
    return _replace_source(store, src, extracted, llm, reextract=reextract)


def update_source_file(
    store: Store, source_id: int, path: str, llm: ChatBackend | None = None,
) -> IndexResult:
    src = store.get_source(source_id)
    extracted = extract_file(path)
    if src.kind != extracted.kind:
        raise IngestError("INGEST_UNSUPPORTED_FORMAT", "replacement must use the same file format")
    return _replace_source(store, src, extracted, llm)


def _replace_source(
    store: Store, src: Source, extracted: Extracted, llm: ChatBackend | None,
    *, reextract: bool = False,
) -> IndexResult:
    source_id = src.id
    # Guard against SHA-256 collision BEFORE replacing chunks.  Without this check,
    # replace_chunks_for_source commits new chunks and then update_source_sha256 raises
    # SOURCE_ALREADY_EXISTS, leaving the source with new chunks but the old sha256/title —
    # a permanently inconsistent state.
    dup = store.conn.execute(
        "SELECT id FROM sources WHERE notebook_id=? AND sha256=? AND id!=?",
        (src.notebook_id, extracted.sha256, source_id),
    ).fetchone()
    if dup:
        raise StoreError("SOURCE_ALREADY_EXISTS", "refreshed content matches an existing source")
    if extracted.sha256 == src.sha256 and not reextract:
        # Keep indexed text edits and embeddings when the origin has not changed.
        return IndexResult(
            src,
            len(store.text_chunks_for_source(source_id)),
            0,
            # The no-op path still performed a full extraction — a partial
            # one (a PDF whose page objects stayed corrupt) is equally partial
            # here, and callers warn on the same dataclass field either way.
            pages_failed=extracted.pages_failed,
        )
    pairs = _source_chunks(extracted)
    contexts = [c for c, _ in pairs]
    texts = [t for _, t in pairs]
    if not texts:
        raise IngestError(
            "INGEST_EMPTY",
            "no text content could be extracted from refreshed source",
        )
    # spec.md STRIDE DoS control (same guard as index_source): cap total chunks
    # per notebook. Subtract this source's own current chunk count first — a
    # refresh REPLACES this source's chunks, it doesn't add a new source, so the
    # check must be against the notebook total *excluding* what's about to be
    # replaced, or a same-size (or shrinking) refresh at/near the cap would be
    # wrongly rejected.
    notebook_chunks = store.counts(src.notebook_id)["chunks"]
    this_source_chunks = len(store.text_chunks_for_source(source_id))
    if notebook_chunks - this_source_chunks + len(texts) > MAX_CHUNKS_PER_NOTEBOOK:
        raise IngestError(
            "INGEST_NOTEBOOK_FULL",
            f"notebook chunk limit exceeded: {notebook_chunks - this_source_chunks} existing"
            f" (excl. this source) + {len(texts)} new > {MAX_CHUNKS_PER_NOTEBOOK}",
        )
    # Pass sha256 to replace_chunks_for_source so the metadata update happens in
    # the SAME transaction as the chunk replacement — eliminating the two-phase
    # commit gap that previously left new chunks committed with a stale sha256
    # if the process was killed between the two separate commits.
    #
    # title is deliberately NOT passed: refresh's own docstring only promises to
    # update *content* ("replacing all chunks... while keeping the source ID"),
    # and title management is the exclusive job of PATCH /api/sources/{id} (the
    # "Source Title Edit" feature, added in the same commit as refresh). Passing
    # extracted.title here unconditionally overwrote a user's custom rename with
    # the raw page <title> on every refresh, with no way to opt out and no signal
    # in the UI that it happened. Omitting it leaves replace_chunks_for_source's
    # `title or src.title` fallback keep whatever title is currently set.
    # src.title (not extracted.title) is used for the breadcrumb prefix: refresh
    # deliberately keeps the existing title (see the title-omission note above), so
    # the chunk context must reflect the title actually on the source row. `src`
    # was read at the TOP of this function, before extract_url()'s network
    # round-trip (up to URL_TIMEOUT_SEC=15s) — a rename that commits during that
    # fetch would otherwise be silently baked into every new chunk's context as
    # the STALE pre-fetch title, permanently (no later rename ever revisits these
    # rows, since store._rewrite_chunk_context_titles() only rewrites chunks whose
    # context still starts with the title that was actually current at rename
    # time). Re-reading the title here, immediately before use, shrinks that
    # window from the full fetch duration down to this single DB round-trip.
    current = store.get_source(source_id)
    context_for = section_chunk_context if extracted.sections else _chunk_context
    full_contexts = [context_for(current.title, c) for c in contexts]
    if reextract and extracted.sha256 == current.sha256:
        rows = store.id_context_text_chunks_for_source(source_id)
        if len(rows) == len(texts) and all(
            old_context == context and old_text == text
            for (_, old_context, old_text), context, text in zip(
                rows, full_contexts, texts, strict=True,
            )
        ):
            return IndexResult(current, len(rows), 0, pages_failed=extracted.pages_failed)
    chunk_ids = store.replace_chunks_for_source(
        source_id, texts, sha256=extracted.sha256, contexts=full_contexts
    )
    embed_texts = [_embed_input(fc, t) for fc, t in zip(full_contexts, texts, strict=True)]
    n_embedded = _embed_chunks(
        store, llm or _NoEmbed(), chunk_ids, embed_texts,
        expected_texts=texts,
    )
    updated_src = store.get_source(source_id)
    return IndexResult(
        updated_src, len(chunk_ids), n_embedded, pages_failed=extracted.pages_failed
    )


def source_is_refreshable(src: Source) -> bool:
    """The GET-detail `refreshable` predicate, shared so the batch path and
    the Web UI's ↻ button can never disagree: URL origins always qualify;
    a file origin qualifies only while its recorded path still exists."""
    return is_http_url(src.origin) or Path(src.origin).is_file()


def refresh_all_sources(
    store: Store, notebook_id: int, llm: ChatBackend | None = None, *, reextract: bool = False,
) -> list[dict[str, object]]:
    """Refresh every refreshable source in a notebook (v0.2.648 — the batch
    path a cron job or a one-shot UI action needs, product-review #49).

    Per-source outcomes are collected, never raised mid-batch: one dead
    origin must not stop the rest. With reextract=True, skip URL sources
    and re-extract local files even when their bytes have not changed.
    """
    store.get_notebook(notebook_id)  # raises NOTEBOOK_NOT_FOUND if missing
    out: list[dict[str, object]] = []
    for src in store.sources_for_notebook(notebook_id):
        if (reextract and is_http_url(src.origin)) or not source_is_refreshable(src):
            out.append({"id": src.id, "title": src.title, "status": "skipped"})
            continue
        try:
            res = refresh_source(store, src.id, llm, reextract=reextract)
        except (StoreError, IngestError, LLMError) as exc:
            out.append(
                {
                    "id": src.id,
                    "title": src.title,
                    "status": "failed",
                    "code": exc.code,
                }
            )
            continue
        refreshed = res.source.sha256 != src.sha256 or (
            reextract and res.source.content_rev != src.content_rev
        )
        item: dict[str, object] = {
            "id": src.id,
            "title": src.title,
            "status": "refreshed" if refreshed else "unchanged",
            "n_chunks": res.n_chunks,
            "n_embedded": res.n_embedded,
        }
        if res.pages_failed:
            item["pages_failed"] = res.pages_failed
        out.append(item)
    return out


def reindex_notebook(store: Store, llm: ChatBackend, notebook_id: int) -> tuple[int, int]:
    """Re-embed all chunks for a notebook with the current embedding model.

    Returns (n_embedded, n_total). Useful after changing SHOIN_EMBED_MODEL.
    Raises StoreError(NOTEBOOK_NOT_FOUND) if the notebook does not exist.
    """
    store.get_notebook(notebook_id)  # raises NOTEBOOK_NOT_FOUND if missing
    rows = store.id_context_text_chunks_for_notebook(notebook_id)
    if not rows:
        return 0, 0
    chunk_ids = [r[0] for r in rows]
    # Re-embed the SAME context+text string index_source used, so a reindexed
    # notebook never mixes context-aware and text-only vectors. The stored context
    # column already holds the full title+breadcrumb, so no reconstruction needed.
    embed_texts = [_embed_input(r[1], r[2]) for r in rows]
    n_embedded = _embed_chunks(
        store, llm, chunk_ids, embed_texts, force=True,
        expected_texts=[r[2] for r in rows],
    )
    return n_embedded, len(rows)
