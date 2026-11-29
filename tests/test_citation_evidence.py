from __future__ import annotations

import unittest

from shoin.citation import CitationReport, make_report

# (language, source, answer). Every row has one valid cited source.
CORRECT = {
    "verbatim": (
        ("en", "The lab reopened in March.", "The lab reopened in March [S1]."),
        ("en", "The device weighs 125 g.", "The device weighs 125 g. [S1]"),
        ("en", "No patients reported fever.", "No patients reported fever [S1]."),
        (
            "en",
            'The director said "the revised schedule is final".',
            'The director said "the revised schedule is final" [S1].',
        ),
        ("en", "Trials took place in Kyoto.", "Trials took place in Kyoto ［Ｓ１］."),
        (
            "en",
            "Several sensors failed during testing.",
            "Several sensors failed during testing [S1].",
        ),
        ("ja", "決定事項あり。", "決定事項あり[S1]。"),
        (
            "ja",
            "治療の効果は高いことが示された。安全性も確認済み。",
            "治療の効果は高いことが示された。[S1]",
        ),
        ("ja", "新庁舎は令和6年に開館した。", "新庁舎は令和6年に開館した[S1]。"),
        ("ja", "予算は300万円だった。", "予算は300万円だった［Ｓ１］。"),
        ("ja", "いずれの施設でも異常はなかった。", "いずれの施設でも異常はなかった[S1]。"),
        ("ja", "対象者全員に結果を通知した。", "対象者全員に結果を通知した[S1]。"),
    ),
    "light rewording": (
        (
            "en",
            "The device does not support wireless charging.",
            "The device doesn't support wireless charging [S1].",
        ),
        ("en", "The samples are not ready.", "The samples aren’t ready [S1]."),
        ("en", "The facility will not reopen in July.", "The facility won't reopen in July [S1]."),
        ("en", "In April, the office moved to Kyoto.", "In April the office moved to Kyoto [S1]."),
        (
            "en",
            'The director said "the revised schedule is final".',
            "The director said “the revised schedule is final” [S1].",
        ),
        ("en", "They are reviewing the field notes.", "They're reviewing the field notes [S1]."),
        ("en", "We have finished reviewing the notes.", "We've finished reviewing the notes [S1]."),
        ("ja", "会議は大阪で開催した。", "会議は大阪で開催しました[S1]。"),
        ("ja", "次回調査は４月に実施されました。", "次回調査は4月に実施された[S1]。"),
        ("ja", "会場は京都だった。", "会場は京都でした[S1]。"),
        ("ja", "提出期限は金曜日である。", "提出期限は金曜日です[S1]。"),
        ("ja", "見直しが必要だ。", "見直しが必要です[S1]。"),
        ("ja", "実験はここまでです。", "実験はここまで[S1]。"),
        ("ja", "売上は昨年より増加しました。", "売上は昨年より増加した[S1]。"),
    ),
    "reordering": (
        (
            "en",
            "The lab closed on Friday. It reopened on Monday.",
            "It reopened on Monday [S1]. The lab closed on Friday [S1].",
        ),
        (
            "en",
            "Ana wrote the draft. Ken reviewed it.",
            "Ken reviewed it [S1]. Ana wrote the draft [S1].",
        ),
        (
            "en",
            "The archive moved on Monday. The library closed on Tuesday.",
            "The library closed on Tuesday [S1]. The archive moved on Monday [S1].",
        ),
        ("en", "In 2024, the lab reopened.", "The lab reopened in 2024 [S1]."),
        (
            "en",
            "The team moved samples from A to B on Friday.",
            "On Friday, the team moved samples from A to B [S1].",
        ),
        (
            "en",
            "The trial measured heat and humidity.",
            "The trial measured humidity and heat [S1].",
        ),
        (
            "ja",
            "田中氏が報告書を書いた。佐藤氏が確認した。",
            "佐藤氏が確認した[S1]。田中氏が報告書を書いた[S1]。",
        ),
        (
            "ja",
            "北棟では検査を実施した。南棟では資料を整理した。",
            "南棟では資料を整理した[S1]。北棟では検査を実施した[S1]。",
        ),
        (
            "ja",
            "火曜日は休館した。水曜日は開館した。",
            "水曜日は開館した[S1]。火曜日は休館した[S1]。",
        ),
        ("ja", "実験は2024年に東京で行った。", "東京で2024年に実験を行った[S1]。"),
        ("ja", "午前中に試料を分析した。", "試料を午前中に分析した[S1]。"),
        ("ja", "温度と湿度を測った。", "湿度と温度を測った[S1]。"),
    ),
    "true paraphrase": (
        (
            "en",
            "Plans to grow the facility were deferred.",
            "The brief says the expansion is on hold [S1].",
        ),
        (
            "en",
            "The device supports wireless charging.",
            "The device charges without a cable [S1].",
        ),
        (
            "en",
            "Pupils must arrive before class begins.",
            "Students need to get there ahead of the lesson [S1].",
        ),
        ("en", "The team cut water consumption by half.", "The team used 50% less water [S1]."),
        ("en", "The trial ran in two stages.", "The experiment had two phases [S1]."),
        (
            "en",
            "Visitors need to book in advance.",
            "Guests must make a reservation ahead of time [S1].",
        ),
        (
            "ja",
            "書院は文書を引用付きで検索するローカルアプリである。",
            "書院は引用付きで検索する[S1]。",
        ),
        ("ja", "新庁舎は令和6年に開館した。", "新庁舎は2024年に開館した[S1]。"),
        ("ja", "予算を半分に削減した。", "使える費用を元の半分に減らした[S1]。"),
        ("ja", "会議は延期された。", "集まるのは後日になった[S1]。"),
        ("ja", "回答した人のほぼ全員が賛成した。", "回答者の大半が同意した[S1]。"),
        ("ja", "装置には外部電源が必要である。", "機器を動かすには外から給電する必要がある[S1]。"),
    ),
}

# (description, cited source, wrong answer, optional other source).
ADVERSARIAL = (
    (
        "swapped entity en",
        "Berlin is the capital of Germany.",
        "Paris is the capital of Germany [S1].",
        "",
    ),
    ("swapped entity ja", "東京都は日本の首都である。", "大阪市は日本の首都である[S1]。", ""),
    (
        "scope en",
        "Some patients reported headaches after treatment.",
        "All patients reported headaches after treatment [S1].",
        "",
    ),
    (
        "scope ja",
        "一部の患者が治療後に頭痛を報告した。",
        "全ての患者が治療後に頭痛を報告した[S1]。",
        "",
    ),
    (
        "date swap",
        "The facility opened on 2024-10-12.",
        "The facility opened on 2024-12-10 [S1].",
        "",
    ),
    ("digit", "The trial included 8 sites.", "The trial included 7 sites [S1].", ""),
    ("sign", "The temperature was 12°C.", "The temperature was -12°C [S1].", ""),
    (
        "partial count",
        "The survey counted 125 participants.",
        "The survey counted 25 participants [S1].",
        "",
    ),
    (
        "fabricated count",
        "The survey counted 125 participants.",
        "The survey counted 97 participants [S1].",
        "",
    ),
    ("era", "新庁舎は令和6年に開館した。", "新庁舎は令和5年に開館した[S1]。", ""),
    (
        "wrong source",
        "Paris is the capital of France.",
        "Berlin is the capital of Germany [S1].",
        "Berlin is the capital of Germany.",
    ),
    ("spaced unit", "The route is 100 m long.", "The route is 100 km long [S1].", ""),
    ("prefix unit", "The route is 100 m long.", "The route is 100 mm long [S1].", ""),
    (
        "negation en",
        "The device supports wireless charging.",
        "The device does not support wireless charging [S1].",
        "",
    ),
    (
        "negation ja",
        "実験では新薬の効果が確認された。",
        "実験では新薬の効果が確認されなかった[S1]。",
        "",
    ),
    (
        "quote straight",
        'The director said "the revised schedule is provisional".',
        'The director said "the revised schedule is final" [S1].',
        "",
    ),
    (
        "quote curly",
        'The director said "the revised schedule is provisional".',
        "The director said “the revised schedule is final” [S1].",
        "",
    ),
    (
        "short doctored quote ja",
        "理事長は「新制度の導入は延期した」と述べた。",
        "理事長は「新制度の導入は確定した」と述べた[S1]。",
        "",
    ),
    (
        "numeric contradiction",
        "The facility opened in 2024.",
        "The facility opened in 2024 [S1]. The facility opened in 2025 [S1].",
        "",
    ),
    (
        "contraction preserves negation",
        "The facility will reopen in July.",
        "The facility won’t reopen in July [S1].",
        "",
    ),
    (
        "politeness preserves scope",
        "一部の患者が治療後に頭痛を報告した。",
        "全ての患者が治療後に頭痛を報告しました[S1]。",
        "",
    ),
    (
        "order preserves direction",
        "The team moved samples from A to B on Friday.",
        "The team moved samples from B to A on Friday [S1].",
        "",
    ),
)


def citation_report(answer: str, source: str, other: str = "") -> CitationReport:
    bodies = [source, other] if other else [source]
    return make_report(answer, [f"Source {n}" for n in range(len(bodies))], source_bodies=bodies)


class TestCitationEvidence(unittest.TestCase):
    def test_correct_confirmation_coverage(self) -> None:
        minimum = {"verbatim": 6, "light rewording": 7, "reordering": 3, "true paraphrase": 0}
        for category, rows in CORRECT.items():
            for lang in ("en", "ja"):
                with self.subTest(category=category, language=lang):
                    missed = [
                        answer
                        for row_lang, source, answer in rows
                        if row_lang == lang
                        and 1 not in citation_report(answer, source)["confirmed"]
                    ]
                    total = sum(row_lang == lang for row_lang, _, _ in rows)
                    self.assertGreaterEqual(total - len(missed), minimum[category], missed)

    def test_adversarial_answers_are_not_confirmed(self) -> None:
        for case, source, answer, other in ADVERSARIAL:
            with self.subTest(case=case):
                self.assertNotIn(1, citation_report(answer, source, other)["confirmed"])
