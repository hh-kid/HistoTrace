"use strict";

let doctorApplicant = null;
let doctorApplication = null;
let doctorApplicationError = "";

function doctorApplicationScreen() {
  if (!doctorApplicant) return workbenchLoginForm();
  const status = doctorApplication?.status;
  const statusLabels = { pending: "待审核", approved: "已通过", rejected: "已驳回" };
  let content = '<p role="status">正在读取申请记录…</p>';
  if (doctorApplicationError) {
    content = '<p role="alert">' + escape(doctorApplicationError) + '</p>';
  } else if (doctorApplication) {
    content = '<div class="qualification-status"><strong>' + (statusLabels[status] ?? "暂无申请") + '</strong>'
      + (status ? '<p>' + escape(doctorApplication.hospital) + ' · ' + escape(doctorApplication.department) + '</p>' : '')
      + (doctorApplication.review_note ? '<p>审核意见　' + escape(doctorApplication.review_note) + '</p>' : '')
      + (status === "pending" ? '<p>审核通过后，重新登录即可进入医生工作台。</p>' : '')
      + '</div>';
    if (!status || status === "rejected") {
      content += `<form data-form="doctor-qualification">
        <label>姓名<input name="full_name" required maxlength="80" autocomplete="name"></label>
        <label>所属医院<input name="hospital" required maxlength="160"></label>
        <label>科室<input name="department" required maxlength="80"></label>
        <label>执业证书编号<input name="license_number" required maxlength="80"></label>
        <p class="admin-filter-error" role="alert" hidden></p>
        <button class="btn primary block" type="submit">提交资格申请</button>
      </form>`;
    }
  }
  return `<h2>医生资格申请</h2><p>当前账号　${escape(doctorApplicant.email)}</p>${content}
    <div class="signin-actions">${button("刷新进度", "refresh-doctor-application", "text")}
      ${button("退出并切换账号", "sign-out", "text")}</div>`;
}

async function loadDoctorApplication(account) {
  const current = { ...account };
  doctorApplicant = current;
  doctorApplication = null;
  doctorApplicationError = "";
  render();
  try {
    const [application] = await adminRequest("/doctor-applications/me", {}, { limit: 1 });
    if (doctorApplicant === current) doctorApplication = application ?? {};
  } catch (error) {
    if (doctorApplicant === current) doctorApplicationError = adminErrorText(error, "无法读取申请记录。");
  }
  if (doctorApplicant === current) render();
}

async function submitDoctorApplication(form) {
  const submit = form.querySelector('button[type="submit"]');
  if (submit.disabled || !doctorApplicant) return;
  const applicant = doctorApplicant;
  const feedback = form.querySelector("[role=alert]");
  const data = Object.fromEntries([...new FormData(form)].map(([key, value]) => [key, value.trim()]));
  if (Object.values(data).some(value => !value)) {
    feedback.textContent = "请填写完整的执业信息。";
    feedback.hidden = false;
    return;
  }
  submit.disabled = true;
  feedback.hidden = true;
  try {
    const application = await adminRequest("/doctor-applications", { method: "POST", body: data });
    if (doctorApplicant !== applicant) return;
    doctorApplication = application;
    render();
    showNotice("申请已提交，等待管理员审核。");
  } catch (error) {
    if (doctorApplicant !== applicant || !form.isConnected) return;
    if (error.status === 409) {
      await loadDoctorApplication(applicant);
    } else {
      feedback.textContent = adminErrorText(error, "提交失败，请稍后重试。");
      feedback.hidden = false;
    }
  } finally {
    submit.disabled = false;
  }
}
