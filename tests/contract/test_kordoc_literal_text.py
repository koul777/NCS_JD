"""What a person typed must be what the finished HWPX shows.

These tests run the pinned Kordoc through the real bridge, so they are skipped
where Node or ``node_modules`` is missing.
"""

from __future__ import annotations

import io
import re
import shutil
import zipfile
from pathlib import Path
from xml.etree import ElementTree

import pytest

from ncs_jd.adapters.kordoc_hwpx_renderer import KordocHwpxRenderer
from ncs_jd.application.document_renderer import HwpxTemplate


ROOT = Path(__file__).parents[2]
BLANK_FORM = ROOT / "reports" / "samples" / "ncs-jd-supported-template.hwpx"
LINES = (
    "예산(안) *필수, 결산 *선택",
    "[공지](https://example.org/a_b) 게시",
    "**중요** 문서 보관",
    "__init__ 점검",
    "<br> 태그 고치기",
    r"\\공유서버\인사 폴더 정리",
    "접수|심사|발표 안내",
    "HR_PAY_2027 갱신",
)

pytestmark = pytest.mark.skipif(
    shutil.which("node") is None or not (ROOT / "node_modules" / "kordoc").is_dir(),
    reason="Node와 Kordoc이 있어야 하는 시험",
)


def _shown_lines(content: bytes) -> list[str]:
    lines: list[str] = []
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        for name in archive.namelist():
            if not re.fullmatch(r"Contents/section\d+\.xml", name):
                continue
            for paragraph in ElementTree.fromstring(archive.read(name)).iter():
                if not paragraph.tag.endswith("}p"):
                    continue
                parts: list[str] = []
                for run in paragraph:
                    for node in run if run.tag.endswith("}run") else ():
                        if node.tag.endswith("}t"):
                            parts.append(node.text or "")
                            for child in node:
                                parts.append("\n" if child.tag.endswith("}lineBreak") else "")
                                parts.append(child.tail or "")
                lines.extend("".join(parts).split("\n"))
    return [" ".join(line.split()) for line in lines if line.strip()]


def _values(text: str) -> tuple[tuple[str, str], ...]:
    return (("채용분야", "행정"), ("직무수행내용", text), ("필요지식", "문서 양식"))


@pytest.mark.parametrize("form", ["standard", "blank", "filled"])
def test_special_characters_survive_in_every_document_route(form: str) -> None:
    renderer = KordocHwpxRenderer()
    values = _values("\n".join(LINES))
    template = None
    if form == "blank":
        template = HwpxTemplate("form.hwpx", BLANK_FORM.read_bytes(), values)
    elif form == "filled":
        example = renderer.render_fields(_values("예시 업무"), job_title="예시").content
        template = HwpxTemplate("form.hwpx", example, values)

    rendered = renderer.render_fields(values, job_title="행정", template=template)

    expected_mode = {"standard": "standard_generate", "blank": "hwpx-preserve", "filled": "template_rebuild"}
    assert rendered.template_capability.mode == expected_mode[form]
    shown = _shown_lines(rendered.content)
    assert [line for line in LINES if line not in shown] == []
