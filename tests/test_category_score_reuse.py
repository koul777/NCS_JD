from unittest.mock import patch

from ncs_jd.application import automatic_drafting as drafting
from ncs_jd.application.ncs_source import ScopeCandidate


def test_each_unit_is_normalized_once_across_duties_and_evidence_stays_separate():
    items = [
        ScopeCandidate(
            "분류", "공통", f"C{index}", name, None, "정리",
            major_code="01", middle_code="02", small_code="03", sub_code="04",
            sub_name="사무 행정",
        ) for index, name in enumerate(["문서 작성", "자료 정리"])
    ]
    matches = {item.unit_code: drafting._UnitMatch(item) for item in items}
    terms = tuple(
        drafting._DutyTerm((term,), False, 1.0, frozenset())
        for term in ("사무행정", "문서작성", "자료정리", "정리")
    )
    with patch.object(drafting, "_candidate_fields", wraps=drafting._candidate_fields) as normalize:
        fits = drafting._category_fits(("업무", "업무"), (terms, terms), matches, ())
    assert normalize.call_count == len(items)
    assert fits[0] == fits[1]
    category = ("01", "02", "03", "04")
    assert fits[0][category].matched_terms == tuple(term.aliases[0] for term in terms)
    assert fits[0][category].coverage == 1.0
    assert [[term.hit(item) for term in terms] for item in items] == [
        [1.2, 1.0, 0.0, 0.8], [1.2, 0.0, 1.0, 1.0],
    ]
