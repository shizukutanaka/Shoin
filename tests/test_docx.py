import unittest
from contextlib import redirect_stdout
from io import BytesIO, StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

from shoin.cli import main
from shoin.ingest import IngestError, extract_file
from shoin.pipeline import _NoEmbed, index_source
from shoin.qa import ask, build_context
from shoin.search import retrieve
from shoin.store import Store
from shoin.studio import suggest_questions

NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
PACKAGE_NS = "http://schemas.openxmlformats.org/package/2006"
REL_TYPE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml"


def make_docx(**parts: str) -> bytes:
    with BytesIO() as buffer:
        with ZipFile(buffer, "w", ZIP_DEFLATED) as package:
            package.writestr(
                "[Content_Types].xml",
                f'<Types xmlns="{PACKAGE_NS}/content-types">'
                f'<Default Extension="rels" ContentType="application/vnd.openxmlformats-package'
                f'.relationships+xml"/><Override PartName="/word/document.xml"'
                f' ContentType="{MIME}.document.main+xml"/>'
                + "".join(
                    f'<Override PartName="/word/{part}.xml" ContentType="{MIME}.{part}+xml"/>'
                    for part in parts if part != "document"
                )
                + "</Types>",
            )
            package.writestr(
                "_rels/.rels",
                f'<Relationships xmlns="{PACKAGE_NS}/relationships">'
                f'<Relationship Id="r1" Type="{REL_TYPE}/officeDocument"'
                ' Target="word/document.xml"/></Relationships>',
            )
            package.writestr(
                "word/_rels/document.xml.rels",
                f'<Relationships xmlns="{PACKAGE_NS}/relationships">'
                + "".join(
                    f'<Relationship Id="r{i}" Type="{REL_TYPE}/{part}" Target="{part}.xml"/>'
                    for i, part in enumerate(parts, 1) if part != "document"
                )
                + "</Relationships>",
            )
            for part, xml in parts.items():
                package.writestr(f"word/{part}.xml", xml)
        return buffer.getvalue()


def sample_docx() -> bytes:
    return make_docx(
        document=f'<w:document xmlns:w="{NS}"><w:body>'
        '<w:p><w:pPr><w:pStyle w:val="LocalHeading"/></w:pPr><w:r><w:t>防災計画</w:t></w:r></w:p>'
        '<w:p><w:r><w:ruby><w:rubyPr><w:rubyAlign w:val="center"/><w:hps w:val="10"/>'
        '<w:hpsRaise w:val="22"/><w:hpsBaseText w:val="22"/><w:lid w:val="ja-JP"/>'
        '</w:rubyPr><w:rt><w:r><w:t>ひなんけいろ</w:t></w:r></w:rt>'
        '<w:rubyBase><w:r><w:t>避難経路</w:t></w:r></w:rubyBase></w:ruby>'
        '<w:t>は北階段です。</w:t><w:footnoteReference w:id="1"/></w:r></w:p>'
        '<w:tbl><w:tblPr/><w:tblGrid><w:gridCol w:w="2000"/><w:gridCol w:w="2000"/></w:tblGrid>'
        '<w:tr><w:tc><w:p><w:r><w:t>集合場所</w:t></w:r></w:p></w:tc>'
        '<w:tc><w:p><w:r><w:t>中央広場です。</w:t></w:r></w:p></w:tc></w:tr></w:tbl>'
        '<w:p><w:r><w:t>連絡先は管理課です。</w:t><w:endnoteReference w:id="2"/></w:r></w:p>'
        '</w:body></w:document>',
        styles=f'<w:styles xmlns:w="{NS}"><w:style w:type="paragraph" w:styleId="LocalHeading">'
        '<w:name w:val="heading 1"/><w:pPr><w:outlineLvl w:val="0"/></w:pPr></w:style></w:styles>',
        footnotes=f'<w:footnotes xmlns:w="{NS}"><w:footnote w:id="1">'
        '<w:p><w:r><w:t>非常口は西側です。</w:t></w:r></w:p></w:footnote></w:footnotes>',
        endnotes=f'<w:endnotes xmlns:w="{NS}"><w:endnote w:id="2">'
        '<w:p><w:r><w:t>予備出口は東側です。</w:t></w:r></w:p></w:endnote></w:endnotes>',
    )


def sample_section_docx() -> bytes:
    return make_docx(
        document=f'<w:document xmlns:w="{NS}" xmlns:r="{REL_TYPE}"><w:body>'
        '<w:p><w:r><w:t>巡回点検の記録は管理課に提出してください。</w:t></w:r></w:p>'
        '<w:p><w:pPr><w:sectPr><w:headerReference w:type="default" r:id="r2"/>'
        '</w:sectPr></w:pPr></w:p>'
        '<w:p><w:r><w:t>夜間の提出は翌朝に確認します。</w:t></w:r></w:p>'
        '<w:sectPr><w:headerReference w:type="default" r:id="r2"/>'
        '<w:footerReference w:type="default" r:id="r3"/></w:sectPr></w:body></w:document>',
        header=f'<w:hdr xmlns:w="{NS}"><w:p><w:r>'
        '<w:t>非常用発電機の鍵は北口防災室にあります。</w:t></w:r></w:p></w:hdr>',
        footer=f'<w:ftr xmlns:w="{NS}"><w:p><w:r>'
        '<w:t>停電時の緊急連絡は守衛室です。</w:t></w:r></w:p></w:ftr>',
        unused=f'<w:hdr xmlns:w="{NS}"><w:p><w:r>'
        '<w:t>旧版の鍵は中央倉庫にあります。</w:t></w:r></w:p></w:hdr>',
    )


class CitationReplay(_NoEmbed):
    def chat(self, messages: list[dict[str, str]], temperature: float = 0.2) -> str:
        return "避難経路は北階段です。[S1]"


class TestDocx(unittest.TestCase):
    def test_offline_citations_keep_word_and_markdown_headings_separate(self) -> None:
        sections = (
            ("日中の手順", "受付窓口は管理課です。"),
            ("夜間の手順", "受付窓口は守衛室です。"),
        )
        word = "".join(
            '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr>'
            f'<w:r><w:t>{heading}</w:t></w:r></w:p>'
            f'<w:p><w:r><w:t>{body}</w:t></w:r></w:p>'
            for heading, body in sections
        )
        markdown = "\n\n".join(f"# {heading}\n\n{body}" for heading, body in sections)
        for suffix, data in (
            ("docx", make_docx(
                document=f'<w:document xmlns:w="{NS}"><w:body>{word}</w:body></w:document>',
            )),
            ("md", markdown.encode("utf-8")),
        ):
            with self.subTest(suffix=suffix), TemporaryDirectory() as tmp:
                path = Path(tmp) / f"引継ぎ資料.{suffix}"
                path.write_bytes(data)
                with Store(":memory:") as store:
                    nb = store.create_notebook("施設管理")
                    index_source(store, nb.id, str(path))
                    llm = _NoEmbed()
                    answer = ask(store, llm, nb.id, "守衛室", k=1, persist=False)
                    self.assertEqual(answer.report["source_contexts"], {"S1": "夜間の手順"})
                    self.assertNotIn("管理課", answer.report["source_excerpts"]["S1"])
                    hits = retrieve(store, nb.id, "受付窓口", k=2)
                    excerpt = build_context(store, hits).source_bodies[0]
                    for heading, body in sections:
                        self.assertIn(f"§ {heading}\n# {heading}\n\n{body}", excerpt)

    def test_offline_questions_use_word_headings_and_return_evidence(self) -> None:
        contact = "夜間の緊急連絡先は守衛室の内線３１７です。"
        intro = "指定された経路を回り、点検結果を記録簿に記入してください。" * 8
        with TemporaryDirectory() as tmp, Store(":memory:") as store:
            path = Path(tmp) / "引継ぎ資料.docx"
            path.write_bytes(make_docx(document=(
                f'<w:document xmlns:w="{NS}"><w:body>'
                '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr>'
                '<w:r><w:t>巡回手順</w:t></w:r></w:p>'
                f'<w:p><w:r><w:t>{intro}</w:t></w:r></w:p>'
                '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr>'
                '<w:r><w:t>夜間の緊急連絡先</w:t></w:r></w:p>'
                f'<w:p><w:r><w:t>{contact}</w:t></w:r></w:p></w:body></w:document>'
            )))
            nb = store.create_notebook("施設管理").id
            source = index_source(store, nb, str(path)).source
            llm = _NoEmbed()
            with patch.dict("os.environ", {"SHOIN_LANG": "ja"}):
                questions = suggest_questions(store, llm, nb)
                self.assertEqual(
                    questions, ["「巡回手順」とは何ですか", "「夜間の緊急連絡先」とは何ですか"],
                )
                answer = ask(store, llm, nb, questions[1], persist=False)
                self.assertTrue(answer.degraded)
                self.assertEqual(answer.report["source_id_map"], {"S1": source.id})
                self.assertIn(contact, answer.report["source_excerpts"]["S1"])

                plain = Path(tmp) / "受付簿.docx"
                plain.write_bytes(make_docx(document=(
                    f'<w:document xmlns:w="{NS}"><w:body>'
                    '<w:p><w:r><w:t>受付で記録を確認します。</w:t></w:r></w:p>'
                    '</w:body></w:document>'
                )))
                index_source(store, nb, str(plain))
                self.assertIn("「受付簿.docx」とは何ですか", suggest_questions(store, llm, nb))

    def test_word_compatibility_choices_do_not_cite_inactive_text_boxes(self) -> None:
        mc = "http://schemas.openxmlformats.org/markup-compatibility/2006"
        shapes = "http://schemas.microsoft.com/office/word/2010/wordprocessingShape"
        current = "非常用発電機の鍵は北口防災室にあります。"
        stale = "非常用発電機の鍵は中央倉庫にあります。"
        fallback = "停電時の緊急連絡は守衛室です。"

        def box(text: str) -> str:
            return f"<w:txbxContent><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:txbxContent>"

        with TemporaryDirectory() as tmp, Store(":memory:") as store:
            path = Path(tmp) / "夜間点検手順.docx"
            path.write_bytes(make_docx(document=(
                f'<w:document xmlns:w="{NS}" xmlns:mc="{mc}" xmlns:shape="{shapes}"'
                ' xmlns:future="urn:unsupported" xmlns:v="urn:schemas-microsoft-com:vml">'
                '<w:body><w:p><w:r><mc:AlternateContent>'
                '<mc:Choice Requires="shape" xmlns:shape="urn:shadowed">'
                f'{box("互換性のない案内")}</mc:Choice>'
                f'<mc:Choice Requires="shape"><w:drawing><shape:wsp><shape:txbx>{box(current)}'
                '</shape:txbx></shape:wsp></w:drawing></mc:Choice>'
                f'<mc:Choice Requires="shape">{box("第２候補")}</mc:Choice>'
                f'<mc:Fallback><w:pict><v:shape><v:textbox>{box(stale)}'
                '</v:textbox></v:shape></w:pict></mc:Fallback></mc:AlternateContent></w:r></w:p>'
                '<w:p><w:r><mc:AlternateContent><mc:Choice Requires="shape future">'
                f'{box("未対応形式の記述")}</mc:Choice><mc:Fallback>{box(fallback)}'
                '</mc:Fallback></mc:AlternateContent></w:r></w:p></w:body></w:document>'
            )))
            self.assertEqual(extract_file(path).text, current + "\n\n" + fallback)
            nb = store.create_notebook("夜間点検")
            index_source(store, nb.id, str(path))
            answer = ask(store, _NoEmbed(), nb.id, "非常用発電機の鍵", k=1, persist=False)
            self.assertIn("[S1]", answer.text)
            self.assertIn(current, answer.text)
            self.assertNotIn(stale, answer.text)
            self.assertEqual(retrieve(store, nb.id, "中央倉庫", k=1), [])

    def test_tracked_table_row_deletion_does_not_enter_japanese_search(self) -> None:
        with TemporaryDirectory() as tmp, Store(":memory:") as store:
            path = Path(tmp) / "非常時連絡網.docx"
            path.write_bytes(make_docx(
                document=f'<w:document xmlns:w="{NS}"><w:body><w:tbl>'
                '<w:tr><w:trPr><w:del w:id="1" w:author="総務"/></w:trPr>'
                '<w:tc><w:p><w:r><w:t>廃止連絡先は第一管理室です。</w:t>'
                '<w:footnoteReference w:id="1"/></w:r></w:p></w:tc></w:tr>'
                '<w:tr><w:trPr><w:ins w:id="2" w:author="総務"/></w:trPr>'
                '<w:tc><w:p><w:r><w:t>最新連絡先は夜間受付です。</w:t></w:r></w:p></w:tc></w:tr>'
                '<w:tr><w:trPr><w:trPrChange w:id="3" w:author="総務">'
                '<w:trPr><w:del w:id="4" w:author="総務"/></w:trPr></w:trPrChange></w:trPr>'
                '<w:tc><w:p><w:r><w:t>連絡は内線へ。</w:t></w:r></w:p></w:tc></w:tr>'
                '</w:tbl></w:body></w:document>',
                footnotes=f'<w:footnotes xmlns:w="{NS}"><w:footnote w:id="1">'
                '<w:p><w:r><w:t>廃止済みの内線番号。</w:t></w:r></w:p></w:footnote></w:footnotes>',
            ))
            current = "最新連絡先は夜間受付です。"
            self.assertEqual(extract_file(path).text, current + "\n\n連絡は内線へ。")
            nb = store.create_notebook("防災")
            index_source(store, nb.id, str(path))
            self.assertEqual(retrieve(store, nb.id, "第一管理室", k=1), [])
            [hit] = retrieve(store, nb.id, "夜間受付", k=1)
            self.assertIn(current, hit.text)
            self.assertNotIn("廃止", hit.text)

    def test_offline_citation_preserves_word_table_row_values(self) -> None:
        with TemporaryDirectory() as tmp, Store(":memory:") as store:
            path = Path(tmp) / "設備連絡網.docx"
            path.write_bytes(make_docx(document=(
                f'<w:document xmlns:w="{NS}"><w:body>'
                '<w:p><w:r><w:t>設備連絡網</w:t></w:r></w:p><w:tbl>'
                '<w:tr><w:tc><w:p><w:r><w:t>夜間の設備故障</w:t></w:r></w:p></w:tc>'
                '<w:tc><w:p/></w:tc>'
                '<w:tc><w:p><w:r><w:t>守衛室</w:t></w:r></w:p>'
                '<w:p><w:r><w:t>内線３１７</w:t></w:r></w:p></w:tc></w:tr>'
                '<w:tr><w:tc><w:p><w:r><w:t>日中の設備故障</w:t></w:r></w:p></w:tc>'
                '<w:tc><w:p><w:r><w:t>管理課の内線２０１</w:t></w:r></w:p></w:tc></w:tr>'
                '</w:tbl><w:p><w:r><w:t>連絡後に記録してください。</w:t></w:r></w:p>'
                '</w:body></w:document>'
            )))
            row = "夜間の設備故障 | 守衛室 内線３１７"
            nb = store.create_notebook("施設管理")
            index_source(store, nb.id, str(path))
            answer = ask(store, _NoEmbed(), nb.id, "夜間の設備故障", k=1, persist=False)
            self.assertTrue(answer.degraded)
            self.assertIn(row, answer.report["source_excerpts"]["S1"])
            self.assertEqual(extract_file(path).text.split("\n\n"), [
                "設備連絡網", row, "日中の設備故障 | 管理課の内線２０１",
                "連絡後に記録してください。",
            ])

    def test_cli_import_search_and_cite_japanese_docx(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "防災.docx"
            path.write_bytes(sample_docx())
            ex = extract_file(path)
            self.assertEqual(ex.text.split("\n\n"), [
                "# 防災計画", "避難経路は北階段です。", "集合場所 | 中央広場です。",
                "連絡先は管理課です。", "## Footnotes", "非常口は西側です。",
                "## Endnotes", "予備出口は東側です。",
            ])
            db = Path(tmp) / "index.sqlite3"
            with Store(db) as store:
                nb = store.create_notebook("防災")
            llm = CitationReplay()
            with redirect_stdout(StringIO()):
                self.assertEqual(main(["--db", str(db), "add", str(nb.id), tmp], llm=llm), 0)
            with Store(db) as store:
                [src] = store.sources_for_notebook(nb.id)
                self.assertEqual((src.kind, src.title), ("docx", path.name))
                for q, text in (
                    ("避難経路", "避難経路は北階段です。"),
                    ("中央広場", "中央広場です。"),
                    ("非常口", "非常口は西側です。"),
                    ("予備出口", "予備出口は東側です。"),
                ):
                    with self.subTest(query=q):
                        hits = retrieve(store, nb.id, q, k=1)
                        self.assertEqual(hits[0].source_id, src.id)
                        self.assertIn(text, hits[0].text)
                answer = ask(store, llm, nb.id, "避難経路", k=1)
                self.assertIn(1, answer.report.get("confirmed", []))
                self.assertEqual(answer.hits[0].source_id, src.id)
                self.assertIn("避難経路は北階段です。", answer.hits[0].text)

    def test_section_headers_and_footers_are_searchable_once(self) -> None:
        header = "非常用発電機の鍵は北口防災室にあります。"
        footer = "停電時の緊急連絡は守衛室です。"
        with TemporaryDirectory() as tmp, Store() as store:
            path = Path(tmp) / "夜間点検手順.docx"
            path.write_bytes(sample_section_docx())
            self.assertEqual(extract_file(path).text.split("\n\n"), [
                "巡回点検の記録は管理課に提出してください。",
                "夜間の提出は翌朝に確認します。",
                "## Headers", header, "## Footers", footer,
            ])
            nb = store.create_notebook("夜間点検")
            index_source(store, nb.id, str(path))
            for query, passage in (("非常用発電機の鍵", header), ("停電時の緊急連絡", footer)):
                with self.subTest(query=query):
                    answer = ask(store, _NoEmbed(), nb.id, query, k=1, persist=False)
                    self.assertIn("[S1]", answer.text)
                    self.assertIn(passage, answer.text)
                    self.assertNotIn("中央倉庫", answer.text)

    def test_docx_section_rejects_external_header_relationship(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "夜間点検手順.docx"
            with ZipFile(BytesIO(sample_section_docx())) as source, ZipFile(path, "w") as target:
                for name in source.namelist():
                    data = source.read(name)
                    if name == "word/_rels/document.xml.rels":
                        data = data.replace(
                            b'Target="header.xml"',
                            b'Target="https://example.test/header.xml" TargetMode="External"',
                        )
                    target.writestr(name, data)
            with self.assertRaises(IngestError) as raised:
                extract_file(path)
            self.assertEqual(raised.exception.code, "INGEST_PARSE_FAILED")

    def test_docx_invalid_parts_and_dtd_are_rejected(self) -> None:
        incomplete_package = BytesIO()
        with ZipFile(incomplete_package, "w") as package:
            package.writestr(
                "word/document.xml",
                f'<w:document xmlns:w="{NS}"><w:body><w:p><w:r><w:t>本文</w:t>'
                '</w:r></w:p></w:body></w:document>',
            )
        cases = (
            (b"not a ZIP", "INGEST_PARSE_FAILED"),
            (incomplete_package.getvalue(), "INGEST_PARSE_FAILED"),
            (bytes.fromhex("D0CF11E0A1B11AE1"), "INGEST_DOCX_ENCRYPTED"),
            (make_docx(document="<broken"), "INGEST_PARSE_FAILED"),
            (make_docx(styles="<styles/>"), "INGEST_PARSE_FAILED"),
            (
                make_docx(document=f'<!DOCTYPE document><w:document xmlns:w="{NS}">'
                          '<w:body /></w:document>'),
                "INGEST_PARSE_FAILED",
            ),
        )
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "document.docx"
            for data, code in cases:
                with self.subTest(code=code, size=len(data)):
                    path.write_bytes(data)
                    with self.assertRaises(IngestError) as cm:
                        extract_file(path)
                    self.assertEqual(cm.exception.code, code)

    def test_docx_combined_xml_size_is_bounded_before_reading_large_part(self) -> None:
        data = make_docx(
            document=f'<w:document xmlns:w="{NS}"><w:body>{" " * 2050}</w:body></w:document>',
            styles=f'<w:styles xmlns:w="{NS}">{" " * 2050}</w:styles>',
        )
        with TemporaryDirectory() as tmp, patch("shoin.ingest.MAX_UPLOAD_BYTES", 4096):
            path = Path(tmp) / "document.docx"
            path.write_bytes(data)
            self.assertLess(len(data), 4096)
            with self.assertRaises(IngestError) as cm:
                extract_file(path)
            self.assertEqual(cm.exception.code, "INGEST_FILE_TOO_LARGE")
