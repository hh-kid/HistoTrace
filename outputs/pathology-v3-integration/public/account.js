"use strict";

const accountViews = ["register", "verify", "register-doctor", "verify-doctor", "doctor", "reset", "reset-confirm"];
const accountFlowKey = "pathology-account-flow";

function accountView() {
  if (!document.getElementById("app").hasAttribute("data-account-entry")) return "login";
  const view = new URLSearchParams(window.location.search).get("view");
  return accountViews.includes(view) ? view : "register";
}

function accountHref(view) {
  return view === "login" ? "index.html" : "account.html?view=" + view;
}

function goToAccountView(view, message, email) {
  try {
    sessionStorage.setItem(accountFlowKey, JSON.stringify({ view, message, email }));
  } catch {
    // The next page still works with a manually entered email.
  }
  window.location.assign(accountHref(view));
}

function readAccountFlow(view) {
  try {
    const flow = JSON.parse(sessionStorage.getItem(accountFlowKey));
    sessionStorage.removeItem(accountFlowKey);
    return flow?.view === view ? flow : null;
  } catch {
    return null;
  }
}

function accountLink(view, label) {
  return '<a class="btn text" href="' + accountHref(view) + '">' + label + '</a>';
}

const doctorAccountView = () => ["doctor", "register-doctor", "verify-doctor"].includes(state.auth);

function liveAccountForm() {
  if (state.auth === "doctor") return doctorApplicationScreen();
  const email = '<label>邮箱<input name="email" type="email" autocomplete="username" required value="' + escape(state.accountEmail) + '"></label>';
  const password = '<label>新密码<input name="password" type="password" autocomplete="new-password" aria-describedby="password-hint" required></label>'
    + '<p id="password-hint" class="help">使用 15–128 个字符。</p>';
  const back = doctorAccountView() ? accountLink("doctor", "返回医生申请") : accountLink("login", "返回登录");
  const screens = {
    register: ["注册患者账号", "注册后验证邮箱，再使用邮箱和密码登录。",
      email + password, "注册", back + accountLink("verify", "已有账号，验证邮箱")],
    "register-doctor": ["创建医生申请账号", "验证工作邮箱后，登录填写执业信息并提交审核。",
      email + password, "创建账号", back + accountLink("verify-doctor", "验证已有邮箱")],
    verify: ["验证邮箱", "发送验证码，再输入邮件中的 6 位数字。",
      email + '<label>验证码<input name="code" autocomplete="one-time-code" inputmode="numeric" pattern="[0-9]{6}" maxlength="6" required></label>',
      "验证邮箱", back],
    reset: ["找回密码", "向已验证的邮箱申请一次性重置凭证。", email, "发送重置邮件",
      back + accountLink("reset-confirm", "已有重置凭证")],
    "reset-confirm": ["重置密码", "复制邮件中的一次性凭证，再设置新密码。",
      email + '<label>一次性凭证<input name="token" autocomplete="off" spellcheck="false" minlength="43" maxlength="43" required></label>' + password,
      "保存新密码", back + accountLink("reset", "重新申请凭证")],
  };
  screens["verify-doctor"] = screens.verify;
  const [title, description, fields, submit, links] = screens[state.auth];
  const sendCode = ["verify", "verify-doctor"].includes(state.auth)
    ? '<button class="btn block" type="submit" value="send" formnovalidate>发送验证码</button>' : "";
  return '<h2>' + title + '</h2><p>' + description + '</p><form data-form="live-account">' + fields
    + '<p class="admin-filter-error" role="alert" hidden></p><button class="btn primary block" type="submit">'
    + submit + '</button>' + sendCode + '</form><div class="signin-actions">' + links + '</div>';
}

async function submitLiveAccount(form, submitter) {
  const emailInput = form.elements.email;
  if (!emailInput.reportValidity() || form.getAttribute("aria-busy") === "true") return;
  const email = emailInput.value.trim();
  const screen = state.auth;
  const doctor = doctorAccountView();
  const feedback = form.querySelector("[role=alert]");
  const controls = [...form.querySelectorAll("button")];
  form.setAttribute("aria-busy", "true");
  controls.forEach(control => { control.disabled = true; });
  feedback.hidden = true;
  const post = (path, body = { email }) => adminFetch("/auth" + path, { method: "POST", body });
  try {
    if (screen === "register" || screen === "register-doctor") {
      const account = await post("/register", { email, password: form.elements.password.value });
      goToAccountView(doctor ? "verify-doctor" : "verify", "注册成功，请发送验证码并验证邮箱。", account.email);
    } else if (["verify", "verify-doctor"].includes(screen) && submitter?.value === "send") {
      await post("/email-verification/send-code");
      showNotice("验证码发送请求已受理，请查收邮件。");
    } else if (["verify", "verify-doctor"].includes(screen)) {
      await post("/email-verification/verify", { email, code: form.elements.code.value });
      goToAccountView(doctor ? "doctor" : "login", "邮箱已验证，请登录。", email);
    } else if (screen === "reset") {
      const result = await post("/password-reset/request");
      goToAccountView("reset-confirm", result.message, email);
    } else if (screen === "reset-confirm") {
      await post("/password-reset/confirm", {
        email, token: form.elements.token.value.trim(), new_password: form.elements.password.value
      });
      goToAccountView("login", "密码已更新，请使用新密码登录。", email);
    }
  } catch (error) {
    const passwordLengthError = Array.isArray(error.detail) && error.detail.some(item =>
      ["password", "new_password"].includes(item.loc?.at(-1)) && ["too_short", "too_long"].includes(item.type)
    );
    feedback.textContent = passwordLengthError
      ? "新密码须为 15–128 个字符。"
      : adminErrorText(error, "操作失败，请稍后重试。");
    feedback.hidden = false;
  } finally {
    form.removeAttribute("aria-busy");
    controls.forEach(control => { control.disabled = false; });
  }
}
