"""Application contract for deterministic JobProfile document rendering.

``JobProfile`` is the sole source of facts.  Rendered HWPX bytes and SVG
previews are disposable representations and never become another domain
record.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

from ncs_jd.domain.job_profile import JobProfile, ReviewFlag


HWPX_MEDIA_TYPE = "application/vnd.hancom.hwpx"
# The exact labels ``job_profile_to_template_values`` emits.  The agent-loop
# path needs them as its target field list, so they are named here rather than
# duplicated at each call site.
SUPPORTED_TEMPLATE_LABELS = (
    "채용분야",
    "대분류",
    "중분류",
    "소분류",
    "세분류",
    "능력단위",
    "직무수행내용",
    "필요지식",
    "필요기술",
    "직무수행태도",
    "필요자격",
    "직업기초능력",
    "비고/근거",
)

DRAFT_DISCLAIMER = (
    "본 문서는 검토용 초안(draft)이며 공식 승인 문서, 채용 결정, "
    "법적 적격성 판단 또는 공식 자격 인정이 아닙니다."
)


class DocumentRenderError(RuntimeError):
    """Base class for safe, structured renderer failures."""

    default_code = "document_render_error"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code or self.default_code

    def as_dict(self) -> dict[str, str]:
        return {"code": self.code, "message": str(self)}


class DocumentRenderTooLargeError(DocumentRenderError):
    default_code = "document_render_too_large"


class DocumentRenderTimeoutError(DocumentRenderError):
    default_code = "document_render_timeout"


class RendererNodeUnavailableError(DocumentRenderError):
    default_code = "node_unavailable"


class KordocRendererError(DocumentRenderError):
    default_code = "kordoc_error"


class InvalidRendererResponseError(DocumentRenderError):
    default_code = "invalid_renderer_response"


class InvalidHwpxError(DocumentRenderError):
    default_code = "invalid_hwpx"


class InvalidTemplateError(DocumentRenderError):
    default_code = "invalid_template"


@dataclass(frozen=True, slots=True)
class HwpxTemplate:
    """Optional presentation template; it is never a source of job facts."""

    source_name: str
    content: bytes
    field_values: tuple[tuple[str, str], ...] | None = None

    def __post_init__(self) -> None:
        if not self.source_name.strip():
            raise ValueError("template source_name must not be empty")
        if not isinstance(self.content, bytes):
            raise TypeError("template content must be bytes")
        if self.field_values is not None:
            labels = [label for label, _ in self.field_values]
            if any(not label.strip() for label in labels) or len(labels) != len(set(labels)):
                raise ValueError("template field labels must be unique and non-empty")
            if any(not isinstance(value, str) for _, value in self.field_values):
                raise TypeError("template field values must be strings")


@dataclass(frozen=True, slots=True)
class HwpxValidationSummary:
    valid: bool
    entry_count: int
    issue_count: int

    def __post_init__(self) -> None:
        if self.entry_count < 0 or self.issue_count < 0:
            raise ValueError("validation counts must not be negative")


@dataclass(frozen=True, slots=True)
class TemplateCapability:
    """Honest report of whether an uploaded template was preserved."""

    requested: bool = False
    supported: bool = False
    used: bool = False
    mode: Literal["standard_generate", "template_rebuild", "hwpx-preserve"] = "standard_generate"
    fallback_reason: str | None = None
    matched_fields: tuple[str, ...] = ()
    unmatched_fields: tuple[str, ...] = ()
    ambiguous_fields: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.used and (
            not self.requested
            or not self.supported
            or self.mode not in {"template_rebuild", "hwpx-preserve"}
        ):
            raise ValueError("used template must be a supported requested template mode")
        if not self.requested and (self.used or self.matched_fields):
            raise ValueError("unrequested template cannot be used or matched")


@dataclass(frozen=True, slots=True)
class RenderedHwpx:
    filename: str
    content: bytes
    validation: HwpxValidationSummary
    template_capability: TemplateCapability = field(default_factory=TemplateCapability)
    media_type: str = HWPX_MEDIA_TYPE

    def __post_init__(self) -> None:
        if not self.filename.strip() or not self.filename.casefold().endswith(".hwpx"):
            raise ValueError("rendered filename must end with .hwpx")
        if not self.content:
            raise ValueError("rendered HWPX must not be empty")
        if not self.validation.valid:
            raise ValueError("rendered HWPX validation must be successful")


@dataclass(frozen=True, slots=True)
class HwpxRenderPreview:
    svg: str
    page_count: int
    warnings: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.svg.lstrip().startswith("<svg"):
            raise ValueError("preview must contain an SVG document")
        if self.page_count < 1:
            raise ValueError("preview page_count must be positive")


@runtime_checkable
class DocumentRendererPort(Protocol):
    """Technology-neutral HWPX output boundary."""

    def render(
        self,
        profile: JobProfile,
        *,
        filename: str | None = None,
        template: HwpxTemplate | None = None,
    ) -> RenderedHwpx: ...

    def render_fields(
        self,
        field_values: tuple[tuple[str, str], ...],
        *,
        job_title: str,
        filename: str | None = None,
        template: HwpxTemplate | None = None,
    ) -> RenderedHwpx: ...

    def render_preview(self, content: bytes) -> HwpxRenderPreview: ...


def job_profile_to_markdown(profile: JobProfile) -> str:
    """Render a validated profile to stable, bounded, table-oriented Markdown.

    The function deliberately uses only presentation fields already present in
    the validated model.  Reference previews and raw criteria are not copied
    into the document body.
    """

    if not isinstance(profile, JobProfile):
        raise TypeError("profile must be a validated JobProfile")

    title = profile.job_description.job_title.text
    jd = profile.job_description
    spec = profile.person_specification

    lines = [
        f"# NCS 기반 채용 직무 설명자료 : {_md(title)}",
        "",
        f"> {DRAFT_DISCLAIMER}",
        "",
        "## 기본 정보",
        "",
        "| 항목 | 내용 |",
        "| --- | --- |",
        f"| 채용분야 | {_md(title)} |",
        f"| 문서상태 | {_md(profile.document_status)} |",
        "",
        "### NCS 분류체계",
        "",
        "| 대분류 | 중분류 | 소분류 | 세분류 | 전체 경로 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for path in profile.scope_selection.classification_paths:
        labels = _classification_labels(path.label)
        cells = (
            _coded_label(path.major_code, labels[0]),
            _coded_label(path.middle_code, labels[1]),
            _coded_label(path.small_code, labels[2]),
            _coded_label(path.sub_code, labels[3]),
            path.label,
        )
        lines.append("| " + " | ".join(_md(cell) for cell in cells) + " |")

    lines.extend(
        [
            "",
            "## 직무기술서",
            "",
            "| 항목 | 내용 |",
            "| --- | --- |",
            f"| 직무명 | {_md(title)} |",
            f"| 직무목적 | {_md(jd.job_purpose.text)} |",
            f"| 능력단위 | {_md(_grouped_by_subcategory(profile, profile.scope_selection.included_units, key=lambda unit: unit.unit_code, text=lambda unit: unit.unit_name))} |",
            f"| 주요책무 | {_items(_titled(item.title, item.summary) for item in jd.duties)} |",
            f"| 직무수행내용 | {_md(_grouped_by_subcategory(profile, jd.tasks, text=lambda item: _titled(item.title, item.description)))} |",
            f"| 핵심책임 | {_items(item.text for item in jd.responsibilities)} |",
            f"| 의사결정 권한 | {_items(item.text for item in jd.decision_authority)} |",
            f"| KPI·기대성과 | {_items(item.text for item in jd.kpis)} |",
            f"| 협업대상 | {_items(item.text for item in jd.collaboration)} |",
            f"| 보고관계 | {_items(item.text for item in jd.reporting_relationships)} |",
            f"| 비고/근거 | {_md(_ncs_basis_note(profile, _flags_for(profile, ('scope_selection', 'job_description'))))} |",
            "",
            "## 직무명세서",
            "",
            "| 항목 | 내용 |",
            "| --- | --- |",
            f"| 목표수준 | {_target_level(profile)} |",
            f"| 필요지식 | {_md(_grouped_by_subcategory(profile, spec.knowledge))} |",
            f"| 필요기술 | {_md(_grouped_by_subcategory(profile, spec.skills))} |",
            f"| 직무수행태도 | {_md(_grouped_by_subcategory(profile, spec.attitudes))} |",
            f"| 경력요건 | {_items(item.text for item in spec.experience_requirements)} |",
            f"| 학력요건 | {_items(item.text for item in spec.education_requirements)} |",
            f"| 공고 자격조건 | {_items(item.text for item in spec.qualification_requirements)} |",
            f"| 공고 우대사항 | {_items(item.text for item in spec.preference_requirements)} |",
            f"| 자격 참고 | {_advisory_items(item.text for item in spec.qualification_references)} |",
            f"| 직업기초능력 | {_advisory_items(item.text for item in spec.job_base_references)} |",
            f"| 비고/근거 | {_md(_ncs_basis_note(profile, _flags_for(profile, ('person_specification',))))} |",
            "",
            "---",
            "검토 후 조직의 승인 절차를 별도로 거쳐야 합니다.",
        ]
    )
    return "\n".join(lines) + "\n"


# The standard NCS 채용 직무 설명자료 form lays its rows out in this order, with
# the classification block right below 채용분야.  The agent returns fields in its
# own order (classification last), so rows are reordered to the form even when the
# classification stays a slash-joined line rather than a merged grid.
_STANDARD_FIELD_ORDER = (
    "채용분야",
    "대분류",
    "중분류",
    "소분류",
    "세분류",
    "능력단위",
    "직무수행내용",
    "필요지식",
    "필요기술",
    "직무수행태도",
    "필요자격",
    "직업기초능력",
    "비고/근거",
    "참고사이트",
)
_STANDARD_FIELD_INDEX = {
    "".join(label.split()): index for index, label in enumerate(_STANDARD_FIELD_ORDER)
}


def _standard_order_key(label: str) -> int:
    """Rank a field by the standard form order; unknown labels keep their tail."""

    return _STANDARD_FIELD_INDEX.get("".join(label.split()), len(_STANDARD_FIELD_ORDER))


def field_values_to_markdown(
    field_values: Iterable[tuple[str, str]],
    *,
    job_title: str,
) -> str:
    """Render an already-composed label/value document to bounded Markdown.

    The agent-loop path produces a finished field set rather than a
    ``JobProfile``.  Its prose is written directly against NCS records the agent
    read itself, so there is no structured model to round-trip through: parsing
    that prose back into a profile just to render it would invent structure the
    agent never asserted.  Emitting the pairs keeps what it wrote intact.

    The document is therefore a draft with the same disclaimer as the
    deterministic path, but its per-item ``source_refs`` invariant does not
    apply -- the agent's own ``비고/근거`` field carries the evidence instead.
    """

    title = str(job_title).strip()
    if not title:
        raise ValueError("job_title must not be empty")
    rows = [
        (str(label).strip(), str(value).strip())
        for label, value in field_values
    ]
    rows = [row for row in rows if row[0]]
    if not rows:
        raise ValueError("field_values must not be empty")
    labels = [label for label, _ in rows]
    if len(labels) != len(set(labels)):
        raise ValueError("field labels must be unique")
    # Stable sort keeps unknown labels in their original order after the known
    # form rows, so nothing is dropped -- only repositioned to match the form.
    rows.sort(key=lambda row: _standard_order_key(row[0]))

    lines = [
        f"# NCS 기반 채용 직무 설명자료 : {_md(title)}",
        "",
        f"> {DRAFT_DISCLAIMER}",
        "",
        "| 항목 | 내용 |",
        "| --- | --- |",
    ]
    lines.extend(
        f"| {_md(label)} | {_md(value) if value else '조직 입력 필요'} |" for label, value in rows
    )
    lines.extend(["", "---", "검토 후 조직의 승인 절차를 별도로 거쳐야 합니다."])
    return "\n".join(lines) + "\n"


def job_profile_to_template_values(profile: JobProfile) -> dict[str, str]:
    """Return the exact-label value set accepted by the safe template path."""

    if not isinstance(profile, JobProfile):
        raise TypeError("profile must be a validated JobProfile")
    paths = profile.scope_selection.classification_paths
    split_labels = [_classification_labels(path.label) for path in paths]
    jd = profile.job_description
    spec = profile.person_specification
    all_flags = tuple(profile.review_flags)
    return {
        "채용분야": jd.job_title.text,
        "대분류": "\n".join(_coded_label(path.major_code, labels[0]) for path, labels in zip(paths, split_labels, strict=True)),
        "중분류": "\n".join(_coded_label(path.middle_code, labels[1]) for path, labels in zip(paths, split_labels, strict=True)),
        "소분류": "\n".join(_coded_label(path.small_code, labels[2]) for path, labels in zip(paths, split_labels, strict=True)),
        "세분류": "\n".join(_coded_label(path.sub_code, labels[3]) for path, labels in zip(paths, split_labels, strict=True)),
        "능력단위": _grouped_by_subcategory(
            profile,
            profile.scope_selection.included_units,
            key=lambda unit: unit.unit_code,
            text=lambda unit: unit.unit_name,
        ),
        "직무수행내용": _announcement_duties_note(profile)
        + _grouped_by_subcategory(
            profile, jd.tasks, text=lambda item: _titled(item.title, item.description)
        ),
        "필요지식": _grouped_by_subcategory(profile, spec.knowledge),
        "필요기술": _grouped_by_subcategory(profile, spec.skills),
        "직무수행태도": _grouped_by_subcategory(profile, spec.attitudes),
        "필요자격": _plain_items(item.text for item in spec.qualification_requirements),
        "직업기초능력": _plain_advisory(item.text for item in spec.job_base_references),
        "비고/근거": "\n".join(
            part
            for part in (
                _announcement_requirements_note(profile),
                _ncs_basis_note(profile, all_flags, with_announcement_duties=True),
                DRAFT_DISCLAIMER,
            )
            if part
        ),
    }


def _classification_labels(label: str) -> tuple[str, str, str, str]:
    parts = [part.strip() for part in label.split(">") if part.strip()]
    parts.extend([""] * (4 - len(parts)))
    return tuple(parts[:4])  # type: ignore[return-value]


def _subcategory_digits(code: str) -> str:
    """The first eight digits of an NCS code identify its subcategory.

    A unit code like ``1901070111_22v3`` shares its ``19010701`` prefix with the
    ``19·01·07·01`` classification path.  Synthetic fixtures use non-numeric
    codes, which yield ``""`` and fall back to an ungrouped list.
    """

    digits = "".join(ch for ch in str(code) if ch.isdigit())
    return digits[:8] if len(digits) >= 8 else ""


def _subcategory_index(profile: JobProfile) -> tuple[dict[str, str], dict[str, str], list[str]]:
    """Map codes to a subcategory name, keyed by the shared 8-digit prefix.

    Returns ``(unit_code -> subcat_key, subcat_key -> 세분류명, ordered keys)``.
    """

    order: list[str] = []
    names: dict[str, str] = {}
    for path in profile.scope_selection.classification_paths:
        key = _subcategory_digits(
            f"{path.major_code}{path.middle_code}{path.small_code}{path.sub_code}"
        )
        if not key or key in names:
            continue
        names[key] = _classification_labels(path.label)[3] or path.label
        order.append(key)
    unit_keys = {
        unit.unit_code: _subcategory_digits(unit.unit_code)
        for unit in profile.scope_selection.included_units
    }
    return unit_keys, names, order


def _grouped_by_subcategory(
    profile: JobProfile,
    items: Iterable[object],
    *,
    key: Callable[[Any], str] | None = None,
    text: Callable[[Any], str] = lambda item: item.text,
) -> str:
    """Render items as ``○ (세분류)`` groups with ``·`` bullets, deduplicated.

    This mirrors the reference document a curated run produces: evidence stays in
    the subcategory it came from and repeated phrases collapse.  When an item's
    subcategory cannot be resolved -- synthetic fixtures, or KSA with no
    resolvable unit -- the whole field degrades to a flat bullet list rather than
    inventing a grouping.
    """

    ref_to_unit = {ref.ref_id: ref.unit_code for ref in profile.references if ref.unit_code}
    unit_keys, names, order = _subcategory_index(profile)

    def item_key(item: object) -> str:
        if key is not None:
            return unit_keys.get(key(item), _subcategory_digits(key(item)))
        for ref in getattr(item, "source_refs", ()):  # first resolvable unit wins
            unit = ref_to_unit.get(ref)
            if unit and unit_keys.get(unit):
                return unit_keys[unit]
        return ""

    buckets: dict[str, list[str]] = {}
    for item in items:
        value = str(text(item)).strip()
        if not value:
            continue
        bucket = buckets.setdefault(item_key(item), [])
        if value not in bucket:  # dedupe repeated KSA phrasing within a group
            bucket.append(value)

    if not buckets:
        return "조직 입력 필요"
    # Fall back to a flat list unless at least one item resolved to a named group.
    if not any(k in names for k in buckets):
        return _plain_items(v for bucket in buckets.values() for v in bucket)

    ordered_keys = [k for k in order if k in buckets] + [
        k for k in buckets if k not in names
    ]
    lines: list[str] = []
    for k in ordered_keys:
        if k in names:
            lines.append(f"○ ({names[k]})")
        elif lines:  # ungrouped remainder trails the named groups
            lines.append("○ (기타)")
        lines.extend(f"· {value}" for value in buckets[k])
    return "\n".join(lines)


def _ncs_basis_note(
    profile: JobProfile,
    flags: tuple[ReviewFlag, ...],
    *,
    with_announcement_duties: bool = False,
) -> str:
    """List the adopted unit codes per subcategory -- never internal ref IDs.

    The old note dumped ``ref-unit-…`` identifiers straight into the document.
    Those are internal provenance handles, meaningless to a reader; the auditable
    trail a reader needs is the NCS unit codes, grouped like the reference form.
    """

    unit_keys, names, order = _subcategory_index(profile)
    by_key: dict[str, list[str]] = {}
    for unit in profile.scope_selection.included_units:
        by_key.setdefault(unit_keys.get(unit.unit_code, ""), []).append(unit.unit_code)

    lines: list[str] = ["[NCS 근거]"]
    ordered_keys = [k for k in order if k in by_key] + [k for k in by_key if k not in names]
    for k in ordered_keys:
        heading = names.get(k, "기타")
        lines.append(f"○ {heading} : " + ", ".join(by_key[k]))
    lines.append(
        "직무수행내용·필요지식·필요기술·직무수행태도는 위 능력단위의 정의 및 "
        "능력단위요소별 KSA에서 도출하였습니다."
    )
    if with_announcement_duties and profile.job_description.responsibilities:
        lines.append("직무수행내용의 '공고 업무'는 공고문에서 옮긴 조직 입력이며 NCS 근거가 아닙니다.")
    for flag in flags:
        lines.append(f"※ 검토 필요({flag.code.value}): {flag.message}")
    return "\n".join(lines)


def _titled(title: str, detail: str) -> str:
    """``제목: 설명``, or the title alone when NCS gives the same text for both."""

    same = " ".join(title.split()) == " ".join(detail.split())
    return title if same else f"{title}: {detail}"


def _coded_label(code: str, label: str) -> str:
    return f"{code}. {label}" if label else code


# Characters that Markdown would take as emphasis, code, a link or strikethrough
# and drop from the document: *필수, [공지](주소), __init__, ~~접수~~.
_MD_SPECIAL_RE = re.compile(
    r"[\\|*`\[\]]|~(?=~)|(?<=~)~|(?<![0-9A-Za-z가-힣])_|_(?![0-9A-Za-z가-힣])"
)
_MD_BREAK_TAG_RE = re.compile(r"(<br\s*/?)>", re.IGNORECASE)


def _md(value: object) -> str:
    escaped = _MD_SPECIAL_RE.sub(lambda match: "\\" + match.group(), str(value))
    escaped = _MD_BREAK_TAG_RE.sub(r"\1\\>", escaped)
    return escaped.replace("\r\n", "<br>").replace("\n", "<br>")


def _items(values: Iterable[object]) -> str:
    normalized = [str(value).strip() for value in values if str(value).strip()]
    if not normalized:
        return "조직 입력 필요"
    return "<br>".join(f"• {_md(value)}" for value in normalized)


def _advisory_items(values: Iterable[object]) -> str:
    normalized = [str(value).strip() for value in values if str(value).strip()]
    if not normalized:
        return "조직 입력 필요"
    return "<br>".join(f"• {_md(value)} (참고 전용, 필수조건 아님)" for value in normalized)


def _plain_items(values: Iterable[object]) -> str:
    normalized = [str(value).strip() for value in values if str(value).strip()]
    return "\n".join(f"• {value}" for value in normalized) if normalized else "조직 입력 필요"


def _plain_advisory(values: Iterable[object]) -> str:
    normalized = [str(value).strip() for value in values if str(value).strip()]
    return "\n".join(f"• {value} (참고 전용, 필수조건 아님)" for value in normalized) if normalized else "조직 입력 필요"


def _flags_for(profile: JobProfile, prefixes: tuple[str, ...]) -> tuple[ReviewFlag, ...]:
    return tuple(flag for flag in profile.review_flags if flag.section.startswith(prefixes))


def _target_level(profile: JobProfile) -> str:
    level = profile.person_specification.target_level
    org = level.organization_value or "조직 입력 필요"
    ncs = ", ".join(level.ncs_level_references) or "참고 없음"
    return _md(f"조직 목표: {org}; NCS 수준 참고: {ncs}; 자동 동일시하지 않음")


def _announcement_duties_note(profile: JobProfile) -> str:
    """Put the posting's own duties ahead of the NCS tasks in agency templates.

    Agency templates have no 핵심책임 row, so without this the duties the agency
    wrote would be missing from the finished document.
    """

    duties = [item.text.strip() for item in profile.job_description.responsibilities]
    if not any(duties):
        return ""
    lines = ["○ (공고 업무, 조직 입력)", *(f"· {duty}" for duty in dict.fromkeys(duties) if duty)]
    return "\n".join(lines) + "\n"


def _announcement_requirements_note(profile: JobProfile) -> str:
    """Keep announcement-owned conditions visible in legacy 12-field templates."""

    spec = profile.person_specification
    sections = []
    qualifications = _plain_items(item.text for item in spec.qualification_requirements)
    preferences = _plain_items(item.text for item in spec.preference_requirements)
    if qualifications != "조직 입력 필요":
        sections.append(f"공고 자격조건(조직 입력):\n{qualifications}")
    if preferences != "조직 입력 필요":
        sections.append(f"공고 우대사항(조직 입력):\n{preferences}")
    return "\n".join(sections)


__all__ = [
    "DocumentRenderError",
    "DocumentRendererPort",
    "DocumentRenderTimeoutError",
    "DocumentRenderTooLargeError",
    "DRAFT_DISCLAIMER",
    "HWPX_MEDIA_TYPE",
    "HwpxRenderPreview",
    "HwpxTemplate",
    "HwpxValidationSummary",
    "InvalidHwpxError",
    "InvalidRendererResponseError",
    "InvalidTemplateError",
    "KordocRendererError",
    "RenderedHwpx",
    "RendererNodeUnavailableError",
    "SUPPORTED_TEMPLATE_LABELS",
    "TemplateCapability",
    "field_values_to_markdown",
    "job_profile_to_markdown",
    "job_profile_to_template_values",
]
