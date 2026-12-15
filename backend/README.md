# 病理资料接力后端

## 第一阶段 患者注册

使用 Python 3.13、FastAPI、SQLAlchemy 和 Alembic。注册后账号固定为患者，邮箱状态为待验证。密码使用 Argon2id 哈希存储。邮箱中的英文字母统一为小写，数据库唯一约束保证并发请求也只创建一个账号。

在 PostgreSQL 中创建项目数据库和登录账号。在 `backend` 目录里复制 `.env.example` 为 `.env`，填入实际连接信息。已经配置本机开发库时，直接使用现有 `.env`。Alembic 和应用读取同一个 `PATHOLOGY_DATABASE_URL`，系统环境变量优先。

在 PowerShell 中进入 `backend` 并启动本地服务。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8104 --no-proxy-headers
```

在 [接口文档](http://127.0.0.1:8104/docs) 中打开 `POST /api/v1/auth/register` 并试调。示例使用保留域名邮箱，测试密码仅用于本地。

```json
{
  "email": "patient@example.com",
  "password": "demo-password-only-2026"
}
```

首次登记返回 `201`，包含账号 ID、规范化后的邮箱、`patient` 角色和 `pending_email_verification` 状态。重复邮箱返回 `409`。无效邮箱、密码长度超出 15 至 128 个字符范围，或提交额外字段时返回 `422`。

## 第二阶段 验证患者邮箱

注册后，调用 `POST /api/v1/auth/email-verification/send-code`，请求体为 `{"email":"patient@example.com"}`。接口返回 `202`。再调用 `POST /api/v1/auth/email-verification/verify`，提交同一邮箱和邮件中的六位 `code` 字符串。验证通过返回 `204`，并在 `accounts.email_verified_at` 记录验证时间。

验证码有效期为 10 分钟，每个验证码最多尝试 5 次。重发间隔至少 60 秒，每个账号每小时最多发送 5 封。重发成功后旧验证码失效，验证码摘要保存在 PostgreSQL。

本机开发使用 `PATHOLOGY_EMAIL_MODE=local`。发送后，在 `backend/.local-mail` 中打开最新的 `.eml` 文件查看验证码。接入真实邮件时，设为 `smtp`，填写 `.env.example` 中的 SMTP 配置。加密方式可选 `implicit` 或 `starttls`，端口以邮件服务说明为准。各实例共享同一个 `PATHOLOGY_EMAIL_CODE_SECRET`，可以用 `python -c "import secrets; print(secrets.token_urlsafe(32))"` 生成。

## 第三阶段 登录与会话

更新代码后运行 `alembic upgrade head`，将数据库更新至当前版本。

1. 用已验证的邮箱和密码调用 `POST /api/v1/auth/login`。响应包含账号、`access_token`、`refresh_token`、访问令牌到期时间 `expires_at` 和会话到期时间 `session_expires_at`。邮箱或密码错误返回 `401`，邮箱待验证返回 `403`。
2. 调用 `GET /api/v1/auth/me` 时带上 `Authorization: Bearer <access_token>`。也可以在接口文档中点击 **Authorize**，仅粘贴返回的令牌。凭证无效、过期或会话已注销时返回 `401`。
3. 访问令牌过期后，可以调用 `POST /api/v1/auth/refresh`，请求体为 `{"refresh_token":"当前刷新令牌"}`。成功后用响应中的两枚新令牌替换手上的两枚，旧访问令牌立即失效。
4. 使用当前访问令牌调用 `POST /api/v1/auth/logout`，撤销当前会话。返回 `204`。同一账号的其他登录会话继续有效。

### 刷新轮换与重放检测

每次登录生成独立会话。访问令牌有效期最多 15 分钟，会话自登录起最多 8 小时。续期可换发令牌，绝对到期时间沿用首次登录时计算的值。PostgreSQL 保存 256 位随机令牌的 SHA-256 摘要。旧版签发的访问令牌可使用至原到期时间。

刷新时，服务先锁定 PostgreSQL 的会话记录，再在同一事务内标记旧刷新令牌为已使用、签发一对新令牌。部分唯一索引限制同一会话最多有一枚未使用的刷新令牌。已使用的刷新令牌再次出现时，系统记录 `refresh_reuse` 并撤销对应会话。此时最新的访问令牌和刷新令牌都会失效。

客户端应串行刷新。同一枚刷新令牌并发提交两次时，一次可轮换成功，另一次触发会话撤销。若刷新成功但响应丢失，需要重新登录。部署到其他设备可访问的环境时，通过 HTTPS 传递登录请求和凭证。

### DPoP 公钥绑定与请求重放检测

客户端生成 P-256 密钥对，持有私钥，并为每次请求生成签名证明。后端在登录时验证证明，将公钥的 JWK 指纹绑定到会话。访问和刷新令牌都是随机字符串。只有客户端签发的短时 DPoP 请求证明采用 ES256 JWT。省略登录请求的 `DPoP` 头时，仍可创建普通 Bearer 会话。

| API | DPoP 会话的请求方式 |
| --- | --- |
| `POST /api/v1/auth/login` | 在 `DPoP` 头提交签名证明，响应的 `token_type` 为 `DPoP`。 |
| `GET /api/v1/auth/me`、`POST /api/v1/auth/logout` | 使用 `Authorization: DPoP <access_token>`，并在 `DPoP` 头提交为当前请求签发的证明。 |
| `POST /api/v1/auth/refresh` | 在请求体提交当前刷新令牌，在 `DPoP` 头提交由同一把私钥签发的新证明。刷新后沿用原公钥绑定。 |

签名证明的 JWT 头字段为 `typ`、`alg` 和 `jwk`，值分别为 `dpop+jwt`、`ES256` 和公开的 P-256 JWK。每个证明都包含新的 `jti`、Unix 秒级签发时间 `iat`、请求方法 `htm` 和目标 URI `htu`。使用访问令牌时再带上 `ath`，其值为访问令牌 SHA-256 摘要的 Base64URL 编码，去掉尾部填充。目标 URI 去掉查询参数和片段。后端以 `PATHOLOGY_DPOP_ORIGIN` 指定的公开访问地址核对目标，默认是 `http://127.0.0.1:8104`。更换访问域名或端口时同步修改该配置。

服务端接受签发未满两分钟的证明，并容许最多五秒的未来时钟偏差。多请求或多实例共用 PostgreSQL 的唯一约束，按公钥指纹和 `jti` 原子去重。刷新接口先确认公钥与会话绑定一致，再消费刷新令牌。已用刷新令牌携带新的有效证明再次提交时，系统撤销该会话。

本地接口与 PostgreSQL 联调验证通过。正确签名查询账号返回 `200`。缺少证明、换用其他密钥、签名无效、方法或 URI 不匹配、令牌摘要不符、证明过期均返回 `401`。两次并发提交同一证明，一次返回 `200`，一次返回 `401`。有效证明触发刷新令牌重用检测后，当前会话的访问和刷新令牌失效，同账号的其他会话仍可用。

此阶段在自有登录 API 中实现 DPoP 请求证明与公钥绑定，覆盖登录、当前账号查询、刷新和退出。Swagger 的 Authorize 面板可调试 Bearer 会话。使用 DPoP 会话时，客户端需要生成并发送请求证明。[RFC 9449](https://www.rfc-editor.org/rfc/rfc9449.html) · [RFC 9700](https://www.rfc-editor.org/rfc/rfc9700.html)

## 第四阶段 医生资格申请与审核

医生用已验证邮箱的普通账号登录并提交姓名、医院、科室和执业证书编号。管理员人工核对资料，记录通过或驳回。驳回时填写原因，申请人可以查看并重新提交。通过后账号成为医生，重新登录后生效。

开发环境可在 `backend` 目录为指定的已验证账号配置管理员角色。把命令里的示例邮箱替换为管理员自己的注册邮箱。

```powershell
.\.venv\Scripts\python.exe -m app.create_admin admin@example.com
```

| 接口 | 访问与用法 |
| --- | --- |
| `POST /api/v1/doctor-applications` | 普通账号提交 `full_name`、`hospital`、`department`、`license_number`。同一账号已有待审核记录时返回 `409`。 |
| `GET /api/v1/doctor-applications/me` | 仅返回当前账号的申请与审核历史。 |
| `GET /api/v1/admin/doctor-applications` | 管理员按 `status` 查看申请，默认为 `pending`，还可选 `approved` 或 `rejected`。两类列表都支持 `offset` 和 `limit`。 |
| `POST /api/v1/admin/doctor-applications/{application_id}/review` | 管理员提交 `decision`，可取 `approved` 或 `rejected`。`note` 用于记录审核说明，驳回时必填。 |

这些接口沿用登录会话校验，DPoP 会话需要发送为相应接口签发的证明。数据库记录审核结果、审核人和时间。审批通过时，角色更新、旧会话撤销与审批记录在同一事务中提交。行锁序列化同一申请人的提交与审核，部分唯一索引保证同一账号最多一份待审核申请。

## 第五阶段 找回密码

启动服务前运行 `alembic upgrade head`，将 PostgreSQL 更新至 `0007_password_reset` 或更新版本。患者、医生和管理员均可通过已验证邮箱找回密码，邮件沿用现有 SMTP 或本地邮件配置。

| 接口 | 用法 |
| --- | --- |
| `POST /api/v1/auth/password-reset/request` | 提交 `email`。接口统一返回 `202`，后端在返回响应后按账号状态和发送频率决定是否发信。 |
| `POST /api/v1/auth/password-reset/confirm` | 提交 `email`、邮件中的 `token` 和 `new_password`。新密码长度为 15 至 128 个字符。成功返回 `204`，凭证不匹配、过期或已使用时返回 `400`。 |

邮件凭证由 32 字节随机数生成，有效期 15 分钟。PostgreSQL 仅保存凭证摘要。每个账号两次发信至少间隔一分钟，一小时的计数窗口内最多申请五次发信。签发新凭证后，上一份凭证失效。

重置时以账号行为锁定单位，在同一事务内更新密码、标记凭证已用，并撤销该账号所有旧会话。旧访问令牌和刷新令牌随即失效，用户用新密码重新登录。

### 登录后修改密码

`POST /api/v1/auth/change-password` 接收 `current_password` 和 `new_password`。携带当前有效的访问令牌。DPoP 会话还需提交为此请求签发的证明。新密码须为 15 至 128 个字符，并与当前密码不同。

修改成功返回 `204`。后端在同一事务中更新密码、作废已发出的找回密码凭证，并撤销包括当前会话在内的所有旧会话。用户用新密码重新登录。当前密码错误或新旧密码相同返回 `400`，登录凭证失效或签名证明不符合要求时返回 `401`。

## 第六阶段 密码登录限流

启动新版服务前运行 `alembic upgrade head`，将 PostgreSQL 更新至 `0008_login_rate_limit` 或更新版本。

`POST /api/v1/auth/login` 同时按规范化邮箱和来源 IP 计数。10 分钟窗口内，同一邮箱最多累计 5 次未通过的登录尝试，同一来源 IP 最多累计 30 次。正在校验的请求也暂占额度。登录成功，或密码正确但邮箱待验证时，该次尝试归还额度。达到任一限额后，接口返回 `429`，`Retry-After` 给出等待秒数。窗口到期后，下次请求开启新窗口，受限期间重试不会延长当前窗口。

校验密码前，后端在短事务内用 PostgreSQL 的原子更新同时预占两种额度。多个后端实例共享限流状态，无需把 Argon2id 校验放在持有计数行锁的事务里。计数表以邮箱或 IP 的摘要为键，并按批清理过期记录。

直连运行时使用上文的 `--no-proxy-headers`，来源取实际连接的 IP。部署反向代理时，由代理覆盖来源转发头，并在 Uvicorn 中将 `--forwarded-allow-ips` 设为可信代理地址。

## 第七阶段 多设备会话管理

启动新版服务前运行 `alembic upgrade head`，将 PostgreSQL 更新至 `0009_session_metadata` 或更新版本。

| 接口 | 用法 |
| --- | --- |
| `GET /api/v1/auth/sessions` | 查看自己的活跃会话。返回会话 ID、客户端提供的 `user_agent`、令牌类型、登录时间、会话到期时间及当前会话标记。当前会话排在首位，列表支持 `offset` 和 `limit`。 |
| `DELETE /api/v1/auth/sessions/{session_id}` | 按会话 ID 退出指定登录，返回 `204`。会话不存在或属于其他账号时返回 `404`。 |
| `DELETE /api/v1/auth/sessions` | 撤销当前账号所有会话，包括发起请求的会话，返回 `204`。 |

请求沿用会话鉴权，DPoP 会话需要发送为当前请求签发的证明。客户端未提供 `User-Agent`，或会话创建于本次升级前，`user_agent` 为空。访问令牌到期后，会话仍可在其允许续期的期限内显示。续期沿用已签发的会话 ID。

撤销操作按账号加锁，并在锁内复核发起请求的会话。撤销后，该会话的访问令牌和刷新令牌均失效。数据库用 `logout_session` 或 `logout_all` 记录本次撤销的原因。

## 第八阶段 管理员安全事件查询

启动新版服务前运行 `alembic upgrade head`，将 PostgreSQL 更新至 `0010_security_events` 或更新版本。

`GET /api/v1/admin/security-events` 需要管理员会话。支持按 `account_id`、`event_type`、`start_at` 和 `end_at` 筛选。日期使用带时区的时间戳，开始时间包含，结束时间不包含。默认按时间倒序返回 20 条，支持 `offset` 和 `limit` 分页，单次最多 100 条。

事件包含发生时间、类型、系统动作、相关账号或会话 ID，以及可获得的来源 IP。覆盖密码登录成功、密码校验失败、触发限流、刷新令牌重放导致会话撤销、修改或重置密码，以及主动退出。限流按账号或来源记录，每个计数窗口首次拒绝时写入一条。密码、令牌和验证码不进入事件记录。

会话签发、密码变更和会话撤销与对应事件在同一事务中提交。事件从本次启用时开始采集，历史会话不回填。

## 第九阶段 病例管理与医生授权

运行 `alembic upgrade head`，将现有 PostgreSQL 库更新至 `0011_cases` 或更新版本。病例使用系统生成的 UUID 作为编号。患者创建或编辑时提交 `review_reason`、`original_hospital` 和格式为 `YYYY-MM-DD` 的 `visit_date`。

| 接口 | 用法 |
| --- | --- |
| `POST /api/v1/cases` | 患者创建自己的病例，成功返回 `201`。 |
| `GET /api/v1/cases` | 患者查看自己的病例，医生查看授权给自己的病例。 |
| `GET /api/v1/cases/{case_id}` | 查看病例详情。病例不存在或当前账号没有访问权时返回 `404`。 |
| `PUT /api/v1/cases/{case_id}` | 患者更新自己的病例，提交完整的三个基本信息字段。 |
| `GET /api/v1/cases/{case_id}/doctors` | 病例所属患者查找通过资格审核且已验证邮箱的医生。可用 `q` 按医生姓名、医院、科室搜索，支持分页。目录只提供医生 ID、姓名、医院和科室。 |
| `POST /api/v1/cases/{case_id}/doctor-grants` | 病例所属患者提交从目录选中的 `doctor_id`，也支持提交医生的已验证邮箱 `email`。医生须通过资格审核。重复授权返回已存在的授权。 |
| `GET /api/v1/cases/{case_id}/doctor-grants` | 病例所属患者查看当前授权记录。 |
| `DELETE /api/v1/cases/{case_id}/doctor-grants/{doctor_id}` | 病例所属患者撤回对指定医生的授权，成功返回 `204`。 |

列表接口支持 `offset` 和 `limit` 分页。所有接口沿用会话鉴权，DPoP 会话需要签发本次请求的证明。医生的访问范围由每次查询中的病例授权确定。撤回后，医生的后续病例详情请求返回 `404`，列表也会去掉该病例。管理员权限用于账号审核与安全事件查询。

## 第十阶段 病例资料上传与访问

运行 `alembic upgrade head`，将现有 PostgreSQL 库更新至 `0012_case_documents` 或更新版本。数据库保存资料目录、版本号和原件的 SHA-256 摘要。原件默认放在后端的 `.local-case-documents` 私有目录，可用 `PATHOLOGY_CASE_DOCUMENT_DIR` 指定其他私有目录。备份时应一起保存数据库和原件目录。

| 接口 | 用法 |
| --- | --- |
| `POST /api/v1/cases/{case_id}/documents` | 患者以 `multipart/form-data` 提交 `file`、`document_type` 和 `source_hospital`。可选填 `examination_date` 和 `sample_number`。 |
| `GET /api/v1/cases/{case_id}/documents` | 查看有权访问的病例资料清单和每份资料的最新版号。 |
| `POST /api/v1/cases/{case_id}/documents/{document_id}/versions` | 患者以 `multipart/form-data` 提交新版 `file`，沿用资料的来源和样本信息。 |
| `GET /api/v1/cases/{case_id}/documents/{document_id}/versions` | 查看版本、原始文件名、文件大小和内容摘要。 |
| `GET /api/v1/cases/{case_id}/documents/{document_id}/versions/{version}/file` | 携带访问令牌读取指定版本的原件。PDF 和图片以预览方式返回，加 `?download=true` 可按附件下载。CSV 和 XLSX 以附件方式返回。 |

资料类型可选 `pathology_report`、`imaging_report`、`lab_result`、`discharge_summary`、`slide_image` 或 `other`。支持 PDF、UTF-8 CSV、XLSX、JPG 和 PNG，单个文件最多 32 MiB。上传时检查大小和基本格式。版本按顺序分配，旧版原件可按版本号读取。

资料清单、版本记录和原件读取都沿用病例授权。患者撤回后，医生使用原地址发起的读取及分段下载请求返回 `404`。文件响应使用 `Cache-Control: private, no-store`。浏览器打开原件的客户端需要携带访问令牌，DPoP 会话还需携带该次请求的证明。

## 第十一阶段 读取资料文字和表格

在 `/api/v1/cases/{case_id}/documents/{document_id}/versions/{version}` 下新增两个读取接口。接口按请求读取已有原件，沿用当前病例授权和已有的版本记录。

| 接口 | 返回内容 |
| --- | --- |
| `GET /text?page=1` | 读取 PDF 第 1 页已有的文字层。返回资料 ID、版本号、页码、总页数和文字。纯扫描页通常返回 `has_text: false`，表示这一页没有读到文字。单页最多返回 50,000 字符，超出时返回 `truncated: true`。 |
| `GET /rows?start_row=1&limit=20` | 读取 UTF-8 CSV 或 XLSX。CSV 返回记录序号和物理行范围，适用于跨多行的带引号单元格。XLSX 返回工作表名单和 Excel 行号，可用 `sheet` 指定工作表，默认读取第一张。 |

表格按一基序号读取，每次最多 50 行，返回前 100 列，每个单元格预览最多 2,000 字符。Excel 单元格返回值的文本表示，公式使用文件中保存的结果。需要查看完整排版或单元格内容时，可读取对应的原件版本。

## 第十二阶段 样本档案与证据关联

运行 `alembic upgrade head`，将 PostgreSQL 更新至 `0013_case_samples` 或更新版本。以下路径以 `/api/v1/cases/{case_id}` 开头。

| 接口 | 用法 |
| --- | --- |
| `POST /samples` | 患者登记样本。提交 `source_hospital`、`sample_number` 和可选的 `collection_date`。相同医院、编号和取材日期的重复登记返回 `409`。 |
| `GET /samples` | 患者和获授权医生查看病例的样本。 |
| `GET /documents/{document_id}/sample-matches` | 根据资料登记的来源医院和样本编号查候选。恰有一个候选时返回 `matched`，没有候选或有多个候选时返回 `needs_confirmation`。 |
| `GET /samples/{sample_id}/evidence` | 查看资料 ID、版本、文件名、关联方式和原件位置。 |
| `POST /samples/{sample_id}/evidence` | 患者手动关联同一病例下的 `document_id`、`version` 和 `locator`。 |
| `DELETE /samples/{sample_id}/evidence/{link_id}` | 患者移除指定手动关联。 |

自动匹配要求病例、来源医院和样本编号均相同，显示资料当前版本的整份原件。仅在候选唯一时显示自动关联。手动关联固定到登记时的资料版本，可使用 `{"kind":"file"}` 指向整份原件、`{"kind":"pdf_page","page":2}` 指向 PDF 页，或 `{"kind":"table_row","row":8}` 指向 CSV 记录。定位到 Excel 时，需同时填写 `sheet` 和 `row`。一份资料可关联多个样本。


## 第十三阶段 病例补件待办

运行 `alembic upgrade head`，将 PostgreSQL 更新至 `0014_case_issues` 或更新版本。以下路径以 `/api/v1/cases/{case_id}` 开头。

| 接口 | 用法 |
| --- | --- |
| `POST /issues` | 获授权的医生填写 `description`，说明需要补交哪些资料。 |
| `GET /issues` | 病例所属患者和获授权医生查看待办列表，支持 `offset` 和 `limit`。 |
| `GET /issues/{issue_id}` | 查看状态、补件数量、发起及关闭记录。 |
| `GET /issues/{issue_id}/submissions` | 分页查看每次补件的上传人、时间及资料 ID、版本号和文件名。可按该版本读取原件。 |
| `POST /issues/{issue_id}/close` | 获授权的医生发起确认，提交已核对的 `submission_count`，可附上 `note`。 |

患者通过现有 `POST /documents` 或 `POST /documents/{document_id}/versions` 上传时，在表单里带上该病例的 `issue_id`。首次补交后，待办状态由 `awaiting_submission`（待补件）变为 `awaiting_confirmation`（待确认）。医生可查看每次补交的具体版本，确认后状态变为 `closed`（已关闭）。

未收到补件、关闭后上传补件，或医生确认时已有新的补件，接口返回 `409`。有新补件时，医生刷新待办及补件记录后可重新确认。关闭后以相同的补件数量重复确认，返回首次关闭的记录。病例授权撤回后，医生的后续读写请求返回 `404`。


## 第十四阶段 病例送审与医生复核

运行 `alembic upgrade head`，将 PostgreSQL 更新至 `0015_case_reviews` 或更新版本。以下路径以 `/api/v1/cases/{case_id}` 开头。

| 接口 | 用法 |
| --- | --- |
| `GET /review` | 病例所属患者和获授权医生查看送审进度、补件数量、操作者、时间和已完成的复核意见。 |
| `POST /review/submit` | 病例所属患者提交复核，记录提交人和时间。 |
| `POST /review/start` | 患者提交后，获得该病例授权的医生开始复核，记录首次开始复核的医生和时间。 |
| `POST /review/complete` | 获授权医生填写 `note` 并确认完成，可用 `evidence` 引用最多十处资料位置。 |

每个病例保存一份复核记录。已有病例在患者提交前显示为 `draft`（待提交）。提交后为 `submitted`（待复核），医生开始后为 `in_review`（复核中）。送审后若仍有未上传的补件，显示 `awaiting_supplement`（待补件）。已经上传、等医生确认的补件仍计入 `open_issue_count`，需要逐项关闭才可完成。复核完成后状态为 `completed`（已完成），该病例的复核意见和引用固定，并停止接受新的补件待办。

证据引用与样本关联使用同样的格式，例如 `{"document_id":"资料 UUID","version":1,"locator":{"kind":"pdf_page","page":2}}`。支持整份原件、PDF 页码和表格行，资料须属于同一病例。后续上传资料新版时，复核仍引用原来指定的版本。

重复发送提交或开始复核请求会返回当前进度，保留首次操作记录。完成请求可由同一医生使用相同的意见和引用重试。病例授权撤回后，该医生的后续复核读写请求返回 `404`。

## 第十五阶段 病例处理时间线

`GET /api/v1/cases/{case_id}/timeline` 供病例所属患者和获授权医生查询，返回病例建立、上传资料、发起补件、提交补件、确认补件以及送审和复核的时间。记录按操作时间倒序返回，时间使用 UTC。支持 `offset`（默认 0）和 `limit`（默认 20，最多 100）分页。

每条记录包含 `event_type`、`event_id`、`occurred_at` 和 `actor_id`。`event_type` 与 `event_id` 的组合可用来标识一条记录。上传事件带 `document_id`、`version` 和 `filename`，用返回的版本号可打开该次上传的原件。补件关联的上传只显示为一条 `supplement_submitted`，并带有 `issue_id`，可据此查看补件待办。复核意见通过 `GET /review` 查阅。

时间线直接读取 PostgreSQL 中已有的业务记录，已有病例可按已记录的操作时间展示。授权撤回后，医生再次查询返回 `404`。此阶段无需数据库迁移。


## 第十六阶段 病例交接清单

运行 `alembic upgrade head`，将 PostgreSQL 更新至 `0016_case_handoffs` 或更新版本。以下路径以 `/api/v1/cases/{case_id}` 开头。

| 接口 | 用法 |
| --- | --- |
| `POST /handoffs` | 生成当前病例的交接清单，无需请求体。新版本返回 `201`。内容与最新版相同时返回该版本和 `200`。 |
| `GET /handoffs` | 按版本号倒序查看清单列表，返回生成时间和操作人，支持 `offset` 和 `limit`。 |
| `GET /handoffs/{version}` | 查看指定版本的交接清单。 |

病例所属患者和当前获授权医生可以生成及查看清单。送审和复核期间均可生成。清单保存生成时的病例基本信息、样本、当时的资料版本、补件状态、复核进度与已提交的复核意见。资料目录中的 `file_version.version` 和复核意见中的 `evidence` 可用来打开指定版本的原件。上传新版或确认补件后，重新生成可保存新清单，历史清单仍显示当时的状态和资料版本。医生授权撤回后，其后续请求返回 `404`。


## 第十七阶段 角色工作台

工作台接口沿用登录会话校验。每个入口由对应角色访问，使用其他角色的会话会收到 `403`。

| 接口 | 返回内容 |
| --- | --- |
| `GET /api/v1/patient/workbench` | 患者自己的病例进度和各状态数量，另列出需要本人上传资料的补件。 |
| `GET /api/v1/doctor/workbench` | 医生当前获授权病例的复核进度和各状态数量，另列出已收到资料、待医生确认的补件。 |
| `GET /api/v1/admin/workbench` | 待审核医生申请及其总数，以及过去 24 小时的账号安全事件、总数和分类计数。申请详情和事件详情可使用原接口查看。 |

患者和医生可用 `review_status` 筛选病例，如 `submitted`（待复核）或 `completed`（已完成）。医生还可用 `q` 搜索授权病例，支持 TCGA 编号、样本编号、来源、复核事由或完整病例 UUID。空格分隔的关键词需同时匹配。`case_counts` 始终统计该账号所有可见病例，`case_count` 是当前筛选的病例数量。病例列表用 `offset` 分页，补件列表用 `supplement_offset` 分页。`supplement_count` 按角色统计所有待处理的补件，独立于病例筛选。医生被撤销某个病例的授权后，该病例和关联补件会从后续工作台查询中移除。

管理员用 `offset` 分页查看待审核申请，用 `security_offset` 分页查看安全事件。三个接口每个列表默认返回 10 条，通过 `limit` 可调整至最多 50 条。工作台直接查询 PostgreSQL 的业务记录，无需数据库迁移。


## 第十八阶段 病例访问审计

运行 `alembic upgrade head`，将 PostgreSQL 更新至 `0017_case_audit` 或更新版本。管理员使用 `GET /api/v1/admin/case-audit-events` 查询记录。支持按 `case_id`、`actor_id`、`event_type` 和 `start_at`、`end_at` 筛选，时间范围包含开始时间，排除结束时间。结果按操作时间倒序返回，使用 `offset` 和 `limit` 分页。

| 事件 | 记录时机 |
| --- | --- |
| `document_preview_requested` | 带权限的原件请求通过校验，服务端按预览方式返回。 |
| `document_download_requested` | 带权限的原件请求通过校验，服务端按附件方式返回。 |
| `document_text_read`、`document_rows_read` | 已成功读取指定版本的 PDF 文本或表格行。 |
| `doctor_access_granted`、`doctor_access_revoked` | 病例所属患者实际新增、恢复或撤回医生授权。 |

审计返回操作时间、账号与角色、病例编号，以及对应的资料编号和版本或医生账号编号。授权变更和审计同事务提交，重复执行同一状态的授权或撤权不会重复记账。预览和下载记录的是服务端处理请求，分段请求可能分别记账。审计从功能上线时开始采集，病例原文、患者姓名、文件名和凭证不写入审计记录。


## 第十九阶段 导出交接清单 PDF

`GET /api/v1/cases/{case_id}/handoffs/{version}/pdf` 将已保存的交接清单按指定版本导出为中文 PDF。下载需要病例所属患者或当前获授权医生的会话。PDF 包含病例、样本、资料和版本、补件记录及医生复核意见，证据引用标明原件版本、PDF 页码或表格行。导出读取保存时的清单，之后的资料更新会反映在新生成的清单版本中。

更新后端依赖后启动服务，无需数据库迁移。服务端会使用可用的系统中文字体。也可以在 `.env` 里用 `PATHOLOGY_HANDOFF_PDF_FONT` 指定带简体中文字形的 TrueType 字体路径，例如 Noto Sans SC 的 TTF 版本。系统找不到可用字体时，导出接口返回 `503`。

## 病理资料提取与核验

使用组内 Phase 1.2 的 `pathology_relay`。安装依赖并执行 `alembic upgrade head` 后，患者上传资料即可按版本显式发起提取。PDF 文字层和 XLSX 支持规则提取。扫描 PDF 和标签图片需要安装 `requirements-ocr.txt`，首次运行 PaddleOCR 会加载对应语言的模型。本地 Ollama 启动并加载 `qwen3:4b` 后，可设置 `PATHOLOGY_OLLAMA_MODEL=qwen3:4b` 启用诊断描述和取材部位的候选提取。

### 在 Windows 上启用本地模型

1. 安装并打开 Ollama，然后在 PowerShell 下载模型并确认本机服务可访问。[Ollama Windows 下载](https://ollama.com/download/windows)

   ```powershell
   ollama pull qwen3:4b
   (Invoke-RestMethod 'http://127.0.0.1:11434/api/tags').models | Select-Object name
   ```

2. 在 `backend/.env` 中设置 `PATHOLOGY_OLLAMA_MODEL=qwen3:4b`，重启后端。后端通过本机 `127.0.0.1:11434` 调用模型。
3. 用患者账号打开示例病例，进入「资料核验」，选中「病理报告」并点击「提取字段」。使用「提取字段」可重跑已处理的版本。「查看结果」读取上次保存的结果。界面显示「大模型提取已完成 · qwen3:4b」时，表示报告提取流程成功调用了模型。Excel 和切片标签仍走规则与 OCR 流程。

下列路径以 `/api/v1/cases/{case_id}` 为前缀，使用现有登录凭据。

| 接口 | 用法 |
|---|---|
| `POST /documents/{document_id}/versions/{version}/extraction` | 患者对自己的指定版本发起或重跑提取。传 `{"language":"ch"}`，英文扫描件传 `en`。单进程同一时间处理一份，正忙返回 `429`，超时返回 `504`。 |
| `GET /documents/{document_id}/versions/{version}/extraction` | 病例患者或当前获授权医生读取候选字段及页码、文字框、OCR 框或单元格。还没提取时返回 `404`。 |
| `POST /document-verifications` | 病例患者或当前获授权医生提交 `{"sources":[{"role":"report","document_id":"资料 UUID","version":1}]}`。角色可选 `report`、`requisition`、`handover`、`label`。服务端用已保存的字段计算核验状态。 |

核验返回来源文件及版本、单条关系和对应证据。PDF 可以跳到页，XLSX 可以跳到工作表与行，标签可打开原图。响应另保留更细的坐标和单元格。来源未提取或识别不完整时查看 `incomplete_sources`。报告、送检单、交接表和切片标签的必查关系全部有依据且一致，方可返回 `auto_confirm=true`。该状态用于资料关系核验，医生复核仍走病例原有的复核流程。

`recommendation` 按核验结果给出资料复核优先级、下一步操作和可选补件草稿。未选择某类资料时先提示核对归档目录。资料尚未提取时先提示查看原件或重新提取。来源的 `is_latest` 表示核验当时是否为最新版，医生页对历史版本保留证据查看，并隐藏补件草稿入口。

医生可在同一界面使用 `POST /document-verifications/agent`。请求与普通核验相同。后台为所选资料创建限时票据。第一个 MCP 工具 `read_document_review_evidence` 返回资料版本清单、提取状态及可查询的关系编号。第二个工具 `query_document_review_relations` 按所选关系返回比对所需的临时字段编号、机构名称等价关系、OCR 低置信标记和本次查询回执。相同字段值在同一条关系内得到同一个临时编号。文件名、原文、编号值和患者资料留在病例系统。

Nexent 的 `pathology_document_review` 使用盘古 2.1 Pro 读取 `nexent/skills/pathology-document-verification/SKILL.md`，根据比对输入计算字段关系及复核建议。后台独立计算结果，并比较引用、回执和实际工具调用。任务结束前再次复查病例授权和资料快照。网页展示所用版本及原件入口。模型输出未通过校验时网页继续展示本地结果与依据。

## 病例证据图谱与切片质检

`POST /document-verifications?include_graph=true` 随字段核验返回 `case_graph`。`nodes` 是切片、蜡块、样本与报告，`edges` 是带原件定位的关系，`traces` 保留完整路径和证据不足的断点。前端可用 `document_id`、`version`、`locator` 打开对应原件，标签文字框取 `field_evidence` 中的 `bbox_xywh_normalized`。`document_verification` 仍表示原字段核验结果，完整路径查 `traces[].report_paths`。

跨院交接表支持首行表头加数据行，也支持每一行交替填写字段名和字段值。完整交接行应有 `来源机构`、`原病理号`、`原蜡块号`、`接收机构`、`接收病理号`、`接收切片号`、`交接单号`。接收侧三项需与切片标签上证据充分的机构、病理号、切片号相符。原侧蜡块通过送检单和报告继续追溯。同一切片指向多个原院蜡块时保留冲突。已有交接表可继续查看原字段核验，新交接字段需对原件重新提取。

跨院证据缺失时，`case_graph.supplement` 提供待补资料角色、文件格式、所需字段和断点编号。以下路径相对于 `/api/v1/cases/{case_id}`。

核验响应同时保留两层结论。顶层 `field_verification` 是报告、送检单、交接清单和标签字段的局部比对结果，`graph_verification` 是图谱证据链结果。医生端的主结论依据后者，取值为 `cross_hospital_confirmed`、`same_hospital_confirmed`、`conflict` 或 `needs_review`。交接清单存在多行时，字段比对只读取图谱锁定的切片对应行，其他行仍保留在图谱原件证据中。这样同一张清单里的其他病例不会改变当前切片的核验结论。

1. 获授权的医生调用 `POST /document-verifications/graph-supplements`，请求体沿用资料核验的 `sources`。首次返回 `201`，相同资料选择和补件角色已有开放待办时返回 `200` 及现有待办。`graph_context` 记录原始资料版本和当时的图谱依据。
2. 患者上传资料或追加版本时带上 `issue_id`，再对该版本调用资料提取接口。可通过 `GET /issues/{issue_id}/submissions` 查看待办下收到的资料版本。
3. 医生调用 `POST /issues/{issue_id}/graph-recheck`，在 `sources` 中选择本待办补交的资料版本。系统保留未替换的原选资料。只有不同机构之间存在带交接单号的完整路径，且切片身份一致，才返回 `status=confirmed`。需要人工核对时返回 `needs_review`。医生查阅原件后，向同一接口提交相同 `sources`、上一次返回的 `evidence_sha256` 和 `confirmation`（包含 `submission_count` 及可选的 `note`），由系统重新核验并保存确认时的路径与证据版本。

先在 `backend` 执行 `alembic upgrade head`，本次本体审核方法元数据迁移版本为 `0023_ontology_method_metadata`。`mapping_candidates` 使用 `ontology-evidence-fusion/1.1` 对已审核别名、表头角色/实体词、Excel 邻接上下文、交接行结构与重复出现、HL7 FHIR R4 对齐及显式语义反证做多视角弱监督排序，返回 `support_score`、分差、正反证分解、备选字段和来源位置。分数表示证据点，不表示概率。分数低于 55 或前两名差距小于 12 时算法弃权；其余候选仍需管理员审核，永不自动发布。七类交接字段均映射到 FHIR R4 的 `Organization.identifier`、`Specimen.accessionIdentifier`、`Specimen.identifier` 或 `DocumentReference.identifier`。详细方法、阈值和评测要求见 [`pathology_kg/LOW_RESOURCE_ONTOLOGY.md`](pathology_kg/LOW_RESOURCE_ONTOLOGY.md)。

管理员通过 `GET /api/v1/admin/case-ontology/releases` 查询当前版本和发布历史。响应提供候选算法、弃权门槛和 HL7 FHIR 版本。通过同路径的 `POST` 审核并发布时，提交基于版本、变更说明和核对过的来源。服务端记录审核账号、发布时间、算法版本与 FHIR 版本。可用 `remove_headers` 在新版本撤下此前发布的扩展表头。发布保留历史版本，基线过期时返回 `409`。这些接口管理全站交接表映射，来源说明填写科室模板或规范出处。

```json
{
  "base_version": "relay-phase12/2",
  "summary": "核对科室交接模板中的接收方登记号",
  "aliases": [
    {
      "header": "接收方登记号",
      "field": "receiving_accession",
      "reference": "已核对的科室交接模板及具体条款或表头位置"
    }
  ]
}
```

病例核验默认使用最新发布版本。`mapping_version` 可指定历史版本，`compare_mappings=true` 与前一版本对比，也可用 `baseline_mapping_version` 选择基线。一次对比对两版使用同一组已保存的提取结果，返回关系与断点差异。历史提取记录中缺少新表头原始位置时，先重新提取该版 Excel，再用同一次请求对比。已有 `PATHOLOGY_KG_MAPPING` 配置可作为首次发布的基线。

医生调用 `POST /document-verifications/agent?include_graph=true` 时会使用新增的 MCP 工具 `query_document_review_graph`。工具使用当次核验票据，只返回临时编号和关系。部署时刷新 MCP 工具列表，在 Nexent 的 `pathology_document_review` 挂载该工具和更新后的 `pathology-document-verification` Skill，再发布 Agent。

### 病理交接规范知识库

用 `nexent/knowledge/pathology-standards.json` 重建「病理交接规范与证据」知识库。语料只包含公开规范、会诊空白表单的出处和中文释义，以及本项目如何使用这些信息。标准文档使用 `urn:pathology-standard:<目录版本>:<条目 ID>` 作为 Nexent 文档键。目录升级后写入新的版本化条目并保留旧记录，核验请求只允许搜索当前版本。规范原文链接保留在每条语料和返回引用中。目录 `pathology-standards/2` 包含 10 项。实际病例原件继续存放在病例系统，模型查询只使用当次票据和通用规范检索词。

1. 在目标 Nexent 创建独立知识库，配置可用的本地嵌入模型。本机使用 Ollama `nomic-embed-text`。向病例核验服务账号所在的组授予该库只读权限。
2. 在 `backend` 运行 `.\.venv\Scripts\python.exe -m app.index_pathology_standards <内部索引名> <有库编辑权限的邮箱>`，按提示输入密码。同步程序只新增未导入的版本键，不删除历史文档；核验时用精确文档白名单检索本目录版本，旧版本不会混入当前结果。
3. 导入 `nexent/pathology_document_review.zip`，或在现有 `pathology_document_review` 按工作流配置资料核验 MCP 工具和 `pathology-document-verification` Skill。把 `knowledge_base_search` 的默认范围绑定到新导入的规范库，设置混合模式和 Top 4。导出包保留原本地工具端点及资源映射，换环境后按实际 MCP 地址、持证服务账号、模型和知识库重新绑定。发布后使用网页上的「用 Nexent 核验」。
4. 固定同一批病例资料，验证响应有 `nexent.graph_action`、`nexent.standards_status=checked` 和 `nexent.standards`。后端将最终引用与本次检索事件中的文件名和正式 URL 比对，并检查条款是否适用于本次复核动作。未核验通过的规范引用不会出现在医生端。病例复核动作仍依据本地证据及规则，规范检索只补充依据。

诊断检索可在 `backend` 运行 `.\.venv\Scripts\python.exe -m app.evaluate_pathology_standards <内部索引名> <邮箱> --output ../outputs/病理规范检索评测.json`。结果保留题目、预期相关条目、实际前四条和排名指标。

切片质检依赖 OpenCV 和 NumPy。使用独立环境时可安装 `requirements-slide-quality.txt`。接口以下列路径作为后缀，前缀为 `/api/v1/cases/{case_id}/documents/{document_id}/versions/{version}`。支持归档为 `slide_image` 的 PNG/JPG 局部组织图，沿用病例权限。

| 方法与后缀 | 结果 |
|---|---|
| `POST /slide-quality` | 对指定版本执行质检并保存结果。重复调用复用相同版本和参数的结果。 |
| `GET /slide-quality` | 读取已保存的状态、覆盖率、疑似失焦比例及区域坐标。 |
| `GET /slide-quality/artifacts/{artifact}` | 读取 `overlay`、`focus_score_map`、`tissue_mask`、`checked_mask` 或 `suspected_defocus_mask`。 |

默认 `scale=unknown`。已知来自原分辨率或缩小后的图，分别使用 `scale=original` 或 `scale=downsampled`，查询时使用与执行时相同的参数。标记框为原编码栅格内的 `[x, y, width, height]`。结果保存在原件目录下的 `.slide-quality` 私有目录，每版资料分别保留。质检提示用于人工核对图像与补件，适用范围为单张局部图。

## Nexent 公开病例核验联调

发布 `pathology_evidence_review` 后，病理后端通过本机 Nexent 的 `/nb/v1/chat/run` 调用发布版本。使用普通角色的 API 服务账号，并为其所在的服务组授予「公开病理证据」库的只读权限。凭据可通过环境变量 `PATHOLOGY_NEXENT_API_KEY` 提供，本机联调也可从 `.local-mcp/nexent-runtime.key` 读取。联调依赖 `requirements-mcp.txt`。先启动 Nexent、本地模型和 `start-public-case-mcp.ps1`，然后在 `backend` 中运行：

```powershell
.\.venv\Scripts\python.exe -m app.nexent_review TCGA-A8-A09E
```

程序只接受 `.local-mcp/scope.json` 批准的公开病例。Nexent 调用病例证据 MCP 和知识库检索后，后端用 PostgreSQL 里的报告页锚点与 GDC 登记快照核对页码、共享样本、组织材料及切片编号。结果包含资料版本和 SHA-256、GDC 来源、Nexent 会话编号以及待人工复核结论。模型输出缺少字段、调用工具不完整或结论与来源不符时，`agent_status` 为 `unverified`，`claims` 仍可展示由数据库和 GDC 登记独立核实的事实。资料快照在运行期间变化时，程序退出并报告失败原因。

如需比较替代模型，先在 Nexent 模型库配置并检测，再在同一命令后加 `--model-id <模型 ID>`。后台入口只接受受批准的公开资料，可用相同病例校验华为云候选模型的工具调用、结构化结果及证据一致性。

### 医生端异步核验接口

在 `backend` 中执行 `alembic upgrade head` 更新至 `0019_case_agent_review_jobs`，再启动 API 和独立的任务进程。任务进程使用与 API 相同的 PostgreSQL 配置，可用 `--model-id <模型 ID>` 选择已在 Nexent 配置的推理模型。

```powershell
.\.venv\Scripts\python.exe -m app.nexent_review_worker
```

以下接口均以 `/api/v1/cases/{case_id}/agent-reviews` 为前缀，要求已登录并获得该病例授权的医生会话。公开资料范围由 `.local-mcp/scope.json` 和 `.local-mcp/cohort/*/scope.json` 声明。

| 方法与路径 | 行为 |
| --- | --- |
| `POST /` | 请求无正文，带 UUID 格式的 `Idempotency-Key`。首次创建返回 `202`、任务编号和 `Location`。重发同一个键返回原任务和 `200`。同一医生已有待处理任务时，新键返回 `409` 及正在运行或排队的 `job_id`。 |
| `GET /` | 列出当前医生在本次授权期间发起的任务，按时间倒序。支持 `offset` 和 `limit`。 |
| `GET /availability` | 返回 `available`，供医生病例页判断是否显示核验入口。 |
| `GET /public-evidence` | 读取当前病例的 GDC 登记、报告页码和切片原件版本。沿用病例授权，可在发起 AI 核验前查看。 |
| `GET /{job_id}` | 查询单个任务的状态、时间、结果及失败原因。网页可每 2 秒查询一次，进入 `completed` 或 `failed` 后停止。 |

状态为 `queued`、`running`、`completed` 或 `failed`。已完成的任务在 `result.claims` 中提供报告页码和两段登记编号，在 `result.document_evidence` 中提供原件 UUID 与版本供现有资料预览接口使用。模型证据校验状态在 `result.agent_status`，为 `unverified` 时可展示后台独立复算的事实和原因。登记差异作为医生复核提示，仍走原有医生确认流程。

完成的任务还返回 `result.recommendation`。后端根据已核对的 GDC 登记生成工作优先级、判断依据与补件草稿。编号对应段有差异时建议优先核对样本登记，编号一致时建议常规核对报告正文与切片。医生可打开原件、编辑草稿后显式发起补件。历史记录仍可查阅，历史结果和关联资料已更新的结果不提供补件快捷入口。

`POST /api/v1/cases/{case_id}/agent-reviews/{job_id}/handoff-draft` 将该次公开核验的已校验字段交给 Nexent 的 `pathology_public_handoff`。该 Agent 挂载 `pathology-handoff-draft`，当前使用华为盘古 2.1 Pro，提示词见 `nexent/handoff-draft-prompt.md`。后端核对当前医生授权、公开证据快照及返回的关键编号。医生可编辑草稿并自行选择原件引用，经确认后由原有交接接口生成正式清单。

### 导入 GDC 公开病例

从 `backend` 目录运行以下命令。导入程序复用已有公开示例的病例所属账号及其当前获授权医生。重复导入使用相同的病例和资料 ID，既有撤权也会保留。未提供的就诊日期在界面显示为缺失。

```powershell
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m app.import_gdc_cases ../outputs/gdc-pathology-public
```

带有报告、切片预览及 GDC 配对登记的病例支持 AI 资料核验。ML 原始清单里的报告与完整切片可在病例资料中查看或下载。

### 同步 Nexent 公开证据索引

使用有知识库编辑权限的 Nexent 项目账号，在 `backend` 运行下列命令，按提示输入密码。导入按 GDC 病例登记 URL 去重，索引内容来自批准病例的公开登记关系及文件标识。

```powershell
.\.venv\Scripts\python.exe -m app.index_gdc_knowledge <知识库内部索引名> <Nexent项目邮箱>
```

网页发起任务时按病例限定知识库文档范围。MCP 读取已归档的版本、报告页面及登记关系，模型结果仍用 PostgreSQL 和 GDC 登记快照独立复算。编号一致表示 GDC 登记的对应段一致，报告正文与切片的直接对应关系继续交由医生复核。

公开病例核验 Agent 使用 `nexent/skills/` 下的四份 Skill。流程入口 `public-pathology-review` 按 `pathology-evidence-inventory` 查询资料，通过 `pathology-registration-crosscheck` 检索并核对登记，交互请求可使用 `pathology-handoff-draft` 整理草稿。网页任务仍要求目录 MCP 与知识库两项工具调用及五个结构化证据字段。医生确认后的交接清单由病例系统根据已保存的意见和引用生成。

### 同步 Nexent 病理交接流程语料

项目流程语料位于 `backend/nexent/knowledge/handover`，由常规交接、缺件补交、蜡块关系冲突、新表头审核和标签遮挡复核五份资料组成。同步程序只读取这个目录里的 UTF-8 `.txt` 文件，不会将原件复制到工作区。每份文档必须在正文中标明“内部合成”“内部构造”或“内部测试”，同步时会把 `validation_scope=internal_test` 和内容 SHA-256 写入 Nexent 文档元数据，并在 E 盘语料目录生成清单。该清单用于复现和核对导入版本，不构成真实医院交接数据证明。

使用具备知识库编辑权限的 Nexent 账号，在 `backend` 目录执行：

```powershell
.\.venv\Scripts\python.exe -m app.sync_nexent_handover_corpus
```

程序会交互式读取邮箱和密码，不把密码写入命令行或项目文件。默认同步到当前本机的「病理交接核验案例」知识库；迁移到其他 Nexent 实例时，可传入新的知识库内部 ID，并用 `--corpus`、`--api` 指定语料位置和登录 API。程序以文件 URI 去重，只提交尚未完成索引的资料，随后轮询 Nexent 文件状态；全部成功后在 E 盘写入 `nexent-corpus-manifest.json`。若嵌入服务不可用，程序会报告失败并在 Nexent 文件清单出现失败状态时拒绝生成成功清单。

跨文档核验带图谱时，后端通过 Nexent 每次运行的 `tool_params` 同时限定行业标准库和内部流程库，并将可检索文档限定为标准目录 URL 与 E 盘五份流程语料的精确文件 URI。流程语料只有在 E 盘导入清单记录该知识库、Nexent 已索引完成且当前文件 SHA-256 与清单相同时才会进入检索允许列表。`pathology-document-verification` Skill 明确区分两类来源，标准条目只支持流程解释，内部语料只支持本项目操作提示。响应里的 `nexent.workflow_knowledge` 单列命中的流程来源、SHA-256 和 `internal_test` 范围，标准引用校验仍只接受本次检索命中的标准文件。

### 病例资料助手

`POST /api/v1/cases/{case_id}/assistant` 接收 `{"question":"登记编号有差异吗？"}`。获授权医生可在已开放核验的公开病例中使用。模型识别问题类型，后端根据登记快照组织答复、回填原件版本和页码。后端在发问与返回时都检查病例授权。每次提问独立运行，网页在助手抽屉中暂存对话记录。

Nexent 中发布 `pathology_case_assistant`，使用 `backend/nexent/case-assistant-prompt.md`，关闭记忆，并配置一个文本模型。本机当前使用 Qwen3。已开通盘古推理服务时，在 Nexent 模型库添加可用的推理端点，进行连通和生成测试，再设置 `PATHOLOGY_ASSISTANT_MODEL_ID` 为 Nexent 分配的模型 ID，重启工作台服务以选用该模型。可将 `PATHOLOGY_ASSISTANT_MODEL_LABEL` 设置为实际模型的展示名称。

发起时固定公开证据快照，执行前后复查。队列存入 PostgreSQL，重启后可继续领取排队任务。执行进程中断时，超过六分钟的运行任务会在后续领取时标为 `worker_lease_expired`，医生可用新请求键重试。病例授权撤回后，发起与读取均返回 `404`，进行中的任务也无法以旧授权写入可用结果。重新授权后可发起新任务。

### 医生悬浮 AI 助手

医生工作台右下角可打开独立问答窗口。`GET /api/v1/doctor/assistant` 返回模型名称，`POST /api/v1/doctor/assistant` 接收 `question` 和可选的 `history`，最多携带最近两轮 `{"question":"…","answer":"…"}`。两个接口均需要医生登录。问答只传送窗口内的文本，病例文件和患者档案由原有病例证据助手处理。

在 Nexent 发布 `pathology_doctor_assistant`，提示词见 `nexent/doctor-assistant-prompt.md`。该 Agent 关闭记忆、知识库和工具，使用与病例核验相同的 Nexent 服务账号配置。当前医生工作台配置为华为盘古 openPangu 2.1 Pro，Nexent 中的模型 ID 为 5。迁移时，在目标 Nexent 模型库添加并验证华为云 MaaS 模型 `openpangu-2.1-pro`，将 Agent 配置为该模型并发布。将 `PATHOLOGY_DOCTOR_ASSISTANT_MODEL_ID` 和 `PATHOLOGY_DOCTOR_ASSISTANT_MODEL_LABEL` 设为目标 Nexent 模型库分配的数字 ID 和显示名称，再重启工作台服务。华为云 API Key 配置在 Nexent 模型库中。

图片和 PDF 问答使用多 Agent 协同。`pathology_vision_observer` 由本机 Ollama `qwen3-vl:2b-instruct` 执行图片感知。Nexent 中独立发布的 `pathology_visual_evidence_review` 整理可见事实和不确定项，`pathology_domain_context` 解释病理资料接力场景，`pathology_safety_auditor` 审查来源支持、临床越界和隐私风险，最后由 `pathology_doctor_assistant` 综合生成医生可读答复。每个专项 Agent 都可以独立换模型。当前 Nexent 部署中模型 5（盘古 openPangu 2.1 Pro）已通过实际调用验证。已尝试将视觉证据和安全审计 Agent 改用模型 2（Qwen3 4B），但 Nexent 模型端点返回“无法访问模型服务”，所以已恢复到模型 5。文本问题走领域推理、安全审计和最终协调，不调用图像模型。Nexent 本地默认专项 Agent ID 为 9、10、11，可通过 `PATHOLOGY_DOCTOR_VISUAL_REVIEW_AGENT_ID`、`PATHOLOGY_DOCTOR_DOMAIN_AGENT_ID`、`PATHOLOGY_DOCTOR_SAFETY_AGENT_ID` 覆盖。模型分别由 `PATHOLOGY_DOCTOR_VISUAL_REVIEW_MODEL_ID`、`PATHOLOGY_DOCTOR_DOMAIN_MODEL_ID`、`PATHOLOGY_DOCTOR_SAFETY_MODEL_ID` 配置。Agent ID 和模型 ID 是不同配置，各 Nexent 安装环境须核对实际分配值。模型选择不限制为盘古，换模型前需要通过同一调用接口完成连通性和结构化输出验证。

### 医生助手 MCP 与 Skill 工作流

既有 `pathology_public_evidence` MCP 增加了两个只读工具。`lookup_pathology_standards` 从版本化的 `nexent/knowledge/pathology-standards.json` 按专题过滤条目，只返回原始来源、章节、URL 和适用说明。`audit_multimodal_answer_tool` 用规则检测潜在诊断/治疗措辞、未披露的不确定性和无效标准 ID。审计返回 `no_rule_findings` 只表示规则未命中，不表示临床结论获批。

领域、视觉和协调 Skills 要求标准主张必须来自该次 MCP 检索结果；安全 Skill 和协调 Skill 要求在候选答案上调用规则审计。后端跟踪每个 Nexent Agent 实际调用的 MCP 工具，并把调用名与会话 ID、模型和阶段耗时一同返回。MCP 未被调用时，对强制审计阶段按失败处理，不把提示词声明当作工具执行证据。

新增技能源文件位于 `nexent/skills/pathology-domain-context-review`、`nexent/skills/pathology-multimodal-safety-audit` 和 `nexent/skills/pathology-doctor-response-coordinator`。本机 Nexent Agent 9、10、11、6 已挂载相应 Skill 与 MCP 工具。平台 Skill Space 中的 9 份 Skill 已通过管理 API 更新；导出 Agent 4、6、7、8、9、10、11 后逐一核验，包内 Skill 内容与当前源文件哈希一致。视觉分析、领域解释、安全审计和最终答复各保留独立执行记录。

部署视觉 Agent 时运行 `ollama pull qwen3-vl:2b-instruct`，并保持 Ollama 监听 `127.0.0.1:11434`。可通过 `PATHOLOGY_DOCTOR_VISION_MODEL` 和 `PATHOLOGY_DOCTOR_VISION_MODEL_LABEL` 设置视觉模型及其展示名称。医生通过 `POST /api/v1/doctor/assistant/vision` 提交 multipart 附件 `image`、JSON 文本字段 `context` 和可选页码 `page`。支持 JPG、PNG 和 PDF，单个附件最大 8 MiB，PDF 每次渲染指定页（默认第 1 页）。响应包含实际 Agent、模型、耗时、Nexent 会话编号、工作流阶段、运行编号和上传文件名/PDF 页码。视觉输入仍由本地 Qwen3-VL 处理，盘古 Agent 获取文字观察及审计意见，因此本链路不宣称盘古直接接收图片。

### 可导入的 Nexent Skills 与执行链

Skill 源文件保存在 `nexent/skills/`。运行打包器可重建可在 Skill Space 上传的 ZIP，以及包含最新资料核验 Skill 的 Agent 导出包：

```powershell
python .\nexent\build_skill_packages.py
```

产物位于 `nexent/dist/skills/` 和 `nexent/dist/pathology_document_review_current.zip`。当前本机 Nexent 中 9 个 Skill 已更新，Agent 4、6、7、8、9、10、11 的导出包均已验证引用最新 Skill。工作流定义见 `nexent/workflows/pathology-agent-workflows.json`，按 Agent 列出必需 MCP 工具、条件工具、输出契约和服务端校验。迁移至其他 Nexent 实例时，需导入 Skill、挂载到对应 Agent 并重新发布。MCP 仓库只管理服务连接与工具目录，不会自动安装 Skill。

医生助手在 Nexent 协调 Agent 之后，后端会用 Streamable HTTP MCP 协议再次调用 `audit_multimodal_answer_tool`，将规则审计结果返回为 `mcp_audit`，并把“服务端 MCP 规则复核”写入 Agent 执行轨迹。涉及病理编号、标本关系、切片标签或跨院交接的问题，还必须在相关专科 Agent 的本次执行记录中实际调用 `lookup_pathology_standards`。缺少必需的工具调用或服务端终审不可用时，助手返回不可用状态，不会把未经审计的生成结果作为成功答复返回。

本机验收记录：Nexent readiness 返回 `ready`，Web 入口返回 HTTP 200；病理 MCP 的 `tools/list` 返回 7 个工具。标准检索和安全审计均通过 Streamable HTTP 协议调用。安全审计对诊断措辞、治疗建议、不确定性披露缺失和未知标准 ID 返回了风险项。新增的 `validate_document_review_decision` 按短时病例票据校验 Agent 候选决策、依据编号、图谱结果和一次性回执。它只返回接受状态、差异字段和规范化决策对象，不返回病例原始值。Nexent 的 `pathology_document_review` 已挂载该 MCP 工具并发布为版本 10；后端也将该工具调用列为 `checked` 状态的必需条件，随后仍会与自身计算结果再次比对。上述记录证明接口与规则执行链可运行，不等同于临床有效性验证或竞赛获奖保证。

Skill 更新后的公开病例 Agent 复跑中，一次返回 `evidence_checked`，MCP 与知识库工具均有调用记录；另一次因模型未按约定返回 JSON，被后端标记为 `unverified`，病例仍处于 `needs_human_review`。后端没有把格式错误的生成结果当作核验成功。该格式稳定性仍需继续优化和重复评测。
