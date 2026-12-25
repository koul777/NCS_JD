from __future__ import annotations

from dataclasses import asdict, fields

import pytest

from ncs_jd.application.announcement_extraction import extract_announcement
from ncs_jd.application.document_parser import (
    DocumentMetadata,
    ParseQualitySummary,
    ParsedBlock,
    ParsedDocument,
    SourceLocator,
)


def _document(*blocks: ParsedBlock, markdown: str = "") -> ParsedDocument:
    return ParsedDocument(
        source_name="채용공고.pdf",
        document_format="pdf",
        markdown=markdown or "\n".join(block.markdown for block in blocks),
        blocks=tuple(blocks),
        metadata=DocumentMetadata(page_count=3),
        quality=ParseQualitySummary(
            total_blocks=len(blocks),
            text_blocks=len(blocks),
            table_blocks=sum(block.block_type == "table" for block in blocks),
            page_count=3,
            character_count=sum(len(block.markdown) for block in blocks),
            warning_count=0,
            status="good" if blocks else "empty",
        ),
    )


def _block(
    index: int,
    block_type: str,
    *,
    text: str = "",
    markdown: str = "",
    rows: tuple[tuple[str, ...], ...] = (),
    page: int = 1,
) -> ParsedBlock:
    return ParsedBlock(
        locator=SourceLocator(f"block-{index + 1:04d}", index, page),
        block_type=block_type,  # type: ignore[arg-type]
        text=text,
        markdown=markdown,
        table_rows=rows,
    )


def test_multi_role_table_is_split_deterministically() -> None:
    document = _document(
        _block(
            0,
            "table",
            page=2,
            rows=(
                ("채용분야", "담당업무", "지원자격", "우대사항", "NCS 세분류"),
                ("인사", "채용계획 수립\n면접 운영", "관련 분야 경력", "자격증 소지자", "인사·조직"),
                ("홍보", "보도자료 작성", "학력 제한 없음", "공공기관 경험", "PR"),
            ),
        )
    )

    first = extract_announcement(document)
    second = extract_announcement(document)

    assert first == second
    assert [candidate.candidate_id for candidate in first.role_candidates] == ["role-001", "role-002"]
    assert [candidate.role_title.text for candidate in first.role_candidates if candidate.role_title] == ["인사", "홍보"]
    assert [item.text for item in first.role_candidates[0].duties] == ["채용계획 수립", "면접 운영"]
    assert first.role_candidates[0].ncs_subcategory_candidates[0].text == "인사·조직"
    assert all(item.source_locator.block_id == "block-0001" for item in first.role_candidates[0].duties)
    assert all(item.source_locator.page_number == 2 for item in first.role_candidates[0].duties)
    assert "multiple_roles_review_required" in {flag.code for flag in first.review_flags}


def test_split_heading_and_markdown_only_table_extracts_role_and_duties() -> None:
    document = _document(
        _block(0, "heading", text="채용 분야", markdown="### 채용 분야"),
        _block(1, "heading", text="및 담당 업무", markdown="### 및 담당 업무"),
        _block(
            2,
            "table",
            markdown=(
                "| 직종 | 직급 | 채용인원 | 담당 업무 | 채용예정일 |\n"
                "| --- | --- | --- | --- | --- |\n"
                "| 기능직<br>(전기) | 5등급<br>(부기능원) | 1명 | "
                "◦ 전기 관련 설비 점검<br>◦ 전기시설물 유지 보수 업무 | 2026.01.01. |"
            ),
        ),
    )

    result = extract_announcement(document)

    assert len(result.role_candidates) == 1
    candidate = result.role_candidates[0]
    assert candidate.role_title is not None
    assert candidate.role_title.text == "기능직 (전기)"
    assert [item.text for item in candidate.duties] == [
        "전기 관련 설비 점검",
        "전기시설물 유지 보수 업무",
    ]
    assert "duties_missing" not in {flag.code for flag in result.review_flags}


def test_paragraph_sections_preserve_source_locator_and_review_requirement() -> None:
    document = _document(
        _block(0, "heading", text="채용분야: 기록물관리", markdown="## 채용분야: 기록물관리", page=1),
        _block(1, "heading", text="주요업무", markdown="## 주요업무", page=2),
        _block(2, "list", text="기록물 분류", markdown="- 기록물 분류\n- 이관 계획 수립", page=2),
        _block(3, "paragraph", text="NCS 세분류: 기록물관리", markdown="NCS 세분류: 기록물관리", page=3),
    )

    result = extract_announcement(document)
    candidate = result.role_candidates[0]

    assert candidate.role_title is not None
    assert candidate.role_title.text == "기록물관리"
    assert [item.text for item in candidate.duties] == ["기록물 분류", "이관 계획 수립"]
    assert candidate.duties[0].source_locator == SourceLocator("block-0003", 2, 2)
    assert candidate.duties[0].extraction_method == "heading_section"
    assert candidate.duties[0].review_required is True
    assert candidate.ncs_subcategory_candidates[0].source_locator.page_number == 3


def test_pdf_style_qualification_and_preference_sections_stop_at_numbered_heading() -> None:
    text = """응시 자격 요건
◦ 전기 분야 기능사 이상의 자격증 소지자
가점 및 우대 사항
◦ 장애인
3
근무 조건
◦ 주 5일 근무
"""
    result = extract_announcement(
        _document(_block(0, "paragraph", text=text, markdown=text))
    )

    candidate = result.role_candidates[0]
    assert [item.text for item in candidate.qualifications] == [
        "전기 분야 기능사 이상의 자격증 소지자"
    ]
    assert [item.text for item in candidate.preferences] == ["장애인"]


def test_role_with_empty_duties_gets_review_flag() -> None:
    document = _document(
        _block(
            0,
            "table",
            rows=(("채용분야", "지원자격"), ("전산", "관련 자격증 소지자")),
        )
    )

    result = extract_announcement(document)

    assert len(result.role_candidates) == 1
    assert result.role_candidates[0].duties == ()
    assert any(
        flag.code == "duties_missing" and flag.role_candidate_id == "role-001"
        for flag in result.review_flags
    )


def test_attachment_reference_only_and_empty_document_are_flagged() -> None:
    attachment = _document(
        _block(0, "heading", text="담당업무", markdown="## 담당업무"),
        _block(1, "paragraph", text="붙임 참조", markdown="붙임 참조"),
    )
    empty = _document(markdown="")

    attachment_result = extract_announcement(attachment)
    empty_result = extract_announcement(empty)

    assert "attachment_reference_only" in {flag.code for flag in attachment_result.review_flags}
    assert "duties_missing" in {flag.code for flag in attachment_result.review_flags}
    assert empty_result.role_candidates == ()
    assert "announcement_empty" in {flag.code for flag in empty_result.review_flags}


def test_extraction_contract_has_no_automatic_approval_fields() -> None:
    document = _document(
        _block(0, "paragraph", text="채용분야: 인사", markdown="채용분야: 인사"),
        _block(1, "paragraph", text="담당업무: 채용 운영", markdown="담당업무: 채용 운영"),
    )
    result = extract_announcement(document)
    serialized = asdict(result)
    forbidden = {"reviewed", "accepted", "human_reviewed", "approved", "approval_status"}

    assert forbidden.isdisjoint({field.name for field in fields(type(result.role_candidates[0]))})
    assert not any(token in repr(serialized) for token in forbidden)
    assert result.role_candidates[0].duties[0].review_required is True


def test_pasted_posting_preserves_reason_qualifications_and_preferences() -> None:
    text = """채용 사유
구성원의 인권보호와 폭력 예방을 위한 상담·교육 실무 인력이 필요함.
담당 업무
- 고충상담활동
- 예방교육 및 홍보 업무
- 사건 조사 및 처리 업무
- 기타 소속부서에서 부여한 각종 업무
채용 조건
(자격 조건)
- 관련 분야 석사학위 취득자
- 관련 분야 학사학위 취득 후 2년 이상 관련 경력 있는 자
우대 사항
- 상담심리사 2급 이상 소지자
- 외국어(영어) 능통자
"""
    result = extract_announcement(
        _document(_block(0, "paragraph", text=text, markdown=text))
    )

    candidate = result.role_candidates[0]
    assert candidate.role_title is None
    assert [item.text for item in candidate.recruitment_reasons] == [
        "구성원의 인권보호와 폭력 예방을 위한 상담·교육 실무 인력이 필요함."
    ]
    assert [item.text for item in candidate.duties][-1] == "기타 소속부서에서 부여한 각종 업무"
    assert [item.text for item in candidate.qualifications] == [
        "관련 분야 석사학위 취득자",
        "관련 분야 학사학위 취득 후 2년 이상 관련 경력 있는 자",
    ]
    assert [item.text for item in candidate.preferences] == [
        "상담심리사 2급 이상 소지자",
        "외국어(영어) 능통자",
    ]


def _pasted(text: str):
    return extract_announcement(_document(_block(0, "paragraph", text=text, markdown=text)))


def _texts(items) -> list[str]:
    return [item.text for item in items]


@pytest.mark.parametrize(
    ("heading", "item"),
    [
        ("□ {}", " ○ {}"),
        ("■ {}", " · {}"),
        ("1. {}", "  가. {}"),
        ("◎ {}", "ㅇ {}"),
        ("[{}]", "- {}"),
        ("【{}】", "① {}"),
        ("○ {}(상세)", " - {}"),
        ("&nbsp;□ {}", "\u200b- {}"),
    ],
)
def test_headings_and_items_are_read_with_the_markers_postings_use(heading: str, item: str) -> None:
    text = "\n".join(
        [
            heading.format("담당업무"),
            item.format("시설 예약 관리"),
            item.format("비품 구매"),
            heading.format("지원자격"),
            item.format("관련 경력 2년 이상"),
            heading.format("근무조건"),
            item.format("주 40시간 근무"),
            heading.format("전형절차"),
            item.format("서류전형"),
        ]
    )

    candidate = _pasted(text).role_candidates[0]

    assert _texts(candidate.duties) == ["시설 예약 관리", "비품 구매"]
    assert _texts(candidate.qualifications) == ["관련 경력 2년 이상"]
    assert candidate.preferences == ()


def test_conditions_after_a_section_do_not_become_duties_or_qualifications() -> None:
    result = _pasted(
        "담당업무\n민원 접수\n근무지: 본관 3층\n지원자격\n고졸 이상\n"
        "근무시간 09:00~18:00\n문의처: 총무과 02-000-0000\n"
    )

    candidate = result.role_candidates[0]
    assert _texts(candidate.duties) == ["민원 접수"]
    assert _texts(candidate.qualifications) == ["고졸 이상"]


def test_duties_named_like_posting_sections_are_kept() -> None:
    result = _pasted(
        "담당업무\n- 급여\n- 근무시간 관리\n- 직무 분석\n- 제출서류 검토\n지원자격\n- 학사 이상\n"
    )

    assert _texts(result.role_candidates[0].duties) == [
        "급여",
        "근무시간 관리",
        "직무 분석",
        "제출서류 검토",
    ]


def test_ambiguous_line_left_out_of_duties_is_reported() -> None:
    result = _pasted("담당업무\n비품 관리\n\n급여\n\n지원자격\n학사 이상\n")

    flags = {flag.code: flag.message for flag in result.review_flags}
    assert _texts(result.role_candidates[0].duties) == ["비품 관리"]
    assert "급여" in flags["section_skipped"]


def test_wrapped_duty_page_number_and_inline_numbering() -> None:
    wrapped = _pasted(
        "담당업무\n- 국제학술회의 개최를 위한 행사장 섭외 및\n  참가자 등록 관리\n- 3 -\n- 회의록 작성\n"
    )
    inline = _pasted("담당업무: 1) 방문객 안내 2) 주차권 발급\n")

    assert _texts(wrapped.role_candidates[0].duties) == [
        "국제학술회의 개최를 위한 행사장 섭외 및 참가자 등록 관리",
        "회의록 작성",
    ]
    assert _texts(inline.role_candidates[0].duties) == ["방문객 안내", "주차권 발급"]


def test_numbers_that_belong_to_a_duty_are_not_taken_as_markers() -> None:
    result = _pasted("담당업무\n- 1.5톤 차량 운전\n- 3D 모델 제작\n")

    assert _texts(result.role_candidates[0].duties) == ["1.5톤 차량 운전", "3D 모델 제작"]


def test_pasted_tab_table_and_grade_line_keep_one_role_each() -> None:
    table = _pasted("채용분야\t담당업무\t자격요건\n행정직\t이사회 운영\t경력 1년\n전산직\t보안 점검\t기사\n")
    grade = _pasted("채용분야: 행정직\n직급: 7급 상당\n담당업무\n- 공문서 접수\n")

    assert [
        (role.role_title.text, _texts(role.duties), _texts(role.qualifications))
        for role in table.role_candidates
    ] == [("행정직", ["이사회 운영"], ["경력 1년"]), ("전산직", ["보안 점검"], ["기사"])]
    assert [role.role_title.text for role in grade.role_candidates] == ["행정직"]


def test_conditions_inside_a_duty_list_are_left_out_and_reported() -> None:
    result = _pasted(
        "담당업무\n- 문서 작성\n- 근무지\n  서울 본원\n- 급여: 회사 내규에 따름\n- 회의 준비\n"
    )

    flags = {flag.code: flag.message for flag in result.review_flags}
    assert _texts(result.role_candidates[0].duties) == ["문서 작성", "회의 준비"]
    assert "근무지" in flags["section_skipped"]
    assert "급여: 회사 내규에 따름" in flags["section_skipped"]


def test_unmarked_duty_and_same_marker_heading_do_not_end_the_list() -> None:
    unmarked = _pasted("담당업무\n- 민원 접수\n전화 응대\n- 기록물 관리\n기관 소개\n- 2001년 설립\n")
    flat = _pasted("- 담당업무\n- 문의: 민원 답변\n- 문서 작성\n")

    assert _texts(unmarked.role_candidates[0].duties) == ["민원 접수", "전화 응대", "기록물 관리"]
    assert _texts(flat.role_candidates[0].duties) == ["문의: 민원 답변", "문서 작성"]


def test_job_category_after_finished_duties_starts_another_role() -> None:
    result = _pasted("채용분야: 행정직\n담당업무: 문서 작성\n직종: 전산직\n담당업무: 서버 운영\n")

    assert [
        (role.role_title.text, _texts(role.duties)) for role in result.role_candidates
    ] == [("행정직", ["문서 작성"]), ("전산직", ["서버 운영"])]


def test_numbered_official_posting_and_nested_requirement_headings() -> None:
    result = _pasted(
        "1. 채용분야 및 인원\n  가. 채용분야: 행정직\n2. 담당업무\n  가. 예산 편성\n"
        "3. 응시자격\n  가. 필수\n    - 학사 이상\n  나. 우대\n    - 관련 경력자\n4. 전형방법\n  가. 서류전형\n"
    )

    assert len(result.role_candidates) == 1
    candidate = result.role_candidates[0]
    assert candidate.role_title.text == "행정직"
    assert _texts(candidate.duties) == ["예산 편성"]
    assert _texts(candidate.qualifications) == ["학사 이상"]
    assert _texts(candidate.preferences) == ["관련 경력자"]


def test_item_after_a_nested_heading_returns_to_the_section() -> None:
    candidate = _pasted(
        "3. 응시자격\n  가. 공통 자격요건\n    - 결격사유가 없는 사람\n  나. 행정 경력 2년 이상\n"
        "  다. 운전면허 소지자\n4. 전형방법\n  가. 서류전형\n"
    ).role_candidates[0]

    assert _texts(candidate.qualifications) == [
        "결격사유가 없는 사람",
        "행정 경력 2년 이상",
        "운전면허 소지자",
    ]


def test_labels_joined_by_slashes_on_one_line_are_read_separately() -> None:
    candidate = _pasted(
        "직무명: 안내원 / 담당업무: 방문객 안내 / 자격요건: 고졸 이상 / 근무지: 본관\n"
    ).role_candidates[0]
    kept = _pasted("담당업무: 접수 / 심사 / 발표 안내\n").role_candidates[0]

    assert candidate.role_title.text == "안내원"
    assert _texts(candidate.duties) == ["방문객 안내"]
    assert _texts(candidate.qualifications) == ["고졸 이상"]
    assert _texts(kept.duties) == ["접수 / 심사 / 발표 안내"]


def test_sentence_under_a_short_duty_is_kept_as_its_explanation() -> None:
    candidate = _pasted("담당업무\n1. 통계 관리\n   조사표를 만들고 정리합니다\n").role_candidates[0]

    assert _texts(candidate.duties) == ["통계 관리: 조사표를 만들고 정리합니다"]


def test_skipped_line_with_a_phone_number_is_reported_without_it() -> None:
    result = _pasted("담당업무\n- 문서 작성\n인사팀 홍길동 02-0000-0000\n지원자격\n- 학사 이상\n")

    message = {flag.code: flag.message for flag in result.review_flags}["section_skipped"]
    assert _texts(result.role_candidates[0].duties) == ["문서 작성"]
    assert "연락처가 적힌 줄" in message
    assert "0000" not in message and "홍길동" not in message


@pytest.mark.parametrize(
    ("duty", "qualification", "other"),
    [
        ("📝 주요 업무", "🙋 이런 분을 찾아요", "☕ 우리 팀은 이렇게 지내요"),
        ("담당하실 업무는 다음과 같습니다.", "지원 자격은 아래와 같습니다.", "근무 조건은 다음과 같습니다."),
        ("Key Responsibilities:", "Minimum Qualifications:", "Benefits:"),
        ("What you'll do", "Requirements", "How to Apply"),
        ("담당업무: 아래와 같음", "응시자격: 다음과 같음", "근무시간"),
    ],
)
def test_picture_sentence_and_english_headings_open_the_same_sections(
    duty: str, qualification: str, other: str
) -> None:
    candidate = _pasted(
        f"직무명: 안내원\n{duty}\n- 방문객 안내\n- 전화 응대\n{qualification}\n- 안내 경력 1년\n{other}\n- 주 5일\n"
    ).role_candidates[0]

    assert _texts(candidate.duties) == ["방문객 안내", "전화 응대"]
    assert _texts(candidate.qualifications) == ["안내 경력 1년"]


def test_picture_bullets_are_items_and_repeated_pictures_are_headings() -> None:
    candidate = _pasted(
        "📌 직무명: 매장 관리자\n📌 담당업무\n✅ 매장 진열\n🧾 근무표 작성\n📌 매장 소개\n✅ 역 앞에 있어요\n"
    ).role_candidates[0]

    assert candidate.role_title is not None and candidate.role_title.text == "매장 관리자"
    assert _texts(candidate.duties) == ["매장 진열", "근무표 작성"]


@pytest.mark.parametrize("edge", ["|", ""])
def test_table_typed_with_bars_is_read_one_role_per_row(edge: str) -> None:
    rows = ["직무 | 주요업무 | 자격요건", "--- | --- | ---", "사서 | 도서 정리 | 준사서", "전산 | 서버 점검 | 제한 없음"]
    result = _pasted("\n".join(f"{edge} {row} {edge}".strip() for row in rows))

    assert [
        (role.role_title.text, _texts(role.duties), _texts(role.qualifications))
        for role in result.role_candidates
        if role.role_title
    ] == [("사서", ["도서 정리"], ["준사서"]), ("전산", ["서버 점검"], ["제한 없음"])]


def test_english_word_that_starts_a_duty_is_not_a_heading() -> None:
    candidate = _pasted("직무명: 개발자\nResponsibilities\nRequirements 문서 검토\n결제 서버 운영\n").role_candidates[0]

    assert _texts(candidate.duties) == ["Requirements 문서 검토", "결제 서버 운영"]
    assert candidate.qualifications == ()
