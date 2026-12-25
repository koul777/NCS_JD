"""담당자가 화면에서 겪는 흐름을 실제 스크립트로 실행해 확인한다."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ncs_jd.web.api import DEFAULT_MAX_ANNOUNCEMENT_BYTES, DEFAULT_MAX_TEMPLATE_BYTES
from ncs_jd.web.app import create_app

HERE = Path(__file__).resolve().parent

READY = {
    "body": {
        "providers": [
            {"provider": name, "installed": True, "logged_in": True, "login_in_progress": False, "code": "ready"}
            for name in ("claude", "codex")
        ]
    }
}


def _role(title: str, duties: list[str], qualifications: list[str] | None = None) -> dict[str, Any]:
    return {
        "role_title": {"text": title},
        "duties": [{"text": duty} for duty in duties],
        "qualifications": [{"text": item} for item in qualifications or []],
        "preferences": [],
    }


ACCOUNTING = _role("회계", ["결산 업무", "예산 집행"], ["회계 자격"])
PERSONNEL = _role("인사", ["채용 운영"], ["인사 경력"])


def _stream(*events: dict[str, Any]) -> dict[str, Any]:
    return {"body": "".join(json.dumps(event, ensure_ascii=False) + "\n" for event in events)}


def _result(*field_values: tuple[str, str]) -> dict[str, Any]:
    values = field_values or (("채용분야", "회계"), ("직무수행내용", "결산 업무"))
    return {
        "event": "result",
        "field_values": [list(pair) for pair in values],
        "unit_codes": ["0203020101_20v4"],
        "notes": [],
        "tool_calls": 2,
        "duration_ms": 1200,
    }


PROGRESS = {"event": "progress", "kind": "tool_call", "step": 1, "label": "NCS 검색", "detail": ""}
HWPX = {"body": "hwpx", "headers": {"Content-Disposition": "attachment; filename*=UTF-8''a.hwpx"}}
MOCKS: dict[str, Any] = {
    "/api/llm/providers": READY,
    "/api/extract": {"body": {"role_candidates": [ACCOUNTING]}},
    "/api/agent-draft": _stream(PROGRESS, _result()),
    "/api/agent-draft/export/hwpx": HWPX,
    "/api/generate-job-description": HWPX,
    "/api/template/schema": {
        "body": {
            "source_format": "hwpx",
            "labels": ["채용분야", "직무수행내용"],
            "detected_field_count": 2,
            "usable_label_count": 2,
        }
    },
}

START = """
await pick('input[name="run_mode"][value="agent"]');
await pick('input[name="engine"][value="claude"]');
await attach("#announcement-file", "공고.pdf");
"""
CONFIRM = 'await submit(); await tick("[data-review-confirm]");'
EXPORT = 'await tick("[data-agent-export]");'


def _run(scenario: str, **mocks: Any) -> Any:
    dependency = object()
    client = TestClient(
        create_app(
            workflow=dependency,  # type: ignore[arg-type]
            ncs_source=dependency,  # type: ignore[arg-type]
            renderer=dependency,  # type: ignore[arg-type]
            cli_template_mapper=dependency,  # type: ignore[arg-type]
            scope_selectors={"claude": dependency, "codex": dependency},  # type: ignore[dict-item]
            agent_runners={"claude": dependency, "codex": dependency},  # type: ignore[dict-item]
            case_library=(),
        )
    )
    node = shutil.which("node")
    assert node, "node가 필요함(Kordoc 연결에도 쓰는 프로그램)"
    payload = {
        "html": client.get("/").text,
        "scripts": [client.get(f"/static/{name}").text for name in ("provider-login.js", "app.js")],
        "mocks": {**MOCKS, **mocks},
        "scenario": scenario,
    }
    done = subprocess.run(
        [node, str(HERE / "fake_page.cjs")],
        input=json.dumps(payload, ensure_ascii=False),
        capture_output=True,
        encoding="utf-8",
        timeout=30,
        check=False,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_edited_job_title_names_the_exported_and_saved_files() -> None:
    result = _run(
        START
        + CONFIRM
        + """
        type('[data-agent-field-value="채용분야"]', "\\n 인사 \\n(정규직)");
        """
        + EXPORT
        + """
        await tick("[data-agent-save]");
        return { sent: lastCall("/api/agent-draft/export/hwpx").fields, saved: page.downloads };
        """
    )
    assert result["sent"]["job_title"] == "인사"
    assert result["sent"]["fields"][1] == {"label": "직무수행내용", "value": "결산 업무"}
    assert result["saved"] == ["a.hwpx", "인사_초안.json"]


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ([("직무명", "인사"), ("직무수행내용", "채용 공고 작성")], "채용담당"),
        ([("채용 직무", "인사"), ("직무수행내용", "채용 공고 작성")], "채용담당"),
        ([("채용분야", "행정직"), ("직무명", "인사")], "행정직"),
    ],
)
def test_job_title_edited_in_an_institution_form_names_the_document(fields: list[tuple[str, str]], expected: str) -> None:
    label = next(name for name, _ in fields if name != "채용분야")
    sent = _run(
        START
        + CONFIRM
        + f"""type('[data-agent-field-value="{label}"]', "채용담당");"""
        + EXPORT
        + 'return lastCall("/api/agent-draft/export/hwpx").fields.job_title;',
        **{"/api/agent-draft": _stream(_result(*fields))},
    )
    assert sent == expected


def test_long_job_title_is_cut_to_what_the_server_accepts() -> None:
    title = _run(
        START
        + CONFIRM
        + 'type(\'[data-agent-field-value="채용분야"]\', "😀".repeat(300));'
        + EXPORT
        + 'return lastCall("/api/agent-draft/export/hwpx").fields.job_title;'
    )
    assert title == "😀" * 200


@pytest.mark.parametrize(
    "schema",
    [
        {"status": 422, "body": {"error": {"message": "HWPX 템플릿 또는 문서가 유효하지 않습니다."}}},
        {"body": {"source_format": "pdf", "labels": [], "detected_field_count": 0, "usable_label_count": 0}},
    ],
)
def test_unreadable_form_is_reported_and_not_sent_on(schema: dict[str, Any]) -> None:
    result = _run(
        START
        + 'await attach("#template-file", "기관양식.hwpx");'
        + "await submit();"
        + 'const shown = !$("[data-review-schema]").hidden && $("[data-review-schema]").textContent;'
        + 'await tick("[data-review-confirm]");'
        + EXPORT
        + """
        return {
          shown,
          draft: "template" in lastCall("/api/agent-draft").fields,
          sent: "template" in lastCall("/api/agent-draft/export/hwpx").fields,
        };
        """,
        **{"/api/template/schema": schema},
    )
    assert "표준 양식으로 진행합니다" in result["shown"]
    assert "기관양식.hwpx" in result["shown"]
    assert result["draft"] is False and result["sent"] is False


@pytest.mark.parametrize(("used", "fallback"), [("false", True), ("true", False)])
def test_export_says_when_the_institution_form_was_not_used(used: str, fallback: bool) -> None:
    status = _run(
        START
        + 'await attach("#template-file", "기관양식.hwpx");'
        + CONFIRM
        + EXPORT
        + 'return $("[data-agent-export-status]").textContent;',
        **{
            "/api/agent-draft/export/hwpx": {
                "body": "hwpx",
                "headers": {
                    "Content-Disposition": "attachment; filename*=UTF-8''a.hwpx",
                    "X-HWPX-Template-Used": used,
                    "X-HWPX-Template-Fallback": "template_required_fields_unmatched",
                },
            }
        },
    )
    assert ("표준 양식으로 만들었습니다" in status) is fallback
    assert ("직무수행내용 칸" in status) is fallback
    assert "a.hwpx" in status


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (_stream(PROGRESS, {"event": "error", "message": "제공자 사용량 한도에 도달했습니다."}), "한도"),
        (_stream(PROGRESS), "연결이 끊겼습니다"),
        ({"networkError": True}, "프로그램이 켜져 있는지"),
    ],
)
def test_failed_run_returns_the_reviewed_text(answer: dict[str, Any], expected: str) -> None:
    result = _run(
        START
        + 'await submit(); type("[data-review-duties]", "직접 고친 업무"); await tick("[data-review-confirm]");'
        + """
        return {
          hidden: $("[data-review]").hidden,
          duties: $("[data-review-duties]").value,
          error: $("[data-error]").textContent,
          status: $("[data-status]").textContent,
          headline: $("[data-agent-headline]").textContent,
        };
        """,
        **{"/api/agent-draft": answer},
    )
    assert result["hidden"] is False
    assert result["duties"] == "직접 고친 업무"
    assert expected in result["error"]
    assert result["status"] == ""
    assert "마치지 못했습니다" in result["headline"]


@pytest.mark.parametrize(("lines", "started"), [(40, True), (41, False)])
def test_too_many_duties_are_caught_before_the_run_starts(lines: int, started: bool) -> None:
    result = _run(
        START
        + f"""
        await submit();
        type("[data-review-duties]", Array.from({{ length: {lines} }}, (_, i) => `업무 ${{i}}`).join("\\n"));
        await tick("[data-review-confirm]");
        return {{ called: Boolean(lastCall("/api/agent-draft")), error: $("[data-error]").textContent }};
        """
    )
    assert result["called"] is started
    assert ("40줄까지" in result["error"] and "41줄" in result["error"]) is not started


@pytest.mark.parametrize(
    ("typed", "expected"),
    [("", "결산 업무\n예산 집행"), ("인사", "채용 운영"), ("인사 담당자", "채용 운영"), ("행정지원", "결산 업무\n예산 집행")],
)
def test_typed_job_title_decides_which_role_is_reviewed(typed: str, expected: str) -> None:
    result = _run(
        START
        + f"""
        type("#job-title", {json.dumps(typed)});
        await submit();
        return {{ duties: $("[data-review-duties]").value, title: $("[data-review-title]").value }};
        """,
        **{"/api/extract": {"body": {"role_candidates": [ACCOUNTING, PERSONNEL]}}},
    )
    assert result == {"duties": expected, "title": typed or "회계"}


def test_other_roles_can_be_chosen_without_losing_edits() -> None:
    result = _run(
        START
        + """
        await submit();
        const select = $("[data-review-role]");
        const go = (index) => { select.value = String(index); select.dispatchEvent(new Event("change")); };
        const names = select.textContent;
        type("[data-review-duties]", "고친 결산 업무");
        go(1);
        const other = [$("[data-review-title]").value, $("[data-review-qualifications]").value];
        go(0);
        return { names, other, back: $("[data-review-duties]").value, hidden: $("[data-review-roles]").hidden };
        """,
        **{"/api/extract": {"body": {"role_candidates": [ACCOUNTING, PERSONNEL]}}},
    )
    assert "회계 (업무 2건)" in result["names"] and "인사 (업무 1건)" in result["names"]
    assert result["other"] == ["인사", "인사 경력"]
    assert result["back"] == "고친 결산 업무"
    assert result["hidden"] is False


def test_single_role_announcement_does_not_show_the_role_chooser() -> None:
    assert _run(START + 'await submit(); return $("[data-review-roles]").hidden;') is True


def test_ai_engines_are_selectable_again_after_visiting_the_local_path() -> None:
    result = _run(
        """
        await pick('input[name="run_mode"][value="agent"]');
        await pick('input[name="engine"][value="claude"]');
        await pick('input[name="run_mode"][value="off"]');
        const idle = $('input[name="engine"][value="claude"]').disabled;
        await pick('input[name="run_mode"][value="agent"]');
        return { idle, back: $('input[name="engine"][value="claude"]').disabled };
        """
    )
    assert result == {"idle": True, "back": False}


def test_late_login_status_does_not_wake_the_engines_on_the_local_path() -> None:
    disabled = _run(
        """
        await pick('input[name="run_mode"][value="agent"]');
        await pick('input[name="run_mode"][value="off"]');
        await wait(120);
        return ['input[name="engine"][value="claude"]', '[data-login-provider="claude"]', "[data-provider-refresh]"]
          .map((selector) => $(selector).disabled);
        """,
        **{"/api/llm/providers": {**READY, "delay": 60}},
    )
    assert disabled == [True, True, True]


def test_stopped_program_is_explained_in_korean_on_the_local_path() -> None:
    error = _run(
        'await attach("#announcement-file", "공고.pdf"); await submit(); return $("[data-error]").textContent;',
        **{"/api/generate-job-description": {"networkError": True}},
    )
    assert "프로그램이 켜져 있는지" in error and "fetch" not in error


def test_clearing_pasted_text_resets_the_file_label() -> None:
    labels = _run(
        """
        const label = $('[data-file-name="announcement"]');
        const seen = [];
        type("#announcement-text", "담당 업무"); seen.push(label.textContent);
        type("#announcement-text", " "); seen.push(label.textContent);
        return seen;
        """
    )
    assert labels == ["붙여넣은 공고문 사용", "파일을 선택하세요"]


def test_changing_the_announcement_closes_the_old_review() -> None:
    result = _run(
        START
        + """
        await submit();
        const open = !$("[data-review]").hidden;
        await attach("#announcement-file", "다른 공고.pdf");
        return { open, closed: $("[data-review]").hidden, status: $("[data-status]").textContent };
        """
    )
    assert result["open"] is True and result["closed"] is True
    assert "다시 눌러" in result["status"]


def test_failed_reading_of_a_new_announcement_does_not_leave_the_old_review_open() -> None:
    result = _run(
        START
        + """
        await submit();
        await submit();
        return { closed: $("[data-review]").hidden, error: $("[data-error]").textContent };
        """,
        **{
            "/api/extract": [
                {"body": {"role_candidates": [ACCOUNTING]}},
                {"status": 503, "body": {"error": {"message": "공고문 분석 서비스를 사용할 수 없습니다."}}},
            ]
        },
    )
    assert result == {"closed": True, "error": "공고문 분석 서비스를 사용할 수 없습니다."}


def test_form_added_during_the_review_is_used_and_edits_stay() -> None:
    result = _run(
        START
        + """
        await submit();
        type("[data-review-duties]", "직접 고친 업무");
        await attach("#template-file", "기관양식.hwpx");
        await tick("[data-review-confirm]");
        const sent = lastCall("/api/agent-draft").fields;
        return { duties: sent.duties, labels: sent.template_labels, form: sent.template?.filename };
        """
    )
    assert result == {
        "duties": ["직접 고친 업무"],
        "labels": ["채용분야", "직무수행내용"],
        "form": "기관양식.hwpx",
    }


def test_review_left_open_on_the_local_path_asks_for_an_engine() -> None:
    result = _run(
        START
        + """
        await submit();
        await pick('input[name="run_mode"][value="off"]');
        await tick("[data-review-confirm]");
        return { called: Boolean(lastCall("/api/agent-draft")), error: $("[data-error]").textContent };
        """
    )
    assert result["called"] is False
    assert "AI를 고르고" in result["error"]


def test_hiring_reason_and_parser_warnings_reach_the_reviewer_and_the_run() -> None:
    role = {**ACCOUNTING, "candidate_id": "role-001", "recruitment_reasons": [{"text": "육아휴직 대체"}]}
    flags = [
        {"code": "multiple_roles_review_required", "message": "여러 직무"},
        {"code": "duties_missing", "message": "x", "role_candidate_id": "role-002"},
        {
            "code": "unrecognized_section_labels",
            "message": "인식되지 않은 라벨 패턴입니다: 근무 형태. 필요 시 다음 라벨을 추가해 보강하세요.",
        },
    ]
    result = _run(
        START
        + """
        await submit();
        const shown = $("[data-review-flags]").children.map((item) => item.textContent);
        const reason = $("[data-review-reasons]").value;
        type("[data-review-context]", "정부출연연구원");
        await tick("[data-review-confirm]");
        return { shown, reason, context: lastCall("/api/agent-draft").fields.organization_context };
        """,
        **{"/api/extract": {"body": {"role_candidates": [role], "review_flags": flags}}},
    )
    assert result["shown"] == [
        "무슨 내용인지 정하지 못한 제목이 있습니다: 근무 형태. 빠진 업무나 자격이 없는지 공고문과 맞춰 보세요."
    ]
    assert result["reason"] == "육아휴직 대체"
    assert result["context"] == "정부출연연구원 / 채용 사유: 육아휴직 대체"


def test_announcement_that_only_points_to_an_attachment_says_so() -> None:
    error = _run(
        START + 'await submit(); return $("[data-error]").textContent;',
        **{
            "/api/extract": {
                "body": {
                    "role_candidates": [],
                    "review_flags": [{"code": "attachment_reference_only", "message": "x"}],
                }
            }
        },
    )
    assert "붙임 파일을 올리거나" in error


def test_stopping_a_run_brings_the_review_back_with_its_edits() -> None:
    result = _run(
        START
        + """
        await submit();
        type("[data-review-duties]", "고친 업무");
        const before = $("[data-agent-stop]").hidden;
        await tick("[data-review-confirm]");
        const during = { stop: $("[data-agent-stop]").hidden, busy: $('button[type="submit"]').disabled };
        $("[data-agent-restore]").files = [new File(["{}"], "초안.json")];
        $("[data-agent-restore]").dispatchEvent(new Event("change"));
        const note = $("[data-restore-note]").textContent;
        await tick("[data-agent-stop]");
        return {
          before, during, note,
          review: $("[data-review]").hidden, duties: $("[data-review-duties]").value,
          stop: $("[data-agent-stop]").hidden, busy: $('button[type="submit"]').disabled,
          error: $("[data-error]").textContent, status: $("[data-status]").textContent,
        };
        """,
        **{"/api/agent-draft": {**_stream(_result()), "delay": 5000}},
    )
    assert result["before"] is True and result["during"] == {"stop": False, "busy": True}
    assert "중단한 뒤에" in result["note"]
    assert result["review"] is False and result["duties"] == "고친 업무"
    assert result["stop"] is True and result["busy"] is False
    assert result["error"] == "" and "중단했습니다" in result["status"]


def test_announcement_and_form_are_read_at_the_same_time() -> None:
    result = _run(
        START
        + """
        await attach("#template-file", "양식.hwpx");
        await submit(30);
        const started = page.calls.map((call) => call.url).filter((url) => url !== "/api/llm/providers");
        await wait(150);
        return { started, open: !$("[data-review]").hidden };
        """,
        **{
            "/api/template/schema": {**MOCKS["/api/template/schema"], "delay": 100},
            "/api/extract": {**MOCKS["/api/extract"], "delay": 100},
        },
    )
    assert sorted(result["started"]) == ["/api/extract", "/api/template/schema"]
    assert result["open"] is True


def test_only_the_last_chosen_form_is_used() -> None:
    result = _run(
        START
        + """
        await submit();
        $("#template-file").files = [new File(["가"], "처음.hwpx")];
        $("#template-file").dispatchEvent(new Event("change"));
        $("#template-file").files = [new File(["나"], "마지막.hwpx")];
        $("#template-file").dispatchEvent(new Event("change"));
        await wait(30);
        const early = $("[data-review-confirm]").disabled;
        await wait(120);
        await tick("[data-review-confirm]");
        const sent = lastCall("/api/agent-draft").fields;
        return { early, form: sent.template.filename, labels: sent.template_labels };
        """,
        **{
            "/api/template/schema": [
                {"body": {"labels": ["옛 항목"], "source_format": "hwpx"}, "delay": 100},
                {"body": {"labels": ["새 항목"], "source_format": "hwpx"}, "delay": 20},
            ]
        },
    )
    assert result["form"] == "마지막.hwpx" and result["labels"] == ["새 항목"]


def test_local_path_stops_asking_for_the_login_status() -> None:
    waiting = {
        "body": {
            "providers": [
                {"provider": "claude", "installed": True, "logged_in": False, "login_in_progress": True, "code": ""}
            ]
        }
    }
    counts = _run(
        """
        const quick = globalThis.setTimeout;
        globalThis.setTimeout = (job, ms, ...rest) => quick(job, ms === 2000 ? 15 : ms, ...rest);
        const asked = () => page.calls.filter((call) => call.url === "/api/llm/providers").length;
        await pick('input[name="run_mode"][value="agent"]');
        await wait(80);
        const polling = asked();
        await pick('input[name="run_mode"][value="off"]');
        await wait(20);
        const left = asked();
        await wait(100);
        return { polling, extra: asked() - left };
        """,
        **{"/api/llm/providers": waiting},
    )
    assert counts["polling"] >= 3 and counts["extra"] == 0


def test_misread_form_can_be_swapped_for_the_standard_one() -> None:
    result = _run(
        START
        + """
        await attach("#template-file", "잘못읽은양식.hwpx");
        await submit();
        const button = $("[data-review-standard]");
        const said = $("[data-review-schema-note]").textContent.includes(button.textContent);
        type("[data-review-duties]", "고친 업무");
        await tick("[data-review-standard]");
        const shown = { schema: $("[data-review-schema]").hidden, name: $('[data-file-name="template"]').textContent };
        await tick("[data-review-confirm]");
        const sent = lastCall("/api/agent-draft").fields;
        return { said, ...shown, form: sent.template ?? null, labels: sent.template_labels, duties: sent.duties };
        """
    )
    assert result == {
        "said": True,
        "schema": True,
        "name": "없으면 표준 양식 사용",
        "form": None,
        "labels": [],
        "duties": ["고친 업무"],
    }


def test_form_chosen_after_the_result_is_explained_at_the_export_button() -> None:
    result = _run(
        START
        + """
        await attach("#template-file", "처음.hwpx");
        """
        + CONFIRM
        + """
        await attach("#template-file", "나중.hwpx");
        const note = $("[data-agent-export-status]").textContent;
        """
        + EXPORT
        + 'return { note, sent: lastCall("/api/agent-draft/export/hwpx").fields.template.filename };'
    )
    assert result["sent"] == "처음.hwpx"
    assert "처음.hwpx 양식" in result["note"] and "다시 시작" in result["note"]


def test_confirming_waits_for_the_last_chosen_form() -> None:
    result = _run(
        START
        + """
        await submit();
        $("#template-file").files = [new File(["가"], "처음.hwpx")];
        $("#template-file").dispatchEvent(new Event("change"));
        $("#template-file").files = [new File(["나"], "마지막.hwpx")];
        $("#template-file").dispatchEvent(new Event("change"));
        await wait(60);
        const between = { closed: $("[data-review-confirm]").disabled, status: $("[data-status]").textContent };
        await wait(120);
        await tick("[data-review-confirm]");
        return { ...between, form: lastCall("/api/agent-draft").fields.template?.filename };
        """,
        **{
            "/api/template/schema": [
                {"body": {"labels": ["옛 항목"], "source_format": "hwpx"}, "delay": 20},
                {"body": {"labels": ["새 항목"], "source_format": "hwpx"}, "delay": 120},
            ]
        },
    )
    assert result["closed"] is True and "반영했습니다" not in result["status"]
    assert result["form"] == "마지막.hwpx"


def test_form_changed_while_the_announcement_is_read_is_the_one_used() -> None:
    result = _run(
        START
        + """
        await attach("#template-file", "처음.hwpx");
        await submit(5);
        await attach("#template-file", "마지막.hwpx");
        await wait(150);
        await tick("[data-review-confirm]");
        return lastCall("/api/agent-draft").fields.template?.filename;
        """,
        **{"/api/extract": {**MOCKS["/api/extract"], "delay": 80}},
    )
    assert result == "마지막.hwpx"


def test_announcement_changed_while_it_is_read_does_not_open_the_old_review() -> None:
    result = _run(
        START
        + """
        await submit(5);
        await attach("#announcement-file", "다른공고.pdf");
        await wait(120);
        return { open: !$("[data-review]").hidden, status: $("[data-status]").textContent };
        """,
        **{"/api/extract": {**MOCKS["/api/extract"], "delay": 60}},
    )
    assert result["open"] is False and "다시 눌러 주세요" in result["status"]


def test_local_path_says_why_the_form_failed_and_lets_it_be_taken_out() -> None:
    failed = {
        "status": 422,
        "body": {
            "error": {
                "code": "template_not_applied",
                "message": "업로드한 예시 양식을 안전하게 적용하지 못했습니다.",
                "diagnostics": {"fallback_reason": "template_required_fields_unmatched"},
            }
        },
    }
    result = _run(
        """
        await attach("#announcement-file", "공고.pdf");
        const before = $("[data-template-clear]").hidden;
        await attach("#template-file", "기관양식.hwpx");
        await submit();
        const error = $("[data-error]").textContent;
        await tick("[data-template-clear]");
        const after = $("[data-template-clear]").hidden;
        await submit();
        return { before, after, error, sent: "template" in lastCall("/api/generate-job-description").fields,
                 shown: !$("[data-result]").hidden };
        """,
        **{"/api/generate-job-description": [failed, HWPX]},
    )
    assert "직무수행내용 칸을 찾지 못했습니다" in result["error"] and "양식 빼기" in result["error"]
    assert "template_not_applied" not in result["error"]
    assert result["before"] is True and result["after"] is True
    assert result["sent"] is False and result["shown"] is True


BIG = """
const big = async (selector, name) => {
  const file = new File(["x"], name);
  Object.defineProperty(file, "size", { value: 26 * 1024 * 1024 });
  $(selector).files = [file];
  $(selector).dispatchEvent({ type: "change" });
  await wait();
};
"""


def test_file_over_the_limit_is_refused_before_it_is_sent() -> None:
    assert DEFAULT_MAX_ANNOUNCEMENT_BYTES == DEFAULT_MAX_TEMPLATE_BYTES == 25 * 1024 * 1024
    result = _run(
        BIG
        + """
        await big("#announcement-file", "스캔.pdf"); await submit();
        const first = [$("[data-error]").textContent, lastCall("/api/generate-job-description") ?? null];
        await attach("#announcement-file", "공고.pdf"); await big("#template-file", "양식.hwpx"); await submit();
        return { first, second: [$("[data-error]").textContent, lastCall("/api/generate-job-description") ?? null] };
        """
    )
    assert result["first"][0].startswith("공고문 파일이 26MB입니다. 25MB까지 읽을 수 있습니다.")
    assert result["second"][0].startswith("양식 파일이 26MB입니다. 25MB까지 읽을 수 있습니다.")
    assert result["first"][1] is None and result["second"][1] is None


def test_too_large_form_chosen_during_review_falls_back_with_the_reason() -> None:
    result = _run(
        BIG
        + START
        + """
        await submit(); await big("#template-file", "양식.hwpx");
        return {
          note: $("[data-review-schema]").textContent, sent: lastCall("/api/template/schema") ?? null,
          open: !$("[data-review-confirm]").disabled,
        };
        """
    )
    assert "양식 파일이 26MB입니다" in result["note"] and "표준 양식으로 진행합니다" in result["note"]
    assert result["sent"] is None and result["open"] is True


CONTACT = "문의처: 홍길동 02-1234-5678 hr@example.org"


def test_contact_rows_are_taken_out_of_what_goes_to_the_ai() -> None:
    role = _role("인사", ["채용 지원", CONTACT, "문의 전화 응대"], ["사회복지사 1급", "증빙은 hr@example.org로 제출"])
    result = _run(
        START
        + """
        await submit();
        const flags = $("[data-review-flags]").children.map((item) => item.textContent);
        const notice = $("[data-review]").textContent;
        await tick("[data-review-confirm]");
        return { flags, notice, sent: lastCall("/api/agent-draft").fields };
        """,
        **{"/api/extract": {"body": {"role_candidates": [role]}}},
    )
    assert result["sent"]["duties"] == ["채용 지원", "문의 전화 응대"]
    assert result["sent"]["qualifications"] == ["사회복지사 1급", "증빙은 hr@example.org로 제출"]
    assert result["flags"] == [
        f"문의처 줄은 AI로 보내지 않도록 뺐습니다: {CONTACT}",
        "전화번호나 전자우편이 든 줄이 있습니다. 필요 없으면 지워 주세요: 증빙은 hr@example.org로 제출",
    ]
    assert "외부 회사의 서버로 갑니다" in result["notice"]


@pytest.mark.parametrize(("mode", "url"), [("agent", "/api/extract"), ("local", "/api/generate-job-description")])
def test_saved_draft_is_not_opened_over_an_announcement_being_read(mode: str, url: str) -> None:
    draft = {
        "schema": "ncs_jd.agent_draft/v1",
        "job_title": "앞 공고",
        "field_values": [["채용분야", "앞 공고"]],
        "unit_codes": [],
        "template": {"filename": "앞기관.hwpx", "content_base64": "eA=="},
    }
    result = _run(
        (START if mode == "agent" else 'await attach("#announcement-file", "공고.pdf");')
        + "const draft = "
        + json.dumps(json.dumps(draft, ensure_ascii=False))
        + """;
        const open = async () => {
          $("[data-agent-restore]").files = [new File([draft], "초안.json")];
          $("[data-agent-restore]").dispatchEvent(new Event("change"));
          await wait(10);
          return [$("[data-restore-note]").textContent, $("[data-agent-result]").hidden];
        };
        await submit(10);
        const during = await open();
        await wait(150);
        const after = await open();
        return { during, after };
        """,
        **{url: {**MOCKS[url], "delay": 80}},
    )
    assert result["during"] == ["공고문을 처리하는 중입니다. 끝난 뒤에 열어 주세요.", True]
    assert result["after"] == ["초안.json 불러옴", False]


SAVED = json.dumps(
    {"schema": "ncs_jd.agent_draft/v1", "field_values": [["직무수행내용", "저장본"]], "unit_codes": []},
    ensure_ascii=False,
)
OPEN_SAVED = f"""
$("[data-agent-restore]").files = [new File([{json.dumps(SAVED)}], "초안.json")];
$("[data-agent-restore]").dispatchEvent(new Event("change"));
await wait(20);
"""
SHOWN = '$(\'[data-agent-field-value="직무수행내용"]\').value'


@pytest.mark.parametrize("action", [OPEN_SAVED, "await submit();"], ids=["다른 초안 열기", "새 공고 읽기"])
def test_unsaved_draft_is_not_replaced_without_asking(action: str) -> None:
    result = _run(
        START
        + CONFIRM
        + "type('[data-agent-field-value=\"직무수행내용\"]', '위원회 검토를 마친 문장'); page.answer = false;"
        + action
        + f"""
        const kept = [{SHOWN}, $("[data-agent-result]").hidden, page.leaveIsQuestioned()];
        page.answer = true;
        {action}
        return {{ kept, asked: page.asked.length, reads: page.calls.filter((call) => call.url === "/api/extract").length,
          gone: $("[data-agent-result]").hidden || {SHOWN} === "저장본" }};
        """
    )
    assert result["kept"] == ["위원회 검토를 마친 문장", False, True]
    assert result["asked"] == 2 and result["gone"] is True
    assert result["reads"] == (2 if "submit" in action else 1)


@pytest.mark.parametrize("keep", ['await tick("[data-agent-save]");', EXPORT], ids=["초안 저장", "HWPX"])
def test_saved_or_exported_draft_is_replaced_without_a_question(keep: str) -> None:
    result = _run(
        START
        + CONFIRM
        + "const before = page.leaveIsQuestioned();"
        + keep
        + f"const after = page.leaveIsQuestioned(); {OPEN_SAVED} return {{ before, after, asked: page.asked, shown: {SHOWN} }};"
    )
    assert result == {"before": True, "after": False, "asked": [], "shown": "저장본"}


def test_shown_duty_counts_match_what_is_sent() -> None:
    result = _run(
        START
        + """
        await submit();
        const count = () => $("[data-review-count]").textContent;
        const options = () => $("[data-review-role]").children.map((option) => option.textContent);
        const first = [count(), options()];
        type("[data-review-duties]", "자료 작성\\n자료 작성\\n 예산 관리 ");
        const edited = [count(), options()];
        await tick("[data-review-confirm]");
        return { first, edited, sent: lastCall("/api/agent-draft").fields.duties };
        """,
        **{"/api/extract": {"body": {"role_candidates": [ACCOUNTING, _role("전산", ["서버 운영", "보안", "장애 대응"])]}}},
    )
    assert result["first"] == ["3건", ["회계 (업무 2건)", "전산 (업무 3건)"]]
    assert result["edited"] == ["2건 · 같은 줄 1건은 한 번만 보냄", ["회계 (업무 2건)", "전산 (업무 2건)"]]
    assert result["sent"] == ["자료 작성", "예산 관리"]


def test_context_limit_counts_characters_like_the_server() -> None:
    context = "💼" * 400
    result = _run(
        START
        + f"""
        await submit();
        type("[data-review-context]", "{context}");
        type("[data-review-reasons]", "가".repeat(200));
        await tick("[data-review-confirm]");
        const sent = lastCall("/api/agent-draft")?.fields.organization_context || "";
        return {{ sent: Array.from(sent).length, error: $("[data-form-error]")?.textContent || "" }};
        """
    )
    assert result["sent"] == 610, result["error"]


@pytest.mark.parametrize(("labels", "reads"), [([], 0), (["채용분야"], 1)])
def test_form_without_usable_labels_is_not_encoded(labels: list[str], reads: int) -> None:
    result = _run(
        START
        + """
        const form = new File(["x"], "양식.hwpx");
        let reads = 0;
        form.arrayBuffer = async () => { reads += 1; return new ArrayBuffer(1); };
        $("#template-file").files = [form];
        await submit();
        return reads;
        """,
        **{"/api/template/schema": {"body": {"source_format": "hwpx", "labels": labels}}},
    )
    assert result == reads


def test_page_says_a_form_goes_to_claude_even_on_the_local_path() -> None:
    result = _run(
        """
        const note = $("[data-form-ai-note]");
        const shown = [!note.hidden];
        await attach("#template-file", "양식.hwpx");
        shown.push(!note.hidden);
        await pick('input[name="run_mode"][value="agent"]');
        shown.push(!note.hidden);
        await pick('input[name="run_mode"][value="off"]');
        shown.push(!note.hidden);
        await tick("[data-template-clear]");
        return [...shown, !note.hidden, note.textContent];
        """
    )
    assert result[:5] == [False, True, False, True, False]
    assert "'로컬 전용'을 골라도" in result[5] and "Claude로 갑니다" in result[5]


@pytest.mark.parametrize(
    ("line", "sent", "warned"),
    [
        ("문의/민원 전화(02-1234-5678) 응대", True, True),
        ("담당자 홍길동 주임 ☎ 070\u20131234\u20135678", False, True),
        ("총무팀 070\u20111234\u20115678", True, True),
        ("사업비 010-2026 정산", True, False),
    ],
)
def test_contact_details_are_told_apart_from_work_that_mentions_a_phone(line: str, sent: bool, warned: bool) -> None:
    result = _run(
        START
        + """
        await submit();
        const flags = $("[data-review-flags]").textContent;
        await tick("[data-review-confirm]");
        return { flags, duties: lastCall("/api/agent-draft").fields.duties };
        """,
        **{"/api/extract": {"body": {"role_candidates": [_role("총무", ["문서 관리", line])]}}},
    )
    assert (line in result["duties"]) is sent
    assert (line in result["flags"]) is warned


@pytest.mark.parametrize(("form", "told"), [("기관양식.hwpx", True), ("", False)])
def test_saving_a_draft_says_the_form_is_inside_it(form: str, told: bool) -> None:
    attach_form = f'await attach("#template-file", "{form}");' if form else ""
    status = _run(
        START
        + attach_form
        + CONFIRM
        + 'await tick("[data-agent-save]"); return $("[data-agent-export-status]").textContent;'
    )
    assert "초안을 저장했습니다." in status
    assert (f"올린 양식({form})도 이 파일에 그대로 들어 있으니" in status) is told


def test_form_picked_while_reading_again_does_not_lock_the_start_button() -> None:
    schema = {**MOCKS["/api/template/schema"], "delay": 60}
    result = _run(
        START
        + """
        await submit();
        attach("#template-file", "기관양식.hwpx");
        await submit(200);
        const status = $("[data-status]").textContent;
        const locked = $("[data-review-confirm]").disabled;
        await tick("[data-review-confirm]");
        return { status, locked, form: lastCall("/api/agent-draft")?.fields.field_labels ?? null };
        """,
        **{"/api/template/schema": schema},
    )
    assert result["locked"] is False
    assert "읽은 내용을 확인한 뒤 시작해 주세요." in result["status"]


@pytest.mark.parametrize(
    ("url", "act", "expected"),
    [
        ("/api/llm/providers", "", "로그인 상태를 확인하지 못했습니다."),
        ("/api/llm/providers/claude/login", """await tick('[data-login-provider="claude"]');""", "Claude Code 로그인을 시작하지 못했습니다."),
    ],
)
def test_stopped_program_is_explained_in_korean_at_login(url: str, act: str, expected: str) -> None:
    logged_out = {"body": {"providers": [
        {"provider": "claude", "installed": True, "logged_in": False, "login_in_progress": False, "code": "login_required"}
    ]}}
    feedback = _run(
        f"""
        await pick('input[name="run_mode"][value="agent"]');
        {act}
        return $("[data-login-feedback]").textContent;
        """,
        **{"/api/llm/providers": logged_out, url: {"networkError": True}},
    )
    assert feedback.startswith(expected) and "NCS JD 프로그램이 켜져 있는지" in feedback
    assert "fetch" not in feedback


@pytest.mark.parametrize(("notes", "told"), [(["분류체계를 다시 확인해 주세요."], True), ([], False)])
def test_export_says_the_review_notes_are_not_in_the_file(notes: list[str], told: bool) -> None:
    status = _run(
        START + CONFIRM + EXPORT + 'return $("[data-agent-export-status]").textContent;',
        **{"/api/agent-draft": _stream(PROGRESS, {**_result(), "notes": notes})},
    )
    assert status.startswith("a.hwpx 내려받기 완료.")
    assert ("'검토가 필요한 사항' 1건은 이 파일에 들어가지 않습니다" in status) is told


def test_saved_draft_remembers_which_notice_it_came_from() -> None:
    result = _run(
        START.replace("공고.pdf", "2026-17호.pdf")
        + CONFIRM
        + """
        const saved = [];
        const blob = globalThis.Blob;
        globalThis.Blob = class extends blob { constructor(parts, options) { super(parts, options); saved.push(parts.join("")); } };
        await attach("#announcement-file", "다른 공고.pdf");
        const shown = $("[data-agent-summary]").textContent;
        await tick("[data-agent-save]");
        globalThis.Blob = blob;
        $("[data-agent-restore]").files = [new File(saved.slice(-1), "회계_초안.json")];
        $("[data-agent-restore]").dispatchEvent(new Event("change"));
        await wait();
        return { shown, source: JSON.parse(saved.at(-1)).source, reopened: $("[data-agent-summary]").textContent };
        """
    )
    assert result["source"] == "2026-17호.pdf"
    assert result["shown"].startswith("공고문 2026-17호.pdf · 능력단위 1개")
    assert result["reopened"].startswith("공고문 2026-17호.pdf · 저장한 초안 · 능력단위 1개")


def test_saved_draft_with_an_unreadable_field_is_refused_by_name() -> None:
    draft = json.dumps({
        "schema": "ncs_jd.agent_draft/v1", "job_title": "인사",
        "field_values": [["직무명", "인사"], ["필요경력", 3]], "unit_codes": [], "notes": [],
    })
    result = _run(f"""
        $("[data-agent-restore]").files = [new File([{json.dumps(draft)}], "인사_초안.json")];
        $("[data-agent-restore]").dispatchEvent(new Event("change"));
        await wait();
        return [$("[data-restore-note]").textContent, $("[data-agent-result]").hidden];
    """)
    assert result[0].startswith("초안 파일의 2번째 항목('필요경력')을 읽지 못해 열지 않았습니다.")
    assert result[1] is True


def test_forms_passed_over_are_not_sent_to_the_end() -> None:
    result = _run(
        START
        + """
        await submit();
        const signals = []; const send = globalThis.fetch;
        globalThis.fetch = (url, options) => {
          if (url === "/api/template/schema") signals.push(options.signal);
          return send(url, options);
        };
        const choose = (name) => {
          $("#template-file").files = [new File(["가"], name)];
          $("#template-file").dispatchEvent(new Event("change"));
        };
        for (let i = 1; i <= 10; i += 1) choose(`양식${i}.hwpx`);
        const stopped = signals.map((signal) => Boolean(signal?.aborted));
        await wait(120);
        const last = [$("[data-review-schema]").textContent, $("[data-review-confirm]").disabled];
        choose("다시.hwpx");
        $("[data-review-standard]").click();
        await wait(120);
        return {
          stopped, last, after: signals.at(-1).aborted, error: $("[data-error]")?.textContent ?? "",
          open: !$("[data-review]").hidden, locked: $("[data-review-confirm]").disabled,
        };
        """,
        **{"/api/template/schema": {**MOCKS["/api/template/schema"], "delay": 60}},
    )
    assert result["stopped"] == [True] * 9 + [False]
    assert "양식" in result["last"][0] and result["last"][1] is False
    assert result["after"] is True
    assert (result["error"], result["open"], result["locked"]) == ("", True, False)


def test_reopened_draft_names_the_form_inside_it_and_can_leave_it_out() -> None:
    draft = json.dumps({
        "schema": "ncs_jd.agent_draft/v1", "job_title": "인사", "field_values": [["직무명", "인사"]],
        "unit_codes": [], "notes": [], "template": {"filename": "다른기관.hwpx", "content_base64": "eA=="},
    })
    result = _run(
        f"""
        $("[data-agent-restore]").files = [new File([{json.dumps(draft)}], "인사_초안.json")];
        $("[data-agent-restore]").dispatchEvent(new Event("change"));
        await wait();
        """
        + """
        const shown = [$("[data-agent-form-note]").hidden, $("[data-agent-form-text]").textContent];
        await tick("[data-agent-export]");
        const before = lastCall("/api/agent-draft/export/hwpx").fields.template?.filename;
        await tick("[data-agent-form-drop]");
        await tick("[data-agent-export]");
        const sent = lastCall("/api/agent-draft/export/hwpx").fields;
        return { shown, before, after: sent.template ?? null, fields: sent.fields, hidden: $("[data-agent-form-note]").hidden };
        """
    )
    assert result["shown"][0] is False
    assert "초안 파일에 들어 있던 양식(다른기관.hwpx)" in result["shown"][1]
    assert "처음 보는 양식이면 표준 양식으로 바꿔 주세요" in result["shown"][1]
    assert result["before"] == "다른기관.hwpx"
    assert result["after"] is None and result["hidden"] is True
    assert result["fields"] == [{"label": "직무명", "value": "인사"}]


def test_result_without_a_form_does_not_mention_one() -> None:
    assert _run(START + CONFIRM + 'return $("[data-agent-form-note]").hidden;') is True


OPEN_OTHER = """
$("[data-agent-restore]").files = [new File([JSON.stringify({
  schema: "ncs_jd.agent_draft/v1", job_title: "회계", field_values: [["직무명", "회계"]], unit_codes: [], notes: [],
})], "회계_초안.json")];
$("[data-agent-restore]").dispatchEvent(new Event("change"));
await wait();
"""


@pytest.mark.parametrize("answer", [False, True])
@pytest.mark.parametrize("leave", ['await tick("[data-review-cancel]");', "await submit();", OPEN_OTHER])
def test_corrected_review_is_not_dropped_without_asking(leave: str, answer: bool) -> None:
    result = _run(
        START
        + f"""
        await submit();
        const read = $("[data-review-duties]").value;
        {leave}
        const untouched = page.asked.length;
        await submit();
        const questioned = [page.leaveIsQuestioned()];
        type("[data-review-duties]", "고친 업무");
        questioned.push(page.leaveIsQuestioned());
        page.answer = {json.dumps(answer)};
        {leave}
        return {{
          read, untouched, questioned, asked: page.asked.slice(untouched), open: !$("[data-review]").hidden,
          duties: $("[data-review-duties]").value,
        }};
        """
    )
    assert result["untouched"] == 0, "고친 것이 없으면 묻지 않음"
    assert result["questioned"] == [False, True], "창을 닫을 때도 같음"
    assert len(result["asked"]) == 1 and "고친 내용" in result["asked"][0]
    if not answer:
        assert result["open"] is True and result["duties"] == "고친 업무"
    elif "submit" in leave:
        assert result["duties"] == result["read"]
    else:
        assert result["open"] is False


def test_opening_another_draft_clears_the_earlier_download_message() -> None:
    result = _run(
        START + CONFIRM + EXPORT + 'const before = $("[data-agent-export-status]").textContent;' + OPEN_OTHER
        + 'return [before, $("[data-agent-export-status]").textContent, $("[data-restore-note]").textContent];'
    )
    assert result[0].startswith("a.hwpx 내려받기 완료.")
    assert result[1:] == ["", "회계_초안.json 불러옴"]
