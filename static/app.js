(() => {
  "use strict";

  const connected = document.body.dataset.backendState === "connected";
  const form = document.getElementById("generator-form");
  const announcementInput = document.getElementById("announcement-file");
  const announcementText = document.getElementById("announcement-text");
  const jobTitleInput = document.getElementById("job-title");
  const templateInput = document.getElementById("template-file");
  const runModeInputs = Array.from(document.querySelectorAll('input[name="run_mode"]'));
  const engineInputs = Array.from(document.querySelectorAll('input[name="engine"]'));
  const enginePicker = document.querySelector("[data-engine-picker]");
  const submitButton = form?.querySelector('button[type="submit"]');
  const statusNode = document.querySelector("[data-status]");
  const errorNode = document.querySelector("[data-error]");
  const progress = document.querySelector("[data-progress]");
  const result = document.querySelector("[data-result]");
  let lastDownload = null;

  const setStatus = (message) => {
    if (statusNode) statusNode.textContent = message;
    if (errorNode) errorNode.textContent = "";
  };

  const setError = (message) => {
    if (errorNode) errorNode.textContent = message;
    if (statusNode) statusNode.textContent = "";
  };

  // The server stops at the same size, but only after the whole file was sent.
  const MAX_FILE_MB = 25;
  const largeFileText = (file, name) => {
    const size = Number(file?.size || 0) / 1024 / 1024;
    if (size <= MAX_FILE_MB) return "";
    return `${name} 파일이 ${Math.ceil(size)}MB입니다. ${MAX_FILE_MB}MB까지 읽을 수 있습니다.`;
  };

  // The browser reports a stopped local program as "Failed to fetch".  Messages
  // written for people are Korean, so anything else is replaced here.
  const errorText = (error, fallback) => {
    const message = String(error?.message || "");
    if (/[가-힣]/.test(message)) return message;
    if (/fetch|network|load failed/i.test(message)) {
      return "NCS JD 프로그램과 연결이 끊겼습니다. 프로그램이 켜져 있는지 확인하고 다시 시도해 주세요.";
    }
    return fallback;
  };

  const localTimestamp = (date = new Date()) => {
    const pad = (value) => String(Math.abs(Math.trunc(value))).padStart(2, "0");
    const offset = -date.getTimezoneOffset();
    const sign = offset < 0 ? "-" : "+";
    return (
      `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}` +
      `T${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}` +
      `${sign}${pad(offset / 60)}:${pad(offset % 60)}`
    );
  };

  const filenameFromHeader = (header) => {
    const encoded = /filename\*=UTF-8''([^;]+)/i.exec(header || "");
    if (encoded) {
      try { return decodeURIComponent(encoded[1]); } catch { /* use fallback */ }
    }
    const plain = /filename="([^"]+)"/i.exec(header || "");
    return plain?.[1] || "NCS_직무기술서.hwpx";
  };

  const download = (blob, filename) => {
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = filename;
    document.body.append(anchor);
    anchor.click();
    anchor.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };

  const setProgress = (activeIndex) => {
    if (!progress) return;
    progress.hidden = false;
    const steps = Array.from(progress.querySelectorAll("li"));
    steps.forEach((step, index) => {
      step.classList.toggle("is-active", index === activeIndex);
      step.classList.toggle("is-done", index < activeIndex);
    });
  };

  const bindFileName = (input, key, emptyText) => {
    input?.addEventListener("change", () => {
      const node = document.querySelector(`[data-file-name="${key}"]`);
      if (node) node.textContent = input.files?.[0]?.name || emptyText;
      result.hidden = true;
    });
  };
  bindFileName(announcementInput, "announcement", "파일을 선택하세요");
  bindFileName(templateInput, "template", "없으면 표준 양식 사용");
  // The file dialog has no way to take a form back out, so the page offers one.
  const templateClear = document.querySelector("[data-template-clear]");
  const clearTemplate = () => {
    templateInput.value = "";
    templateInput.dispatchEvent(new Event("change", { bubbles: true }));
  };
  const formAiNote = document.querySelector("[data-form-ai-note]");
  const syncFormNote = () => {
    if (templateClear) templateClear.hidden = !templateInput.files?.length;
    // The agent path says what it sends on its own review step.
    if (formAiNote) formAiNote.hidden = !templateInput.files?.length || usesAgent();
  };
  templateInput?.addEventListener("change", syncFormNote);
  templateClear?.addEventListener("click", clearTemplate);
  // Two controls, one decision: the run mode says whether an AI is involved at
  // all, and the engine says which one.  Everything downstream reads the single
  // provider name they resolve to.
  const usesAgent = () =>
    runModeInputs.find((input) => input.checked)?.value === "agent";
  const selectedEngine = () => engineInputs.find((input) => input.checked)?.value || "";
  const selectedProvider = () => (usesAgent() ? selectedEngine() || "agent" : "off");
  const syncProvider = () => {
    const agent = usesAgent();
    if (enginePicker) {
      // The engines stay on screen even when the local path is chosen: hiding
      // them made the feature look deleted.  Idle means visible but inert --
      // the controls are dead and no login state has been fetched yet.
      const wasIdle = enginePicker.classList.contains("is-idle");
      enginePicker.classList.toggle("is-idle", !agent);
      if (!agent) {
        engineInputs.forEach((input) => {
          input.checked = false;
          input.disabled = true;
        });
        enginePicker
          .querySelectorAll("[data-login-provider], [data-provider-refresh]")
          .forEach((button) => { button.disabled = true; });
      } else if (wasIdle) {
        // provider-login.js re-enables each control from the real login state;
        // until that lands the controls stay dead rather than falsely ready.
        enginePicker.querySelector("[data-provider-refresh]")?.removeAttribute("disabled");
        enginePicker.dispatchEvent(new CustomEvent("ncs-jd:engine-picker-shown"));
      }
    }
    const label = submitButton?.querySelector("strong");
    if (label) {
      label.textContent = agent ? "공고문 읽고 확인하기" : "NCS 직무기술서 만들기";
    }
  };
  runModeInputs.forEach((input) => input.addEventListener("change", () => { syncProvider(); syncFormNote(); }));
  engineInputs.forEach((input) => input.addEventListener("change", syncProvider));
  syncProvider();
  announcementInput?.addEventListener("change", () => {
    if (announcementInput.files?.length && announcementText) announcementText.value = "";
  });
  announcementText?.addEventListener("input", () => {
    if (announcementText.value.trim() && announcementInput) {
      announcementInput.value = "";
      const node = document.querySelector('[data-file-name="announcement"]');
      if (node) node.textContent = "붙여넣은 공고문 사용";
    } else if (!announcementText.value.trim() && !announcementInput?.files?.length) {
      const node = document.querySelector('[data-file-name="announcement"]');
      if (node) node.textContent = "파일을 선택하세요";
    }
  });

  // ---------------------------------------------------------------- agent flow
  // The agent path is two-step on purpose: a run costs minutes, so a person
  // confirms what was read out of the announcement before it starts.
  const review = document.querySelector("[data-review]");
  const reviewTitle = document.querySelector("[data-review-title]");
  const reviewDuties = document.querySelector("[data-review-duties]");
  const reviewQualifications = document.querySelector("[data-review-qualifications]");
  const reviewPreferences = document.querySelector("[data-review-preferences]");
  const reviewContext = document.querySelector("[data-review-context]");
  const reviewReasons = document.querySelector("[data-review-reasons]");
  const reviewFlags = document.querySelector("[data-review-flags]");
  const reviewCount = document.querySelector("[data-review-count]");
  const agentPanel = document.querySelector("[data-agent-progress]");
  const agentLog = document.querySelector("[data-agent-log]");
  const agentBar = document.querySelector("[data-agent-bar]");
  const agentStop = document.querySelector("[data-agent-stop]");
  const reviewConfirm = document.querySelector("[data-review-confirm]");
  const reviewStandard = document.querySelector("[data-review-standard]");
  const agentHeadline = document.querySelector("[data-agent-headline]");
  const agentElapsed = document.querySelector("[data-agent-elapsed]");
  const agentResult = document.querySelector("[data-agent-result]");
  const reviewSchema = document.querySelector("[data-review-schema]");
  const reviewRoles = document.querySelector("[data-review-roles]");
  const reviewRoleSelect = document.querySelector("[data-review-role]");
  // Same ceiling as AgentDraftPayload.  Checked here so a long list is caught
  // before the person's edits leave the screen.
  const MAX_REVIEW_LINES = 40;
  const MAX_TITLE_CHARS = 200;
  const MAX_CONTEXT_CHARS = 1000;
  let elapsedTimer = null;
  let agentTitle = "";
  // Labels read off an uploaded institution form, and the form itself, so the
  // export can rebuild that form rather than the standard layout.
  let agentLabels = [];
  let agentTemplate = null;
  let lastAgentPayload = null;

  const lines = (value) => value.split("\n").map((line) => line.trim()).filter(Boolean);

  // The server drops a repeated duty and counts characters, not UTF-16 halves.
  const distinctLines = (value) => [...new Set(lines(value))];
  const charCount = (value) => Array.from(value).length;
  const roleLabel = (name, duties) => `${name} (업무 ${distinctLines(duties).length}건)`;

  const syncDutyCount = () => {
    if (!reviewDuties) return;
    const count = distinctLines(reviewDuties.value).length;
    const repeated = lines(reviewDuties.value).length - count;
    if (reviewCount) reviewCount.textContent = `${count}건${repeated ? ` · 같은 줄 ${repeated}건은 한 번만 보냄` : ""}`;
    const option = reviewRoleSelect?.children[reviewIndex];
    if (option) option.textContent = roleLabel(option.dataset.name, reviewDuties.value);
  };
  reviewDuties?.addEventListener("input", syncDutyCount);

  const titleKey = (value) => String(value || "").replace(/\s+/g, "").toLowerCase();

  // The role named by the typed job title wins.  Otherwise the role with the
  // most duties is shown first and the others stay one click away.
  const pickRole = (roles, typedTitle) => {
    const key = titleKey(typedTitle);
    if (key) {
      const titleOf = (role) => titleKey(role.role_title?.text);
      const exact = roles.filter((role) => titleOf(role) === key);
      const named = exact.length
        ? exact
        : roles.filter((role) => {
            const title = titleOf(role);
            return title.length > 1 && key.length > 1 && (title.includes(key) || key.includes(title));
          });
      if (named.length === 1) return named[0];
    }
    return roles.slice().sort((a, b) => (b.duties?.length || 0) - (a.duties?.length || 0))[0];
  };

  let reviewDrafts = [];
  let reviewIndex = 0;
  const readReview = () => ({
    title: reviewTitle.value,
    duties: reviewDuties.value,
    qualifications: reviewQualifications.value,
    preferences: reviewPreferences?.value || "",
    reasons: reviewReasons?.value || "",
    flags: reviewDrafts[reviewIndex]?.flags || [],
  });
  // Reading the announcement again puts its own wording back, so corrections are
  // not dropped without asking.
  let reviewEdited = false;
  [reviewTitle, reviewDuties, reviewQualifications, reviewPreferences, reviewReasons].forEach((node) =>
    node?.addEventListener("input", () => { reviewEdited = true; }));
  const mayDropReview = () =>
    review.hidden || !reviewEdited ||
    window.confirm(
      "확인 화면에서 고친 내용이 있습니다. 계속하면 고친 내용은 사라지고, 다시 열면 공고문에서 읽은 그대로 나옵니다.",
    );
  const fillReview = (draft) => {
    reviewTitle.value = draft.title;
    reviewDuties.value = draft.duties;
    reviewQualifications.value = draft.qualifications;
    if (reviewPreferences) reviewPreferences.value = draft.preferences;
    if (reviewReasons) reviewReasons.value = draft.reasons;
    if (reviewFlags) {
      reviewFlags.replaceChildren(...draft.flags.map((message) => {
        const item = document.createElement("li");
        item.textContent = message;
        return item;
      }));
      reviewFlags.hidden = !draft.flags.length;
    }
    syncDutyCount();
  };
  reviewRoleSelect?.addEventListener("change", () => {
    // Keep what was typed for the role being left, so switching back restores it.
    reviewDrafts[reviewIndex] = readReview();
    reviewIndex = Number(reviewRoleSelect.value) || 0;
    fillReview(reviewDrafts[reviewIndex]);
  });

  // What the parser could not settle, in words that say what to do about it.
  const flagText = (flag) => ({
    role_title_missing: "공고문에서 직무명을 찾지 못했습니다. 직무명을 적어 주세요.",
    duties_missing: "공고문에서 담당 업무를 찾지 못했습니다. 직접 적어 주세요.",
  })[flag.code] || String(flag.message || "")
    .replace("인식되지 않은 라벨 패턴입니다:", "무슨 내용인지 정하지 못한 제목이 있습니다:")
    .replace(/ 필요 시 다음 라벨을.*$/, " 빠진 업무나 자격이 없는지 공고문과 맞춰 보세요.");
  const flagsFor = (extraction, role) => (extraction.review_flags || [])
    .filter((flag) => flag.code !== "multiple_roles_review_required")
    .filter((flag) => !flag.role_candidate_id || flag.role_candidate_id === role?.candidate_id)
    .map(flagText)
    .filter(Boolean);

  // A contact row read as a duty would be searched as work and sent to the AI.
  const CONTACT_LABEL =
    // "문의/민원 전화(02-…) 응대" is work, so a bare "문의" needs a colon or a cell border.
    /^[^\w가-힣]*(?:(?:채용|인사)\s*)?(?:문의(?:처|전화)?|연락처|담당자(?:명)?)\s*(?:\([^)]*\))?\s*(?:[:：|]|(?<!문의\s*)\/|(?<=자\s)[가-힣]{2,4}(?:\s*[가-힣]{2,4})?\s*[☎☏])/;
  const CONTACT_VALUE =
    /(?:^|\D)0\d{1,3}[-‐-―−. )]{1,3}\d{3,4}[-‐-―−. ]{1,3}\d{4}(?!\d)|[\w.+-]+@[\w-]+\.[a-z]/i;
  const splitContacts = (items) => {
    const texts = (items || []).map((item) => item.text);
    const contacts = texts.filter((text) => CONTACT_LABEL.test(text) && CONTACT_VALUE.test(text));
    const kept = texts.filter((text) => !contacts.includes(text));
    return { kept: kept.join("\n"), contacts, personal: kept.filter((text) => CONTACT_VALUE.test(text)) };
  };

  const showReviewGate = (extraction) => {
    const roles = extraction.role_candidates || [];
    const typedTitle = jobTitleInput?.value?.trim() || "";
    const role = pickRole(roles, typedTitle);
    if (!role) {
      const attachment = (extraction.review_flags || []).find((flag) => flag.code === "attachment_reference_only");
      setError(attachment
        ? "공고문 본문에 직무 내용이 없고 붙임 문서를 보라고만 적혀 있습니다. 붙임 파일을 올리거나 내용을 붙여넣어 주세요."
        : "공고문에서 직무수행내역을 찾지 못했습니다. 내용을 직접 붙여넣어 주세요.");
      return false;
    }
    reviewIndex = roles.indexOf(role);
    reviewDrafts = roles.map((item, index) => {
      const parts = [item.duties, item.qualifications, item.preferences, item.recruitment_reasons].map(splitContacts);
      const contacts = parts.flatMap((part) => part.contacts);
      const personal = parts.flatMap((part) => part.personal);
      return {
        title: (index === reviewIndex && typedTitle) || item.role_title?.text || "",
        duties: parts[0].kept,
        qualifications: parts[1].kept,
        preferences: parts[2].kept,
        reasons: parts[3].kept,
        flags: [
          ...flagsFor(extraction, item),
          ...(contacts.length ? [`문의처 줄은 AI로 보내지 않도록 뺐습니다: ${contacts.join(" / ")}`] : []),
          ...(personal.length ? [`전화번호나 전자우편이 든 줄이 있습니다. 필요 없으면 지워 주세요: ${personal.join(" / ")}`] : []),
        ],
      };
    });
    fillReview(reviewDrafts[reviewIndex]);
    if (reviewRoles && reviewRoleSelect) {
      reviewRoleSelect.replaceChildren(...roles.map((item, index) => {
        const name = item.role_title?.text || `직무명 없음 ${index + 1}`;
        const option = new Option(roleLabel(name, reviewDrafts[index].duties), String(index));
        option.dataset.name = name;
        return option;
      }));
      reviewRoleSelect.value = String(reviewIndex);
      const count = document.querySelector("[data-review-role-count]");
      if (count) count.textContent = `${roles.length}개`;
      reviewRoles.hidden = roles.length < 2;
    }
    reviewEdited = false;
    review.hidden = false;
    review.scrollIntoView({ behavior: "smooth", block: "start" });
    return true;
  };

  const showSchema = (schema, failure = "") => {
    if (!reviewSchema) return;
    const heading = document.querySelector("[data-review-schema-title]");
    const note = document.querySelector("[data-review-schema-note]");
    const list = document.querySelector("[data-review-schema-labels]");
    if (heading) {
      heading.textContent = failure ? "표준 양식으로 작성합니다" : "이 양식의 항목으로 작성합니다";
    }
    if (!schema || !schema.labels?.length) {
      if (note) note.textContent = failure;
      if (reviewStandard) reviewStandard.hidden = true;
      list?.replaceChildren();
      reviewSchema.hidden = !failure;
      return;
    }
    if (note) {
      const dropped = schema.detected_field_count - schema.usable_label_count;
      note.textContent =
        `${schema.source_format.toUpperCase()} 양식에서 항목 ${schema.usable_label_count}개를 읽었습니다` +
        (dropped > 0 ? ` (항목명으로 보기 어려운 ${dropped}개는 제외).` : ".") +
        " 잘못 읽었으면 '표준 양식으로 바꾸기'를 누르세요.";
    }
    if (reviewStandard) reviewStandard.hidden = false;
    if (list) {
      list.replaceChildren();
      schema.labels.forEach((label) => {
        const item = document.createElement("li");
        item.textContent = label;
        list.append(item);
      });
    }
    reviewSchema.hidden = false;
  };

  const addLogEntry = (event) => {
    if (!agentLog) return;
    const item = document.createElement("li");
    item.className = `agent-log-item is-${event.kind}`;
    const label = document.createElement("span");
    label.textContent = event.label;
    item.append(label);
    if (event.detail) {
      const detail = document.createElement("em");
      detail.textContent = event.detail;
      item.append(detail);
    }
    agentLog.append(item);
    item.scrollIntoView({ block: "nearest" });
  };

  // A run takes minutes and the edits after it take longer, so neither is
  // replaced without asking until it has been saved or exported.
  let unsavedDraft = false;
  const mayReplaceDraft = () =>
    agentResult.hidden || !unsavedDraft ||
    window.confirm(
      "저장하지 않은 초안이 화면에 있습니다. 계속하면 지금 초안과 고친 내용이 사라집니다.\n" +
      "남겨 두려면 '취소'를 누르고 '초안 저장'이나 'HWPX로 내려받기'를 먼저 눌러 주세요.",
    );
  window.addEventListener("beforeunload", (event) => {
    if (
      agentBar?.classList.contains("is-running") || (unsavedDraft && !agentResult.hidden) || (reviewEdited && !review.hidden)
    ) event.preventDefault();
  });

  // The export keeps the form's own text, and a reopened draft may carry a form
  // nobody here has seen, so the result names it and lets it be left out.
  const syncResultForm = (reopened = false) => {
    const note = document.querySelector("[data-agent-form-note]");
    const text = document.querySelector("[data-agent-form-text]");
    if (!note || !text) return;
    note.hidden = !agentTemplate;
    text.textContent = agentTemplate
      ? `내려받으면 ${reopened ? "이 초안 파일에 들어 있던" : "올린"} 양식(${agentTemplate.filename})에 넣어 만듭니다. ` +
        `양식에 적혀 있던 글이 결과에 남을 수 있습니다.${reopened ? " 처음 보는 양식이면 표준 양식으로 바꿔 주세요." : ""}`
      : "";
  };
  document.querySelector("[data-agent-form-drop]")?.addEventListener("click", () => {
    agentTemplate = null;
    syncResultForm();
    const statusNode = document.querySelector("[data-agent-export-status]");
    if (statusNode) statusNode.textContent = "표준 양식으로 내려받습니다. 항목과 내용은 그대로입니다.";
  });

  const renderAgentResult = (payload, summaryOverride) => {
    // "a.hwpx 내려받기 완료" belongs to the draft that was here before.
    const exportStatus = document.querySelector("[data-agent-export-status]");
    if (exportStatus) exportStatus.textContent = "";
    syncResultForm(Boolean(summaryOverride));
    const summary = document.querySelector("[data-agent-summary]");
    if (summary) {
      const source = payload.source ? `공고문 ${payload.source} · ` : "";
      summary.textContent = source + (
        summaryOverride ||
        `능력단위 ${payload.unit_codes.length}개 · 도구 호출 ${payload.tool_calls}회 · ` +
        `${Math.round(payload.duration_ms / 1000)}초 소요`);
    }
    const notesWrapper = document.querySelector("[data-agent-notes]");
    const notesList = document.querySelector("[data-agent-notes-list]");
    if (notesList) {
      notesList.replaceChildren();
      payload.notes.forEach((note) => {
        const item = document.createElement("li");
        item.textContent = note;
        notesList.append(item);
      });
      if (notesWrapper) notesWrapper.hidden = payload.notes.length === 0;
    }
    const fields = document.querySelector("[data-agent-fields]");
    if (fields) {
      fields.replaceChildren();
      payload.field_values.forEach(([label, value]) => {
        const block = document.createElement("article");
        block.className = "agent-field";
        const heading = document.createElement("h3");
        heading.textContent = label;
        // Editable because the export sends back exactly what is shown here;
        // a reviewer correcting a line must not have to redo the whole run.
        const body = document.createElement("textarea");
        body.dataset.agentFieldValue = label;
        body.value = value;
        body.rows = Math.min(14, Math.max(2, value.split("\n").length));
        // Textareas clip overflowing text on paper, so a mirror carries the
        // full value into print and is kept in step with every edit.
        const printable = document.createElement("p");
        printable.className = "agent-print-value";
        printable.textContent = value;
        body.addEventListener("input", () => {
          unsavedDraft = true;
          printable.textContent = body.value;
          body.rows = Math.min(14, Math.max(2, body.value.split("\n").length));
        });
        block.append(heading, body, printable);
        fields.append(block);
      });
    }
    lastAgentPayload = payload;
    agentTitle = payload.job_title || "";
    agentResult.hidden = false;
  };

  const collectAgentFields = () =>
    Array.from(document.querySelectorAll("[data-agent-field-value]")).map((node) => ({
      label: node.dataset.agentFieldValue,
      value: node.value,
    }));

  // The title follows what the reviewer last typed into 채용분야, or into the
  // name an institution form uses for it, so the file name and the heading
  // never disagree with the document.
  const TITLE_LABELS = ["채용분야", "직무명", "채용직무", "채용직무명", "모집분야"];
  const currentAgentTitle = (fields) => {
    const typed = TITLE_LABELS.map((name) => fields.find(({ label }) => titleKey(label) === name)?.value || "");
    const title =
      [...typed, agentTitle, reviewTitle?.value || ""].map((value) => lines(value)[0]).find(Boolean) ||
      "직무기술서";
    return Array.from(title).slice(0, MAX_TITLE_CHARS).join("");
  };

  const TEMPLATE_FALLBACKS = {
    template_required_fields_unmatched: "올린 양식에서 직무수행내용 칸을 찾지 못했습니다.",
    template_fields_ambiguous: "올린 양식에 이름이 같은 칸이 여러 개 있습니다.",
    template_output_too_large: "올린 양식에 채운 파일이 허용 크기를 넘었습니다.",
    template_format_not_supported: "올린 양식의 파일 형식을 쓸 수 없습니다.",
    template_format_mismatch: "올린 양식의 확장자와 실제 형식이 다릅니다.",
    template_parse_failed: "올린 양식을 읽지 못했습니다.",
  };

  const exportAgentDraft = async () => {
    const fields = collectAgentFields();
    const statusNode = document.querySelector("[data-agent-export-status]");
    const button = document.querySelector("[data-agent-export]");
    if (!fields.length) return;
    const title = currentAgentTitle(fields);
    const sentTemplate = Boolean(agentTemplate);
    if (statusNode) statusNode.textContent = "HWPX를 만들고 있습니다.";
    if (button) button.disabled = true;
    try {
      const response = await fetch("/api/agent-draft/export/hwpx", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          job_title: title,
          fields,
          ...(agentTemplate ? { template: agentTemplate } : {}),
        }),
      });
      if (!response.ok) {
        const payload = await response.json().catch(() => ({}));
        throw new Error(payload.error?.message || "HWPX를 만들지 못했습니다.");
      }
      const blob = await response.blob();
      const filename = filenameFromHeader(response.headers.get("Content-Disposition"));
      // Deliberately not stored as `lastDownload`: pressing this button again
      // re-exports, which is what a reviewer who just edited a field wants.
      download(blob, filename);
      if (JSON.stringify(fields) === JSON.stringify(collectAgentFields())) unsavedDraft = false;
      // The renderer falls back to the standard layout without failing, so the
      // reviewer has to be told before the wrong form is handed in.
      const fellBack = sentTemplate && response.headers.get("X-HWPX-Template-Used") === "false";
      const reason =
        TEMPLATE_FALLBACKS[response.headers.get("X-HWPX-Template-Fallback")] ||
        "올린 양식의 칸에 내용을 넣지 못했습니다.";
      if (statusNode) {
        statusNode.textContent = fellBack
          ? `올린 양식에 맞추지 못해 표준 양식으로 만들었습니다. ${reason} (${filename})`
          : `${filename} 내려받기 완료.`;
        const notes = lastAgentPayload?.notes?.length || 0;
        if (notes) {
          statusNode.textContent +=
            ` 위에 적힌 '검토가 필요한 사항' ${notes}건은 이 파일에 들어가지 않습니다. 공고에 붙이기 전에 확인해 주세요.`;
        }
      }
    } catch (error) {
      if (statusNode) statusNode.textContent = errorText(error, "HWPX를 만들지 못했습니다.");
    } finally {
      if (button) button.disabled = false;
    }
  };

  document.querySelector("[data-agent-export]")?.addEventListener("click", exportAgentDraft);

  // A run costs minutes, so the reviewed draft is saveable as a plain local file
  // and can be reopened later without touching the announcement again.
  const DRAFT_SCHEMA = "ncs_jd.agent_draft/v1";

  const safeFilename = (value) => value.replace(/[\\/:*?"<>|]/g, "_").trim() || "직무기술서";

  const saveAgentDraft = () => {
    const fields = collectAgentFields();
    const statusNode = document.querySelector("[data-agent-export-status]");
    if (!fields.length || !lastAgentPayload) return;
    const title = currentAgentTitle(fields);
    const draft = {
      schema: DRAFT_SCHEMA,
      saved_at: localTimestamp(),
      job_title: title,
      source: lastAgentPayload.source || "",
      unit_codes: lastAgentPayload.unit_codes,
      notes: lastAgentPayload.notes,
      // Kept with the draft so a reopened file exports into the same institution form.
      template: agentTemplate,
      field_values: fields.map(({ label, value }) => [label, value]),
    };
    const blob = new Blob([JSON.stringify(draft, null, 2)], { type: "application/json" });
    download(blob, `${safeFilename(title)}_초안.json`);
    unsavedDraft = false;
    if (statusNode) {
      statusNode.textContent = "초안을 저장했습니다. 위쪽 '저장한 초안 열기'로 이어서 검토할 수 있습니다."
        + (agentTemplate ? ` 올린 양식(${agentTemplate.filename})도 이 파일에 그대로 들어 있으니 다른 사람에게 줄 때 확인해 주세요.` : "");
    }
  };

  const parseSavedDraft = (text) => {
    let data;
    try {
      data = JSON.parse(text);
    } catch {
      throw new Error("JSON 파일을 읽지 못했습니다.");
    }
    if (!data || data.schema !== DRAFT_SCHEMA) {
      throw new Error("이 프로그램에서 저장한 초안 파일이 아닙니다.");
    }
    const strings = (value) => (Array.isArray(value) ? value.filter((item) => typeof item === "string") : []);
    const fieldValues = Array.isArray(data.field_values) ? data.field_values : [];
    if (!fieldValues.length) throw new Error("초안 파일에 항목이 없습니다.");
    // Skipping an unreadable field would open the draft with that field missing.
    const broken = fieldValues.findIndex(
      (pair) => !(Array.isArray(pair) && typeof pair[0] === "string" && typeof pair[1] === "string"),
    );
    if (broken >= 0) {
      const label = fieldValues[broken]?.[0];
      throw new Error(
        `초안 파일의 ${broken + 1}번째 항목${typeof label === "string" ? `('${label}')` : ""}을 읽지 못해 열지 않았습니다. ` +
        "직접 고친 파일이라면 저장했던 원래 파일로 열어 주세요.",
      );
    }
    const template = data.template;
    const usableTemplate =
      template && typeof template.filename === "string" && typeof template.content_base64 === "string"
        ? { filename: template.filename, content_base64: template.content_base64 }
        : null;
    return {
      field_values: fieldValues.map(([label, value]) => [label, value]),
      unit_codes: strings(data.unit_codes),
      notes: strings(data.notes),
      tool_calls: 0,
      duration_ms: 0,
      job_title: typeof data.job_title === "string" ? data.job_title : "",
      source: typeof data.source === "string" ? data.source : "",
      saved_at: typeof data.saved_at === "string" ? data.saved_at : "",
      template: usableTemplate,
    };
  };

  const restoreAgentDraft = async (file) => {
    const note = document.querySelector("[data-restore-note]");
    if (note) note.textContent = "";
    if (agentBar?.classList.contains("is-running")) {
      // The finished run would replace the opened draft without a word.
      if (note) note.textContent = "탐색이 끝나거나 탐색을 중단한 뒤에 열어 주세요.";
      return;
    }
    if (reading) {
      // Its answer would open a second document over the restored draft.
      if (note) note.textContent = "공고문을 처리하는 중입니다. 끝난 뒤에 열어 주세요.";
      return;
    }
    try {
      const draft = parseSavedDraft(await file.text());
      if (!(mayReplaceDraft() && mayDropReview())) return;
      schemaTurn += 1;
      schemaRead?.abort();
      review.hidden = true;
      if (agentPanel) agentPanel.hidden = true;
      if (progress) progress.hidden = true;
      if (result) result.hidden = true;
      agentTemplate = draft.template;
      agentLabels = draft.field_values.map(([label]) => label);
      const savedAt = draft.saved_at ? ` · ${draft.saved_at.slice(0, 16).replace("T", " ")} 저장` : "";
      renderAgentResult(draft, `저장한 초안 · 능력단위 ${draft.unit_codes.length}개${savedAt}`);
      unsavedDraft = false;
      setStatus("저장한 초안을 불러왔습니다. 고친 뒤 다시 내려받을 수 있습니다.");
      if (note) note.textContent = `${file.name} 불러옴`;
      agentResult.scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (error) {
      if (note) note.textContent = errorText(error, "초안을 불러오지 못했습니다.");
    }
  };

  document.querySelector("[data-agent-save]")?.addEventListener("click", saveAgentDraft);
  document.querySelector("[data-agent-print]")?.addEventListener("click", () => window.print());
  document.querySelector("[data-agent-restore]")?.addEventListener("change", (event) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (file) void restoreAgentDraft(file);
  });

  const runAgentDraft = async () => {
    const duties = distinctLines(reviewDuties?.value || "");
    const title = reviewTitle?.value?.trim() || "";
    if (!selectedEngine()) { setError("정밀 탐색에 사용할 AI를 고르고 로그인해 주세요."); return; }
    if (!title) { setError("직무명을 입력해 주세요."); return; }
    if (!duties.length) { setError("직무수행내역을 한 건 이상 입력해 주세요."); return; }
    const qualifications = lines(reviewQualifications?.value || "");
    const preferences = lines(reviewPreferences?.value || "");
    const tooLong = [["직무수행내역", duties], ["자격요건", qualifications], ["우대사항", preferences]]
      .find(([, items]) => items.length > MAX_REVIEW_LINES);
    if (tooLong) {
      setError(
        `${tooLong[0]}은 ${MAX_REVIEW_LINES}줄까지 보낼 수 있습니다. 지금 ${tooLong[1].length}줄입니다. ` +
        "비슷한 줄을 합치거나 필요 없는 줄을 지워 주세요.",
      );
      errorNode?.scrollIntoView({ behavior: "smooth", block: "center" });
      return;
    }
    // The run has no slot of its own for the hiring reason, so it travels with
    // the organisation context instead of being dropped.
    const reasons = lines(reviewReasons?.value || "").join(" ");
    const context = [reviewContext?.value?.trim(), reasons && `채용 사유: ${reasons}`].filter(Boolean).join(" / ");
    if (charCount(context) > MAX_CONTEXT_CHARS) {
      setError(`기관 맥락과 채용 사유는 합쳐서 ${MAX_CONTEXT_CHARS}자까지 보낼 수 있습니다. 지금 ${charCount(context)}자입니다.`);
      errorNode?.scrollIntoView({ behavior: "smooth", block: "center" });
      return;
    }

    review.hidden = true;
    agentResult.hidden = true;
    if (agentLog) agentLog.replaceChildren();
    agentPanel.hidden = false;
    agentBar?.classList.add("is-running");
    if (agentHeadline) agentHeadline.textContent = "NCS 근거를 탐색하고 있습니다";
    if (agentElapsed) agentElapsed.textContent = "0초";
    agentPanel.scrollIntoView({ behavior: "smooth", block: "start" });
    setStatus("NCS 근거를 탐색하고 있습니다. 창을 닫지 마세요.");
    submitButton.disabled = true;

    let finished = false;
    // Kept so a saved draft can be checked against the notice it came from.
    const source = announcementInput?.files?.[0]?.name || "붙여넣은 내용";
    const finish = (event) => {
      finished = true;
      renderAgentResult({ ...event, job_title: title, source });
      unsavedDraft = true;
      setStatus("정밀 탐색이 완료되었습니다. 내용을 검토해 주세요.");
    };
    const stopper = new AbortController();
    const stop = () => stopper.abort();
    agentStop?.addEventListener("click", stop);
    if (agentStop) agentStop.hidden = false;
    const startedAt = Date.now();
    elapsedTimer = setInterval(() => {
      if (agentElapsed) agentElapsed.textContent = `${Math.round((Date.now() - startedAt) / 1000)}초`;
    }, 1000);

    try {
      const response = await fetch("/api/agent-draft", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          job_title: title,
          duties,
          qualifications,
          preferences,
          organization_context: context,
          template_labels: agentLabels,
          provider: selectedEngine(),
          ...(agentTemplate ? { template: agentTemplate } : {}),
        }),
        signal: stopper.signal,
      });
      if (!response.ok) {
        const payload = await response.json().catch(() => ({}));
        throw new Error(payload.error?.message || "에이전트 초안을 시작하지 못했습니다.");
      }
      // Read the NDJSON stream so each tool call appears as it happens rather
      // than the whole run landing at once.
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const parts = buffer.split("\n");
        buffer = parts.pop() || "";
        for (const part of parts) {
          if (!part.trim()) continue;
          const event = JSON.parse(part);
          if (event.event === "progress") {
            addLogEntry(event);
            if (agentHeadline) agentHeadline.textContent = event.label;
          } else if (event.event === "result") {
            finish(event);
          } else if (event.event === "error") {
            throw new Error(event.message || "에이전트 초안을 만들지 못했습니다.");
          }
        }
      }
      if (buffer.trim()) {
        const event = JSON.parse(buffer);
        if (event.event === "result") {
          finish(event);
        } else if (event.event === "error") {
          throw new Error(event.message || "에이전트 초안을 만들지 못했습니다.");
        } else if (event.event === "progress") {
          addLogEntry(event);
          if (agentHeadline) agentHeadline.textContent = event.label;
        }
      }
      if (!finished) throw new Error("탐색이 끝나기 전에 연결이 끊겼습니다. 다시 시작해 주세요.");
    } catch (error) {
      if (!finished) {
        // Bring the reviewed text back: retyping it is the expensive part.
        review.hidden = false;
        if (stopper.signal.aborted) {
          if (agentHeadline) agentHeadline.textContent = "탐색을 중단했습니다";
          setStatus("탐색을 중단했습니다. 확인 내용을 고친 뒤 다시 시작할 수 있습니다.");
          review.scrollIntoView({ behavior: "smooth", block: "start" });
          return;
        }
        if (agentHeadline) agentHeadline.textContent = "탐색을 마치지 못했습니다";
        setError(errorText(error, "에이전트 초안을 만들지 못했습니다."));
        errorNode?.scrollIntoView({ behavior: "smooth", block: "center" });
      }
    } finally {
      clearInterval(elapsedTimer);
      agentStop?.removeEventListener("click", stop);
      if (agentStop) agentStop.hidden = true;
      agentBar?.classList.remove("is-running");
      submitButton.disabled = false;
    }
  };

  reviewConfirm?.addEventListener("click", runAgentDraft);
  document.querySelector("[data-review-cancel]")?.addEventListener("click", () => {
    if (!mayDropReview()) return;
    review.hidden = true;
    setStatus("");
  });

  const toBase64 = async (file) => {
    const bytes = new Uint8Array(await file.arrayBuffer());
    let binary = "";
    // Chunked because spreading a multi-MB array overflows the call stack.
    for (let i = 0; i < bytes.length; i += 0x8000) {
      binary += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
    }
    return btoa(binary);
  };

  let schemaTurn = 0;
  let schemaRead = null;
  let reading = false;
  const readTemplateSchema = async (template) => {
    // Only the form chosen last may set the labels, whichever answer lands last.
    const turn = ++schemaTurn;
    schemaRead?.abort();
    schemaRead = new AbortController();
    agentLabels = [];
    agentTemplate = null;
    showSchema(null);
    if (!template) return;
    const large = largeFileText(template, "양식");
    if (large) {
      showSchema(null, `${large} 표준 양식으로 진행합니다. 올린 양식을 쓰려면 용량을 줄여 다시 골라 주세요.`);
      return;
    }
    setStatus("올린 양식의 항목을 읽고 있습니다.");
    const body = new FormData();
    body.append("template", template, template.name);
    let response;
    try {
      response = await fetch("/api/template/schema", { method: "POST", body, signal: schemaRead.signal });
    } catch (error) {
      if (turn !== schemaTurn) return; // Stopped above because another form was chosen.
      throw error;
    }
    if (!response.ok) {
      // A form we cannot read is not fatal: the standard layout still applies.
      // It is not sent on either, or the export would be refused for it later.
      const payload = await response.json().catch(() => ({}));
      const reason = payload.error?.message ? `${payload.error.message} ` : "";
      if (turn === schemaTurn) showSchema(null, `올린 양식(${template.name})을 읽지 못해 표준 양식으로 진행합니다. ${reason}`);
      return;
    }
    const schema = await response.json().catch((error) => {
      if (turn === schemaTurn) throw error;
    });
    if (turn !== schemaTurn) return;
    if (!schema.labels?.length) {
      showSchema(null, `올린 양식(${template.name})에서 항목 이름을 찾지 못해 표준 양식으로 진행합니다.`);
      return;
    }
    const content = await toBase64(template);
    if (turn !== schemaTurn) return;
    agentLabels = schema.labels;
    agentTemplate = { filename: template.name, content_base64: content };
    showSchema(schema);
  };

  // The review on screen belongs to the files it was read from.  A new form is
  // read in place so typed corrections survive; a new announcement is not.
  templateInput?.addEventListener("change", async () => {
    const template = templateInput.files?.[0];
    if (review.hidden) {
      const note = document.querySelector("[data-agent-export-status]");
      if (note && !agentResult.hidden) {
        note.textContent =
          `이 결과는 내려받을 때 ${agentTemplate ? `${agentTemplate.filename} 양식` : "표준 양식"}을 씁니다. ` +
          "새로 고른 양식으로 받으려면 '공고문 읽고 확인하기'부터 다시 시작해 주세요.";
      }
      return;
    }
    if (reviewConfirm) reviewConfirm.disabled = true;
    // An earlier form's answer must not open the run while the last one is read.
    const turn = schemaTurn + 1;
    try {
      await readTemplateSchema(template);
      if (turn !== schemaTurn) return;
      setStatus(`${template ? "바꾼 양식을 반영했습니다" : "표준 양식으로 만듭니다"}. 아래 확인 내용을 이어서 고칠 수 있습니다.`);
    } catch (error) {
      if (turn === schemaTurn) setError(errorText(error, "양식을 읽지 못했습니다."));
    } finally {
      if (reviewConfirm && turn === schemaTurn) reviewConfirm.disabled = false;
    }
  });
  reviewStandard?.addEventListener("click", clearTemplate);
  const dropStaleReview = () => {
    if (review.hidden) return;
    review.hidden = true;
    setStatus("공고문이 바뀌었습니다. '공고문 읽고 확인하기'를 다시 눌러 주세요.");
  };
  announcementInput?.addEventListener("change", dropStaleReview);
  announcementText?.addEventListener("input", dropStaleReview);

  const startAgentFlow = async (announcement, pastedText, template) => {
    agentResult.hidden = true;
    review.hidden = true;
    const body = new FormData();
    if (announcement) {
      body.append("announcement", announcement, announcement.name);
    } else {
      body.append("announcement", new File([pastedText], "pasted-announcement.txt", { type: "text/plain" }));
    }
    const formRead = readTemplateSchema(template);
    setStatus(template ? "공고문과 양식을 읽고 있습니다." : "공고문에서 직무수행내역을 읽고 있습니다.");
    const [response] = await Promise.all([fetch("/api/extract", { method: "POST", body }), formRead]);
    if (!response.ok) {
      const payload = await response.json().catch(() => ({}));
      throw new Error(payload.error?.message || "공고문을 읽지 못했습니다.");
    }
    const extraction = await response.json();
    // The files stay selectable while they are read; the review must match them.
    const current = announcementInput?.files?.[0];
    if (current !== announcement || (!current && (announcementText?.value?.trim() || "") !== pastedText)) {
      setStatus("공고문이 바뀌었습니다. '공고문 읽고 확인하기'를 다시 눌러 주세요.");
      return;
    }
    if (!showReviewGate(extraction)) return;
    // A form picked over the earlier review may have left this locked.
    if (reviewConfirm) reviewConfirm.disabled = false;
    setStatus("읽은 내용을 확인한 뒤 시작해 주세요.");
    if (templateInput?.files?.[0] !== template) templateInput.dispatchEvent(new Event("change", { bubbles: true }));
  };

  form?.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!connected) {
      setError("NCS 백엔드 연결을 확인해 주세요.");
      return;
    }
    const announcement = announcementInput?.files?.[0];
    const pastedText = announcementText?.value?.trim() || "";
    const provider = selectedProvider();
    const template = templateInput?.files?.[0];
    if (!announcement && !pastedText) {
      setError("채용 공고문을 선택하거나 내용을 붙여넣어 주세요.");
      return;
    }
    const large = largeFileText(announcement, "공고문") || largeFileText(template, "양식");
    if (large) {
      setError(`${large} 용량을 줄여 다시 저장한 파일을 골라 주세요. 공고문은 내용을 붙여넣어도 됩니다.`);
      return;
    }
    if (provider === "agent") {
      setError("정밀 탐색에 사용할 AI를 고르고 로그인해 주세요.");
      return;
    }
    if (!crypto?.randomUUID) {
      setError("문서 ID를 만들 수 없습니다. 로컬 주소로 다시 접속해 주세요.");
      return;
    }

    if (usesAgent() && !(mayReplaceDraft() && mayDropReview())) return;
    reading = true;
    if (usesAgent()) {
      submitButton.disabled = true;
      result.hidden = true;
      if (progress) progress.hidden = true;
      try {
        await startAgentFlow(announcement, pastedText, template);
      } catch (error) {
        setError(errorText(error, "공고문을 읽지 못했습니다."));
      } finally {
        reading = false;
        submitButton.disabled = false;
      }
      return;
    }

    const body = new FormData();
    if (announcement) body.append("announcement", announcement, announcement.name);
    else body.append("announcement_text", pastedText);
    const jobTitle = jobTitleInput?.value?.trim();
    if (jobTitle) body.append("job_title", jobTitle);
    if (template) body.append("template", template, template.name);
    body.append("document_id", crypto.randomUUID());
    body.append("created_at", localTimestamp());
    body.append("provider", provider);

    submitButton.disabled = true;
    result.hidden = true;
    setStatus("공고문에서 직무수행내역을 읽고 있습니다.");
    setProgress(0);
    const timers = [
      setTimeout(() => { setProgress(1); setStatus("직무수행내역과 NCS 세분류·능력단위를 연결하고 있습니다."); }, 2500),
      setTimeout(() => {
        setProgress(2);
        setStatus("NCS 근거만으로 결정적 초안을 조립하고 있습니다.");
      }, 7000),
      setTimeout(() => {
        setProgress(3);
        setStatus("직무기술서 양식에 맞춰 HWPX를 만들고 있습니다.");
      }, 14000),
    ];

    try {
      const response = await fetch("/api/generate-job-description", { method: "POST", body });
      if (!response.ok) {
        const payload = await response.json().catch(() => ({}));
        if (payload.error?.code === "template_not_applied") {
          const reason =
            TEMPLATE_FALLBACKS[payload.error.diagnostics?.fallback_reason] ||
            "양식의 칸 이름과 빈 입력칸을 확인해 주세요.";
          throw new Error(
            `올린 양식에 맞춰 만들지 못했습니다. ${reason} 표준 양식으로 받으려면 '양식 빼기'를 누르고 다시 만들어 주세요.`,
          );
        }
        const code = payload.error?.code ? ` (${payload.error.code})` : "";
        throw new Error(`${payload.error?.message || "직무기술서를 만들지 못했습니다."}${code}`);
      }
      const blob = await response.blob();
      const filename = filenameFromHeader(response.headers.get("Content-Disposition"));
      lastDownload = { blob, filename };
      download(blob, filename);
      setProgress(4);
      setStatus("NCS 직무기술서 생성이 완료되었습니다.");
      document.querySelector("[data-result-filename]").textContent = filename;
      document.querySelector("[data-result-units]").textContent = response.headers.get("X-NCS-JD-Selected-Units") || "0";
      document.querySelector("[data-result-subcategories]").textContent = response.headers.get("X-NCS-JD-Selected-Subcategories") || "0";
      // Report what actually ran, not what was requested: scope selection falls
      // back silently and form mapping only runs when a form was uploaded.
      const scopeMode = response.headers.get("X-NCS-JD-Scope-Selection") || "deterministic";
      const mapping = response.headers.get("X-NCS-JD-Template-Mapping") || "off";
      const engineNames = { claude: "Claude Code", codex: "Codex" };
      const used = [];
      if (engineNames[scopeMode]) used.push(`${engineNames[scopeMode]} 능력단위 선정`);
      if (engineNames[mapping]) used.push(`${engineNames[mapping]} 양식 필드 대응`);
      document.querySelector("[data-result-provider]").textContent =
        used.length ? used.join(" · ") : "외부 AI 미사용";
      const templateUsed = response.headers.get("X-HWPX-Template-Used") === "true";
      document.querySelector("[data-result-template]").textContent = templateUsed
        ? "올린 양식에 맞춰 만들었습니다"
        : "표준 양식으로 생성됨";
      result.hidden = false;
    } catch (error) {
      progress.hidden = true;
      setError(errorText(error, "직무기술서를 만들지 못했습니다."));
    } finally {
      timers.forEach(clearTimeout);
      reading = false;
      submitButton.disabled = false;
    }
  });

  document.querySelector("[data-download-again]")?.addEventListener("click", () => {
    if (lastDownload) download(lastDownload.blob, lastDownload.filename);
  });

})();
