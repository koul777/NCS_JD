"""Deterministic extraction of job-announcement facts for human review."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from typing import Literal

from ncs_jd.application.document_parser import ParsedBlock, ParsedDocument, SourceLocator


ExtractionField = Literal[
    "role_title",
    "recruitment_reason",
    "duty",
    "qualification",
    "preference",
    "ncs_subcategory",
]
ExtractionMethod = Literal["table_cell", "explicit_label", "heading_section"]
ReviewSeverity = Literal["info", "warning"]

_ROLE_LABELS = (
    "채용분야",
    "모집분야",
    "직무명",
    "채용직무",
    "채용직무명",
    "근무분야",
    "직무",
    "직무명칭",
    "모집직무",
    "지원분야",
    "직종",
    "직급",
    "직종/직급",
    "채용직종",
    "모집직종",
    "포지션",
    "모집포지션",
    "채용포지션",
    "Position",
    "Job Title",
)
_RECRUITMENT_REASON_LABELS = (
    "채용사유",
    "채용 사유",
    "채용목적",
    "채용 목적",
    "채용개요",
    "채용개요 및 배경",
)
_DUTY_LABELS = (
    "담당업무",
    "수행업무",
    "직무수행내용",
    "직무내용",
    "주요업무",
    "주요업무내용",
    "담당직무",
    "업무내용",
    "업무",
    "담당업무내용",
    "주요담당업무",
    "주요직무",
    "수행직무",
    "직무수행내역",
    "역할",
    "하는일",
    "맡게될업무",
    "이런일을해요",
    "이런일을합니다",
    "이런일을하게돼요",
    "이런일을하게됩니다",
    "담당하실업무",
    "맡으실업무",
    "맡게되실업무",
    "수행하실업무",
    "맡게될일",
    "하게될일",
    "하시게될일",
    "어떤일을하나요",
    "어떤일을하게되나요",
    "무슨일을하나요",
    "Responsibilities",
    "Key Responsibilities",
    "Job Responsibilities",
    "Roles and Responsibilities",
    "Duties and Responsibilities",
    "Duties",
    "Key Duties",
    "Main Duties",
    "Job Duties",
    "What you'll do",
    "What you will do",
)
_QUALIFICATION_LABELS = (
    "지원자격",
    "응시자격",
    "자격요건",
    "자격조건",
    "자격 조건",
    "채용조건",
    "채용 조건",
    "지원요건",
    "응시요건",
    "응시자격요건",
    "학력요건",
    "경력요건",
    "학력 및 경력요건",
    "자격사항",
    "응시 자격 요건",
    "자격",
    "필수요건",
    "필수자격",
    "자격기준",
    "필수",
    "필수사항",
    "공통자격",
    "공통자격요건",
    "이런분을찾아요",
    "이런분을찾습니다",
    "이런분을원해요",
    "이런분을기다려요",
    "이런분과함께하고싶어요",
    "어떤분을찾나요",
    "Qualifications",
    "Requirements",
    "Job Requirements",
    "Required Qualifications",
    "Minimum Qualifications",
    "Basic Qualifications",
)
_PREFERENCE_LABELS = (
    "우대사항",
    "우대조건",
    "우대요건",
    "우대자격",
    "가점사항",
    "가점요건",
    "가점및우대사항",
    "가점 및 우대 사항",
    "우대",
    "가산점",
    "이런분이면더좋아요",
    "이런분이면더좋습니다",
    "이런경험이있으면좋아요",
    "이런경험이있으면더좋아요",
    "Preferred",
    "Preferred Qualifications",
    "Preferred Skills",
    "Nice to have",
    "Bonus Points",
)
_NCS_LABELS = ("NCS세분류", "NCS 세분류", "세분류명", "세분류")
# 직무기술서에 넣지 않는 공고 항목. 이 제목이 나오면 업무·자격·우대 읽기를 멈춤.
_OTHER_LABELS = frozenset(
    """
    근무지 근무지역 근무장소 근무처 근무시간 근무일 근무요일 근무기간 근무형태 근무조건 근무여건 근무환경 근무부서
    고용형태 고용조건 채용형태 계약기간 계약형태 임용기간 임용조건 임용예정일 채용예정일 입사예정일 채용기간 수습기간
    채용인원 모집인원 선발인원 선발예정인원 채용예정인원 인원 연봉 월급 접수기간 접수방법 접수처 접수마감 원서접수
    원서접수기간 응시원서접수 지원방법 지원기간 지원서접수 공고기간 제출서류 구비서류 제출방법 문의처 문의사항 문의전화
    연락처 담당자 결격사유 응시결격사유 합격자발표 전형일정 전형방법 전형절차 전형단계 채용절차 채용일정 채용방법 심사방법
    심사기준 심사절차 선발방법 선발절차 시험방법 시험일정 유의사항 기타유의사항 응시자유의사항 지원자유의사항 참고사항
    안내사항 공통사항 공지사항 이의신청 채용서류반환 서류반환 블라인드채용 근무지주소 소재지 붙임 별첨 첨부 첨부파일
    이렇게일해요 이렇게일합니다 이렇게합류해요 혜택및복지
    benefits perks benefitsandperks location worklocation salary compensation employmenttype workinghours
    howtoapply applicationprocess hiringprocess deadline aboutus
    """.split()
)
# 업무 이름으로도 쓰는 말. 업무 목록과 같은 글머리표로 적혀 있으면 업무로 읽음.
_OTHER_LABELS_ALSO_DUTIES = frozenset(
    "급여 보수 보수수준 임금 처우 복리후생 복지 복지제도 기타 기타사항 문의 전화 이메일 홈페이지 시험 면접 서류심사 면접심사".split()
)
_LABEL_TAILS = frozenset(
    "일정 방법 절차 기준 내용 안내 사항 기간 서류 요건 조건 경력 역할 책임 장소 시간 형태 인원 자격".split()
)
# 직급·직종은 채용분야가 따로 적혀 있으면 그 직무에 딸린 정보일 뿐 새 직무가 아님.
_ROLE_LABEL_RANK = {"직급": 0, "직종직급": 0, "직종": 1, "채용직종": 1, "모집직종": 1}
_DEFAULT_ROLE_RANK = 2
_ATTACHMENT_ONLY = re.compile(r"^(?:세부(?:내용|사항)(?:은|는)?\s*)?(?:별첨|붙임|첨부)(?:파일|문서)?\s*(?:참조|참고)$")
_LABEL_SEPARATOR = re.compile(r"\s*(?:[:：]|\s[-–—]\s)\s*", re.UNICODE)
# 그림 글자(📌, ✅, ★)와 숫자 키 모양(1️⃣).
_PICTOGRAM = (
    "(?:[\U0001F000-\U0001FAFF\u2600-\u2775\u2794-\u27BF\u2B00-\u2BFF\u2300-\u23FF\u203C\u2049]"
    "|[0-9]\uFE0F?\u20E3)\uFE0F?"
)
# "주요 업무는 다음과 같습니다."처럼 문장으로 쓴 제목의 뒷부분.
_AS_FOLLOWS = r"(?:다음|아래)\s*(?:과|와)?\s*같(?:습니다|아요|음|다)\s*[.。:：]*"
_SENTENCE_HEADING_TAIL = re.compile(rf"\s*(?:은|는)\s*{_AS_FOLLOWS}\s*$")
_POINTS_BELOW = re.compile(rf"{_AS_FOLLOWS}|(?:다음|아래)\s*(?:참조|참고)[.。]?")
_LIST_MARKER = re.compile(
    rf"""(?:
        (?P<glyph>[□■◇◆◈◎○◯●⦁•∙⋅‧・·▪▫◦❍❏❑▶▷►▸▹➤✓✔☞ㅇᄋ])\s*
      | (?P<pictogram>(?:{_PICTOGRAM})+)\s*
      | (?P<dash>[-–—](?=\s|[가-힣A-Za-z(<「『"'])|[*+oO](?=\s))\s*
      | (?P<circled>[①-⑳])\s*
      | (?P<number>\d{{1,2}}[.)])(?!\d)\s*
      | (?P<paren>\(\d{{1,2}}\)|\([가나다라마바사아자차카타파하]\))\s*
      | (?P<hangul>[가나다라마바사아자차카타파하][.)])\s+
      | (?P<roman>[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ][.)]?|[IVX]{{1,4}}[.)])\s*
    )""",
    re.VERBOSE,
)
_BRACKETED = re.compile(r"[\[【<〈《「『〔(](?P<label>[^\[\]【】<>〈〉《》「」『』〔〕()]+)[\]】>〉》」』〕)]\s*(?P<rest>.*)")
_PAGE_NUMBER = re.compile(r"[-–—]\s*\d{1,3}\s*[-–—]|\d{1,3}\s*/\s*\d{1,3}|\d{1,3}\s*쪽")
_OPEN_ENDED = re.compile(r"(?:[,·]|(?:^|\s)(?:및|또는|혹은|등의)|(?:위한|대한|관한|따른))$")
_WRAPPED_LINE_LENGTH = 30
_SHORT_TITLE_LENGTH = 20
_CONTACT = re.compile(r"\d{2,4}[-. )]{1,3}\d{3,4}[-. ]{1,3}\d{4}|[\w.+-]+@[\w-]+\.\w")
_SENTENCE_ENDING = re.compile(r"(?:니다|한다|함|음|요)[.]?$")
# 글머리표 없이 끼어든 줄이 이 말로 끝나면 새 제목이 아니라 업무로 봄.
_ACTION_ENDING = re.compile(
    r"\s\S*(?:작성|관리|운영|응대|지원|정리|점검|접수|처리|검토|분석|기획|수립|보조|상담|개발|제작|등록|발급|집행|배포"
    r"|보관|유지|편집|촬영|구매|계약|정산|협의|조정|대응|업무)$"
)
# "급여: 월 250만원", "복리후생: 4대보험"은 업무가 아니라 근무 조건.
_CONDITION_VALUE = re.compile(r"\d|내규|협의|협상|규정에\s*따|따름")


@dataclass(frozen=True, slots=True)
class ExtractedAnnouncementItem:
    field: ExtractionField
    text: str
    source_locator: SourceLocator
    extraction_method: ExtractionMethod
    confidence: float
    review_required: Literal[True] = True

    def __post_init__(self) -> None:
        if not self.text.strip():
            raise ValueError("extracted text must not be empty")
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError("confidence must be between 0 and 1")


@dataclass(frozen=True, slots=True)
class AnnouncementReviewFlag:
    code: str
    severity: ReviewSeverity
    message: str
    role_candidate_id: str | None = None
    source_locator: SourceLocator | None = None


@dataclass(frozen=True, slots=True)
class RoleCandidate:
    candidate_id: str
    role_title: ExtractedAnnouncementItem | None
    recruitment_reasons: tuple[ExtractedAnnouncementItem, ...] = ()
    duties: tuple[ExtractedAnnouncementItem, ...] = ()
    qualifications: tuple[ExtractedAnnouncementItem, ...] = ()
    preferences: tuple[ExtractedAnnouncementItem, ...] = ()
    ncs_subcategory_candidates: tuple[ExtractedAnnouncementItem, ...] = ()


@dataclass(frozen=True, slots=True)
class AnnouncementExtraction:
    source_name: str
    role_candidates: tuple[RoleCandidate, ...]
    review_flags: tuple[AnnouncementReviewFlag, ...]


@dataclass(slots=True)
class _CandidateBuilder:
    role_title: ExtractedAnnouncementItem | None = None
    recruitment_reasons: list[ExtractedAnnouncementItem] = field(default_factory=list)
    duties: list[ExtractedAnnouncementItem] = field(default_factory=list)
    qualifications: list[ExtractedAnnouncementItem] = field(default_factory=list)
    preferences: list[ExtractedAnnouncementItem] = field(default_factory=list)
    ncs_subcategories: list[ExtractedAnnouncementItem] = field(default_factory=list)
    role_rank: int = _DEFAULT_ROLE_RANK

    def is_empty(self) -> bool:
        return self.role_title is None and not self.has_content()

    def has_content(self) -> bool:
        return bool(
            self.recruitment_reasons
            or self.duties
            or self.qualifications
            or self.preferences
            or self.ncs_subcategories
        )

    def last_text(self, kind: ExtractionField) -> str:
        collection = self._collections().get(kind)
        return collection[-1].text if collection else ""

    def drop_last(self, kind: ExtractionField) -> None:
        self._collections()[kind].pop()

    def extend_last(self, kind: ExtractionField, text: str) -> bool:
        """Join a wrapped line to the item it continues."""

        collection = self._collections().get(kind)
        if not collection:
            return False
        previous = collection[-1].text
        # A sentence under a short title explains it; other lines were just wrapped.
        explains = (
            len(previous) <= _SHORT_TITLE_LENGTH
            and _SENTENCE_ENDING.search(text)
            and not _OPEN_ENDED.search(previous)
        )
        collection[-1] = replace(
            collection[-1], text=f"{previous}{':' if explains else ''} {text}"
        )
        return True

    def _collections(self) -> dict[str, list[ExtractedAnnouncementItem]]:
        return {
            "recruitment_reason": self.recruitment_reasons,
            "duty": self.duties,
            "qualification": self.qualifications,
            "preference": self.preferences,
            "ncs_subcategory": self.ncs_subcategories,
        }

    def add(self, item: ExtractedAnnouncementItem) -> None:
        collection = self._collections().get(item.field)
        if collection is None:
            if item.field == "role_title" and self.role_title is None:
                self.role_title = item
            return
        signature = (item.text.casefold(), item.source_locator.block_id)
        if all((existing.text.casefold(), existing.source_locator.block_id) != signature for existing in collection):
            collection.append(item)


def extract_announcement(document: ParsedDocument) -> AnnouncementExtraction:
    """Extract explicitly stated announcement fields without inference or approval."""

    builders: list[_CandidateBuilder] = []
    unresolved_labels: list[str] = []
    skipped_headings: list[str] = []
    for block in document.blocks:
        if block.block_type == "table" and (block.table_rows or block.markdown.strip()):
            _extract_table(block, builders)
    _extract_text_blocks(document.blocks, builders, unresolved_labels, skipped_headings)

    builders = [builder for builder in builders if not builder.is_empty()]
    candidates = tuple(
        RoleCandidate(
            candidate_id=f"role-{index + 1:03d}",
            role_title=builder.role_title,
            recruitment_reasons=tuple(builder.recruitment_reasons),
            duties=tuple(builder.duties),
            qualifications=tuple(builder.qualifications),
            preferences=tuple(builder.preferences),
            ncs_subcategory_candidates=tuple(builder.ncs_subcategories),
        )
        for index, builder in enumerate(builders)
    )
    flags = _review_flags(
        document,
        candidates,
        tuple(dict.fromkeys(unresolved_labels)),
        tuple(dict.fromkeys(skipped_headings)),
    )
    return AnnouncementExtraction(document.source_name, candidates, flags)


def _extract_table(block: ParsedBlock, builders: list[_CandidateBuilder]) -> None:
    source_rows = block.table_rows or _markdown_table_rows(block.markdown)
    rows = [tuple(_clean_cell(cell) for cell in row) for row in source_rows]
    _extract_rows([row for row in rows if any(row)], block.locator, builders)


def _extract_rows(
    rows: list[tuple[str, ...]],
    locator: SourceLocator,
    builders: list[_CandidateBuilder],
) -> None:
    if not rows:
        return

    # Record table: 채용분야 | 담당업무 | 지원자격, followed by one row per role.
    headers = [_label_kind(cell) for cell in rows[0]]
    recognized = sum(kind is not None for kind in headers)
    role_index = next((index for index, kind in enumerate(headers) if kind == "role_title"), None)
    if role_index is None and recognized and any(_normalized_label(cell) == "구분" for cell in rows[0]):
        role_index = next(index for index, cell in enumerate(rows[0]) if _normalized_label(cell) == "구분")
    if len(rows) > 1 and recognized >= 2 and role_index is not None:
        for row in rows[1:]:
            if role_index >= len(row) or not row[role_index]:
                continue
            builder = _builder_for_role(builders, row[role_index], locator, "table_cell", 0.99)
            for index, kind in enumerate(headers):
                if kind and kind != "role_title" and index < len(row):
                    _add_values(builder, kind, row[index], locator, "table_cell", 0.97)
        return

    # Matrix table: labels down the first column and one role per following column.
    row_kinds = [_label_kind(row[0]) if row else None for row in rows]
    role_row_index = next((index for index, kind in enumerate(row_kinds) if kind == "role_title"), None)
    if role_row_index is not None and len(rows[role_row_index]) > 2:
        role_row = rows[role_row_index]
        for column in range(1, len(role_row)):
            role_text = role_row[column]
            if not role_text:
                continue
            builder = _builder_for_role(builders, role_text, locator, "table_cell", 0.99)
            for row_index, kind in enumerate(row_kinds):
                if kind and kind != "role_title" and column < len(rows[row_index]):
                    _add_values(builder, kind, rows[row_index][column], locator, "table_cell", 0.97)
        return

    # Key/value table. Repeated role rows naturally start or select candidates.
    current: _CandidateBuilder | None = None
    for row in rows:
        kind = _label_kind(row[0]) if row else None
        if kind is None:
            continue
        value = "\n".join(cell for cell in row[1:] if cell).strip()
        if not value:
            continue
        if kind == "role_title":
            current = _role_builder(
                builders, current, row[0], value, locator, "table_cell", 0.99
            )
        else:
            current = current or _last_or_new(builders)
            _add_values(current, kind, value, locator, "table_cell", 0.97)


@dataclass(frozen=True, slots=True)
class _Line:
    """One announcement line; ``text`` has its list marker taken off."""

    indent: int
    marker: str
    text: str
    source: str


@dataclass(slots=True)
class _Section:
    """The labelled section being read and how its heading and items are written."""

    kind: ExtractionField | None = None
    label: str = ""
    heading: _Line = _Line(0, "", "", "")
    # ``None`` until the first item; ``"="`` while only an inline value was read.
    item_marker: str | None = None
    item_indent: int = 0
    last_source: str = ""
    skipping: bool = False
    # Set while reading a sub-heading of the same field, as in 응시자격 > 공통 자격요건.
    parent: _Line | None = None

    def open(self, kind: ExtractionField, line: _Line, value: str) -> None:
        nested = kind == self.kind and not value and line.marker != self.heading.marker
        self.parent = (self.parent or self.heading) if nested and line.marker else None
        self.kind = kind
        self.label = _label_text(line.text)
        self.heading = line
        self.item_marker = "=" if value else None
        self.skipping = False
        self.last_source = line.source if value else ""

    def close(self) -> None:
        self.kind = None

    @property
    def has_marked_items(self) -> bool:
        return self.item_marker not in {None, "", "="}


def _parse_line(raw: str, *, escaped: bool) -> _Line:
    """Take the marker off a line; ``escaped`` lines carry Markdown escapes."""

    source = raw.rstrip()
    indent = len(source) - len(source.lstrip())
    source = re.sub(r"^#{1,6}\s+", "", source.lstrip())
    source = re.sub(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1", r"\2", source)
    if escaped:
        source = re.sub(r"\\([\\`*_~{}\[\]()<>#+\-.!|])", r"\1", source)
    match = _LIST_MARKER.match(source)
    if match and source[match.end() :].strip():
        return _Line(indent, _marker_style(match), source[match.end() :].strip(), source)
    bracketed = _BRACKETED.fullmatch(source)
    return _Line(indent, "[" if bracketed and not bracketed.group("rest") else "", source, source)


# Tells pictogram markers apart from the typed ones when styles are compared.
_PICTOGRAM_STYLE = "pictogram "


def _marker_style(match: re.Match[str]) -> str:
    """Name a marker so that ``1.`` and ``2.`` or ``가)`` and ``나)`` compare equal."""

    text = match.group(0).strip()
    if match.group("glyph"):
        return "○" if text in "○◯ㅇᄋ" else text
    if match.group("pictogram"):
        return _PICTOGRAM_STYLE + re.sub(r"[0-9\uFE0F]", "", text)
    if match.group("dash"):
        return "-" if text in "-–—" else text
    if match.group("circled"):
        return "①"
    return re.sub(r"[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩIVX]+", "Ⅰ", re.sub(r"[가-하]", "가", re.sub(r"\d+", "1", text)))


def _extract_text_blocks(
    blocks: tuple[ParsedBlock, ...],
    builders: list[_CandidateBuilder],
    unresolved_labels: list[str],
    skipped_headings: list[str],
) -> None:
    current = builders[-1] if builders else None
    section = _Section()
    heading_markers: set[str] = set()
    after_number = after_blank = False
    for block in blocks:
        if block.block_type == "table":
            section.close()
            continue
        escaped = bool(block.markdown) and block.markdown != block.text
        for raw_line in _lines_or_pasted_table(block, builders):
            if isinstance(raw_line, _CandidateBuilder):
                current = raw_line
                section.close()
                continue
            compact = raw_line.strip()
            if not compact:
                after_blank = True
                continue
            follows_blank, after_blank = after_blank, False
            if (compact.startswith("|") and compact.endswith("|")) or _PAGE_NUMBER.fullmatch(compact):
                continue
            if re.fullmatch(r"\d+", compact):
                after_number = True
                continue
            line = _parse_line(raw_line, escaped=escaped)
            if after_number:
                # A bare number is either a page number inside a list or the
                # number of the next heading split onto its own line.
                after_number = False
                if not section.has_marked_items or line.marker != section.item_marker:
                    section.close()
            is_item = section.kind is not None and _is_item(line, section, heading_markers)

            label, value = _split_labeled_line(line.text, compact_labels=not is_item)
            label = label or _label_kind(line.text)
            if label is not None:
                heading_markers.add(line.marker)
                section.open(label, line, value)
                if value and label == "role_title":
                    current = _role_builder(
                        builders, current, section.label, value, block.locator, "explicit_label", 0.97
                    )
                    section.close()
                elif value:
                    current = current or _last_or_new(builders)
                    _add_values(current, label, value, block.locator, "explicit_label", 0.95)
                continue

            other = _other_section(line.text)
            if other is not None:
                also_duty, has_value = other
                same_marker = bool(line.marker) and line.marker == section.heading.marker
                listed = (
                    is_item
                    or (section.item_marker == "" and not has_value and not follows_blank)
                    or (same_marker and section.item_marker in {None, line.marker})
                )
                if listed and also_duty and has_value and _CONDITION_VALUE.search(line.text):
                    skipped_headings.append(line.text)
                    continue
                if section.kind is None or not listed or (not also_duty and not is_item):
                    if also_duty and not has_value and section.kind == "duty":
                        # 급여 can be a duty or the next heading; say that it was left out.
                        skipped_headings.append(line.text)
                    heading_markers.add(line.marker)
                    section.close()
                    continue
                if has_value and not also_duty:
                    continue  # A condition such as 근무지 inside the list; keep reading the list.

            if section.kind is None:
                unresolved = _extract_unknown_labeled_line(line.text)
                if unresolved is not None:
                    unresolved_labels.append(unresolved)
                continue
            if section.kind == "role_title":
                current = _role_builder(
                    builders, current, section.label, line.text, block.locator, "heading_section", 0.91
                )
                section.close()
                continue
            current = current or _last_or_new(builders)
            if _continues_previous(line, section):
                previous = current.last_text(section.kind)
                if section.skipping or _other_section(previous) == (False, False):
                    # "- 근무지" with the place on the next line is a condition, not a duty.
                    if not section.skipping:
                        current.drop_last(section.kind)
                        skipped_headings.append(previous)
                    section.skipping = True
                    continue
                if current.extend_last(section.kind, line.text):
                    section.last_source = line.source
                    continue
            if section.parent is not None and line.marker == section.heading.marker:
                # The sub-heading's list ended; this line is an item of the section itself.
                section.heading, section.parent = section.parent, None
                section.item_marker = None
            if _is_sibling_heading(line, section):
                skipped_headings.append(line.text)
                section.close()
                continue
            section.skipping = False
            _add_values(current, section.kind, line.source, block.locator, "heading_section", 0.89)
            if section.item_marker in {None, "="}:
                section.item_marker, section.item_indent = line.marker, line.indent
            section.last_source = line.source


def _lines_or_pasted_table(
    block: ParsedBlock,
    builders: list[_CandidateBuilder],
) -> Iterator[str | _CandidateBuilder]:
    """Yield text lines, or the last role of a pasted table read on the way.

    Copying a table out of a word processor or a web page leaves one line per
    row with tabs between the cells.  Tables typed by hand use ``|``.
    """

    pending: list[str] = []
    separator = ""

    def flush() -> Iterator[str | _CandidateBuilder]:
        if separator == "|":
            rows = list(_markdown_table_rows("\n".join(f"|{line.strip().strip('|')}|" for line in pending)))
            rows = [tuple(_clean_cell(cell) for cell in row) for row in rows]
            lines = [piece for line in pending for piece in _split_labels_on_one_line(line)]
        else:
            rows = [tuple(_clean_cell(cell) for cell in line.strip().split("\t")) for line in pending]
            lines = [line.replace("\t", "  ") for line in pending]
        pending.clear()
        known = [[_label_kind(cell) for cell in row] for row in rows]
        if rows and (
            (len(rows) > 1 and sum(kind is not None for kind in known[0]) >= 2)
            or any(row[0] for row in known)
        ):
            _extract_rows(rows, block.locator, builders)
            if builders:
                yield builders[-1]
        else:
            yield from lines

    for raw_line in _visible(block.markdown or block.text).splitlines():
        text = raw_line.strip()
        found = "\t" if "\t" in text else "|" if re.search(r"^\||\s\|\s", text) else ""
        if found != separator:
            yield from flush()
            separator = found
        if found:
            pending.append(raw_line)
        else:
            yield from _split_labels_on_one_line(raw_line)
    yield from flush()


def _split_labels_on_one_line(line: str) -> tuple[str, ...]:
    """Split ``직무명: 안내 / 담당업무: 접수 / 근무지: 본관`` at its slashes."""

    pieces = re.split(r"\s+[/|]\s+", line.strip())
    labelled = sum(
        _split_labeled_line(piece, compact_labels=False)[0] is not None
        or _other_section(piece) is not None
        for piece in pieces
    )
    return tuple(pieces) if len(pieces) > 1 and labelled == len(pieces) else (line,)


def _visible(text: str) -> str:
    """Turn copied non-breaking spaces into spaces and drop zero-width characters."""

    text = re.sub(r"&nbsp;|&#160;|\u00a0|\u3000", " ", text)
    return re.sub(r"[\u200b-\u200d\u2060\ufeff]", "", text)


def _is_item(line: _Line, section: _Section, heading_markers: set[str]) -> bool:
    """Tell a list item from a heading by comparing how the two are marked."""

    if not line.marker or line.marker == section.heading.marker:
        return False
    if section.item_marker in {None, "="}:
        return line.marker not in heading_markers
    return line.marker == section.item_marker


def _is_sibling_heading(line: _Line, section: _Section) -> bool:
    """An unknown heading written like the one that opened this section ends it."""

    if section.item_marker is None:
        return False
    if line.marker != section.heading.marker:
        # Postings give every heading its own picture: 📝 주요 업무, then ☕ 우리 팀.
        return (
            line.marker.startswith(_PICTOGRAM_STYLE)
            and section.heading.marker.startswith(_PICTOGRAM_STYLE)
            and not section.item_marker.startswith(_PICTOGRAM_STYLE)
        )
    if line.marker:
        return section.item_marker != line.marker
    if section.kind == "duty" and _ACTION_ENDING.search(line.text):
        return False
    return section.has_marked_items and line.indent <= section.heading.indent


def _continues_previous(line: _Line, section: _Section) -> bool:
    """Recognize the rest of an item that was wrapped onto the next line."""

    if line.marker or section.item_marker is None:
        return False
    if _OPEN_ENDED.search(section.last_source):
        return True
    return section.has_marked_items and (
        line.indent > section.item_indent or len(section.last_source) >= _WRAPPED_LINE_LENGTH
    )


def _role_builder(
    builders: list[_CandidateBuilder],
    current: _CandidateBuilder | None,
    label: str,
    value: str,
    locator: SourceLocator,
    method: ExtractionMethod,
    confidence: float,
) -> _CandidateBuilder:
    """Start or select a role, keeping 직급·직종 rows with the role they describe."""

    rank = _ROLE_LABEL_RANK.get(_normalized_label(label), _DEFAULT_ROLE_RANK)
    if current is not None and current.role_title is not None:
        if rank < current.role_rank and (rank == 0 or not current.duties):
            return current
        if rank > current.role_rank and not current.has_content():
            builders.remove(current)
    known = len(builders)
    builder = _builder_for_role(builders, value, locator, method, confidence)
    if len(builders) > known:
        builder.role_rank = rank
    return builder


def _builder_for_role(
    builders: list[_CandidateBuilder],
    value: str,
    locator: SourceLocator,
    method: ExtractionMethod,
    confidence: float,
) -> _CandidateBuilder:
    role = " ".join(_clean_cell(value).split())
    for builder in builders:
        if builder.role_title and builder.role_title.text.casefold() == role.casefold():
            return builder
    builder = _CandidateBuilder(
        role_title=ExtractedAnnouncementItem(
            "role_title", role, locator, method, confidence
        )
    )
    builders.append(builder)
    return builder


def _last_or_new(builders: list[_CandidateBuilder]) -> _CandidateBuilder:
    if builders:
        return builders[-1]
    builder = _CandidateBuilder()
    builders.append(builder)
    return builder


def _add_values(
    builder: _CandidateBuilder,
    kind: ExtractionField,
    value: str,
    locator: SourceLocator,
    method: ExtractionMethod,
    confidence: float,
) -> None:
    for text in _split_values(value):
        builder.add(ExtractedAnnouncementItem(kind, text, locator, method, confidence))


def _split_values(value: str) -> tuple[str, ...]:
    normalized = re.sub(r"<br\s*/?>", "\n", value, flags=re.IGNORECASE)
    raw_lines = [
        piece.strip()
        for line in normalized.splitlines()
        for piece in _split_inline_list(line.strip())
        if piece.strip()
    ]
    pieces: list[str] = []
    if any(_LIST_MARKER.match(line) for line in raw_lines):
        current: list[str] = []
        for line in raw_lines:
            match = _LIST_MARKER.match(line)
            if match:
                if current:
                    pieces.append(" ".join(current))
                current = [line[match.end() :].strip()]
            elif current:
                current.append(line)
            else:
                current = [line]
        if current:
            pieces.append(" ".join(current))
    else:
        pieces = raw_lines
    pieces = [piece for piece in pieces if piece]
    return tuple(pieces) or ((_clean_cell(value),) if _clean_cell(value) else ())


def _split_inline_list(line: str) -> tuple[str, ...]:
    """Split ``1) 접수 2) 심사`` or ``○ 접수 ○ 심사`` written on one line."""

    for pattern, order in (
        (r"(?:^|(?<=\s))(\d{1,2})[.)](?!\d)\s*", "1 2 3 4 5 6 7 8 9 10 11 12 13 14 15".split()),
        (r"(?:^|(?<=\s))([①-⑳])\s*", list("①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮")),
        (r"(?:^|(?<=\s))([가-하])[.)]\s+", list("가나다라마바사아자차카타파하")),
        (r"(?:^|(?<=\s))([□■◇◆○◯●◦▪▶])\s*", None),
    ):
        matches = list(re.finditer(pattern, line))
        marks = [match.group(1) for match in matches]
        if len(matches) < 2 or matches[0].start() != 0:
            continue
        if marks != (order[: len(marks)] if order else [marks[0]] * len(marks)):
            continue
        ends = [match.start() for match in matches[1:]] + [len(line)]
        return tuple(line[match.start() : end] for match, end in zip(matches, ends, strict=True))
    return (line,)


def _split_labeled_line(
    line: str,
    *,
    compact_labels: bool = True,
) -> tuple[ExtractionField | None, str]:
    """Split ``담당업무: 홍보`` into its field and value.

    ``compact_labels`` allows a single space as the separator, as in
    ``담당업무 홍보 기획``.  It is off for list items, where 직무 분석 is work.
    """

    kind, value = _labeled_value(line, compact_labels=compact_labels)
    # 담당업무: 아래와 같음 only announces the list that follows.
    return kind, "" if _POINTS_BELOW.fullmatch(value) else value


def _labeled_value(line: str, *, compact_labels: bool) -> tuple[ExtractionField | None, str]:
    bracketed = _BRACKETED.fullmatch(line)
    if bracketed and bracketed.group("rest"):
        kind = _label_kind(bracketed.group("label"))
        if kind is not None:
            return kind, bracketed.group("rest").lstrip(":： ").strip()
    for match in _LABEL_SEPARATOR.finditer(line):
        label_text = line[: match.start()].strip()
        kind = _label_kind(label_text)
        if kind is not None:
            return kind, line[match.end() :].strip()
    for label in (
        *_NCS_LABELS,
        *_RECRUITMENT_REASON_LABELS,
        *_DUTY_LABELS,
        *_QUALIFICATION_LABELS,
        *_PREFERENCE_LABELS,
        *_ROLE_LABELS,
    ):
        # Two-letter labels such as 직무 and 자격 also start ordinary phrases, and so
        # do English ones: Requirements analysis is work.
        gap = r"\s+" if compact_labels and len(label) > 2 and not label.isascii() else r"\s{2,}"
        # 채용분야 및 인원 is a heading, not a role called "및 인원".
        match = re.match(rf"^{re.escape(label)}{gap}(?!및\s)(.+)$", line, flags=re.IGNORECASE)
        if match:
            return _label_kind(label), match.group(1).strip()
    return None, ""


def _label_text(line: str) -> str:
    """The heading part of a labelled line, without its value."""

    bracketed = _BRACKETED.fullmatch(line)
    if bracketed and _label_kind(bracketed.group("label")) is not None:
        return bracketed.group("label")
    for match in _LABEL_SEPARATOR.finditer(line):
        if _label_kind(line[: match.start()]) is not None:
            return line[: match.start()].strip()
    return line if _label_kind(line) is not None else line.split()[0]


def _other_section(line: str) -> tuple[bool, bool] | None:
    """Recognize a posting section that does not belong in a job description.

    Returns ``(also_duty, has_value)``: whether the word can itself name a duty,
    such as 급여, and whether a value follows it on the same line.
    """

    candidates = [(line, False)]
    bracketed = _BRACKETED.fullmatch(line)
    if bracketed and bracketed.group("rest"):
        candidates.append((bracketed.group("label"), True))
    for separator in (
        _LABEL_SEPARATOR.search(line),
        re.search(r"\s{2,}", line),
        # 근무시간 09:00~18:00, 근무시간 주 40시간
        re.search(r"\s+(?=(?:주\s*|월\s*|연\s*|약\s*)?\d)", line),
    ):
        if separator:
            candidates.append((line[: separator.start()], bool(line[separator.end() :].strip())))
    for text, has_value in candidates:
        first, *rest = [_normalized_label(part) for part in re.split(r"\s+및\s+|[/·,]", text)]
        known = _OTHER_LABELS | _OTHER_LABELS_ALSO_DUTIES
        whole = _normalized_label(text)
        if whole in known:
            return whole in _OTHER_LABELS_ALSO_DUTIES, has_value
        if first in known and rest and all(part in known or part in _LABEL_TAILS for part in rest):
            return first in _OTHER_LABELS_ALSO_DUTIES, has_value
    return None


def _extract_unknown_labeled_line(line: str) -> str | None:
    for match in _LABEL_SEPARATOR.finditer(line):
        label = line[: match.start()].strip()
        value = line[match.end() :].strip()
        if not label or not value:
            continue
        if _label_kind(label) is not None:
            continue
        if len(label) < 2 or len(value) > 800:
            continue
        if not re.search(r"[가-힣]", label):
            continue
        normalized = _normalized_label(label)
        if (
            not normalized
            or normalized in {"공고문", "입사지원서", "직무기술서", "첨부", "기타첨부파일", "원문", "근무분야"}
        ):
            continue
        return label
    return None


def _label_kind(value: str) -> ExtractionField | None:
    marker = _LIST_MARKER.match(value.strip())
    if marker:
        value = value.strip()[marker.end() :]
    kind = _exact_label_kind(_normalized_label(value))
    if kind is not None:
        return kind
    # 담당업무 및 역할, 지원자격/우대사항: the first name decides the field.
    first, *rest = [_normalized_label(part) for part in re.split(r"\s+및\s+|[/·,]", value)]
    kind = _exact_label_kind(first) if rest and first else None
    if kind in {None, "role_title"}:
        return None
    if all(part in _LABEL_TAILS or _exact_label_kind(part) is not None for part in rest):
        return kind
    return None


def _exact_label_kind(normalized: str) -> ExtractionField | None:
    if normalized.startswith("및"):
        normalized = normalized[1:]
    lookup: tuple[tuple[tuple[str, ...], ExtractionField], ...] = (
        (_NCS_LABELS, "ncs_subcategory"),
        (_RECRUITMENT_REASON_LABELS, "recruitment_reason"),
        (_DUTY_LABELS, "duty"),
        (_QUALIFICATION_LABELS, "qualification"),
        (_PREFERENCE_LABELS, "preference"),
        (_ROLE_LABELS, "role_title"),
    )
    for labels, kind in lookup:
        if any(normalized == _normalized_label(label) for label in labels):
            return kind
    return None


def _normalized_label(value: str) -> str:
    # 담당업무(주요 내용) names the same section as 담당업무.
    trimmed = re.sub(r"\s*[(（][^()（）]*[)）]\s*$", "", value)
    text = trimmed if re.search(r"[0-9A-Za-z가-힣]", trimmed) else value
    text = _SENTENCE_HEADING_TAIL.sub("", text)
    if re.search(r"[A-Za-z가-힣]", text):
        text = re.sub(_PICTOGRAM, "", text)
    return re.sub(r"[\s#<>*_`()[\]{}【】〈〉《》「」『』〔〕·/:：?!'’]+", "", text).casefold()


def _markdown_table_rows(markdown: str) -> tuple[tuple[str, ...], ...]:
    """Recover Kordoc tables when only the normalized Markdown is populated."""

    rows: list[tuple[str, ...]] = []
    for raw_line in markdown.splitlines():
        line = raw_line.strip()
        if not (line.startswith("|") and line.endswith("|")):
            continue
        cells = tuple(
            re.sub(r"<br\s*/?>", "\n", cell.replace(r"\|", "|"), flags=re.IGNORECASE).strip()
            for cell in re.split(r"(?<!\\)\|", line[1:-1])
        )
        compact = tuple(re.sub(r"\s+", "", cell) for cell in cells)
        if compact and all(re.fullmatch(r":?-{3,}:?", cell) for cell in compact):
            continue
        if any(cells):
            rows.append(cells)
    return tuple(rows)


def _clean_cell(value: str) -> str:
    return re.sub(r"[ \t]+", " ", value.replace("\x00", "")).strip()


def _clean_line(value: str) -> str:
    line = value.strip()
    line = re.sub(r"^#{1,6}\s*", "", line)
    line = re.sub(r"^(?:[-*+]\s+|[•●○▪]\s*)", "", line)
    line = re.sub(r"\\([*_~`])", r"\1", line)
    return re.sub(r"[*_`]", "", line).strip()


def is_attachment_reference(text: str) -> bool:
    """True for a line such as 붙임 참조 that only points to another file."""

    compact = re.sub(r"[.。\s]+", " ", text).strip()
    return bool(_ATTACHMENT_ONLY.fullmatch(compact))


def _review_flags(
    document: ParsedDocument,
    candidates: tuple[RoleCandidate, ...],
    unresolved_labels: tuple[str, ...],
    skipped_headings: tuple[str, ...] = (),
) -> tuple[AnnouncementReviewFlag, ...]:
    flags: list[AnnouncementReviewFlag] = []
    corpus = "\n".join(filter(None, (document.markdown, *(block.text for block in document.blocks))))
    meaningful_items = [
        item
        for candidate in candidates
        for item in (
            *((candidate.role_title,) if candidate.role_title else ()),
            *candidate.recruitment_reasons,
            *candidate.duties,
            *candidate.qualifications,
            *candidate.preferences,
            *candidate.ncs_subcategory_candidates,
        )
    ]
    if not corpus.strip() and not meaningful_items:
        flags.append(
            AnnouncementReviewFlag(
                "announcement_empty",
                "warning",
                "파싱된 공고문에 검토할 텍스트가 없습니다.",
            )
        )
    attachment_items = meaningful_items and all(is_attachment_reference(item.text) for item in meaningful_items)
    if "붙임" in corpus or "별첨" in corpus or "첨부" in corpus:
        visible = [_clean_line(line) for line in corpus.splitlines() if _clean_line(line)]
        attachment_text_only = bool(visible) and all(
            is_attachment_reference(line) or _label_kind(line) is not None for line in visible
        )
        if attachment_items or attachment_text_only:
            flags.append(
                AnnouncementReviewFlag(
                    "attachment_reference_only",
                    "warning",
                    "공고문 본문이 붙임 문서만 참조합니다. 붙임 파일을 추가로 확인해야 합니다.",
                )
            )
    for candidate in candidates:
        if candidate.role_title is None:
            flags.append(
                AnnouncementReviewFlag(
                    "role_title_missing",
                    "warning",
                    "추출 항목에 연결할 채용분야 또는 직무명이 없습니다.",
                    candidate.candidate_id,
                )
            )
        if not candidate.duties or all(is_attachment_reference(item.text) for item in candidate.duties):
            flags.append(
                AnnouncementReviewFlag(
                    "duties_missing",
                    "warning",
                    "담당업무 또는 직무수행내용이 비어 있어 사람의 확인이 필요합니다.",
                    candidate.candidate_id,
                    candidate.role_title.source_locator if candidate.role_title else None,
                )
            )
    if len(candidates) > 1:
        flags.append(
            AnnouncementReviewFlag(
                "multiple_roles_review_required",
                "info",
                "공고문에서 여러 직무 후보가 추출되었습니다. 직무별 연결을 확인해야 합니다.",
            )
        )
    if not candidates and corpus.strip() and not any(flag.code == "attachment_reference_only" for flag in flags):
        flags.append(
            AnnouncementReviewFlag(
                "announcement_fields_missing",
                "warning",
                "채용분야, 업무, 자격 또는 우대사항을 결정적으로 찾지 못했습니다.",
            )
        )
    if skipped_headings:
        # The flag ends up in the document, so a phone number or address must not.
        shown = tuple(
            dict.fromkeys(
                "연락처가 적힌 줄" if _CONTACT.search(heading) else heading[:40]
                for heading in skipped_headings
            )
        )
        sample = ", ".join(shown[:4])
        if len(shown) > 4:
            sample = f"{sample} 외 {len(shown) - 4}건"
        flags.append(
            AnnouncementReviewFlag(
                "section_skipped",
                "info",
                f"업무·자격·우대가 아닌 항목으로 보고 읽지 않았습니다: {sample}. "
                "여기에 업무가 있으면 직접 옮겨 적어 주세요.",
            )
        )
    if unresolved_labels:
        sample = ", ".join(unresolved_labels[:4])
        if len(unresolved_labels) > 4:
            sample = f"{sample} 외 {len(unresolved_labels) - 4}건"
        flags.append(
            AnnouncementReviewFlag(
                "unrecognized_section_labels",
                "info",
                f"인식되지 않은 라벨 패턴입니다: {sample}. 필요 시 다음 라벨을 추가해 보강하세요.",
            )
        )
    return tuple(flags)


__all__ = [
    "AnnouncementExtraction",
    "AnnouncementReviewFlag",
    "ExtractedAnnouncementItem",
    "ExtractionField",
    "ExtractionMethod",
    "RoleCandidate",
    "extract_announcement",
    "is_attachment_reference",
]
