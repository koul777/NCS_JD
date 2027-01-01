"""Deterministic announcement-to-NCS scope planning for the simple workflow."""

from __future__ import annotations

import asyncio
import math
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field, replace

from ncs_jd.application.announcement_extraction import (
    AnnouncementExtraction,
    RoleCandidate,
    is_attachment_reference,
)
from ncs_jd.application.bounded_calls import call_in_order
from ncs_jd.application.llm_scope_selection import (
    ScopeSelectionCandidate,
    ScopeSelectionRequest,
    ScopeSelectionResult,
    ScopeSelectorPort,
)
from ncs_jd.application.ncs_source import NcsSourcePort, ScopeCandidate
from ncs_jd.domain.job_profile import ClassificationPath, IncludedUnit


_TOKEN_RE = re.compile(r"[0-9A-Za-z가-힣]{2,}")
_MAX_DUTY_QUERIES = 12
_MAX_DUTY_CLAUSES = 24
_MAX_SEARCH_VARIANTS_PER_DUTY = 8
_SEARCH_LIMIT = 40
_EXPANSION_LIMIT = 100
_MAX_SUBCATEGORIES = 3
_MAX_UNITS_PER_SUBCATEGORY = 15
_MAX_TOTAL_UNITS = 25
_LLM_POOL_LIMIT = 160
_MAX_POOL_QUERIES = 32
_MAX_ROSTER_QUERIES = 6
_MAX_SELECTION_REASON_LENGTH = 400
_PARTICLE_SUFFIXES = (
    "에서",
    "으로",
    "에게",
    "부터",
    "까지",
    "처럼",
    "보다",
    "이나",
    "거나",
    "하고",
    "이며",
    "와",
    "과",
    "의",
    "을",
    "를",
    "은",
    "는",
    "이",
    "가",
    "에",
    "로",
    "도",
    "만",
)
# 조사처럼 끝나지만 낱말의 일부인 것. 경영평가를 경영평으로, 진로지도를 진로지로 자르지 않음.
_NOUN_ENDING_RE = re.compile(
    r"(?:평가|원가|단가|물가|추가|허가|인가|국가|휴가|여가|전문가|지도|제도|용도|정도|한도|온도|습도|속도|농도|각도|"
    r"도로|경로|진로|통로|선로|수로|회로|피로|놀이|길이|높이|깊이|조이|회의|협의|심의|결의|문의|강의|동의|합의|유의|"
    r"불만|동의서|결과|성과|효과|학과|부과|통과|교과|경과|초과|자본|이용|기계)$"
)
_SEARCH_STOPWORDS = frozenset(
    {
        "및",
        "등",
        "등의",
        "업무",
        "수행",
        "담당",
        "관련",
        "해당",
        "전반",
    }
)
_SEARCH_SYNONYMS = {
    "소방설비": ("소방시설",),
    "분전반설비": ("배전반설비",),
}
_SEMANTIC_SEARCH_EXPANSIONS = {
    # These are search-only bridges to named NCS occupations. They never add a
    # duty or evidence statement to the generated document.
    "고충상담": ("심리상담안내",),
    "성희롱": ("심리상담", "위기상담"),
    "성폭력": ("심리상담", "위기상담"),
    "인권침해": ("심리상담", "위기상담"),
    "예방교육": ("심리교육",),
    "인권보호교육": ("심리교육",),
    "자살예방교육": ("위기상담", "심리교육"),
}
_SEMANTIC_SEARCH_VALUES = frozenset(
    value for values in _SEMANTIC_SEARCH_EXPANSIONS.values() for value in values
)
_ACTION_TERMS = frozenset(
    {
        "점검",
        "정기점검",
        "자체점검",
        "자율점검",
        "검사",
        "유지보수",
        "유지관리",
        "정비",
        "설치",
        "시공",
        "시운전",
        "운영",
        "운용",
        "관리",
        "감독",
        "계획",
        "설계",
        "교체",
        "보수",
        "수리",
        "조치",
        "결함",
        "대응",
        "교육",
        "훈련",
    }
)
# 어느 직무에나 붙는 말. 이 말만 맞으면 NCS 근거로 보지 않음.
_WEAK_TERMS = _ACTION_TERMS | frozenset(
    """
    작성 정리 지원 준비 확인 처리 접수 발송 배포 요청 신고 입력 제작 응대 안내 보고 현황 자료 서비스 검토 조사 분석 개선
    기획 추진 진행 협조 협의 조정 총괄 보조 대행 개최 제출 등록 변경 변동 취합 배부 발급 지급 집행 검수 구축 개발 활용
    만들기 고치기 챙기기 점검표 지도 확보 유지 업데이트 게시 예약 전달 제정 개정 폐지 수발 구입 정산 검증 평가 신청 수립 이행 참여 전산 문의
    결과 부서 유관 협업 관련 내부 외부 신규 전체 각종 일반 기본 주요 직원 직원들 담당자 사업 프로그램 시스템 지속 상시 정기 연간 월간 매월 매일
    """.split()
)
_SUBCATEGORY_NAME_HIT = 1.2
_UNIT_NAME_HIT = 1.0
_DEFINITION_HIT = 0.8
_SEARCH_ONLY_HIT = 0.5
_WEAK_TERM_WEIGHT = 0.3
_UNKNOWN_ACTION_WEIGHT = 0.6
# 업무에 적힌 말 가운데 이만큼은 세분류에서 확인돼야 근거로 봄. 검색으로만 걸린 말은 절반만 셈.
_MIN_DUTY_COVERAGE = 0.45
# "주문하기", "모자라면"처럼 활용한 말. NCS에서 찾지 못하면 업무를 설명하는 말로 세지 않음.
_CONJUGATED_RE = re.compile(r"(?:고|면|서|며|게|기|다|요|해|줘|워)$")
_CLAUSE_SPLIT_RE = re.compile(r"\s+및\s+|\s*[,;]\s*|:\s+|(?<=[가-힣]{2})[와과]\s+")
# "성과 관리"의 과는 조사가 아니고 "작성과 배포"의 과는 조사임.
_NOUN_ENDING_GWA_RE = re.compile(r"(?:성과|효과|결과|학과|교과|경과|통과|부과|초과|[내외]과)$")
_SEONG_ACTION_RE = re.compile(r"(?:작성|편성|구성|양성|육성|조성|형성|생성|합성)과$")
# 직무명에서 떼어 내는 말. '환경미화원'과 '구매 담당'은 NCS 세분류 '환경미화', '구매관리'로 찾음.
_ROLE_SUFFIX_RE = re.compile(
    r"(?<=[가-힣]{2})(?:담당자|담당관|담당|관리자|관리원|관리인|작업원|연구사|연구원|전문가|전문관|지도사|지도원|"
    r"운영자|상담원|안내원|보조원|교사|강사|기사|직원|요원|인력|지원|보조|직|원|사|공)$"
)
_GENERIC_TITLE_TERMS = frozenset(
    "담당 담당자 직원 업무 근무 근무자 보조 지원 관리 운영 기사 강사 감독 요원 인력 전문 계약직 기간제 공무직 일반 일반직 서비스 센터 작업 작업원 관리원".split()
)
_MAX_TITLE_TERMS = 2
# 세분류 이름에 있는 말이라도 여러 세분류에 흔하면 그것만으로 고르지 않음.
_TELLING_WEIGHT = 0.33
# 세분류 하나에서만 쓰는 말이 능력단위 이름에 있거나, 정의에 있으면서 다른 말이 세분류 이름과 맞으면
# 그것만으로도 근거로 봄.
_UNIQUE_WEIGHT = 1.0
# 직무명이 세분류를 가리키면 그 세분류의 점수를 이만큼까지 올림. 업무와 맞는 말이 하나도 없으면 올릴 점수도 없음.
_TITLE_BOOST = 1.0
_TITLE_CONFIRMED = 0.8
_TITLED_GAIN = 2.0
# 같은 직무의 다른 업무에서도 근거가 나온 세분류를 앞세움.
_COHERENCE_BOOST = 0.6
# 업무에서 가장 잘 맞는 세분류와 견주어 이만큼 맞으면 그 업무를 맡을 수 있다고 봄.
_SHARED_DUTY_FIT = 0.75
_MAINTENANCE_INTENT = frozenset(
    {"점검", "정기점검", "자체점검", "자율점검", "검사", "유지보수", "유지관리", "정비", "교체", "보수", "수리", "조치", "결함", "대응"}
)
_DESIGN_INTENT = frozenset({"설계", "기획", "계획"})
_INSTALLATION_INTENT = frozenset({"설치", "시공", "공사"})
_GENERIC_ASSIGNMENT_DUTY_RE = re.compile(
    r"(?:기타|그\s*밖[의에]|그\s*외|이\s*외).*?(?:소속|부서|기관).*?(?:부여|지시|분장).*?(?:업무|사항)",
)
_ORGANIZATION_ONLY_DUTY_RES = (
    re.compile(r"(?=.*(?:성희롱|성폭력|인권침해))(?=.*(?:조사|처리))"),
    re.compile(r"(?:근무환경.*?)?실태조사"),
    re.compile(r"제반\s*업무.*?(?:기본계획|결과보고|행정업무)"),
)


class AutomaticDraftPlanningError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class AutomaticScopePlan:
    role: RoleCandidate
    title: str
    duties: tuple[str, ...]
    classification_paths: tuple[ClassificationPath, ...]
    included_units: tuple[IncludedUnit, ...]
    match_notes: tuple[str, ...]
    # Callers surface this so a silent fallback to the bigram scorer is visible
    # rather than being mistaken for a poor LLM result.
    selection_mode: str = "deterministic"


@dataclass(slots=True)
class _UnitMatch:
    candidate: ScopeCandidate
    score: float = 0.0
    query_hits: int = 0
    support: float = 0.0


def _candidate_fields(candidate: ScopeCandidate) -> tuple[tuple[str, float], ...]:
    fields = (
        (candidate.sub_name, _SUBCATEGORY_NAME_HIT),
        (candidate.unit_name, _UNIT_NAME_HIT),
        (f"{candidate.unit_definition or ''} {candidate.duty_definition or ''}", _DEFINITION_HIT),
    )
    return tuple(("".join((text or "").split()).casefold(), strength) for text, strength in fields)


@dataclass(frozen=True, slots=True)
class _DutyTerm:
    """A word from a duty, how it was searched, and how much it tells."""

    aliases: tuple[str, ...]
    weak: bool
    weight: float
    found_units: frozenset[str]

    def hit(
        self,
        candidate: ScopeCandidate,
        fields: tuple[tuple[str, float], ...] | None = None,
    ) -> float:
        if fields is None:
            fields = _candidate_fields(candidate)
        if len(self.aliases) == 1:
            alias = self.aliases[0]
            for compact, strength in fields:
                if alias in compact:
                    return strength
        else:
            for compact, strength in fields:
                if any(alias in compact for alias in self.aliases):
                    return strength
        return _SEARCH_ONLY_HIT if candidate.unit_code in self.found_units else 0.0


@dataclass(frozen=True, slots=True)
class _CategoryFit:
    """How well one subcategory explains one duty."""

    score: float
    coverage: float
    matched_terms: tuple[str, ...]
    # One telling word matched; the title, another duty or the subcategory name must agree.
    thin: bool = False
    # The job title names this subcategory.
    titled: bool = False
    # A telling word is in the name of a unit, or every search led to this subcategory.
    last_resort: bool = False


@dataclass(slots=True)
class _CategoryMatch:
    candidate: ScopeCandidate
    scores_by_duty: dict[int, float] = field(default_factory=dict)
    variants_by_duty: dict[int, set[str]] = field(default_factory=dict)

    @property
    def total_score(self) -> float:
        return sum(self.scores_by_duty.values())

    @property
    def duty_hits(self) -> int:
        return len(self.scores_by_duty)


async def plan_automatic_scope(
    extraction: AnnouncementExtraction,
    source: NcsSourcePort,
    *,
    job_title_override: str | None = None,
    scope_selector: ScopeSelectorPort | None = None,
) -> AutomaticScopePlan:
    """Select subcategories first, then expand their competency units.

    With ``scope_selector`` supplied, an official CLI provider picks the units
    from an MCP-returned candidate pool instead of the bigram scorer.  Any
    selector failure falls back to the deterministic path below, so LLM-off
    behaviour and its determinism guarantee are unchanged.
    """

    override = (job_title_override or "").strip()
    role = _select_role(extraction, require_title=not bool(override))
    title = override or (role.role_title.text.strip() if role.role_title else "")
    duties = tuple(
        dict.fromkeys(
            item.text.strip()
            for item in role.duties
            if item.text.strip() and not is_attachment_reference(item.text)
        )
    )
    if not title or not duties:
        raise AutomaticDraftPlanningError(
            "announcement_job_details_missing",
            "공고문에서 직무명과 직무수행내역을 함께 찾지 못했습니다.",
        )

    matching_duties = _matching_duties(duties)
    ignored_generic_duties = tuple(duty for duty in duties if _is_ncs_matching_excluded_duty(duty))
    if not matching_duties:
        raise AutomaticDraftPlanningError(
            "announcement_job_details_missing",
            f"{_quoted(duties)}만으로는 NCS에서 찾을 업무를 정할 수 없습니다. "
            "'회의록 작성'처럼 실제로 하는 일을 한 줄에 하나씩 적어 주세요.",
        )

    if scope_selector is not None:
        selected_plan = await _plan_with_selector(
            source,
            scope_selector,
            role=role,
            title=title,
            duties=duties,
            matching_duties=matching_duties,
            ignored_generic_duties=ignored_generic_duties,
        )
        if selected_plan is not None:
            return selected_plan

    clauses = _duty_clauses(duties)[:_MAX_DUTY_CLAUSES]
    queries = tuple(clause for clause, _ in clauses)
    owners = tuple(owner for _, owner in clauses)
    unit_matches: dict[str, _UnitMatch] = {}
    category_matches: dict[tuple[str, str, str, str], _CategoryMatch] = {}

    variants_by_duty = tuple(_search_variants(query) for query in queries)
    title_terms = _title_terms(title)
    unique_variants = tuple(
        dict.fromkeys((*(variant for variants in variants_by_duty for variant in variants), *title_terms))
    )
    search_results = await _search_many(source, unique_variants, _SEARCH_LIMIT)

    for query_index, query in enumerate(queries):
        seen_in_duty: set[str] = set()
        search_variants = variants_by_duty[query_index]
        duty_terms = tuple(dict.fromkeys(term for variant in search_variants for term in variant.split()))
        for variant in search_variants:
            candidates = search_results[variant]
            query_tokens = _tokens(variant)
            grouped: dict[tuple[str, str, str, str], list[ScopeCandidate]] = {}
            for candidate in candidates:
                category = _category_key(candidate)
                if category is None or not candidate.unit_code.strip() or not candidate.unit_name.strip():
                    continue
                grouped.setdefault(category, []).append(candidate)
                candidate_text = " ".join(
                    value or ""
                    for value in (
                        candidate.sub_name,
                        candidate.duty_definition,
                        candidate.unit_name,
                        candidate.unit_definition,
                    )
                )
                overlap = len(query_tokens.intersection(_tokens(candidate_text)))
                score = 1.0 + min(overlap, 4) * 0.15
                match = unit_matches.setdefault(candidate.unit_code, _UnitMatch(candidate))
                match.score += score
                if candidate.unit_code not in seen_in_duty:
                    match.query_hits += 1
                    seen_in_duty.add(candidate.unit_code)

            # Score a category once per search variant. This prevents a broad
            # category with many rows from drowning out a precise rare match.
            rarity_weight = 1.0 + (2.0 / (len(candidates) + 1))
            for category, category_candidates in grouped.items():
                representative = max(category_candidates, key=_candidate_richness)
                category_match = category_matches.setdefault(
                    category,
                    _CategoryMatch(representative),
                )
                if _candidate_richness(representative) > _candidate_richness(category_match.candidate):
                    category_match.candidate = representative
                unit_codes = {item.unit_code.strip() for item in category_candidates}
                unit_coverage = min(len(unit_codes), 4) * 0.08
                candidate_text = " ".join(
                    value or ""
                    for item in category_candidates
                    for value in (
                        item.sub_name,
                        item.duty_definition,
                        item.unit_name,
                        item.unit_definition,
                    )
                ).casefold()
                lexical_fit = min(sum(term in candidate_text for term in duty_terms), 4) * 0.25
                category_match.scores_by_duty[query_index] = (
                    category_match.scores_by_duty.get(query_index, 0.0)
                    + rarity_weight
                    + unit_coverage
                    + lexical_fit
                )
                category_match.variants_by_duty.setdefault(query_index, set()).add(variant)

    for term in title_terms:
        for candidate in search_results[term]:
            category = _category_key(candidate)
            if category is None or not candidate.unit_code.strip() or not candidate.unit_name.strip():
                continue
            unit_matches.setdefault(candidate.unit_code, _UnitMatch(candidate))
            category_matches.setdefault(category, _CategoryMatch(candidate))
    matched_texts: dict[str, set[str]] = {}
    for found in search_results.values():
        for candidate in found:
            matched_texts.setdefault(candidate.unit_code, set()).update(candidate.matched_texts)
    evidence_texts = {
        code: tuple("".join(text.split()).casefold() for text in sorted(texts))
        for code, texts in matched_texts.items()
        if texts
    }
    compact_units = {
        code: _candidate_fields(match.candidate) for code, match in unit_matches.items()
    }
    duty_terms_by_query = tuple(
        _duty_terms(query, search_results, unit_matches, evidence_texts, compact_units)
        for query in queries
    )
    fits = _category_fits(queries, duty_terms_by_query, unit_matches, title_terms)
    clause_counts = Counter(owners)
    clause_weights = tuple(1.0 / clause_counts[owner] for owner in owners)
    titled = frozenset(key for by_category in fits for key, fit in by_category.items() if fit.titled)
    # One common word is not evidence. When there is nothing else, a word in the name of
    # a unit may still stand, and the note below asks the person to check it.
    assignment = _select_categories(fits, clause_weights, titled) or _select_categories(
        fits, clause_weights, titled, allow_thin=True
    )
    selected_categories = tuple(assignment)
    if not selected_categories:
        raise AutomaticDraftPlanningError(
            "ncs_scope_not_found",
            f"NCS에서 근거를 찾지 못한 업무: {_quoted(tuple(dict.fromkeys(queries)))}. "
            "업무 이름을 '문서 작성', '시설 점검'처럼 무엇을 어떻게 하는지 드러나게 바꿔 적어 주세요. "
            "직무명을 '사무행정', '문헌정보관리' 같은 NCS 세분류 이름으로 적어도 찾을 수 있습니다.",
        )

    # Once a subcategory is selected, query it explicitly so the scope is not
    # limited to only the few units returned for an individual duty sentence.
    expansion_queries = {
        category: (
            category_matches[category].candidate.sub_name
            or category_matches[category].candidate.classification_path
        ).strip()[:500]
        for category in selected_categories
    }
    expansion_results = await _search_many(
        source,
        tuple(dict.fromkeys(expansion_queries.values())),
        _EXPANSION_LIMIT,
    )
    category_budgets = _category_unit_budgets(len(selected_categories))
    for category_index, category in enumerate(selected_categories):
        representative = category_matches[category].candidate
        expanded = expansion_results[expansion_queries[category]]
        baseline = category_matches[category].total_score / max(1, category_matches[category].duty_hits)
        for rank, candidate in enumerate(expanded):
            if _category_key(candidate) != category or not candidate.unit_code or not candidate.unit_name:
                continue
            match = unit_matches.setdefault(candidate.unit_code, _UnitMatch(candidate))
            match.score += baseline / (rank + 2)
    for match in unit_matches.values():
        match.support = sum(
            _unit_support(terms, match.candidate) for terms in duty_terms_by_query
        )

    paths: list[ClassificationPath] = []
    units: list[IncludedUnit] = []
    notes: list[str] = []
    if ignored_generic_duties:
        notes.append(
            "NCS 매칭 제외 — '"
            + "', '".join(ignored_generic_duties)
            + "' 항목은 조직 고유 지시 업무로 보존하되 NCS 세분류·능력단위 선정 근거로 사용하지 않았습니다."
        )
    for category_index, category in enumerate(selected_categories):
        matches = [item for item in unit_matches.values() if _category_key(item.candidate) == category]
        category_variants = {
            variant
            for variants in category_matches[category].variants_by_duty.values()
            for variant in variants
        }
        if category_variants and category_variants.issubset(_SEMANTIC_SEARCH_VALUES):
            # Search bridges identify candidate units, not permission to copy
            # an entire occupation. Keep only units returned by the bounded
            # duty queries; expansion remains available to normal searches.
            matches = [item for item in matches if item.query_hits > 0]
        matches.sort(
            key=lambda item: (
                -round(item.support, 6),
                -item.query_hits,
                -item.score,
                item.candidate.unit_code,
            )
        )
        matches = matches[:_MAX_UNITS_PER_SUBCATEGORY]
        if not matches:
            continue
        representative = matches[0].candidate
        paths.append(
            ClassificationPath(
                major_code=category[0],
                middle_code=category[1],
                small_code=category[2],
                sub_code=category[3],
                label=_classification_label(representative),
            )
        )
        remaining = min(category_budgets[category_index], _MAX_TOTAL_UNITS - len(units))
        for match in matches[:remaining]:
            candidate = match.candidate
            units.append(
                IncludedUnit(
                    unit_code=candidate.unit_code.strip(),
                    unit_name=candidate.unit_name.strip(),
                    unit_level=candidate.unit_level.strip() if candidate.unit_level else None,
                    selection_reason="공고문 직무수행내역 기반 자동 매칭·검토 필요",
                )
            )
        subcategory = representative.sub_name or representative.classification_path
        definition = (representative.duty_definition or "").strip()
        covered = assignment[category]
        matched_terms = tuple(
            dict.fromkeys(
                term for index in covered for term in fits[index][category].matched_terms
            )
        )
        notes.append(
            f"핵심 매칭 근거 — {category[3]} {subcategory}: 공고문 업무 "
            f"{len({owners[index] for index in covered})}건"
            f"('{"', '".join(_shorten(queries[index]) for index in covered)}')의 "
            f"핵심어('{', '.join(matched_terms[:8])}')와 NCS 검색 결과를 합산해 선정했습니다."
            + (
                " 낱말 하나만 맞아 다른 직무의 세분류일 수 있습니다. 맞지 않으면 직무명을 "
                "'문헌정보관리'처럼 NCS 세분류 이름으로 적고 다시 만들어 주세요."
                if all(fits[index][category].thin for index in covered)
                else ""
            )
            + (f" 직무정의: {definition[:350]}" if definition else "")
        )
        if len(units) >= _MAX_TOTAL_UNITS:
            break

    if not paths or not units:
        raise AutomaticDraftPlanningError(
            "ncs_units_not_found",
            "선정 세분류에서 사용할 NCS 능력단위를 찾지 못했습니다.",
        )
    uncovered = _uncovered_duties(duties, clauses, assignment)
    if uncovered:
        notes.append(
            f"NCS 근거 미확보 업무: '{"', '".join(uncovered)}'. "
            f"이번에 고른 세분류(최대 {_MAX_SUBCATEGORIES}개)의 능력단위로 연결하지 못했습니다. "
            "업무 문구는 공고문 그대로 남기고 NCS 근거는 붙이지 않았습니다."
        )
    notes.append(
        f"선정 능력단위 {len(units)}개: "
        + ", ".join(f"{_subcategory_display_name(path)} 세분류" for path in paths)
        + ". 필요지식·기술·태도는 선택 능력단위요소의 NCS KSA 원문에서 구성합니다."
    )
    notes.append(
        "직업기초능력과 자격은 능력단위 KSA와 별도 체계이므로 NCS 직접근거로 자동 생성하지 않습니다."
    )
    return AutomaticScopePlan(role, title, duties, tuple(paths), tuple(units), tuple(notes))


async def _plan_with_selector(
    source: NcsSourcePort,
    selector: ScopeSelectorPort,
    *,
    role: RoleCandidate,
    title: str,
    duties: tuple[str, ...],
    matching_duties: tuple[str, ...],
    ignored_generic_duties: tuple[str, ...],
) -> AutomaticScopePlan | None:
    """Let the selector pick units, or return ``None`` to use the bigram plan."""

    pool = await _llm_candidate_pool(source, matching_duties)
    if not pool:
        return None
    result = await _select_scope_safely(selector, title, matching_duties, pool)
    if result is None:
        return None

    # The selector reports duties it could not cover.  Searching those terms
    # explicitly is the retrieval round a human would run next, and it is what
    # rescues a duty whose vocabulary never appeared in the first sweep.
    if result.unmatched_duties:
        extra = await _llm_candidate_pool(
            source,
            tuple(result.unmatched_duties),
            exclude=frozenset(candidate.unit_code for candidate in pool),
        )
        if extra:
            keep = max(0, _LLM_POOL_LIMIT - len(extra))
            widened = pool[:keep] + extra
            retried = await _select_scope_safely(selector, title, matching_duties, widened)
            if retried is not None:
                pool, result = widened, retried

    by_code = {candidate.unit_code: candidate for candidate in pool}
    chosen = [
        (by_code[choice.unit_code], choice.reason)
        for choice in result.choices
        if choice.unit_code in by_code
    ]
    if not chosen:
        return None

    paths: list[ClassificationPath] = []
    units: list[IncludedUnit] = []
    seen_categories: set[tuple[str, str, str, str]] = set()
    for candidate, reason in chosen[:_MAX_TOTAL_UNITS]:
        category = _category_key(candidate)
        if category is None:
            continue
        if category not in seen_categories:
            seen_categories.add(category)
            paths.append(
                ClassificationPath(
                    major_code=category[0],
                    middle_code=category[1],
                    small_code=category[2],
                    sub_code=category[3],
                    label=_classification_label(candidate),
                )
            )
        units.append(
            IncludedUnit(
                unit_code=candidate.unit_code.strip(),
                unit_name=candidate.unit_name.strip(),
                unit_level=candidate.unit_level.strip() if candidate.unit_level else None,
                selection_reason=(
                    f"CLI 보조 선정·검토 필요: {reason}"[:_MAX_SELECTION_REASON_LENGTH]
                ),
            )
        )
    if not paths or not units:
        return None

    notes: list[str] = [
        "능력단위 선정 방식 — 공식 CLI 제공자가 NCS MCP 검색 결과 "
        f"{len(pool)}개 후보 중에서 선정했습니다. 제공자는 검색으로 확인된 능력단위 코드만 "
        "고를 수 있으며 능력단위명·정의·분류·수준은 모두 NCS 원천 값을 그대로 사용합니다."
    ]
    if ignored_generic_duties:
        notes.append(
            "NCS 매칭 제외 — '"
            + "', '".join(ignored_generic_duties)
            + "' 항목은 조직 고유 지시 업무로 보존하되 NCS 세분류·능력단위 선정 근거로 사용하지 않았습니다."
        )
    if result.unmatched_duties:
        notes.append(
            "NCS 근거 미확보 업무 — '"
            + "', '".join(result.unmatched_duties)
            + "' 항목은 후보 능력단위로 연결하지 못했습니다. 조직 입력으로만 보존됩니다."
        )
    notes.append(
        f"선정 능력단위 {len(units)}개: "
        + ", ".join(f"{_subcategory_display_name(path)} 세분류" for path in paths)
        + ". 필요지식·기술·태도는 선택 능력단위요소의 NCS KSA 원문에서 구성합니다."
    )
    notes.append(
        "직업기초능력과 자격은 능력단위 KSA와 별도 체계이므로 NCS 직접근거로 자동 생성하지 않습니다."
    )
    return AutomaticScopePlan(
        role,
        title,
        duties,
        tuple(paths),
        tuple(units),
        tuple(notes),
        selection_mode="llm_assisted",
    )


async def _llm_candidate_pool(
    source: NcsSourcePort,
    duties: tuple[str, ...],
    *,
    exclude: frozenset[str] = frozenset(),
) -> tuple[ScopeCandidate, ...]:
    """Recall a wide pool in two phases, then let the selector be the filter.

    Phase one uses single nouns because ``ncs_search`` matches literal
    substrings: the space-joined pairs the deterministic planner builds mostly
    return nothing.  Phase two re-queries each subcategory *by name*, which
    matches the ``duty_definition`` carried on every unit in that subcategory
    and so returns its whole roster.  Without phase two the selector would
    choose from only the handful of units whose own name happened to contain a
    duty keyword, which is the recall gap that made keyword-only matching miss
    the right unit.
    """

    queries: list[str] = []
    for terms in (
        tuple(_domain_terms(duty) for duty in duties[:_MAX_DUTY_QUERIES]),
        tuple(_query_terms(duty) for duty in duties[:_MAX_DUTY_QUERIES]),
    ):
        for duty_terms in terms:
            for term in duty_terms:
                if term not in queries:
                    queries.append(term)
    if not queries:
        return ()

    pool: dict[str, ScopeCandidate] = {}
    keyword_results = await _search_many(
        source,
        tuple(queries[:_MAX_POOL_QUERIES]),
        _SEARCH_LIMIT,
    )
    _absorb_candidates(keyword_results.values(), pool, exclude)

    subcategory_frequency: Counter[str] = Counter()
    for candidate in pool.values():
        name = (candidate.sub_name or "").strip()
        if name:
            subcategory_frequency[name] += 1
    roster_queries = tuple(
        name for name, _ in subcategory_frequency.most_common(_MAX_ROSTER_QUERIES)
    )
    if roster_queries:
        roster_results = await _search_many(source, roster_queries, _EXPANSION_LIMIT)
        _absorb_candidates(roster_results.values(), pool, exclude)

    # Order by how strongly each subcategory was implicated so that trimming to
    # the pool limit drops fringe subcategories rather than roster members of a
    # clearly matched one.
    ordered = sorted(
        pool.values(),
        key=lambda item: (
            -subcategory_frequency.get((item.sub_name or "").strip(), 0),
            item.classification_path,
            item.unit_code,
        ),
    )
    return tuple(ordered[:_LLM_POOL_LIMIT])


def _absorb_candidates(
    result_groups: Iterable[list[ScopeCandidate]],
    pool: dict[str, ScopeCandidate],
    exclude: frozenset[str],
) -> None:
    """Merge search results into the pool, keeping the richest row per unit."""

    for candidates in result_groups:
        for candidate in candidates:
            code = candidate.unit_code.strip()
            if not code or code in exclude or not candidate.unit_name.strip():
                continue
            if _category_key(candidate) is None:
                continue
            previous = pool.get(code)
            if previous is None or _candidate_richness(candidate) > _candidate_richness(previous):
                pool[code] = candidate


async def _select_scope_safely(
    selector: ScopeSelectorPort,
    title: str,
    duties: tuple[str, ...],
    pool: tuple[ScopeCandidate, ...],
) -> ScopeSelectionResult | None:
    """Run the selector off the event loop, treating any failure as a fallback.

    Every failure mode here — provider missing, not logged in, usage exhausted,
    malformed output, unknown unit code — has the same correct response: use the
    deterministic plan instead of blocking the draft.
    """

    try:
        request = ScopeSelectionRequest(
            job_title=title,
            duties=duties,
            candidates=tuple(
                ScopeSelectionCandidate(
                    unit_code=candidate.unit_code.strip(),
                    unit_name=candidate.unit_name.strip(),
                    classification_label=_classification_label(candidate),
                    unit_definition=candidate.unit_definition,
                    duty_definition=candidate.duty_definition,
                )
                for candidate in pool
            ),
        )
    except ValueError:
        return None
    try:
        return await asyncio.to_thread(selector.select_scope, request)
    except Exception:
        return None


def _select_role(
    extraction: AnnouncementExtraction,
    *,
    require_title: bool = True,
) -> RoleCandidate:
    with_duties = [
        (index, role)
        for index, role in enumerate(extraction.role_candidates)
        if any(not is_attachment_reference(duty.text) for duty in role.duties)
    ]
    eligible = [
        (index, role)
        for index, role in with_duties
        if role.role_title is not None or not require_title
    ]
    if not eligible:
        if with_duties:
            message = "공고문에서 업무는 읽었지만 직무명을 찾지 못했습니다. 직무명 칸에 적어 주세요."
        elif any(flag.code == "attachment_reference_only" for flag in extraction.review_flags) or any(
            role.duties for role in extraction.role_candidates
        ):
            message = (
                "공고문에는 붙임 문서를 보라는 말만 있고 업무 내용이 없습니다. "
                "붙임 문서를 올리거나 업무를 붙여넣어 주세요."
            )
        else:
            message = (
                "공고문에서 업무를 찾지 못했습니다. '담당업무'라고 제목을 적고 "
                "그 아래에 업무를 한 줄에 하나씩 적어 주세요."
            )
        raise AutomaticDraftPlanningError("announcement_job_details_missing", message)
    # More concrete duties win; source order is the stable tie-breaker.
    return max(
        eligible,
        key=lambda item: (
            sum(not _is_generic_assignment_duty(duty.text) for duty in item[1].duties),
            len(item[1].duties),
            -item[0],
        ),
    )[1]


def _is_generic_assignment_duty(value: str) -> bool:
    normalized = " ".join(value.split())
    return bool(_GENERIC_ASSIGNMENT_DUTY_RE.search(normalized))


def _is_ncs_matching_excluded_duty(value: str) -> bool:
    """Keep broad or legally sensitive duties as organization input only."""

    normalized = " ".join(value.split())
    return _is_generic_assignment_duty(normalized) or any(
        pattern.search(normalized) for pattern in _ORGANIZATION_ONLY_DUTY_RES
    )


def _matching_duties(duties: tuple[str, ...]) -> tuple[str, ...]:
    expanded: list[str] = []
    for duty in duties:
        if _is_ncs_matching_excluded_duty(duty):
            continue
        for clause in _expand_compound_duty(duty):
            if clause and clause not in expanded:
                expanded.append(clause)
    return tuple(expanded)


def _duty_clauses(duties: tuple[str, ...]) -> tuple[tuple[str, int], ...]:
    """Split duties into searchable clauses, each with the index of its duty.

    급여 지급 및 전표 작성 names two fields of work.  Searching it as one phrase
    lets the first field hide the second.
    """

    clauses: list[tuple[str, int]] = []
    for index, duty in enumerate(duties):
        if _is_ncs_matching_excluded_duty(duty):
            continue
        parts = _expand_compound_duty(duty)
        if len(parts) == 1:
            parts = _split_clauses(parts[0])
        clauses.extend((part, index) for part in dict.fromkeys(parts) if part)
    return tuple(clauses)


def _split_clauses(value: str) -> tuple[str, ...]:
    """Split at 및, commas and 와/과, keeping bare actions with their object."""

    if re.search(r"[()]", value) or any(trigger in value for trigger in _SEMANTIC_SEARCH_EXPANSIONS):
        return (value,)
    starts = [0]
    ends: list[int] = []
    for match in _CLAUSE_SPLIT_RE.finditer(value):
        word = value[: match.end()].split()[-1]
        if _NOUN_ENDING_GWA_RE.search(word) and not _SEONG_ACTION_RE.search(word):
            continue
        if len(value[starts[-1] : match.start()].split()) == 1 and re.search(r"[와과]\s+$", match.group(0)):
            continue  # 교환과 환불 처리 shares one action; 교환 alone would find heat exchangers.
        ends.append(match.start())
        starts.append(match.end())
    ends.append(len(value))
    if len(starts) > 1 and len(value[starts[-1] :].split()) == 1:
        starts.pop()  # 채용 계획 수립과 공고: 공고 alone says nothing.
        ends.pop(-2)
    spans: list[tuple[int, int]] = []
    for start, end in zip(starts, ends, strict=True):
        if any(term not in _WEAK_TERMS for term in _query_terms(value[start:end])) or not spans:
            spans.append((start, end))
        else:
            spans[-1] = (spans[-1][0], end)
    if len(spans) > 1 and all(term in _WEAK_TERMS for term in _query_terms(value[slice(*spans[0])])):
        spans[:2] = [(spans[0][0], spans[1][1])]
    return tuple(value[start:end].strip() for start, end in spans)


def _uncovered_duties(
    duties: tuple[str, ...],
    clauses: tuple[tuple[str, int], ...],
    assignment: dict[tuple[str, str, str, str], tuple[int, ...]],
) -> tuple[str, ...]:
    """Name duties, or the part of a duty, that no selected subcategory explains."""

    covered = {index for indexes in assignment.values() for index in indexes}
    names: list[str] = []
    for duty_index, duty in enumerate(duties):
        if _is_ncs_matching_excluded_duty(duty):
            continue
        own = [index for index, (_, owner) in enumerate(clauses) if owner == duty_index]
        missing = [clauses[index][0] for index in own if index not in covered]
        names.extend([duty] if len(missing) == len(own) else missing)
    return tuple(dict.fromkeys(names))


def _expand_compound_duty(value: str) -> tuple[str, ...]:
    """Split a parenthesized equipment list while preserving stated intent."""

    normalized = " ".join(value.replace("유지 보수", "유지보수").split())
    intent = _stated_action_intent(normalized)
    if not intent:
        return (normalized,)

    groups = re.findall(r"\(([^()]*)\)", normalized)
    list_group = next(
        (
            group
            for group in groups
            if len(re.split(r"[,;·]", group)) >= 2
        ),
        None,
    )
    if list_group is None:
        return (normalized,)

    clauses: list[str] = []
    for raw_item in re.split(r"[,;·]", list_group):
        item = re.sub(r"(?:\s+등(?:의)?)$", "", raw_item).strip(" -")
        if item:
            clauses.append(f"{item} {intent}")

    # Keep a stated whole-facility target as the general electrical scope.
    outside = normalized.replace(f"({list_group})", " ")
    facility_match = re.search(
        rf"([0-9A-Za-z가-힣]+시설물)\s*(?:{re.escape(intent)})",
        outside,
    )
    if facility_match:
        clauses.append(f"{facility_match.group(1)} {intent}")
    return tuple(dict.fromkeys(clauses)) or (normalized,)


def _stated_action_intent(value: str) -> str:
    normalized = value.casefold()
    for phrase in (
        "유지보수",
        "유지관리",
        "정기점검",
        "자체점검",
        "자율점검",
        "점검",
        "정비",
        "시운전",
        "시공",
        "설치",
        "운영",
        "설계",
    ):
        if phrase in normalized:
            return phrase
    return ""


def _duty_terms(
    duty: str,
    search_results: dict[str, list[ScopeCandidate]],
    unit_matches: dict[str, _UnitMatch],
    evidence_texts: dict[str, tuple[str, ...]],
    compact_units: dict[str, tuple[tuple[str, float], ...]] | None = None,
) -> tuple[_DutyTerm, ...]:
    """Weigh each word of a duty by how few subcategories mention it."""

    variants = _search_variants(duty)
    bridged = bool(variants) and set(variants).issubset(_SEMANTIC_SEARCH_VALUES)
    terms: list[_DutyTerm] = []
    words = variants if bridged else _query_terms(re.sub(r"(?<=[가-힣]{2})하기\b", "", duty))
    for word in words:
        aliases = [word]
        for source_term, replacements in _SEARCH_SYNONYMS.items():
            if source_term in word:
                aliases.extend(word.replace(source_term, value) for value in replacements)
        found = frozenset(
            candidate.unit_code for alias in aliases for candidate in search_results.get(alias, ())
        ) | frozenset(
            code
            for code, texts in evidence_texts.items()
            if any(alias in text for alias in aliases for text in texts)
        )
        term = _DutyTerm(tuple(aliases), not bridged and word in _WEAK_TERMS, 1.0, found)
        spread = {
            _category_key(match.candidate)
            for code, match in unit_matches.items()
            if term.hit(match.candidate, compact_units[code] if compact_units is not None else None) > 0
        }
        if not spread and _CONJUGATED_RE.search(word):
            continue
        weight = 1.0 / (1.0 + math.log2(max(1, len(spread))) / 2)
        if not spread and not bridged and word == words[-1]:
            # The closing word usually names the action, as in 숙소 물색.
            weight = _UNKNOWN_ACTION_WEIGHT
        terms.append(replace(term, weight=weight * (_WEAK_TERM_WEIGHT if term.weak else 1.0)))
    return tuple(terms)


def _unit_support(terms: tuple[_DutyTerm, ...], candidate: ScopeCandidate) -> float:
    fields = _candidate_fields(candidate)
    return sum(term.weight * term.hit(candidate, fields) for term in terms)


def _title_terms(title: str) -> tuple[str, ...]:
    """Words of a job title that may name an NCS subcategory, as in 환경미화원."""

    terms: list[str] = []
    for token in _query_terms(re.sub(r"[()]", " ", title)):
        stem = _ROLE_SUFFIX_RE.sub("", token)
        if stem not in terms and stem not in _GENERIC_TITLE_TERMS:
            terms.append(stem)
    return tuple(terms[:_MAX_TITLE_TERMS])


def _title_fit(title_terms: tuple[str, ...], items: list[ScopeCandidate]) -> float:
    """How clearly the job title names this subcategory, from 0 to 1."""

    first = items[0]
    name = "".join((first.sub_name or "").split()).casefold()
    definition = "".join(f"{first.small_name or ''}{first.duty_definition or ''}".split()).casefold()
    units = ["".join(item.unit_name.split()).casefold() for item in items]
    fit = 0.0
    for term in title_terms:
        if name == term or name in {f"{term}관리", f"{term}운영"}:
            strength = 1.0
        elif term in re.split(r"[·,/()]", name) or name.startswith(term):
            strength = 0.9
        elif term in name:
            strength = 0.7
        elif any(term in unit for unit in units):
            strength = 0.5
        elif term in definition:
            strength = 0.4
        else:
            strength = 0.0
        fit = max(fit, strength)
    return fit


def _titled_categories(
    title_fit: dict[tuple[str, str, str, str], float],
) -> frozenset[tuple[str, str, str, str]]:
    """Subcategories that the job title names without ambiguity.

    전기 begins the names of dozens of subcategories and points to none of them.
    """

    exact = frozenset(category for category, fit in title_fit.items() if fit >= 1.0)
    named = frozenset(category for category, fit in title_fit.items() if fit >= _TITLE_CONFIRMED)
    return exact or (named if len(named) == 1 else frozenset())


def _category_fits(
    duties: tuple[str, ...],
    duty_terms: tuple[tuple[_DutyTerm, ...], ...],
    unit_matches: dict[str, _UnitMatch],
    title_terms: tuple[str, ...],
) -> tuple[dict[tuple[str, str, str, str], _CategoryFit], ...]:
    """Score every subcategory that a duty gives real evidence for."""

    members: dict[tuple[str, str, str, str], list[ScopeCandidate]] = {}
    for code in sorted(unit_matches):
        candidate = unit_matches[code].candidate
        category = _category_key(candidate)
        if category is not None:
            members.setdefault(category, []).append(candidate)
    title_fit = {category: _title_fit(title_terms, items) for category, items in members.items()}
    titled = _titled_categories(title_fit)
    fields = {
        category: [(item, _candidate_fields(item)) for item in items]
        for category, items in members.items()
    }

    drafts: list[dict[tuple[str, str, str, str], _CategoryFit]] = []
    for duty, terms in zip(duties, duty_terms, strict=True):
        by_category: dict[tuple[str, str, str, str], _CategoryFit] = {}
        strong_weight = sum(term.weight for term in terms if not term.weak)
        for category, items in members.items():
            # Coverage, co-occurrence and unit support use the same evidence.
            # Keep these scores only for the current duty and subcategory.
            scores = [
                tuple(term.hit(item, compact) for term in terms)
                for item, compact in fields[category]
            ]
            hits = {
                term.aliases[0]: max(row[index] for row in scores)
                for index, term in enumerate(terms)
            }
            matched = tuple(term.aliases[0] for term in terms if hits[term.aliases[0]] > 0)
            strong = [term for term in terms if not term.weak and hits[term.aliases[0]] > 0]
            confirmed = category in titled
            # A confirmed title may stand in for telling words only when the duty has none.
            if not matched or (not strong and (strong_weight or not confirmed)):
                continue
            coverage = (
                sum(term.weight * min(1.0, hits[term.aliases[0]]) for term in strong) / strong_weight
                if strong_weight
                else 0.0
            )
            together = max(
                sum(not term.weak and hit > 0 for term, hit in zip(terms, row, strict=True))
                for row in scores
            )
            name_matched = any(hit >= _SUBCATEGORY_NAME_HIT for hit in hits.values())
            named = any(
                (hits[term.aliases[0]] >= _SUBCATEGORY_NAME_HIT and term.weight >= _TELLING_WEIGHT)
                or (
                    term.weight >= _UNIQUE_WEIGHT
                    and (
                        hits[term.aliases[0]] >= _UNIT_NAME_HIT
                        or (hits[term.aliases[0]] >= _DEFINITION_HIT and name_matched)
                    )
                )
                for term in strong
            )
            # 소방시설 점검 is what the unit 소방시설점검 is about, even though 점검 alone says little.
            unit_named = len(terms) >= 2 and any(
                any(not term.weak and hit >= _UNIT_NAME_HIT for term, hit in zip(terms, row, strict=True))
                and all(hit > 0 for hit in row)
                for row in scores
            )
            best_unit = max(
                sum(term.weight * hit for term, hit in zip(terms, row, strict=True))
                for row in scores
            )
            spread = sum(term.weight * hits[term.aliases[0]] for term in terms)
            name = items[0].sub_name or ""
            # 점검·설계·시공 of the same equipment belong to different subcategories.
            # Scaling keeps the evidence itself decisive: intent alone adds nothing.
            intent = 1.0 + 0.3 * _intent_alignment(duty, f"{name} {items[0].duty_definition or ''}")
            intent += 0.15 * _subcategory_intent_fit(duty, name)
            by_category[category] = _CategoryFit(
                (best_unit + 0.5 * spread) * max(0.1, intent) * (0.5 + 0.5 * coverage),
                coverage,
                matched,
                together < 2 and not named and not unit_named,
                last_resort=len(members) == 1
                or any(hits[term.aliases[0]] >= _UNIT_NAME_HIT for term in strong),
            )
        drafts.append(by_category)

    fits: list[dict[tuple[str, str, str, str], _CategoryFit]] = []
    supporting_duties = Counter(
        category
        for by_category in drafts
        for category, fit in by_category.items()
        if fit.coverage >= _MIN_DUTY_COVERAGE
    )
    for by_category in drafts:
        scored: dict[tuple[str, str, str, str], _CategoryFit] = {}
        for category, fit in by_category.items():
            agreeing = supporting_duties[category] - int(fit.coverage >= _MIN_DUTY_COVERAGE)
            confirmed = category in titled
            if not confirmed and fit.coverage < _MIN_DUTY_COVERAGE:
                continue
            boost = 1.0 + _TITLE_BOOST * title_fit[category] + _COHERENCE_BOOST * agreeing / max(1, len(drafts) - 1)
            scored[category] = replace(
                fit,
                score=fit.score * boost,
                thin=fit.thin and not confirmed,
                titled=confirmed,
            )
        fits.append(scored)
    return tuple(fits)


def _select_categories(
    fits: tuple[dict[tuple[str, str, str, str], _CategoryFit], ...],
    clause_weights: tuple[float, ...],
    titled: frozenset[tuple[str, str, str, str]] = frozenset(),
    *,
    allow_thin: bool = False,
) -> dict[tuple[str, str, str, str], tuple[int, ...]]:
    """Pick the fewest subcategories that explain the duties, up to the limit.

    A subcategory is added only while it explains a duty that nothing selected
    so far explains.  Unused slots stay empty: an unrelated subcategory would
    put knowledge and skills into the document that no duty asks for.
    """

    remaining = {index: by_category for index, by_category in enumerate(fits) if by_category}
    selected: list[tuple[str, str, str, str]] = []
    explained: list[int] = []
    while remaining and len(selected) < _MAX_SUBCATEGORIES:
        gains: dict[tuple[str, str, str, str], float] = {}
        support: dict[tuple[str, str, str, str], int] = {}
        for index, by_category in remaining.items():
            best = max(fit.score for fit in by_category.values())
            for category, fit in by_category.items():
                relative = fit.score / best
                if relative >= _SHARED_DUTY_FIT:
                    gain = clause_weights[index] * relative**2 * (_TITLED_GAIN if category in titled else 1.0)
                    gains[category] = gains.get(category, 0.0) + gain
                    # Two duties that each match one word support each other.
                    enough = not fit.thin or (allow_thin and fit.last_resort)
                    support[category] = support.get(category, 0) + (2 if enough else 1)
        gains = {category: gain for category, gain in gains.items() if support[category] >= 2}
        if not gains:
            break
        total = {
            category: sum(by_category[category].score for by_category in fits if category in by_category)
            for category in gains
        }
        chosen = min(
            gains,
            key=lambda category: (-round(gains[category], 6), -round(total[category], 6), category),
        )
        covered = tuple(
            index
            for index, by_category in remaining.items()
            if chosen in by_category
            and by_category[chosen].score
            >= _SHARED_DUTY_FIT * max(fit.score for fit in by_category.values())
        )
        selected.append(chosen)
        explained.extend(covered)
        for index in covered:
            del remaining[index]

    # Give each duty to the selected subcategory that explains it best, which
    # may be one picked after the duty was already explained.
    owned: dict[tuple[str, str, str, str], tuple[int, ...]] = {}
    for index in sorted(explained):
        owner = min(
            (category for category in selected if category in fits[index]),
            key=lambda category: (-round(fits[index][category].score, 6), category),
        )
        owned[owner] = (*owned.get(owner, ()), index)
    order = sorted(owned, key=lambda category: (-len(owned[category]), owned[category][0]))
    return {category: owned[category] for category in order}


def _quoted(values: tuple[str, ...], limit: int = 5) -> str:
    text = "'" + "', '".join(_shorten(value) for value in values[:limit]) + "'"
    return f"{text} 외 {len(values) - limit}건" if len(values) > limit else text


def _shorten(value: str, limit: int = 40) -> str:
    return value if len(value) <= limit else value[: limit - 1].rstrip() + "…"


def _category_unit_budgets(category_count: int) -> tuple[int, ...]:
    if category_count <= 0:
        return ()
    if category_count == 1:
        return (min(_MAX_UNITS_PER_SUBCATEGORY, _MAX_TOTAL_UNITS),)
    if category_count == 2:
        return (15, 10)
    return (14, 6, 5)


def _category_key(candidate: ScopeCandidate) -> tuple[str, str, str, str] | None:
    values = (candidate.major_code, candidate.middle_code, candidate.small_code, candidate.sub_code)
    if any(not isinstance(value, str) or not value.strip() for value in values):
        return None
    return tuple(value.strip() for value in values)  # type: ignore[return-value]


def _classification_label(candidate: ScopeCandidate) -> str:
    names = (candidate.major_name, candidate.middle_name, candidate.small_name, candidate.sub_name)
    if all(isinstance(name, str) and name.strip() for name in names):
        return " > ".join(str(name).strip() for name in names)
    return candidate.classification_path.strip()


def _subcategory_display_name(path: ClassificationPath) -> str:
    parts = [part.strip() for part in path.label.split(">") if part.strip()]
    return parts[-1] if parts else path.sub_code


def _tokens(value: str) -> set[str]:
    return {token.casefold() for token in _TOKEN_RE.findall(value)}


def _search_variants(value: str) -> tuple[str, ...]:
    terms = list(_query_terms(value))
    if not terms:
        normalized = value.strip()
        return (normalized,) if normalized else ()

    normalized_value = value.casefold()
    variants: list[str] = list(
        dict.fromkeys(
            expansion
            for trigger, expansions in _SEMANTIC_SEARCH_EXPANSIONS.items()
            if trigger in normalized_value
            for expansion in expansions
        )
    )
    if variants:
        # Sensitive-domain bridges are deliberately exclusive. Combining them
        # with generic fragments such as "사건 조사" or "교육 운영" can rank
        # unrelated occupations (for example aviation accident investigation).
        return tuple(variants[:_MAX_SEARCH_VARIANTS_PER_DUTY])
    # Words that fit any job (작성, 지원) are searched only next to a telling word.
    domain_terms = [term for term in terms if term not in _WEAK_TERMS] or [
        term for term in terms if term not in _ACTION_TERMS
    ]
    # A noun/action pair is more precise when the MCP full sentence search is
    # too restrictive (for example, "소방시설 자체점검").
    if domain_terms:
        anchor = domain_terms[0]
        for term in terms:
            if term == anchor:
                continue
            pair = f"{anchor} {term}"
            if pair not in variants:
                variants.append(pair)
        # Generic actions such as "점검" must not be searched alone because
        # they match unrelated occupations. Domain terms are safe fallbacks.
        variants.extend(term for term in domain_terms if term not in variants)
    else:
        variants.extend(terms)
    for variant in tuple(variants):
        for source_term, replacements in _SEARCH_SYNONYMS.items():
            if source_term not in variant:
                continue
            for replacement in replacements:
                synonym_variant = variant.replace(source_term, replacement)
                if synonym_variant not in variants:
                    variants.append(synonym_variant)
    return tuple(variants[:_MAX_SEARCH_VARIANTS_PER_DUTY])


def _query_terms(value: str) -> tuple[str, ...]:
    terms: list[str] = []
    for raw_token in _TOKEN_RE.findall(value):
        token = _strip_particle(raw_token.casefold())
        if len(token) < 2 or token in _SEARCH_STOPWORDS or token in terms:
            continue
        terms.append(token)
    return tuple(terms)


def _domain_terms(value: str) -> tuple[str, ...]:
    return tuple(term for term in _query_terms(value) if term not in _ACTION_TERMS)


def _strip_particle(value: str) -> str:
    token = value
    if _NOUN_ENDING_RE.search(token) and not _SEONG_ACTION_RE.search(token):
        return token
    for suffix in _PARTICLE_SUFFIXES:
        if token.endswith(suffix) and len(token) - len(suffix) >= 2:
            return token[: -len(suffix)]
    return token


def _candidate_richness(candidate: ScopeCandidate) -> tuple[int, int, int, int]:
    return (
        int(bool(candidate.sub_name)),
        int(bool(candidate.duty_definition)),
        int(bool(candidate.unit_definition)),
        len(candidate.classification_path),
    )


def _text_similarity(left: str, right: str) -> float:
    left_grams = _character_ngrams(left)
    right_grams = _character_ngrams(right)
    if not left_grams or not right_grams:
        return 0.0
    return len(left_grams.intersection(right_grams)) / (
        (len(left_grams) * len(right_grams)) ** 0.5
    )


def _character_ngrams(value: str) -> set[str]:
    normalized = "".join(re.findall(r"[0-9A-Za-z가-힣]+", value.casefold()))
    if len(normalized) < 2:
        return {normalized} if normalized else set()
    return {normalized[index : index + 2] for index in range(len(normalized) - 1)}


def _intent_alignment(duty: str, classification: str) -> float:
    duty_terms = set(_query_terms(duty))
    target = classification.casefold()
    score = 0.0
    for requested, positive, competing in (
        (_MAINTENANCE_INTENT, _MAINTENANCE_INTENT, _DESIGN_INTENT | _INSTALLATION_INTENT),
        (_DESIGN_INTENT, _DESIGN_INTENT, _MAINTENANCE_INTENT | _INSTALLATION_INTENT),
        (_INSTALLATION_INTENT, _INSTALLATION_INTENT, _MAINTENANCE_INTENT | _DESIGN_INTENT),
    ):
        if not duty_terms.intersection(requested):
            continue
        if any(term in target for term in positive):
            score += 1.0
        elif any(term in target for term in competing):
            score -= 1.0
    return score


def _subcategory_intent_fit(duty: str, subcategory: str) -> float:
    duty_terms = set(_query_terms(duty))
    target = subcategory.casefold()
    if duty_terms.intersection(_MAINTENANCE_INTENT):
        if any(term in target for term in ("정비", "유지", "운영", "안전관리", "점검")):
            return 2.0
        if any(term in target for term in ("설계", "공사", "시공", "설치")):
            return -1.0
    if duty_terms.intersection(_DESIGN_INTENT) and "설계" in target:
        return 2.0
    if duty_terms.intersection(_INSTALLATION_INTENT) and any(
        term in target for term in ("설치", "공사", "시공")
    ):
        return 2.0
    return 0.0


async def _search_many(
    source: NcsSourcePort,
    queries: tuple[str, ...],
    limit: int,
) -> dict[str, list[ScopeCandidate]]:
    found = await call_in_order(queries, lambda query: source.search_scope_candidates(query, limit))
    return dict(zip(queries, found, strict=True))


__all__ = [
    "AutomaticDraftPlanningError",
    "AutomaticScopePlan",
    "plan_automatic_scope",
]
