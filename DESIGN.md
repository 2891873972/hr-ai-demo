# 设计

**HR_AI｜AI 招聘档案与流程跟进助手**  
依据已确认的 [SPEC.md](SPEC.md) · 设计待确认 · 2026-12-05

候选人确认的资料只录入一次。工作台、群摘要、在线台账与看板从同一条应聘记录取数。外部平台故障不撤销已经保存的业务决定。

本稿所有运行行为、性能和费用均为 **[未验证]**。末节列出验证所需的样例、权限与证据。设计确认前不安装依赖、不创建应用文件、不调用付费 API，也不向群或表格写入。

## 一、技术栈与决策边界

| 边界 | 本稿建议 | 理由与代价 |
|---|---|---|
| Ask First | Windows x64，独立 Python 3.12 CPU 环境，FastAPI 单进程服务，SQLite 本地文件 | 在现有电脑运行，免购服务器。只面向本机演示，不提供跨设备访问或多实例部署 |
| Ask First | 原生 HTML、CSS、JavaScript 模块，同源网页，原生条形图和数据表 | 免装 Node，不依赖 CDN。图表只做规格要求的岗位阶段、待办和 Offer |
| Ask First | 可见页面每秒查询一次看板版本，有变化才更新 | 省去长连接维护。有轮询开销，后台标签页可能被浏览器限速。以两个可见窗口测量 3 秒目标，后台恢复时立即刷新 |
| Ask First | 文字 PDF 直接解析，扫描页用 PaddleOCR 的 PP-OCRv5 移动版检测与识别模型，设备固定为 CPU | 免上传图片，不使用本地 GPU。首次须准备模型文件，复杂版面保留人工核对 |
| Ask First | 外部模型选 DeepSeek Flash 非思考模式，只发虚构文本 | 三类调用可单独计量。无密钥或断网时可手工处理，回放不能替代真实 AI 验收 |
| Ask First | 企业微信内部群机器人 Webhook 推送文本摘要，授权人员在本机工作台按编号处理 | 群里不嵌入审批按钮，不把本机地址当远程入口。无需监听聊天或配置公网回调 |
| Ask First | 腾讯文档优先接智能表格，按记录 ID 更新，普通在线表格是否适配另行确认 | 避免按易变行号覆盖备注。若现有表是普通表，保留该平台模拟入口，真实同步仍待验证 |
| Ask First | 本机角色会话、固定演示岗位、候选人按会话身份关联档案 | 可演示权限与多岗位。同一人换账号不自动合并，不接企业单点登录 |
| Always | 标识符命名、布局、私有辅助函数、测试数据命名 | 限已批准范围，不改变公开字段、权限或验收标准 |
| Never | 自动判定通过、淘汰或定薪，终面调用模型，处理真实简历，越权修改表格，泄露密钥 | 这些行为不属于首版。不得修改规格外文件、删除已有测试或安装清单外依赖 |

本稿各节新增的契约、限制和依赖均属 **Ask First**，随设计一并确认。确认后，变更公开契约、依赖或既有功能仍须先询问。真实平台目标和外发消息须有明确授权，设计确认不等于发送或公开发布许可。

## 二、文件结构与职责

除规格和本稿外，以下均为拟建文件。

- `HR_AI/`
  - `app/` — 服务与业务模块
    - `static/` — 同源网页
  - `tests/` — 自动化验证
    - `fixtures/` — 虚构样例及标注
  - `data/` — 本机运行数据
  - 根目录文件 — 依赖、Git 排除项及项目文档

| 目录或文件 | 职责 |
|---|---|
| `app/main.py`、`app/contracts.py` | 同源页面、路由、会话、请求和响应校验 |
| `app/store.py`、`app/schema.sql` | 事务、唯一约束、版本、审计和持久化队列 |
| `app/resume.py`、`app/ai.py` | 按页解析、字段来源核验、补问、摘要、API 成本预留 |
| `app/workflow.py`、`app/integrations.py` | 人工阶段变更、截止时间检查、平台发送和回读 |
| `app/static/{index.html,app.js,style.css}` | 候选人核对页、HR 工作台、看板、模拟群与台账 |
| `tests/`、`tests/fixtures/` | 单元和接口测试，虚构 PDF、图片、预标注答案以及单独标识的回放响应 |
| `data/` | 本地数据库、临时上传件与 OCR 模型。`incoming_resumes/` 存放 3 份主测试原件和供测试比对的 `primary_expected.json`。整个目录排除出 Git |
| `requirements.txt`、`.gitignore` | 锁定依赖，排除凭据、环境、运行数据与缓存 |
| `SPEC.md`、`DESIGN.md`、`PROGRESS.md`、`README.md` | 规格、设计、逐任务验证记录及安装、启动、测试、构建说明 |

## 三、数据与人工审批

### 保存规则

- 候选人编号绑定已登录的演示候选人，不用姓名做主键。上传先生成私有草稿，确认后才生成正式应聘编号。同一人在第二个岗位复用基本资料，分别记录意向、进度、负责人和待办。
- 每次确认写入一份带版本的资料快照。基本资料改动只影响今后新建或重新确认的应聘记录，已发摘要和已作决定不被静默改写。
- 业务变更在同一 SQLite 事务中核对权限和版本，写入状态、历史、待办、看板版本与待同步事件，然后提交。事务内不调用 OCR、模型或外部平台。
- 写操作按“用户＋请求编号”去重，保留请求摘要和返回结果。重放相同请求返回原结果。向同一应聘记录补交资料时，草稿另外绑定发起补充时的应聘版本，确认时重新比对。不同内容复用编号或两人竞争同一版本，后到者收到冲突和最新版本。网络重试不产生第二次决定。发送事件过时则标为 superseded，保留最新待同步版本。
- 统一保存 UTC 时间，页面按北京时间显示。截止时刻已到且仍待回复时生成待办。按“应聘编号＋截止时间＋待办类型”去重，延期、接受或拒绝均关闭旧待办。服务启动时补查，此后每 30 秒检查一次。

### 阶段与权限

| 当前状态 | 操作及操作者 | 生效条件与结果 |
|---|---|---|
| 草稿或待补充 | 候选人确认 | 姓名、应聘岗位有效，冲突已解决或标记选填项暂未提供。进入 HR 初筛，补充时沿用原应聘编号 |
| HR 初筛 | 授权 HR 推进、要求补充或结束 | 分别进入测评、待补充、已结束。邀请标为模拟 |
| 测评 | HR 登记结论 | 人工复核后进入人工初面或结束 |
| 人工初面 | HR 登记技术面和 HR 面反馈（技术面试官可代为登记），HR 确认 | 两份反馈齐全后可推进终面或结束 |
| 主管终面 | HR 或主管登记通过或结束 | 通过进入谈薪。该阶段不调用模型，也不把反馈送给模型 |
| 谈薪 | HR 确认意向并模拟发出 Offer，或结束 | 发出须有未来回复期限，进入待回复。不记录具体薪资 |
| Offer 待回复 | HR 登记明确接受、拒绝或延期 | 接受和拒绝为终态，延期须晚于当前期限且晚于现在。逾期不改变回复状态 |

所有动作以服务端会话角色和岗位授权为准。候选人只能操作本人资料，面试官与主管只看被分配岗位的必要信息。HR 可处理被授权岗位的记录。禁止前端直接设置阶段、操作者、负责人身份或外发目标。

## 四、接口契约

### 通用约定

接口前缀为 `/api`。除上传外使用 JSON。以下类型中字段默认必填，`?` 表示可省略，`T/null` 表示必填但可为空。未知字段拒收。`ID` 是服务端分配的非空字符串，`Time` 为带时区的 ISO 8601 字符串，`Version` 为非负整数，`Text` 为去空白后 1–500 字符。枚举取下列英文值。

会话使用服务端校验的演示账号和口令，口令由运行环境提供。会话标识写入 HttpOnly、SameSite=Strict Cookie。服务只监听本机，校验写请求来源。所有业务写操作携带 `Idempotency-Key`，值为客户端生成的 UUID。修改现有对象还必须提交 `version`。每个角色使用独立浏览器配置或会话演示。

### 共用数据类型

| 类型 | 字段或取值 |
|---|---|
| Role | candidate、hr、interviewer、manager |
| Stage | screening、supplement、assessment、first_interview、final_interview、negotiation、offer_pending、accepted、declined、closed |
| FieldKey | name、school、degree、major、direction、city、availability。应聘岗位另用 job_id，不能由求职方向推断 |
| Source | kind: text/ocr/answer/profile，page: 正整数/null，quote: Text，value: Text。简历来源须填页码 |
| Field | key: FieldKey，value: Text/null，state: extracted/missing/conflict/confirmed/withheld，sources: Source[]。多个冲突来源全部保留 |
| Draft | id: ID，version: Version，job_id: ID，application_id: ID/null，extraction_origin: api/replay/manual/null，step: queued/reading/extracting/questioning/review/error/confirmed，fields: Field[]，questions: Question[]，error_code: string/null |
| Question | key: FieldKey，prompt: Text，origin: api/replay/manual |
| Application | id: ID，job_id: ID，owner_id: ID，stage: Stage，version: Version，next_action: Text/null，updated_at: Time，offer: Offer/null |
| History | actor_id: ID，role: Role，action: string，from: Stage/null，to: Stage，at: Time，note: Text/null |
| Offer | batch: string，sent_at: Time，deadline: Time，status: pending/accepted/declined，answered_at: Time/null，simulated: true |
| Sync | id: ID，platform: wecom/tencent，mode: live/simulation，state: pending/sending/succeeded/failed/unknown/superseded，attempted_at: Time/null，error_code: string/null |
| Detail | application: Application，fields: Field[]，history: History[]，summary: Text/null，summary_origin: api/replay/null，summary_state: pending/ready/failed，sync: Sync[]。按角色过滤字段和历史条目 |
| LedgerRow | application_id: ID，job_title: Text，stage: Stage，owner_id: ID，updated_at: Time，remark: Text/null，version: Version |
| Dashboard | revision: Version，stages: {job_id: ID, stage: Stage, count: int}[]，todos: {application_id: ID, owner_id: ID, kind: string, due_at: Time/null}[]，offers: {batch: string, sent: int, accepted: int, declined: int, pending: int, overdue: int, rate: number/null}[]，simulated: true |

### 网页与服务端

| 方法和路径 | 输入 | 成功响应 |
|---|---|---|
| POST /session、DELETE /session | 登录用 account: Text、password: string，退出无正文 | 登录 200 {user_id: ID, role: Role}，退出 204 |
| GET /jobs | 无 | 200 {id: ID, title: Text}[]，限可见岗位 |
| POST /drafts | 查询 job_id: ID，正文为 PDF、PNG 或 JPEG 二进制 | 202 Draft。可见处理步骤，逐秒查询，终态停止 |
| GET /drafts/{id} | 无 | 200 Draft，限本人 |
| PATCH /drafts/{id} | version: Version，answers: {key: FieldKey, value: Text/null}[] | 200 Draft。null 表示选填项暂未提供，答案保存为候选人来源 |
| POST /drafts/{id}/confirm | version: Version | 200 Application，后续摘要和平台状态独立更新 |
| GET /applications | 可选查询 job_id: ID | 200 Application[]，仅返回授权范围 |
| GET /applications/{id} | 无 | 200 Detail |
| POST /applications/{id}/supplement | version: Version，仅本人且已被要求补充 | 200 Draft，关联原记录，带回待核项 |
| POST /applications/{id}/actions | version: Version，action: 下表枚举，其他参数按下表 | 200 Application |
| POST /applications/{id}/summary-retry | version: Version，仅初筛阶段且摘要失败，HR | 202 {state: "pending"} |
| POST /sync/{id}/retry | version: Version，指当前应聘版本，HR | 202 Sync。仅限明确失败且允许重试的事件 |
| GET /simulation | HR，无正文 | 200 {messages: {application_id: ID, body: Text, at: Time}[], rows: LedgerRow[]}，限模拟且在岗位授权范围内 |
| PATCH /simulation/rows/{id} | HR，id 为应聘编号，version: Version，remark: Text/null | 200 LedgerRow，仅编辑模拟表格备注，不回写应聘记录 |
| GET /dashboard | 可选查询 job_id: ID、batch: string、since: Version | 200 Dashboard。筛选条件不变且版本未变返回 204，切换筛选不传 since |

| action | 附加字段 | 对应业务 |
|---|---|---|
| invite、advance、accept、decline | 无 | 初筛邀请、初面推进、登记接受或拒绝 |
| request_info | keys: FieldKey[]，至少 1 项，note: Text | HR 指定需要重新核实的字段和原因 |
| assessment_pass、technical_feedback、hr_feedback、final_pass、close | note: Text | 测评结论、两类初面反馈、主管结论、人工结束，均受阶段表约束 |
| issue、extend | deadline: Time，note: Text | 谈薪意向确认并模拟发出，或延期并记录原因 |

错误统一为 `{code: string, message: string, latest_version: Version/null}`。未登录 401，无权 403，不存在 404，版本或阶段冲突 409，超限 413，格式不支持 415，数据不合法 422。异步失败写入对应状态，网页显示原因及可用的补录或重试操作。错误信息不回显口令、原始文件或供应商响应。

### 内部模块与 AI 输出

| 模块 | 输入 | 输出与检查 |
|---|---|---|
| 简历解析 | file: bytes，mime: string | Page[]，每页含 page: 正整数、kind: text/ocr、text: string、elapsed_ms: 非负整数 |
| 字段提取 | pages: Page[] | 模型返回 {items: {key: FieldKey, value: Text, page: int, quote: Text}[]}。服务端逐项核对页码、片段存在且包含取值，再构造 Field[]。同一字段出现不同值时标为冲突，未提及项留空，不从学校所在地推断意向城市 |
| 补问 | issues: {key: FieldKey, reason: missing/conflict/requested, values: Text[]}[] | 模型返回 {questions: {key: FieldKey, prompt: Text}[]}。键集合必须与待核字段一致，无重复。到岗时间未提及时也逐条追问，候选人可标记暂未提供；HR 仍可单独请求 |
| 摘要 | facts: {id: ID, key: FieldKey, value: Text}[]，job_title: Text | 模型选择并排列有来源的短句，返回 {clauses: {fact_id: ID, phrasing: brief/full}[]}。程序按句式填入已确认的原值，附应聘编号、岗位和固定待办。未授权事实、漏写已确认的意向城市或重复引用均拒绝 |
| 同步 | event_id: ID，application_id: ID，version: Version，platform: wecom/tencent，mode: live/simulation | Sync。真实与模拟模式在创建事件时固定，切换配置不重放旧消息 |

**文件边界。** 先校验格式签名、实际字节数、加密状态和全部页可读性，再调用付费模型。上限 10 MiB、5 页。非空可读文字页跳过 OCR，无可读文字的页渲染后识别。混合 PDF 逐页决定。单张解码图像拟限 2,500 万像素，文本拟限 20,000 字符，超限明确报错，不静默截断。识别为空时保留人工补录入口。临时文件在处理结束时清理，重启时清理遗留文件。单页同时有文字和图片时可能漏掉图片里的字段，核对页提示这一限制。

**来源与隐私。** 仅接收虚构材料，提交前明确提示。姓名只在个人核对和授权档案中显示。群摘要限岗位及已确认的学校、学历、专业、方向、城市和到岗信息。为防止自由文本夹带姓名、电话或薪资，群摘要仅使用经过核对的演示词表值，其他值保留在档案并提示人工核对。存在必需但不可推送的值时停止推送，禁显字段不得发送。模型不能调用业务动作或平台工具。摘要允许的句式有限，以便逐句追溯。每个 AI 结果标明真实 API、回放或人工来源。

**进度与失败。** OCR 串行在后台执行，模型和平台请求独立于网页响应。草稿页显示实际步骤，不估算百分比。后台写回必须匹配草稿或快照版本。单次模型调用超时设为 45 秒，网络不明、模型返回空白、截断或校验失败均不自动重试。保留可核对字段，候选人可手填。摘要失败不推送，授权 HR 可重试。模型账本注明用途与应聘或草稿编号，推进前取消该记录尚未发起的旧摘要请求。队列重启后将未完成草稿标为失败并提示重新上传或补录，外发中的事件改为待核实。

### 模型预算

- 采用服务端 HTTPS 请求，模型名 `deepseek-flash`，显式关闭思考模式，JSON 输出，无联网工具。提取输出最多 2,048 tokens，补问和摘要分别最多 512 tokens。拒绝跳转，不启用隐式重试。
- 按官方列出的 1M 上下文保守取 1,048,576 个输入 tokens，预留价按每百万输入 2 元、输出 8 元。每次提取最多预留 **2.113536 元**。这个数是发请求前暂时占用的额度，实际费用须看账单。开通真实调用前复核模型、上下文和最高价，任一不明或变更则暂停调用。
- 总预算以整数微元保存。单个事务内检查已结算保守费用、未结算预留和本次预留的合计不超过 10,000,000 微元。预留成功后才能请求。重试单独计入，服务重启和样例重置不清空账本。
- 有有效用量时按实际 tokens 和上述最高单价结算，释放多余预留。输出不合格仍计费。超时、崩溃或缺用量时保留全部预留，待账单核实。记录调用编号、用途、模型、模式、用量、耗时、预留与结果，不记录密钥或完整提示词。
- 预算约束仅覆盖本 Demo。真实账单、计价变化和账号其他调用 **[未验证]**，须用独立凭据或可归因的调用明细核对。

### 群推送、台账和看板

**企微。** 仅候选人确认且摘要通过校验后创建推送。每个确认版本最多一个发送事件。发出前复查审批阶段和版本，旧摘要停止投递。成功须有平台成功回执，联调验收另需在群内核对。超时或回执丢失标为 unknown，交 HR 查群，不自动补发。

**腾讯文档。** 由程序通过腾讯文档 MCP 调用智能表格查询、新增、更新工具。平台凭据和目标表只保存在服务端。首次按应聘编号检查全部匹配记录，0 条新增、1 条更新、超过 1 条停止写入。保存 record_id，每次写前核对编号，按应聘编号串行处理。系统只写编号、岗位、阶段、负责人、更新时间，HR 备注不进入更新载荷。写后回读，核对系统字段和备注，发现备注变化只报告，不覆盖。回执不明先查表确认，无法判断则保留 unknown。模拟台账同样保留独立的备注列。

**看板。** 以本地已提交事务为准。岗位分布按应聘编号计数。按北京时间发出日期分批，延期不更改原批次。接受率为同批已接受数除以已发出数，值为 0–1，显示为百分比。分母为零返回 null，显示“暂无数据”。逾期是待回复的子集。所有招聘样例及模拟 Offer 单独标示，真实 API 或平台联调不会把样例变为真实业务数据。

## 五、依赖清单

| 直接依赖 | 用途 |
|---|---|
| fastapi、uvicorn、pydantic 2.x | HTTP 服务、同源页面和严格契约校验 |
| httpx | 模型及平台 HTTPS 请求、超时控制和接口测试 |
| pypdfium2、Pillow、numpy | PDF 文字读取与页面渲染，图片解码和 OCR 输入数组 |
| paddleocr 3.x、paddlepaddle 3.x CPU | 移动版中文 OCR 推理。不装 GPU 版或可选的文档分析套件 |

数据库、后台队列、时间、日志与单元测试采用 Python 标准库。上传使用二进制正文，无需表单解析包。腾讯文档连接只实现所需 MCP 握手、工具发现和调用，不把凭据交给模型。

**[未验证]** 上述依赖组合在 Windows x64 的可安装版本及模型文件尚未验证。安装前列出完整版本和传递依赖供确认，以干净环境启动、CPU 推理、接口测试结果作为锁定依据。已有 Anaconda 和 paddle 环境保持不变。

## 六、风险、权衡与验证证据

| 规格 | 需要保留的证据 | 通过条件 |
|---|---|---|
| F1 | 用户提供的 3 份文字 PDF、预标注答案、逐页路径、CPU 配置、耗时和人工纠正前的输出 | 每份 5 个履历字段合计至少 14/15 正确，页首城市 3/3 正确预填待确认，文字页 OCR 调用 0 次。专项回归检查扫描 PDF、PNG 和 3 个缺项留空 |
| F2 | 专项样例中 3 个缺项和 1 个城市冲突的问答，确认前的事件记录 | 4/4 个问题指向待核字段，重复追问和确认前推送均为 0 |
| F3 | 同人两岗、同名两人和单岗变更的记录对照 | 同人 1 份档案、2 条应聘，跨岗误改和同名误合并均为 0 |
| F4 | 三张摘要逐句溯源，重复、并发和越权审批结果 | 每份确认资料 1 张摘要，无来源事实与禁显字段均为 0。竞争同一版本仅 1 次生效，越权 0 次 |
| F5 | 从测评至 Offer 的完整历史、两类初面反馈、终面调用账本 | 禁止跳过人审，终面模型调用 0 次，邀请和发出均标模拟 |
| F6 | 同机双窗口对照提交时间与页面渲染时间，群回执、目标表回读和备注对照 | 5 次合法变更各 ≤3 秒，台账新增、更新各 ≤30 秒，始终 1 行且备注不变 |
| F7 | 同批 4 份模拟 Offer，固定测试时间、重复检查和延期记录 | 接受 1、拒绝 1、待回复 2，其中逾期 1，接受率 25%。检查 3 次仅 1 个逾期待办，延期后旧待办关闭 |
| F8 | 三种用途的脱敏调用明细、账单，预算边界、缺用量、并发预留及重启测试 | 每种至少 1 次真实成功，合计 ≤10 元。超预算或无法估算时请求数为 0 |

### 未验证项与确认条件

- **业务提效 [未验证]**。同一人用同一批 3 份资料手工和辅助建档，分别记录人工用时、核对纠错次数、遗漏数、等待时间。已确认字段的 HR 重录次数应为 0。只报告样例差值。
- **外部平台 [未验证]**。分别需要授权的企微测试群、腾讯文档测试表类型与编辑权限。未联调的平台显示“模拟”，不报告真实送达。普通在线表格格式与并发编辑方式不明，不能用智能表格测试结果代替。
- **环境与交付 [未验证]**。需要在目标机验证依赖、模型文件与外网连通性。GitHub 只交付代码和说明。仓库地址、可见性及具体提交截止时间尚未提供。
- **故障恢复 [未验证]**。注入网络超时、断网、进程重启、重复请求、恶意简历指令和平台回执丢失，核对状态、历史、预算及外发次数。单机服务关闭期间无法即时提醒，重启后补查。

### 官方资料

- [PaddleOCR 通用文字识别与设备参数](https://www.paddleocr.ai/main/version3.x/pipeline_usage/OCR.html)
- [DeepSeek 模型与价格](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/) · [对话补全与 JSON 输出](https://api-docs.deepseek.com/zh-cn/api/create-chat-completion)
- [企业微信群机器人 Webhook](https://cloud.tencent.com/document/product/1759/128391)
- [腾讯文档团队 MCP 工具说明](https://developer.cloud.tencent.com.cn/mcp/server/11803)

官方资料用于选择接口。项目是否可用，以实际运行和平台回执为准。
