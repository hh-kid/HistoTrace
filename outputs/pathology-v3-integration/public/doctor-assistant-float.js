"use strict";

const syncDoctorAssistant = (() => {
  const endpoint = "/doctor/assistant";
  const sparkles = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10 2.5 12 8l5.5 2-5.5 2-2 5.5L8 12l-5.5-2L8 8l2-5.5ZM18.5 13.5l1.1 3.4 3.4 1.1-3.4 1.1-1.1 3.4-1.1-3.4-3.4-1.1 3.4-1.1 1.1-3.4Z"/></svg>';
  let widget;

  function mount() {
    const root = document.createElement("div");
    root.className = "doctor-chat";
    root.innerHTML = `
      <button class="doctor-chat-launch" type="button" aria-expanded="false" aria-controls="doctor-chat-panel">
        ${sparkles}<span>AI 助手</span>
      </button>
      <section id="doctor-chat-panel" class="doctor-chat-panel" role="dialog" aria-labelledby="doctor-chat-title" hidden>
        <header class="doctor-chat-header">
          <span class="doctor-chat-mark">${sparkles}</span>
          <div class="doctor-chat-heading"><h2 id="doctor-chat-title">医生 AI 助手</h2><p data-chat-model>正在获取模型信息…</p></div>
          <button class="doctor-chat-new" type="button" disabled>新对话</button>
          <button class="doctor-chat-minimize" type="button" aria-label="收起助手" title="收起助手">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><path d="M6 12h12"/></svg>
          </button>
        </header>
        <div class="doctor-chat-scroll">
          <div class="doctor-chat-welcome">
            <h3>有什么想了解的？</h3>
            <div class="doctor-chat-suggestions" aria-label="常用问题">
              <button type="button">解释石蜡包埋和冷冻切片的区别</button>
              <button type="button">列一份跨院病理复核的送检材料清单</button>
              <button type="button">帮我起草一段请补交材料的说明</button>
            </div>
          </div>
          <div class="doctor-chat-messages" role="log" aria-label="对话记录"></div>
          <p class="doctor-chat-pending" role="status" hidden><span></span>正在生成回答…</p>
        </div>
        <form class="doctor-chat-form">
          <p class="doctor-chat-error" role="alert" hidden></p>
          <input class="doctor-chat-file" type="file" accept="image/jpeg,image/png,application/pdf,.jpg,.jpeg,.png,.pdf" hidden>
          <div class="doctor-chat-attachment" hidden>
            <img alt="">
            <div><strong data-chat-filename></strong><small>视觉观察 → 专家分析与安全复核</small></div>
            <label class="doctor-chat-page" hidden>页码<input type="number" min="1" max="10000" value="1" step="1"></label>
            <button type="button" class="doctor-chat-remove" aria-label="移除附件" title="移除附件">×</button>
          </div>
          <div class="doctor-chat-composer">
            <button type="button" class="doctor-chat-upload" aria-label="添加图片或 PDF" title="添加图片或 PDF">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3.5" y="4" width="17" height="16" rx="2"/><circle cx="9" cy="9" r="1.5"/><path d="m4 16 4-4 3 3 4-5 5 6"/></svg>
            </button>
            <textarea aria-label="输入问题" placeholder="输入问题或继续追问…" maxlength="1500" rows="2" required></textarea>
            <button class="doctor-chat-send" type="submit" aria-label="发送问题" title="发送问题" disabled>
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 19V5m-6 6 6-6 6 6"/></svg>
            </button>
          </div>
          <p class="doctor-chat-hint">文字问题交由领域与安全 Agent 协同回答；附件先由本机视觉模型读取，再进入专家复核流程。</p>
        </form>
      </section>`;
    const launch = root.querySelector(".doctor-chat-launch");
    const panel = root.querySelector(".doctor-chat-panel");
    const form = root.querySelector(".doctor-chat-form");
    const input = form.querySelector("textarea");
    const send = form.querySelector(".doctor-chat-send");
    const status = form.querySelector(".doctor-chat-error");
    const thread = root.querySelector(".doctor-chat-messages");
    const scroll = root.querySelector(".doctor-chat-scroll");
    const welcome = root.querySelector(".doctor-chat-welcome");
    const pending = root.querySelector(".doctor-chat-pending");
    const model = root.querySelector("[data-chat-model]");
    const newChat = root.querySelector(".doctor-chat-new");
    const upload = root.querySelector(".doctor-chat-upload");
    const file = root.querySelector(".doctor-chat-file");
    const attachment = root.querySelector(".doctor-chat-attachment");
    const preview = attachment.querySelector("img");
    const pageControl = attachment.querySelector(".doctor-chat-page");
    const pageNumber = pageControl.querySelector("input");
    const remove = attachment.querySelector(".doctor-chat-remove");
    const hint = root.querySelector(".doctor-chat-hint");
    const history = [];
    const imageHistory = [];
    let selectedImage;
    let isPdf = false;
    let imageUrl;
    let busy = false;
    let modelKnown = false;

    function updateControls() {
      send.disabled = busy || !input.value.trim();
      input.readOnly = busy;
      newChat.disabled = busy || (!thread.childElementCount && !selectedImage);
      upload.disabled = busy;
      remove.disabled = busy;
      pageNumber.disabled = busy || !isPdf;
      pending.hidden = !busy;
    }

    function setImage(image) {
      if (imageUrl) URL.revokeObjectURL(imageUrl);
      selectedImage = image;
      isPdf = Boolean(image && /\.pdf$/i.test(image.name));
      imageUrl = image && !isPdf ? URL.createObjectURL(image) : undefined;
      preview.hidden = !imageUrl;
      pageControl.hidden = !isPdf;
      pageNumber.value = "1";
      if (imageUrl) preview.src = imageUrl;
      else preview.removeAttribute("src");
      if (image) {
        attachment.querySelector("[data-chat-filename]").textContent = image.name;
      }
      imageHistory.length = 0;
      attachment.hidden = !image;
      input.placeholder = image ? "问图片或选定 PDF 页的内容…" : "输入问题或继续追问…";
      hint.textContent = image ? "图片由本机视觉模型读取，再进入专家解读与安全复核。移除附件可返回文字问答。"
        : "由病理领域 Agent 与安全审计 Agent 协同回答。请勿输入患者姓名、证件号等可识别信息。";
      status.hidden = true;
      updateControls();
    }

    function scrollToBottom() {
      scroll.scrollTop = scroll.scrollHeight;
    }

    function setOpen(open) {
      panel.hidden = !open;
      launch.hidden = open;
      launch.setAttribute("aria-expanded", String(open));
      if (open) {
        scrollToBottom();
        input.focus({ preventScroll: true });
        if (!modelKnown) {
          model.textContent = "正在获取模型信息…";
          void adminRequest(endpoint).then(info => {
            modelKnown = true;
            model.textContent = info.model;
          }).catch(() => {
            if (!modelKnown) model.textContent = "暂未获取模型信息";
          });
        }
      } else {
        launch.focus({ preventScroll: true });
      }
    }

    function addMessage(speaker, text) {
      const item = document.createElement("div");
      item.className = "doctor-chat-message";
      item.dataset.speaker = speaker;
      const label = document.createElement("span");
      label.textContent = speaker === "assistant" ? "AI 助手" : "你";
      const message = document.createElement("p");
      if (speaker === "assistant") {
        const parts = text.trim().split(/(\*\*[^*\n]+\*\*)/u);
        for (let index = 0; index < parts.length; index++) {
          if (index % 2 === 0) {
            message.append(parts[index]);
          } else {
            const strong = document.createElement("strong");
            strong.textContent = parts[index].slice(2, -2);
            message.append(strong);
          }
        }
      } else {
        message.textContent = text;
      }
      item.append(label, message);
      thread.append(item);
      return item;
    }

    function addRunDetails(item, result) {
      const details = document.createElement("details");
      details.className = "doctor-chat-run-details";
      const summary = document.createElement("summary");
      summary.textContent = "查看 Agent 协同、MCP 审计与资料来源";
      const content = document.createElement("div");
      content.className = "doctor-chat-run-content";
      const audit = result.mcp_audit;
      if (audit && typeof audit.status === "string") {
        const auditCard = document.createElement("div");
        auditCard.className = "doctor-chat-audit";
        auditCard.dataset.status = audit.status;
        const state = audit.status === "no_rule_findings" ? "MCP 规则审计未发现风险项"
          : audit.status === "review_required" ? "MCP 标记了需人工确认项" : "MCP 审计状态未知";
        const label = document.createElement("strong");
        label.textContent = state;
        auditCard.append(label);
        if (Array.isArray(audit.findings) && audit.findings.length) {
          const findingList = document.createElement("ul");
          for (const finding of audit.findings) {
            if (!finding || typeof finding !== "object") continue;
            const row = document.createElement("li");
            row.textContent = [finding.severity, finding.code, finding.detail].filter(Boolean).join(" · ");
            findingList.append(row);
          }
          if (findingList.childElementCount) auditCard.append(findingList);
        }
        content.append(auditCard);
      }
      const traces = document.createElement("ol");
      traces.className = "doctor-chat-trace";
      for (const [index, agent] of (result.agents || []).entries()) {
        const row = document.createElement("li");
        row.className = "doctor-chat-trace-stage";
        row.dataset.status = agent.status || "completed";
        const number = document.createElement("span");
        number.className = "doctor-chat-trace-number";
        number.textContent = String(index + 1).padStart(2, "0");
        const body = document.createElement("div");
        body.className = "doctor-chat-trace-body";
        const heading = document.createElement("div");
        heading.className = "doctor-chat-trace-heading";
        const role = document.createElement("strong");
        role.textContent = agent.role || agent.name || "协同 Agent";
        const status = document.createElement("span");
        status.textContent = agent.status === "completed" ? "完成" : agent.status || "已记录";
        heading.append(role, status);
        const meta = document.createElement("small");
        const elapsed = Number.isInteger(agent.elapsed_ms) ? ` · ${agent.elapsed_ms} ms` : "";
        meta.textContent = `${agent.model || "模型未提供"}${elapsed}`;
        body.append(heading, meta);
        if (agent.tools_called?.length) {
          const tools = document.createElement("div");
          tools.className = "doctor-chat-trace-tools";
          for (const tool of agent.tools_called) {
            const badge = document.createElement("span");
            badge.textContent = `MCP · ${tool}`;
            tools.append(badge);
          }
          body.append(tools);
        }
        row.append(number, body);
        traces.append(row);
      }
      if (traces.childElementCount) content.append(traces);
      if (result.workflow?.length) {
        const workflow = document.createElement("p");
        workflow.className = "doctor-chat-workflow";
        workflow.textContent = `流程概要 · ${result.workflow.join(" → ")}`;
        content.append(workflow);
      }
      if (result.source?.filename) {
        const source = document.createElement("p");
        source.textContent = result.source.type === "pdf_page"
          ? `来源：${result.source.filename} · 第 ${result.source.page} 页`
          : `来源：上传图片 · ${result.source.filename}`;
        content.append(source);
      }
      if (result.run_id) {
        const run = document.createElement("p");
        run.textContent = `调用编号：${result.run_id}`;
        content.append(run);
      }
      details.append(summary, content);
      item.append(details);
    }

    launch.addEventListener("click", () => setOpen(true));
    root.querySelector(".doctor-chat-minimize").addEventListener("click", () => setOpen(false));
    upload.addEventListener("click", () => file.click());
    file.addEventListener("change", () => {
      const picked = file.files[0];
      file.value = "";
      if (!picked || busy) return;
      if (!/\.(jpe?g|png|pdf)$/i.test(picked.name) || picked.size > 8 * 1024 * 1024 || !picked.size) {
        status.textContent = "请选择有效的 JPG、PNG 或 PDF，最大 8 MiB。";
        status.hidden = false;
        return;
      }
      setImage(picked);
      input.focus({ preventScroll: true });
    });
    remove.addEventListener("click", () => {
      setImage();
      input.focus({ preventScroll: true });
    });
    pageNumber.addEventListener("input", () => { imageHistory.length = 0; });
    panel.addEventListener("keydown", event => {
      if (event.key === "Escape") setOpen(false);
    });
    root.querySelector(".doctor-chat-suggestions").addEventListener("click", event => {
      const suggestion = event.target.closest("button");
      if (!suggestion || busy) return;
      input.value = suggestion.textContent;
      updateControls();
      input.focus();
    });
    newChat.addEventListener("click", () => {
      history.length = 0;
      thread.replaceChildren();
      welcome.hidden = false;
      status.hidden = true;
      input.value = "";
      setImage();
      input.focus();
    });
    input.addEventListener("input", updateControls);
    input.addEventListener("keydown", event => {
      if (event.key !== "Enter" || event.shiftKey || event.isComposing || event.keyCode === 229) return;
      event.preventDefault();
      if (!send.disabled) form.requestSubmit();
    });
    form.addEventListener("submit", async event => {
      event.preventDefault();
      const question = input.value.trim();
      if (!question || busy) return;
      busy = true;
      status.hidden = true;
      welcome.hidden = true;
      input.value = "";
      const userMessage = addMessage("user", question);
      const contextHistory = selectedImage ? imageHistory : history;
      const context = { question, history: contextHistory };
      let requestBody = context;
      if (selectedImage) {
        const source = document.createElement("span");
        const page = isPdf ? pageNumber.value || "1" : "1";
        source.textContent = isPdf ? `${selectedImage.name} · 第 ${page} 页` : "图片 · " + selectedImage.name;
        userMessage.prepend(source);
        requestBody = new FormData();
        requestBody.append("image", selectedImage);
        requestBody.append("context", JSON.stringify(context));
        requestBody.append("page", page);
      }
      updateControls();
      scrollToBottom();
      try {
        const result = await adminRequest(selectedImage ? endpoint + "/vision" : endpoint, {
          method: "POST", body: requestBody
        });
        if (!root.isConnected) return;
        contextHistory.push({ question, answer: Array.from(result.answer).slice(0, 4500).join("") });
        if (contextHistory.length > 2) contextHistory.shift();
        modelKnown = true;
        model.textContent = result.model;
        const answer = addMessage("assistant", result.answer);
        answer.firstElementChild.textContent = result.model;
        addRunDetails(answer, result);
      } catch (error) {
        if (!root.isConnected) return;
        userMessage.remove();
        welcome.hidden = Boolean(thread.childElementCount);
        input.value = question;
        status.textContent = adminErrorText(error, "暂时无法连接问答服务，请重试。");
        status.hidden = false;
      } finally {
        if (root.isConnected) {
          busy = false;
          updateControls();
          scrollToBottom();
          if (!panel.hidden && document.activeElement === document.body) input.focus({ preventScroll: true });
        }
      }
    });
    document.body.append(root);
    return { root, dispose: () => { if (imageUrl) URL.revokeObjectURL(imageUrl); } };
  }

  return enabled => {
    if (enabled && !widget) widget = mount();
    if (!enabled && widget) {
      widget.dispose();
      widget.root.remove();
      widget = undefined;
    }
  };
})();
