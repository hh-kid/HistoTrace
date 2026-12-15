# HistoTrace · 跨院病理复核与证据溯源智能体

第十一届华为 ICT 大赛创新赛 · 赛题 3 · 基于华为 ModelEngine Nexent 打造可进化决策智能体

**接收医院给玻片编了新号，医生如何找到它对应的原院报告？** HistoTrace 将玻片标签、交接清单、送检记录和病理报告放在同一条证据链上。医生能沿着编号查到原件中的表格行、文字段落或标签图框。遇到两个不同的来源、标签模糊或交接凭据缺失时，工作台会保留断点，供医生核对或发起补件。

[运行自检](#一离线检查) · [启动工作台](#二启动工作台) · [配置 Nexent](#三恢复-nexent-配置) · [查看评测](#四复核与评测)

## 一张玻片的追溯过程

在[内部评测病例 S06](outputs/跨院本体映射评测/fixtures.json) 中，接收标签写着 `SL-46`，原院报告使用病理号 `QP-46`。交接表 E1 的列名是“本次复审流水”，E2 的值为 `LW-46`。审核这列的含义后，程序可以依据同一行的两院编号和交接单号 `TX-46`，把玻片追溯到原院蜡块 `B46`、样本 `S46` 和报告。

| 使用者 | 在工作台中完成的操作 |
| --- | --- |
| 患者 | 建立病例，上传并补交原件，为指定医生授予或撤回单例访问权限。 |
| 医生 | 核对两院编号，查看切片质检和证据图谱，回看争议单元格，签写复核意见并导出交接清单。 |
| 管理员 | 审核医生资格与陌生表头映射，保存版本和审核依据，对照更新前后的关系变化。 |

## 系统架构

```mermaid
flowchart TD
    UI["患者 · 医生 · 管理员工作台"] --> API["FastAPI 业务服务与病例授权"]
    API --> DB[("PostgreSQL · 病例、权限与版本")]
    API --> Extract["报告解析 · 表格定位 · 标签 OCR · 切片质检"]
    Extract --> Graph["证据图谱 · 发号机构与跨院交接关系"]
    Graph --> Snapshot["限定资料范围的证据快照"]
    API --> Agent["Nexent 智能体与 Skills 编排"]
    Agent --> KB["规范与流程知识库"]
    Agent --> Tools["MCP 关系比对、图谱查询与决策校验"]
    Tools --> Snapshot
    Agent --> Check["后端核对工具事件、关系回执与原件版本"]
    Snapshot --> Check
    Check --> Result["医生复核 · 追溯原件 · 补件或交接"]
```

- **低标注条件下的表头映射**。[候选排序器](backend/pathology_kg/ontology_builder.py) 分别计算发号角色、编号对象和上下文的支持分。历史列优先排除，分差过小则暂不推荐。管理员发布新映射后，可固定原件重算并比较图谱差异。
- **跨院路径核验**。[交接行匹配](backend/pathology_kg/relay.py) 同时核对机构、受理号和切片号。如果匹配行指向多个原院蜡块，程序保留冲突。[图谱追溯](backend/pathology_kg/graph.py) 沿已确认的关系查找原报告。
- **检索与推理协作**。[Nexent 工作流](backend/nexent/workflows/pathology-agent-workflows.json) 描述六类角色，[Skills](backend/nexent/skills) 提供可复用步骤。[MCP 工具](backend/app/public_case_mcp.py) 按任务提供证据，后端复查实际调用和决策对象。行业标准用于解释字段，病例归属以本次原件为准。

## 评测范围

[22 例内部构造病例](outputs/跨院本体映射评测/) 中有 11 例应形成完整路径，另 11 例应保留断点或冲突。在固定提取结果、采纳全部候选的受控重放中，正例完整路径命中数从内置词典的 **3/11** 提高到 **8/11**，负例误确认为 **0/11**。实际工作流要求管理员审核候选。该测试用于检查程序逻辑，不能据此推算真实医院的交接准确率。

本项目用于研究和竞赛演示。最终复核意见由医生签写。请勿在公开仓库或 Issue 中上传患者资料、密钥和可用的访问票据。

## 源码导读

| 开发设计文档 | 目录或文件 | 内容 |
|---|---|---|
| 1.2、1.3 | backend/nexent/ | Agent 导出、提示词、工作流、技能源码与导入包、知识库 |
| 1.3 | backend/app/public_case_mcp.py、document_review_mcp.py | MCP 注册、证据目录、关系比对、路径审计及结果校验 |
| 1.4 | backend/pathology_relay/ | PDF、表格及标签提取，切片质检，结构校验及公开数据采集 |
| 1.5、1.6 | backend/pathology_kg/ | 本体候选排序、标准映射、图谱构建、路径计算 |
| 1.6、2.1 | outputs/pathology-v3-integration/ | 三端网页、图谱交互和 FastAPI 同源入口 |
| 1.7 | outputs/跨院本体映射评测/、work/ | 受控评测集、对照结果、工作台与算法验收脚本 |
| 2.1、2.2 | backend/app/、backend/migrations/、backend/tests/ | 业务 API、模型调用、异步任务、数据库迁移和单元测试 |

## 一、离线检查

使用 Python 3.13 和 Windows PowerShell。首次安装依赖需要访问软件源。已下载 ZIP 的读者可在包含 `check.py` 的仓库根目录直接执行下方第三行及后续命令。离线检查无需平台账号或运行中的数据库。

```powershell
git clone https://github.com/hh-kid/HistoTrace.git
Set-Location HistoTrace
py -3.13 -m venv backend/.venv
$py = (Resolve-Path backend/.venv/Scripts/python.exe).Path
& $py -m pip install -r backend/requirements.txt -r backend/requirements-mcp.txt -r backend/requirements-slide-quality.txt
& $py check.py
```

检查程序校验文件指纹，载入网页和 OpenAPI，核对 MCP 工具与技能包，执行单元测试并把 22 例本体评测结果与存档比较。SHA256SUMS.txt 仅对应原始交付文件，修改源码后可直接按下节独立执行各模块。

## 二、启动工作台

1. 准备空的 PostgreSQL 数据库和有建表权限的专用账号。执行 `Copy-Item backend/.env.example backend/.env`，填写 PATHOLOGY_DATABASE_URL。示例端口为 55432，以实际数据库为准。
2. 运行 `& $py -c "import secrets; print(secrets.token_hex(32))"` 生成本机随机值，填入 PATHOLOGY_EMAIL_CODE_SECRET。开发环境默认将邮件投递到 backend/.local-mail。若改用 SMTP，请按实际邮箱服务配置。
3. 在上述 PowerShell 中运行迁移，按提示为新环境创建管理员。管理入口与医生、患者共用登录页。

```powershell
Push-Location backend
& $py -m alembic upgrade head
& $py -m app.create_admin admin@example.com
Pop-Location
& $py -m uvicorn serve:app --app-dir outputs/pathology-v3-integration --host 127.0.0.1 --port 8104 --no-proxy-headers
```

工作台 http://127.0.0.1:8104/ ｜ 接口 http://127.0.0.1:8104/docs 。修改端口时一并修改 PATHOLOGY_DPOP_ORIGIN。导出 PDF 需要系统中文字体，必要时在配置中指定 PATHOLOGY_HANDOFF_PDF_FONT。

标签和扫描件需另装 `& $py -m pip install -r backend/requirements-ocr.txt`，首次启用需下载 OCR 模型。Windows 建议将 PADDLE_PDX_CACHE_HOME 指向可写的英文路径。视觉问答需本地 Ollama 服务及 qwen3-vl:2b-instruct 模型。全切片读取还需要 OpenSlide 动态库和 openslide-python。

## 三、恢复 Nexent 配置

[平台仓库](https://github.com/ModelEngine-Group/nexent) ｜ [官方教程](https://modelengine-group.github.io/nexent/zh/user-guide/home-page.html) ｜ [工程编排说明](backend/nexent/workflows/README.md)

1. 启动 Nexent，核对控制台 3000 和推理网关 5013。配置所需模型，并在 backend/.env 填入目标实例的 PATHOLOGY_NEXENT_API_KEY、Agent 与模型编号。导出快照中的编号属于原实例。
2. 在 backend 目录运行下方命令建立本机 MCP 配置，令牌仅在首次执行时创建。使用目标实例可访问的 MCP 地址，按平台要求配置 Bearer 鉴权。容器需要能访问宿主机服务，原机的 WSL 桥接脚本只作部署参考。

```powershell
Push-Location backend
& $py -c "from pathlib import Path; import secrets; d=Path('.local-mcp'); d.mkdir(exist_ok=True); f=(d/'token').open('x',encoding='ascii'); f.write(secrets.token_hex(32)); f.close()"
& $py -m uvicorn app.public_case_mcp:local_app --factory --host 127.0.0.1 --port 8021 --no-proxy-headers
```

MCP 入口为 http://127.0.0.1:8021/mcp 。未配置公开病例范围时，公开登记查询返回 outside_public_scope。只有在本机导入获准的公开材料并按 PublicScope 绑定实际文档 ID、版本、来源与 SHA-256 后，才启用对应公开登记查询。患者原件由当次授权任务限定。

3. 将 backend/nexent/knowledge 下的规范、公开登记和 handover 内的五份内部流程语料分库维护。可在 backend 下执行 `python -m app.index_pathology_standards --help` 和 `python -m app.sync_nexent_handover_corpus --help` 查看导入参数。使用目标实例实际索引 ID，并同步设置 .env 中的两项知识库索引。
4. 在技能空间导入 backend/nexent/dist/skills 的十个 ZIP。资料核验智能体可从 dist/pathology_document_review_current.zip 导入。agents 目录保留资料核验、医生助手和视觉证据解读三份脱敏 JSON。workflows/pathology-agent-workflows.json 定义六类角色。公开登记、领域解释和安全审计需按工作流在目标实例配置，并核对工具绑定、模型和技能后发布。资料核验需单独检查路径审计与决策校验是否已挂载。可用 `python backend/nexent/build_skill_packages.py` 重建技能包。
5. 在另一个已激活虚拟环境的终端进入 backend，执行 `python -m app.nexent_review_worker`。业务端与工作进程应指向同一数据库和配置目录。单独运行 check.py 只覆盖本地检查，平台验收以实际会话和工具事件为准。

## 四、复核与评测

患者注册、验证邮箱、创建病例。医生申请资质并由管理员审核。患者从 outputs/跨院交接链路合成示例 选取报告、送检单和切片标签，提取字段，授权医生并送审。医生查看断点并要求补交清单。患者上传同目录交接表，医生重新核验，定位第 8 行，沿切片、蜡块、样本回到报告，记录意见并导出清单。示例和 22 例本体评测均为内部构造材料。

在根目录运行 `python outputs/跨院本体映射评测/evaluate.py --output evaluation-new.json` 可复算表头映射、行匹配和路径结果。work/relay_account_acceptance.py 与 work/relay_browser_qa.py 供独立测试数据库使用。浏览器脚本需 Node.js，在 work 目录执行 `npm install` 和 `npx playwright install chromium`，返回项目根目录后启动 Python 验收脚本。

[美国国家癌症研究所 GDC](https://portal.gdc.cancer.gov/) 公开病例 TCGA-A8-A075 用于文件读取和问答检查，来源见同目录 gdc-registration.json。全量公开队列及 SVS 原图需依照 GDC 数据使用条款另行获取，参考 backend/pathology_relay/gdc/collect_cohort.py 及 outputs/gdc-ml-evaluation/source.json。包内保留评测脚本与结果，公开登记不能证明真实医院之间完成交接。

本附件包含项目自研代码与部署资料。Nexent 平台本体、第三方模型权重、数据库实例、个人凭据、用户上传目录和本机运行日志不随源码分发。
