"""Notebook and individual answer export (REQ-104)."""

from __future__ import annotations

import io
import json
import re
import zipfile
from xml.sax.saxutils import escape

from .citation import COVERAGE_LOW, extract_citations, found_bits
from .config import export_credit_enabled, ui_lang
from .store import Source, Store, StoreError

_STRINGS: dict[str, dict[str, str]] = {
    "answer_question": {"ja": "質問", "en": "Question"},
    "answer_body": {"ja": "回答", "en": "Answer"},
    "answer_status": {"ja": "引用検証", "en": "Citation verification"},
    "answer_no_confirmation": {"ja": "確認結果なし", "en": "No verification result"},
    "answer_refs": {"ja": "引用文献", "en": "References"},
    "answer_no_refs": {"ja": "引用文献なし", "en": "No cited sources"},
    "answer_missing": {"ja": "記録なし", "en": "Not recorded"},
    "sources_section": {"ja": "ソース", "en": "Sources"},
    "notes_section": {"ja": "ノート", "en": "Notes"},
    "studio_section": {"ja": "Studio出力", "en": "Studio Output"},
    "chat_section": {"ja": "チャット履歴", "en": "Chat History"},
    "source_label": {"ja": "引用元", "en": "sources"},
    "source_excerpts": {"ja": "引用箇所", "en": "Cited passages"},
    "status_degraded": {"ja": "検索のみ", "en": "search only"},
    "status_truncated": {"ja": "⚠出力打切の可能性", "en": "⚠ possibly truncated"},
    "status_invalid": {"ja": "⚠検証失敗", "en": "⚠ invalid citations"},
    "status_misattr": {"ja": "⚠番号取り違えの可能性", "en": "⚠ possible wrong source"},
    "status_numeric": {"ja": "⚠数値が出典に無し", "en": "⚠ number not in source"},
    "status_unit": {"ja": "⚠単位が出典と不一致", "en": "⚠ unit differs from source"},
    "status_negation": {
        "ja": "⚠出典と逆の主張の可能性",
        "en": "⚠ possible contradiction with source",
    },
    "status_confirmed": {"ja": "✓根拠確認済み", "en": "✓ grounding confirmed"},
    "status_uncited": {"ja": "⚠無出典の断定文", "en": "⚠ uncited assertions"},
    "status_uncited_supported": {
        "ja": "⚠出典内一致=引用欠落",
        "en": "⚠ source match — missing citation",
    },
    "found_label": {"ja": "検出: ", "en": "found: "},
    "found_fts": {"ja": "全文", "en": "full-text"},
    "found_vec": {"ja": "意味", "en": "semantic"},
    "found_lex": {"ja": "語彙", "en": "lexical"},
    "status_degenerate": {"ja": "⚠繰り返し生成の疑い", "en": "⚠ possible generation loop"},
    "status_contradict": {"ja": "⚠前後の記述が矛盾", "en": "⚠ contradictory statements"},
    "status_coverage_low": {"ja": "⚠引用被覆 低", "en": "⚠ low citation coverage"},
    "export_credit": {"ja": "Shoinでエクスポート", "en": "Exported with Shoin"},
}

_REPO_URL = "https://github.com/shizukutanaka/Shoin"


def _credit_line() -> str:
    """One modest attribution line for human-readable exports.

    Plain text in the output: deleting it changes nothing, and
    SHOIN_EXPORT_CREDIT=0 suppresses it (see config.export_credit_enabled).
    """
    return f"{_t('export_credit')} — {_REPO_URL}"


def _t(key: str) -> str:
    lang = ui_lang()
    return _STRINGS[key].get(lang, _STRINGS[key]["en"])

FORMATS = ("md", "bibtex", "ris")
ANSWER_MIME = {
    "md": "text/markdown; charset=utf-8",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


def _status_line(report: dict[str, object]) -> str:
    """Build a Markdown status line reflecting citation verification results.

    Exported Markdown previously showed the [S#] source legend but silently
    dropped confirmed/misattributed/uncited/degraded status — the exact
    verification signal that is Shoin's core differentiator. Without this,
    exported text is indistinguishable from unverified prose once shared or
    archived outside the app.
    """
    bits: list[str] = []
    if report.get("degraded"):
        bits.append(_t("status_degraded"))
    if report.get("truncated"):
        # finish_reason "length": the generation stopped at the token limit —
        # the same caveat the UI badge shows, kept on the exported record.
        bits.append(_t("status_truncated"))
    invalid = report.get("invalid")
    if isinstance(invalid, list) and invalid:
        bits.append(f"{_t('status_invalid')}: " + ", ".join(f"S{i}" for i in invalid))
    misattr = report.get("misattributed")
    if isinstance(misattr, list) and misattr:
        # v0.2.223: carry the right-source hint like the CLI/UI do — an
        # exported 'S3 is wrong' without 'S1 is right' makes the reader
        # re-verify every source by hand.
        sugg_raw = report.get("misattributed_suggested")
        sugg = sugg_raw if isinstance(sugg_raw, dict) else {}
        bits.append(
            f"{_t('status_misattr')}: "
            + ", ".join(
                f"S{i}" + (f"\u2192{sugg[f'S{i}']}" if sugg.get(f"S{i}") else "")
                for i in misattr
            )
        )
    numeric = report.get("numeric_mismatch")
    if isinstance(numeric, list) and numeric:
        bits.append(f"{_t('status_numeric')}: " + ", ".join(f"S{i}" for i in numeric))
    unit = report.get("unit_mismatch")
    if isinstance(unit, list) and unit:
        bits.append(f"{_t('status_unit')}: " + ", ".join(f"S{i}" for i in unit))
    negation = report.get("negation_mismatch")
    if isinstance(negation, list) and negation:
        bits.append(f"{_t('status_negation')}: " + ", ".join(f"S{i}" for i in negation))
    confirmed = report.get("confirmed")
    if isinstance(confirmed, list) and confirmed:
        bits.append(f"{_t('status_confirmed')}: " + ", ".join(f"S{i}" for i in confirmed))
    uncited = report.get("uncited")
    if isinstance(uncited, list) and uncited:
        bits.append(f"{_t('status_uncited')} ({len(uncited)})")
        # Grounded uncited = citation omission, distinguishable from the
        # dangerous ungrounded kind (v0.2.212).
        supported = report.get("uncited_supported")
        if isinstance(supported, list) and supported:
            # v0.2.223: same parity — name the source each grounded sentence
            # should cite (deduped, first-seen order).
            sup_raw = report.get("uncited_supported_source")
            sup_src = sup_raw if isinstance(sup_raw, dict) else {}
            targets = [
                t
                for s in supported
                if isinstance(s, str)
                and isinstance((t := sup_src.get(s, "")), str)
                and t
            ]
            targets = list(dict.fromkeys(targets))
            hint = "\u2192" + ",".join(targets) if targets else ""
            bits.append(f"{_t('status_uncited_supported')} ({len(supported)}){hint}")
    degenerate = report.get("degenerate")
    if isinstance(degenerate, list) and degenerate:
        bits.append(f"{_t('status_degenerate')} ({len(degenerate)})")
    contra = report.get("self_contradiction")
    if isinstance(contra, list) and contra:
        bits.append(f"{_t('status_contradict')} ({len(contra)})")
    # Low coverage = the answer cited only a small share of the sources it was
    # given, i.e. it may be ignoring retrieved evidence. Warned in the Web UI
    # since early on but silently dropped from exports until v0.2.138 — an
    # archived answer should carry the same caveat the app showed the reader.
    cov = report.get("coverage")
    cited = report.get("cited")
    n_sources = report.get("n_sources")
    if (
        isinstance(cov, (int, float))
        and isinstance(cited, list)
        and cited
        and isinstance(n_sources, int)
        and n_sources
        and cov < COVERAGE_LOW
    ):
        # Same malformed-report tolerance: `cited` is ints by contract, but a
        # stored report can hold unhashable elements that break set().
        n_cited = len({c for c in cited if isinstance(c, int)})
        bits.append(f"{_t('status_coverage_low')} ({n_cited}/{n_sources})")
    return " / ".join(bits)


def _parse_report(raw: object) -> dict[str, object]:
    try:
        parsed = json.loads(str(raw or "{}"))
    except (json.JSONDecodeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _answer_field(report: dict[str, object], field: str, label: str) -> str:
    values = report.get(field)
    value = values.get(label) if isinstance(values, dict) else None
    return value if isinstance(value, str) else ""


def _md_plain(text: str) -> str:
    return re.sub(r"([\\`*_{}\[\]<>!~|&])", r"\\\1", text)


def _md_quote(text: str) -> str:
    return "\n".join("> " + _md_plain(line) for line in text.split("\n"))


def _answer_markdown(blocks: list[tuple[str, str]]) -> bytes:
    lines = []
    for kind, text in blocks:
        if kind == "heading":
            lines.append(f"## {text}")
        elif kind == "reference":
            lines.append(f"### {text}")
        elif kind == "quote":
            lines.append(_md_quote(text))
        else:
            lines.append(text)
    return ("\n\n".join(lines) + "\n").encode("utf-8")


def _answer_docx(blocks: list[tuple[str, str]]) -> bytes:
    paragraphs = []
    for kind, text in blocks:
        for line in text.splitlines() or [""]:
            line = escape(re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", line))
            style = '<w:rPr><w:b/></w:rPr>' if kind in ("heading", "reference") else ""
            indent = '<w:pPr><w:ind w:left="360"/></w:pPr>' if kind == "quote" else ""
            paragraphs.append(
                f'<w:p>{indent}<w:r>{style}<w:t xml:space="preserve">{line}</w:t></w:r></w:p>'
            )
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as package:
        package.writestr(
            "[Content_Types].xml",
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.'
            'relationships+xml"/><Override PartName="/word/document.xml" ContentType='
            '"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
            '</Types>',
        )
        package.writestr(
            "_rels/.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/'
            '2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>',
        )
        package.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body>" + "".join(paragraphs) + "</w:body></w:document>",
        )
    return output.getvalue()


def export_answer(store: Store, notebook_id: int, message_id: int, fmt: str = "md") -> bytes:
    if fmt not in ANSWER_MIME:
        raise StoreError(
            "VALIDATION_FIELD_FORMAT_INVALID", f"format must be one of {tuple(ANSWER_MIME)}",
        )
    row, legacy_question = store.get_answer(notebook_id, message_id)
    answer = str(row["body"])
    report = _parse_report(row["citation_report"])
    question = report.get("answer_question")
    if not isinstance(question, str):
        question = legacy_question or _t("answer_missing")
    blocks = [
        ("heading", _t("answer_question")),
        ("quote", question),
        ("heading", _t("answer_body")),
        ("body", answer),
        ("heading", _t("answer_status")),
        ("quote", _status_line(report) or _t("answer_no_confirmation")),
        ("heading", _t("answer_refs")),
    ]
    references = 0
    for number in extract_citations(answer):
        label = f"S{number}"
        title = _answer_field(report, "source_map", label)
        if not title:
            continue
        references += 1
        blocks.append(("reference", f"[{label}]"))
        section = _answer_field(report, "source_contexts", label)
        blocks.append(("quote", f"{title} (§ {section})" if section else title))
        excerpt = _answer_field(report, "source_excerpts", label)
        blocks.append(("quote", excerpt or _t("answer_missing")))
    if not references:
        blocks.append(("quote", _t("answer_no_refs")))
    return _answer_markdown(blocks) if fmt == "md" else _answer_docx(blocks)


def _legend(report: dict[str, object]) -> str:
    """"S1=title (§ section), S2=…" from a citation_report, or "" when it has none.

    Shared by the chat and Studio sections of export_markdown so the two can
    never drift in how they name a source. The section breadcrumb (v0.2.130)
    shows WHICH section each citation is grounded in — the same provenance the
    app's seal viewer surfaces, preserved once the answer leaves the app.
    Old reports without either field yield "" and render exactly as before.
    """
    raw_map = report.get("source_map")
    if not isinstance(raw_map, dict) or not raw_map:
        return ""
    raw_ctx = report.get("source_contexts")
    section_map: dict[str, str] = (
        {k: str(v) for k, v in raw_ctx.items()} if isinstance(raw_ctx, dict) else {}
    )
    # Retrieval provenance (v0.2.229): which channel surfaced each source — the
    # same line the app's seal viewer draws, kept when the answer is archived.
    raw_det = report.get("source_detail")
    detail_map: dict[str, dict[str, float]] = (
        raw_det if isinstance(raw_det, dict) else {}
    )

    def _legend_item(k: str, v: str) -> str:
        sec = f" (§ {section_map[k]})" if section_map.get(k) else ""
        # source_detail values arrive as parsed JSON — a malformed stored
        # report can hold a non-dict here; degrade to no-provenance like
        # every other field guard in this function instead of crashing.
        det = detail_map.get(k)
        bits = [
            f"{_t('found_' + kind)} #{int(val)}"
            if kind != "lex"
            else f"{_t('found_' + kind)} {val:.2f}"
            for kind, val in found_bits(det if isinstance(det, dict) else None)
        ]
        prov = f" [{_t('found_label')}{' + '.join(bits)}]" if bits else ""
        return f"{k}={v}{sec}{prov}"

    return ", ".join(
        _legend_item(k, v)
        for k, v in sorted(
            ((str(k), str(v)) for k, v in raw_map.items()),
            key=lambda kv: int(kv[0][1:]) if kv[0][1:].isdigit() else 0,
        )
    )


def export_markdown(store: Store, notebook_id: int) -> str:
    # One consistent snapshot for the whole document: each getter
    # would otherwise read its own commit point, and a concurrent
    # delete/write could tear the export (source listed, chunks
    # already gone).
    with store.read_snapshot():
        return _export_markdown(store, notebook_id)


def _append_cited_excerpts(parts: list[str], report: dict[str, object]) -> None:
    cited = report.get("cited")
    if not isinstance(cited, list):
        return
    excerpts: list[str] = []
    numbers = {n for n in cited if isinstance(n, int) and not isinstance(n, bool) and n > 0}
    for number in sorted(numbers):
        label = f"S{number}"
        excerpt = _answer_field(report, "source_excerpts", label)
        if excerpt and _answer_field(report, "source_map", label):
            excerpts.extend((f"**{label}**", "", _md_quote(excerpt), ""))
    if excerpts:
        parts.extend(("", f"**{_t('source_excerpts')}**", "", *excerpts[:-1]))


def _export_markdown(store: Store, notebook_id: int) -> str:
    nb = store.get_notebook(notebook_id)
    parts: list[str] = [f"# {_md_line(nb.name)}", ""]

    parts.append(f"## {_t('sources_section')}")
    for i, src in enumerate(store.sources_for_notebook(notebook_id), start=1):
        # Plain numbered list, not [S#]: in the same document an answer's [S1]
        # means "top retrieval hit for that query" while the listing order is
        # the notebook's own — one marker for two indices invites misreading.
        parts.append(f"{i}. {_md_line(src.title)} ({src.kind}) — {_md_line(src.origin)}")
    parts.append("")

    notes = store.list_notes(notebook_id)
    if notes:
        parts.append(f"## {_t('notes_section')}")
        for n in notes:
            parts.append(f"### {_md_line(n['title'])}")
            parts.append(str(n["body"] or ""))
            parts.append("")

    outputs = store.latest_studio_outputs(notebook_id)
    if outputs:
        parts.append(f"## {_t('studio_section')}")
        for o in outputs:
            parts.append(f"### {o['kind']}")
            report = _parse_report(o["citation_report"])
            # Studio outputs cite [S#] exactly like chat answers do, and their
            # persisted report carries the same source_map/source_contexts, but
            # the export only ever rendered the legend for chat — so an archived
            # briefing's [S2] pointed at nothing. Same "3 surfaces, same
            # provenance" rule as v0.2.130-132, applied to the surface it missed.
            legend = _legend(report)
            if legend:
                parts.append(f"*{_t('source_label')}: {legend}*")
            parts.append(str(o["body"] or ""))
            status = _status_line(report)
            if status:
                parts.append(f"*{status}*")
            _append_cited_excerpts(parts, report)
            parts.append("")

    messages = store.list_messages(notebook_id)
    if messages:
        parts.append(f"## {_t('chat_section')}")
        for m in messages:
            role = str(m["role"])
            body = str(m["body"])
            if role == "user":
                parts.append(f"**User**: {_md_line(body)}")
                parts.append("")
            else:
                report = _parse_report(m["citation_report"])
                legend = _legend(report)
                if legend:
                    parts.append(f"**Assistant** ({_t('source_label')}: {legend}):")
                else:
                    parts.append("**Assistant**:")
                parts.append(body)
                status = _status_line(report)
                if status:
                    parts.append(f"*{status}*")
                _append_cited_excerpts(parts, report)
                parts.append("")

    if export_credit_enabled():
        # Modest footer after the last section: a shared export still
        # names the tool that made it. One plain line — delete it and
        # the document is unchanged in every other respect.
        parts.append("---")
        parts.append(f"*{_credit_line()}*")

    return "\n".join(parts).rstrip() + "\n"


def _md_line(text: str) -> str:
    """Collapse multiline text to a single line for Markdown structural elements."""
    return " ".join(text.splitlines())


_BIB_ESC: dict[str, str] = {
    "\\": "\\\\",
    "%": "\\%",    # TeX comment — silently truncates remainder of field
    "&": "\\&",    # TeX tab-stop — LaTeX error outside tabular
    "$": "\\$",    # TeX math delimiter
    "#": "\\#",    # TeX macro parameter
    "_": "\\_",    # TeX subscript — LaTeX error outside math
    # \^{} / \~{} produce circumflex / tilde over an empty box — visually correct
    # and avoid issues in text mode.  Character-by-character replacement prevents
    # the subsequent {}→() substitution from corrupting these two-char sequences.
    "^": "\\^{}",
    "~": "\\~{}",
    "{": "{\\{}",  # {\{} — balanced for BibTeX, renders as literal { in LaTeX
    "}": "{\\}}",  # {\}} — balanced for BibTeX, renders as literal } in LaTeX
}


def _bib_escape(text: str) -> str:
    # splitlines() handles \n, \r\n, and bare \r uniformly.
    single = " ".join(text.splitlines())
    return "".join(_BIB_ESC.get(ch, ch) for ch in single)


def _ris_escape(text: str) -> str:
    """Normalize text for a RIS field value (single-line)."""
    return " ".join(text.splitlines())


def _meta_year(src: Source) -> str:
    """Publication year for a citation export (v0.2.658).

    meta["year"] — written by the user via PATCH/CLI — is the real
    publication year and wins over added_at (which is the ingest date,
    not the document's). Falls back to added_at's leading 4 digits, and
    to "" when neither yields a plausible year so callers emit no field
    rather than a wrong one.
    """
    raw = src.meta.get("year")
    if raw is not None:
        text = str(raw).strip()
        if text.isdigit() and len(text) == 4:
            return text
    year = (src.added_at or "")[:4]
    return year if year.isdigit() and len(year) == 4 else ""


def export_bibtex(store: Store, notebook_id: int) -> str:
    # One consistent snapshot for the whole document: each getter
    # would otherwise read its own commit point, and a concurrent
    # delete/write could tear the export (source listed, chunks
    # already gone).
    with store.read_snapshot():
        return _export_bibtex(store, notebook_id)


def _export_bibtex(store: Store, notebook_id: int) -> str:
    store.get_notebook(notebook_id)
    entries: list[str] = []
    for src in store.sources_for_notebook(notebook_id):
        key = f"shoin{src.id}"
        date = (src.added_at or "")[:10] or "unknown"
        # Emit a structured `year` field (not just the free-text note) so
        # reference managers can render author-year citations and sort by year —
        # the note field is opaque free text they don't parse. meta["year"] (the
        # source's actual publication year, v0.2.658) outranks the ingest
        # timestamp; emit the field only when a 4-digit year is actually there.
        year = _meta_year(src)
        year_line = f"  year = {{{year}}},\n" if year else ""
        # meta["author"] feeds the real `author` field — without it BibTeX
        # degrades to anonymous entries and every exported citation renders
        # "n.d." regardless of how well-catalogued the source is (the #24
        # weakness: descriptive metadata had nowhere to live). BibTeX
        # convention carries several authors as "A and B" verbatim.
        author = src.meta.get("author")
        author_line = (
            f"  author = {{{_bib_escape(author)}}},\n"
            if isinstance(author, str) and author.strip()
            else ""
        )
        entries.append(
            "@misc{" + key + ",\n"
            f"  title = {{{_bib_escape(src.title)}}},\n"
            f"{author_line}"
            f"  howpublished = {{{_bib_escape(src.origin)}}},\n"
            f"{year_line}"
            f"  note = {{Shoin source, added {date}}}\n"
            "}"
        )
    body = "\n\n".join(entries) + ("\n" if entries else "")
    if entries and export_credit_enabled():
        # A `%` comment header: BibTeX ignores text outside entries and
        # reference managers treat `%` lines as comments, so the entries
        # below stay byte-identical. Delete the line to remove it.
        return f"% {_credit_line()}\n\n" + body
    return body


# RIS reference type per Shoin source kind. Shoin is primarily a URL-ingesting
# tool, so most sources are web resources — RIS `ELEC` (electronic/web) lets
# reference managers categorize and render them as such instead of the opaque
# `GEN` (generic). File-based kinds have no better standard RIS type, so GEN.
_RIS_TYPE = {"url": "ELEC", "html": "ELEC"}


def export_ris(store: Store, notebook_id: int) -> str:
    # One consistent snapshot for the whole document: each getter
    # would otherwise read its own commit point, and a concurrent
    # delete/write could tear the export (source listed, chunks
    # already gone).
    with store.read_snapshot():
        return _export_ris(store, notebook_id)


def _export_ris(store: Store, notebook_id: int) -> str:
    store.get_notebook(notebook_id)
    entries: list[str] = []
    for src in store.sources_for_notebook(notebook_id):
        date = ((src.added_at or "")[:10].replace("-", "/")) or "unknown"
        ty = _RIS_TYPE.get(src.kind, "GEN")
        lines = [
            f"TY  - {ty}",
            f"TI  - {_ris_escape(src.title)}",
            f"UR  - {_ris_escape(src.origin)}",
        ]
        # AU is one line per author in RIS; meta["author"] follows the
        # BibTeX "A and B" spelling, so split it the same way BibTeX
        # would (v0.2.658).
        author = src.meta.get("author")
        if isinstance(author, str) and author.strip():
            for name in author.split(" and "):
                name = name.strip()
                if name:
                    lines.append(f"AU  - {_ris_escape(name)}")
        # PY (publication year) is the canonical year field reference managers
        # (Zotero, Mendeley) use for author-year citation and sorting — DA is a
        # generic date they don't reliably derive the year from. meta["year"]
        # outranks the ingest timestamp; emit it only when a 4-digit year
        # exists, mirroring the BibTeX `year` field (v0.2.133, meta v0.2.658).
        year = _meta_year(src)
        if year:
            lines.append(f"PY  - {year}")
        lines.append(f"DA  - {date}")
        lines.append("ER  -")
        entries.append("\n".join(lines))
    return "\n\n".join(entries) + ("\n" if entries else "")


def export(store: Store, notebook_id: int, fmt: str = "md") -> str:
    if fmt == "md":
        return export_markdown(store, notebook_id)
    if fmt == "bibtex":
        return export_bibtex(store, notebook_id)
    if fmt == "ris":
        return export_ris(store, notebook_id)
    raise ValueError(f"unknown export format: {fmt!r}")
