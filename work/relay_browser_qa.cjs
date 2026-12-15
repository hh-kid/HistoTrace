const assert = require('node:assert/strict');
const path = require('node:path');
const { chromium } = require('playwright');
const origin = 'http://127.0.0.1:8106';
const fixture = path.resolve('outputs/跨院交接链路合成示例');
const output = path.resolve('work');
const checkNexent = process.env.RELAY_QA_CHECK_NEXENT === '1';
const checkVision = process.env.RELAY_QA_CHECK_VISION === '1';
const evolutionFile = process.env.RELAY_QA_EVOLUTION_FILE;
const note = '已核对原报告和补交的跨院交接清单。';
const visionCaseFilter = new Set((process.env.RELAY_QA_VISION_CASES || 'public-slide,public-report-page').split(',').filter(Boolean));
const files = {
  report: '病理报告.pdf', requisition: '送检单.pdf', label: '切片标签.png', handover: '交接清单.xlsx',
};
const button = (root, name) => root.getByRole('button', { name, exact: typeof name === 'string' });
const responseFor = (page, ending) => page.waitForResponse(r =>
  r.request().method() === 'POST' && new URL(r.url()).pathname.endsWith(ending),
  {timeout: ending.endsWith('/vision') ? 480000 : 195000});
const checked = async (response) => {
  assert(response.ok(), 'HTTP ' + response.status() + ' ' + new URL(response.url()).pathname + ' ' + await response.text());
  return response.json();
};

(async () => {
  const browser = await chromium.launch({executablePath: process.env.RELAY_BROWSER_PATH || undefined, headless: true});
  let current;
  try {
    const pageErrors = [];
    async function login(role, title) {
      const page = await browser.newPage({viewport: {width: 1440, height: 960}, acceptDownloads: true});
      page.setDefaultTimeout(12000);
      page.on('dialog', d => d.accept());
      page.on('pageerror', e => pageErrors.push(e.message));
      page.on('response', r => {
        if (r.request().method() === 'POST' && r.url().includes('/api/v1/'))
          console.log(r.status(), new URL(r.url()).pathname);
      });
      current = page;
      await page.goto(origin);
      await page.locator('input[name=email]').fill(role + '-workflow-' + process.env.RELAY_QA_RUN_ID + '@example.com');
      await page.locator('input[name=password]').fill(process.env.RELAY_QA_PASSWORD);
      await page.locator('[data-form=workbench-login] button[type=submit]').click();
      await title(page).waitFor();
      return page;
    }
    const patient = await login('patient', page => page.locator('#summary'));
    const doctor = await login('doctor', page => page.getByRole('heading', {name: '医生工作台', exact: true}));
    if (checkVision) {
      const attachmentDir = path.resolve('outputs/gdc-pathology-public/TCGA-BRCA/TCGA-A8-A075');
      const visionCases = [
        {name: 'public-slide', file: path.join(attachmentDir, 'slide-preview.png'), question: '描述图片中可见的组织区域和颜色，不要作疾病诊断。', source: 'image'},
        {name: 'public-report-page', file: path.join(attachmentDir, 'report.pdf'), question: '只识别本页资料类型和清晰可读的非诊断字段，最多列五项。不要解释诊断。', source: 'pdf_page'},
      ].filter(item => visionCaseFilter.has(item.name));
      assert(visionCases.length > 0, 'no multimodal QA cases selected');
      const launchAssistant = doctor.locator('.doctor-chat-launch');
      for (const item of visionCases) {
        if (await doctor.locator('#doctor-chat-panel').isHidden()) await launchAssistant.click();
        const panel = doctor.locator('#doctor-chat-panel');
        await panel.locator('.doctor-chat-file').setInputFiles(item.file);
        await panel.locator('textarea[aria-label="输入问题"]').fill(item.question);
        if (item.source === 'pdf_page') await panel.locator('.doctor-chat-page input').fill('1');
        const response = responseFor(doctor, '/doctor/assistant/vision');
        await panel.locator('.doctor-chat-send').click();
        const result = await checked(await response);
        const names = result.agents.map(agent => agent.name);
        assert.equal(result.source.type, item.source);
        assert.deepEqual(names.filter(name => [
          'pathology_vision_observer', 'pathology_visual_evidence_review', 'pathology_domain_context',
          'audit_multimodal_answer_tool', 'pathology_safety_auditor', 'pathology_doctor_assistant',
          'pathology_public_evidence',
        ].includes(name)), [
          'pathology_vision_observer', 'pathology_visual_evidence_review', 'pathology_domain_context',
          'audit_multimodal_answer_tool', 'pathology_safety_auditor', 'pathology_doctor_assistant',
          'pathology_public_evidence',
        ]);
        assert(result.agents.some(agent => agent.conversation_id), 'Nexent conversation id missing');
        assert(!/<(?:thinking|analysis|code)>/i.test(result.answer), 'internal Agent markup leaked into answer');
        assert(['no_rule_findings', 'review_required'].includes(result.mcp_audit?.status));
        assert(!(result.mcp_audit?.findings || []).some(finding =>
          finding.severity === 'high' && ['potential_treatment_instruction', 'potential_diagnostic_assertion'].includes(finding.code)));
        require('node:fs').appendFileSync(path.join(output, 'nexent-multimodal-qa.log'), JSON.stringify({
          case: item.name, source: result.source, model: result.model,
          agents: result.agents.map(agent => ({name: agent.name, model: agent.model,
            conversation_id: agent.conversation_id, tools_called: agent.tools_called})),
          mcp_audit_status: result.mcp_audit?.status, mcp_findings: result.mcp_audit?.findings || [],
        }) + '\n', 'utf8');
        const assistantMessage = panel.locator('.doctor-chat-message[data-speaker="assistant"]').last();
        await assistantMessage.waitFor();
        await assistantMessage.getByText(result.model, {exact: true}).waitFor();
        await assistantMessage.locator('.doctor-chat-run-details summary').click();
        await assistantMessage.locator('.doctor-chat-run-details').getByText(
          item.source === 'pdf_page' ? `${path.basename(item.file)} · 第 1 页` : `上传图片 · ${path.basename(item.file)}`,
          {exact: false},
        ).waitFor();
        await doctor.screenshot({path: path.join(output, `nexent-${item.name}-five-agent.png`)});
        console.log(`PASS five-stage vision workflow ${item.name}`, names.join(' -> '));
        if (item !== visionCases.at(-1)) await panel.locator('.doctor-chat-new').click();
      }
      await doctor.locator('#doctor-chat-panel .doctor-chat-minimize').click();
    }
    if (checkNexent && process.env.RELAY_QA_SKIP_CHAT !== '1') {
      await button(doctor, 'AI 助手').click();
      await doctor.getByLabel('输入问题').fill('用一句话说明病理蜡块与切片之间的关系。');
      const answerResponse = responseFor(doctor, '/doctor/assistant');
      await button(doctor, '发送问题').click();
      const answer = await checked(await answerResponse);
      assert.match(answer.model, /openPangu 2\.1 Pro/);
      await doctor.getByRole('log').getByText(answer.answer, {exact: true}).waitFor();
      await doctor.screenshot({path: path.join(output, 'nexent-doctor-assistant.png')});
      await button(doctor, '收起助手').click();
      console.log('PASS live doctor assistant', answer.model);
    }
    current = patient;
    console.log('PASS authenticated patient and doctor sessions');
    await patient.locator('#new-case').click();
    await patient.locator('[name=review_reason]').fill('联调验证跨院复核和补件');
    await patient.locator('[name=original_hospital]').fill('合成测试甲院');
    await patient.locator('[name=visit_date]').fill('2026-12-01');
    await patient.locator('#case-form [type=submit]').click();
    await patient.locator('#upload-controls').waitFor();
    await patient.locator('#file-input').setInputFiles([files.report, files.requisition, files.label].map(file => path.join(fixture, file)));
    await patient.locator('#next').click();
    await patient.locator('#review-heading').waitFor();
    for (const [i, type] of ['pathology_report', 'other', 'slide_image'].entries()) {
      await patient.locator('[data-field=type]').nth(i).selectOption(type);
    }
    await patient.locator('[data-field=hospital]').nth(2).fill('合成测试乙院');
    await patient.locator('#next').click();
    await patient.locator('#done-heading').waitFor();
    await patient.locator('#return-archive').click();
    await patient.locator('[data-tab=analysis]').click();
    await button(patient, '选择资料').click();
    const documents = await patient.evaluate("allPages(casePath() + '/documents').then(async docs => Object.fromEntries(await Promise.all(docs.map(async doc => { const versions = await allPages(casePath() + '/documents/' + doc.id + '/versions'); return [versions[0].filename, doc.id]; }))))");
    async function selectSources(page, extract = false) {
      for (const [name, index] of [['report', 0], ['requisition', 1], ['label', 3]]) {
        const card = page.locator('.analysis-panel .analysis-source').nth(index);
        await card.locator('select').first().selectOption(documents[files[name]]);
        await card.locator('select').nth(1).locator('option[value="1"]').waitFor({state: 'attached'});
        if (!extract) continue;
        const response = responseFor(page, '/extraction');
        await button(card, '提取字段').click();
        const result = await checked(await response);
        assert.equal(result.analysis.status, 'completed');
        if (name === 'label') {
          assert(result.analysis.pages.some(item => item.parser === 'ocr'), 'label OCR parser did not complete');
          assert.equal(result.analysis.llm_status, 'not_run', 'label ids must stay in the local-only extraction path');
          for (const [field, expected] of Object.entries({institution:'合成测试乙院', pathology_id:'SYN-B-2026-009', slide_id:'SYN-SL-001'})) {
            const value = result.analysis.fields[field].candidates.find(candidate => candidate.value === expected);
            assert(value?.confidence > .55 && value.bbox?.length === 4 && value.block_ids.length === 2, field);
          }
          await page.locator('.analysis-evidence').filter({hasText:'SYN-SL-001'}).getByRole('button', {name:'查看依据'}).click();
          await page.locator('#preview-content .analysis-image-mark').waitFor();
          await page.locator('#close-preview').click();
        }
        console.log('PASS extraction', name, JSON.stringify({
          parser: result.analysis.pages.map(item => item.parser),
          extraction: result.analysis.status,
          llm: result.analysis.llm_status,
        }));
      }
    }
    await selectSources(patient, true);
    await patient.locator('[data-tab=grants]').click();
    await patient.getByRole('searchbox').fill('联调医院');
    await button(patient, '搜索医生').click();
    await button(patient, /选择医生 联调医生/).click();
    await patient.locator('.doctor-results .status-pill').filter({hasText:'已授权'}).waitFor();
    await patient.locator('#send-review').click();
    await patient.locator('#case-badge [data-status=submitted]').waitFor();

    current = doctor;
    await doctor.reload();
    await button(doctor, '打开病例').click();
    await button(doctor, '开始复核').click();
    await button(doctor, '填写意见并完成').waitFor();
    await button(doctor, '选择资料').click();
    await selectSources(doctor);
    const beforeResponse = responseFor(doctor, '/document-verifications');
    await button(doctor, '核验所选资料').click();
    const before = await checked(await beforeResponse);
    assert.equal(before.case_graph.cross_hospital_paths.length, 0);
    await button(doctor, '发起跨院补件').click();
    await doctor.locator('.doctor-task-list').getByText(/交接/).first().waitFor();
    console.log('PASS graph identifies missing handover and doctor issues supplement request');
    current = patient;
    await patient.reload();
    await patient.locator('#pending-list .record button').click();
    await patient.locator('#upload-context').waitFor();
    await patient.locator('#file-input').setInputFiles(evolutionFile || path.join(fixture, files.handover));
    await patient.locator('#next').click();
    await patient.locator('[data-field=hospital]').fill('合成测试甲院');
    await patient.locator('[data-field=type]').selectOption('other');
    const extraExtraction = responseFor(patient, '/extraction');
    await patient.locator('#next').click();
    const extracted = await checked(await extraExtraction);
    assert.equal(extracted.analysis.status, 'completed');
    await patient.locator('#done-heading').waitFor();

    current = doctor;
    if (evolutionFile) {
      await doctor.reload();
      await button(doctor, '打开病例').click();
      await button(doctor, '选择资料').click();
      await selectSources(doctor);
      await doctor.getByLabel('交接清单资料').selectOption(extracted.document_id);
      await doctor.getByLabel('交接清单版本').locator('option[value="1"]').waitFor({state: 'attached'});
      const run = async (useAgent) => {
        const response = responseFor(doctor, useAgent ? '/document-verifications/agent' : '/document-verifications');
        await button(doctor, useAgent ? '用 Nexent 核验' : '核验所选资料').click();
        return checked(await response);
      };
      const initial = await run(checkNexent);
      console.log('Initial evolution trace', JSON.stringify(initial.nexent));
      assert.equal(initial.case_graph.review_action, 'verify_missing_evidence');
      assert.equal(initial.case_graph.cross_hospital_paths.length, 0);
      if (checkNexent) {
        assert.equal(initial.nexent.graph_action, 'verify_missing_evidence');
        assert.equal(initial.nexent.standards_status, 'checked');
        await doctor.getByText('规范依据 · ' + initial.nexent.standards[0].title, {exact: true}).waitFor();
      }
      const proposal = initial.case_graph.mapping_candidates.find(c => c.status === 'proposed');
      assert.equal(proposal.header, '受理病理编号(院内)');
      assert.equal(proposal.suggested_field, 'receiving_accession');
      assert.equal(proposal.standard.element, 'Specimen.accessionIdentifier');
      const previewResponse = responseFor(doctor, '/document-verifications');
      await button(doctor, '预演映射影响').click();
      const {mapping_preview: preview} = await checked(await previewResponse);
      assert.equal(preview.after_action, 'review_originals');
      assert.equal(preview.added.length, 1);
      await doctor.getByText('审核前预演', {exact: true}).scrollIntoViewIfNeeded();
      await doctor.screenshot({path: path.join(output, 'ontology-before-review.png')});

      const admin = await login('admin', page => page.getByRole('heading', {name: '管理员工作台', exact: true}));
      await button(admin, '交接模板映射').click();
      await admin.getByLabel('新表头').fill(proposal.header);
      await admin.getByLabel('映射字段').selectOption(proposal.suggested_field);
      await admin.getByLabel('模板或规范来源').fill('合成新模板交接清单 · 交接清单 F7');
      await admin.getByLabel('发布说明').fill('审核新模板接收院登记号，现有资料保持固定');
      const releaseResponse = responseFor(admin, '/case-ontology/releases');
      await button(admin, '审核并发布').click();
      const release = await checked(await releaseResponse);
      await admin.getByText(release.mapping_version, {exact:true}).waitFor();
      await admin.screenshot({path: path.join(output, 'ontology-admin-release.png')});

      current = doctor;
      const released = await run(checkNexent);
      const impact = released.mapping_diff;
      console.log('Released evolution trace', JSON.stringify(released.nexent));
      if (checkNexent) {
        assert.equal(released.nexent.standards_status, 'checked');
        await doctor.getByText('规范依据 · ' + released.nexent.standards[0].title, {exact: true}).waitFor();
      }
      assert.equal(released.case_graph.versions.field_mapping, release.mapping_version);
      assert.equal(initial.case_graph.versions.relay_input_sha256, released.case_graph.versions.relay_input_sha256);
      assert.deepEqual(initial.case_graph.versions.selected_extractions, released.case_graph.versions.selected_extractions);
      assert.equal(impact.before_path_count, 0);
      assert.equal(impact.after_path_count, 1);
      assert.equal(impact.added[0].relation, 'slide_from_block');
      assert.equal(impact.added.length, 1);
      assert.equal(impact.removed.length + impact.changed.length, 0);
      if (checkNexent) assert.equal(released.nexent.graph_action, 'review_originals');
      await doctor.getByText('发布版本对比', {exact:true}).scrollIntoViewIfNeeded();
      await doctor.screenshot({path: path.join(output, 'ontology-after-release.png')});
      await doctor.getByLabel('映射版本').fill(impact.before.field_mapping);
      const historical = await run(false);
      assert.equal(historical.case_graph.review_action, initial.case_graph.review_action);
      assert.deepEqual(historical.case_graph.cross_hospital_paths, initial.case_graph.cross_hospital_paths);
      assert.equal(historical.case_graph.versions.relay_input_sha256, impact.before.relay_input_sha256);
      await doctor.getByLabel('映射版本').clear();
      require('node:fs').writeFileSync(path.join(output, 'ontology-evolution-result.json'), JSON.stringify({
        data_provenance: 'synthetic', candidate: proposal, input_hash: impact.before.relay_input_sha256,
        before: {version: impact.before.field_mapping, action: impact.before_action, paths: impact.before_path_count,
          nexent: initial.nexent},
        after: {version: impact.after.field_mapping, action: impact.after_action, paths: impact.after_path_count,
          nexent: released.nexent},
        added_relations: impact.added.map(edge => edge.relation), removed_relations: impact.removed.length,
        changed_relations: impact.changed.length,
      }, null, 2), 'utf8');
      console.log('PASS fixed inputs, candidate preview, administrator publication, and historical version replay');
    }
    await button(doctor, '补件待办').click();
    await button(doctor, '核对').click();
    const recheckResponse = responseFor(doctor, '/graph-recheck');
    await button(doctor, '重核验补交资料').click();
    const recheck = await checked(await recheckResponse);
    assert.equal(recheck.status, 'confirmed', JSON.stringify({reason:recheck.recheck_reason, incomplete:recheck.incomplete_sources}));
    const proof = doctor.locator('#modal .cross-hospital-evidence');
    for (const number of ['SYN-SL-001', 'B1', 'SYN-SP-001', 'SYN-A-2026-001']) {
      await proof.getByText(new RegExp(number)).first().waitFor();
    }
    for (const [kind, title, preview] of [
      ['slide', '切片标签', '#modal img.doctor-original'],
      ['block', '送检单', '#modal iframe[src$="#page=1"]'],
      ['report', '病理报告', '#modal iframe[src$="#page=1"]'],
    ]) {
      await proof.locator('.kg-node[data-kind="' + kind + '"]').first().click();
      await proof.getByRole('button', {name: new RegExp('查看' + title + ' ·')}).first().click();
      await doctor.locator(preview).waitFor();
      if (kind === 'slide') await doctor.locator('#modal .analysis-image-mark').waitFor();
      await button(doctor, '返回证据图谱').click();
      await proof.locator('.kg-node[data-kind="' + kind + '"][aria-pressed=true]').waitFor();
    }
    await proof.locator('.kg-node[data-kind="slide"]').first().click();
    if (process.env.RELAY_QA_ACCEPTANCE_DIR) {
      const fs = require('node:fs');
      fs.mkdirSync(process.env.RELAY_QA_ACCEPTANCE_DIR, {recursive: true});
      await proof.screenshot({path: path.join(process.env.RELAY_QA_ACCEPTANCE_DIR, 'complete-path.png')});
    }
    console.log('PASS label original with OCR box, requisition and report PDF pages, selected graph nodes retained');
    await button(proof, /查看交接清单.*第 8 行/).first().click();
    await doctor.locator('#modal .analysis-table-row').getByText(/SYN-SL-001/).first().waitFor();
    await button(doctor, '返回证据图谱').click();
    await proof.getByRole('button', { name: /查看交接清单.*第 8 行/ }).first().waitFor();
    await button(doctor, '确认交接证据并关闭待办').click();
    await button(doctor, '填写意见并完成').waitFor();
    if (checkNexent && !evolutionFile) {
      await button(doctor, '选择资料').click();
      await selectSources(doctor);
      const handoverId = recheck.sources.find(item => item.role === 'handover').document_id;
      await doctor.locator('.analysis-panel .analysis-source').nth(2).locator('select').first().selectOption(handoverId);
      await doctor.getByLabel('交接清单版本').locator('option[value="1"]').waitFor({state: 'attached'});
      const agentResponse = responseFor(doctor, '/document-verifications/agent');
      await button(doctor, '用 Nexent 核验').click();
      const result = await checked(await agentResponse);
      console.log('Nexent verification', JSON.stringify({
        status: result.nexent.status, tools: result.nexent.tools,
        conversation_id: result.nexent.conversation_id,
        paths: result.case_graph.cross_hospital_paths.length,
        verification_status: result.verification_status, reason: result.reason,
      }));
      const trace = doctor.locator('.analysis-nexent');
      await trace.locator('summary').click();
      await trace.scrollIntoViewIfNeeded();
      await doctor.screenshot({path: path.join(output, 'nexent-document-verification.png')});
      assert.equal(result.nexent.status, 'checked');
      const requiredTools = [
        'knowledge_base_search',
        'query_document_review_graph', 'query_document_review_relations',
        'read_document_review_evidence', 'read_skill_md', 'validate_document_review_decision',
      ];
      assert.deepEqual(requiredTools.filter(tool => result.nexent.tools.includes(tool)).sort(), requiredTools.sort());
      assert.equal(result.case_graph.cross_hospital_paths.length, 1);
      assert.equal(result.verification_status, 'verified');
    }
    await button(doctor, '填写意见并完成').click();
    await doctor.locator('[data-form=doctor-complete] [name=note]').fill(note);
    await doctor.locator('.evidence-picker select').first().selectOption(documents[files.report]);
    await doctor.getByLabel('引用位置', {exact:true}).selectOption('pdf_page');
    await doctor.getByLabel('页码或行号').fill('1');
    await button(doctor, '添加引用').click();
    await button(doctor, '保存意见并完成复核').click();
    await doctor.locator('.doctor-note').getByText(note, {exact:true}).waitFor();
    await button(doctor.locator('.doctor-note'), '查看依据').click();
    await doctor.locator('#modal iframe[src$="#page=1"]').waitFor();
    await button(doctor, '关闭详情').click();
    console.log('PASS graph recheck, Excel evidence at row 8, issue closure and review PDF page reference');

    await button(doctor, '交接清单').click();
    await button(doctor, '生成交接清单').click();
    await button(doctor.locator('#modal'), '查看').click();
    await doctor.locator('#modal').getByText(note, {exact:true}).waitFor();
    const download = doctor.waitForEvent('download');
    await button(doctor.locator('#modal'), '下载 PDF').click();
    const pdf = await download;
    await pdf.saveAs(path.join(output, 'relay-browser-qa-handoff.pdf'));
    if (process.env.RELAY_QA_ACCEPTANCE_DIR) {
      await pdf.saveAs(path.join(process.env.RELAY_QA_ACCEPTANCE_DIR, 'handoff.pdf'));
    }
    current = patient;
    await patient.locator('#return-archive').click();
    await patient.locator('[data-tab=progress]').click();
    await patient.locator('#case-tab-content').getByText(note, {exact:true}).waitFor();
    assert.deepEqual(pageErrors, []);
    if (process.env.RELAY_QA_ACCEPTANCE_DIR) {
      require('node:fs').writeFileSync(path.join(process.env.RELAY_QA_ACCEPTANCE_DIR, 'case-graph-result.json'), JSON.stringify({
        purpose: 'internal_acceptance', data_provenance: 'synthetic',
        physical_transfer_test_data: true, verified_original_views: ['label', 'requisition', 'report', 'handover'],
        result: recheck,
      }, null, 2), 'utf8');
    }
    console.log('PASS handoff PDF download and patient sees review');
  } catch (e) {
    if (current) await current.screenshot({path:path.join(output,'relay-browser-qa-failure.png'), fullPage:true});
    throw e;
  } finally {
    await browser.close();
  }
})().catch(e => {console.error(e); process.exitCode = 1;});

