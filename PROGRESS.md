# HR_AI 开发任务与验证记录

已确认 [规格](SPEC.md)、[设计](DESIGN.md) 和任务列表。**完成 1/18。T2 环境验收通过，提交待核验。** 完整招聘流程仍为 **[未验证]**。演示只用虚构数据。

## 执行约定

- 每项完成后停下等确认。T1 只解析依赖，T2 在版本清单确认后才安装。
- 每项均可更新本文件。修改范围以该项所列文件为限，目录范围仅含设计列出的文件或该项样例。开始前列出具体文件名。一次任务一次本地提交，格式为 `[T编号] 一句话描述`。公开仓库、推送代码、发送群消息和写在线表格均需对应授权。
- 每项保留验证命令、原始输出、改动摘要与状态。验证通过并核对本地提交后报告提交号。输出中不得包含密钥或真实个人信息。未通过或缺证据时不勾选。
- 从项目根目录运行命令。T2 起 `python` 指独立环境的解释器。在 PowerShell 中先运行 `conda activate D:\pythonDemo\HR_AI\.venv`。项目解释器是 `.\.venv\python.exe`。单项测试必须实际发现并运行用例，输出 `OK`，失败、错误和跳过均为 0。需要浏览器、人工或平台证据的项目还须执行表述的手工步骤。
- 全套离线测试命令为 `python -m unittest discover -s tests -v`。所有自动化测试默认禁止外发，真实 API 验收和真实平台联调分别计数。
- T14–T16 相互独立。缺权限、网络或账单时保留对应项为 **[未验证]**，可在你确认后继续无此依赖的任务。T18 可交付注明限制的版本，不表示全部验收通过。

## T1 验证记录 · 2026-12-05

**状态：通过。** 已核对环境、依赖清单、忽略规则和首次本地提交 `7bd07e5`。

### 环境与依赖

使用 `D:\Anaconda3\python.exe`（3.12.7，win-amd64），只读加载本机现有 pip 25.3。通过 PyPI 执行以下参数的解析，解析报告存于临时目录。

```text
--isolated --disable-pip-version-check install --dry-run --ignore-installed --only-binary=:all: --retries 2 --timeout 20 --index-url https://pypi.org/simple --report <临时报告路径> fastapi uvicorn pydantic>=2,<3 httpx pypdfium2 Pillow numpy paddleocr>=3,<4 paddlepaddle>=3,<4
```

根据报告递归核对当前平台下生效的依赖、可选组、版本约束、Python 要求与 wheel 标签。逐项比对 [requirements.txt](requirements.txt) 和报告，并用 pip 重新解析清单。基础环境已安装包名称与版本列表在解析前后摘要相同。以下为核对输出。

```text
GRAPH_OK requested=9 transitive=68 packages=77
Base package inventory unchanged: True
Project environment created: False
Windows-compatible wheel tags and SHA-256 entries: 77
Direct dependencies: 9
GPU packages: 0
SPEC.md unchanged
DESIGN.md unchanged
```

| 直接依赖 | 版本 |
|---|---|
| fastapi | 0.165.1 |
| httpx | 0.29.0 |
| numpy | 2.3.5 |
| paddleocr | 3.8.0 |
| paddlepaddle | 3.3.1 |
| pillow | 13.0.0 |
| pydantic | 2.14.4 |
| pypdfium2 | 5.15.2 |
| uvicorn | 0.55.0 |

安装包数 0。清单的 SHA-256 来自索引，安装文件内容、库导入与推理均为 **[未验证]**。T2 须实际安装并运行依赖检查、CPU 检查，T6 用样例验证识别。

### OCR 模型

在项目目录和已存在的 PaddleX、Hugging Face、本机模型目录下检查 PP-OCRv5 缓存。用户目录下 `.paddlex/official_models` 有 `PP-OCRv5_server_det` 和 `PP-OCRv5_server_rec`，两者均有 `inference.json`、`inference.pdiparams`、`inference.yml`。本轮未加载或替换它们。

```text
Mobile model dirs: 0
```

T2 需要准备 `PP-OCRv5_mobile_det`、`PP-OCRv5_mobile_rec` 各自的模型、参数和推理配置。检查范围外是否另有副本 **[未验证]**，如已有可提供所在目录。

### 本地仓库

执行 `git init -b main`、`git check-ignore data/demo.db .env .venv/`、`git add -- .gitignore SPEC.md DESIGN.md PROGRESS.md requirements.txt`。原始输出如下。

```text
Initialized empty Git repository in D:/pythonDemo/HR_AI/.git/
data/demo.db
.env
.venv/
fatal: Unable to create 'D:/pythonDemo/HR_AI/.git/index.lock': Permission denied
```

首次暂存因仓库写权限受限返回 128。用户随后在本机 PowerShell 完成提交。更新本记录前，在项目目录依次运行 `git --no-optional-locks status -sb`、`git log -1 --format='%h %s' --name-only`、`git rev-list --count HEAD`、`git check-ignore data/demo.db .env .venv/`，输出如下。

```text
## main
7bd07e5 [T1] 核对开发环境并锁定 CPU 依赖清单

.gitignore
DESIGN.md
PROGRESS.md
SPEC.md
requirements.txt
1
data/demo.db
.env
.venv/
```

主分支只有 1 条提交，文件列表与 T1 范围一致。核验时工作区干净，未配置远程。本段记录及 T1 勾选在提交后补写，不在 `7bd07e5` 中。

### 文件变更

- `.gitignore` 排除运行数据、环境、凭据、日志和缓存，保留虚构测试文件。
- `requirements.txt` 列出 9 项直接依赖和 68 项传递依赖，标注来源、锁定版本、wheel 文件名及哈希。
- `PROGRESS.md` 登记检查证据、首次暂存失败及后续提交核验结果。规格与设计原文保持不变。

## T2 验证记录 · 2026-12-05

**环境验收通过，提交待核验。** 用户创建项目内的 Conda 环境、安装依赖并下载解压模型。本次仅验证和记录，未重装依赖。环境、压缩包、解压文件和模型缓存均不纳入 Git。

### 依赖与文件

运行 `python -m pip check`，比对已安装版本与清单。读取两套模型各自的 inference.json、inference.pdiparams、inference.yml 并核对 SHA-256。比对对象是用户下载的本地 TAR，未验证发布方签名。导入 paddle、paddleocr、pypdfium2、fastapi 并查询 CUDA 编译状态及运行设备。输出如下。

```text
No broken requirements found.
D:\pythonDemo\HR_AI\.venv\python.exe 3.12.16
Pinned dependencies: 77/77
PP-OCRv5_mobile_det_infer SHA-256 matches local TAR: 3/3
PP-OCRv5_mobile_rec_infer SHA-256 matches local TAR: 3/3
INFO: Could not find files for the given pattern(s).
D:\pythonDemo\HR_AI\.venv\Lib\site-packages\paddle\utils\cpp_extension\extension_utils.py:712: UserWarning: No ccache found. Please be aware that recompiling all source files may be required. You can download and install ccache from: https://github.com/ccache/ccache/blob/master/doc/INSTALL.md
  warnings.warn(warning_message)
False
device: cpu
```

### CPU 中文识别

在内存中用微软雅黑绘制一行文字，指定本地模型路径和 CPU，使用 2 个线程，关闭 MKL-DNN、方向分类与图像矫正。测试进程拦截 Python 层对外连接。未上传图片，未调用大模型。输出节选如下。

```text
expected: 求职意向城市南京
recognized: 求职意向城市南京
exact_match: True
init_s: 2.44 predict_s: 0.35
```

单次识别用时不含模型初始化。完整简历的文字及字段准确率 **[未验证]**，需要 T6 与 T14 的预标注样例。可选编译缓存 ccache 的缺失警告未阻止识别。

### 环境隔离与 Git

使用 `git check-ignore` 检查环境和两个模型路径。原有 paddle 环境的 Python、PaddleOCR、GPU 版 PaddlePaddle 版本与此前核对一致。输出如下。

```text
.venv/python.exe
data/PP-OCRv5_mobile_det_infer/inference.json
data/PP-OCRv5_mobile_rec_infer/inference.json
Existing paddle env: 3.10.18 3.1.0 3.1.0
```

本次需入库的文件仅为本进度记录，含 T1 提交核验和 T2 环境验收。T3 未开始。

当前会话执行 `git add -- PROGRESS.md` 返回 128，尚未生成 T2 提交。需在本机完成提交后核对标题及文件清单。

```text
fatal: Unable to create 'D:/pythonDemo/HR_AI/.git/index.lock': Permission denied
```

## 任务列表

### 开发环境与数据

- [x] **T1 核对开发环境与依赖清单**（项目准备，无前置任务）
  - 改动范围为 .gitignore、requirements.txt。首次本地提交同时收录已确认的 SPEC.md、DESIGN.md，二者不改内容。
  - 验证时检查 Python 版本，解析 Windows x64 的依赖版本与依赖关系，列出已有 OCR 模型及还需下载的文件。核查 Git 仓库和提交身份，初始化本地仓库后运行 `git check-ignore data/demo.db .env .venv/`。
  - 验收要求 — 3 个路径全部列出，直接依赖与设计一致，传递依赖及版本可核对，安装包数为 0。若解析或本地提交受阻，记录原始错误，不编造版本或提交。

- [ ] **T2 建立独立 CPU 环境**（F1，依赖 T1）
  - 改动范围为 独立 .venv/ 和 data/ 模型缓存，不纳入 Git。
  - 验证时先确认依赖版本，再按清单安装。运行 `python -m pip check` 和 `python -c "import paddle, paddleocr, pypdfium2, fastapi; print(paddle.is_compiled_with_cuda())"`，检查检测、识别模型文件。
  - 验收要求 — 依赖检查输出 `No broken requirements found.`，CUDA 检查输出 `False`，两套模型均可读取。既有 paddle 环境保持不变。

- [ ] **T3 固定样例和答案**（F1、F2，依赖 T2）
  - 改动范围为 tests/fixtures/、tests/test_fixtures.py。
  - 验证时运行 `python -m unittest discover -s tests -p test_fixtures.py -v`，核对下列结果。
  - 验收要求 — 文字 PDF、扫描 PDF、PNG 共 3 份，各含 5 个目标字段和 1 个缺项。另有 1 个城市冲突。逐份人工核对标注并记录样例摘要值。后续识别不能读取标准答案。

- [ ] **T4 实现数据契约、版本与事务**（F3、F4，依赖 T2）
  - 改动范围为 app/contracts.py、app/schema.sql、app/store.py、tests/test_store.py。
  - 验证时运行 `python -m unittest discover -s tests -p test_store.py -v`，核对下列结果。
  - 验收要求 — 同人两岗为 1 份档案、2 条应聘。同名不同人不合并。两次竞争写入仅 1 次生效，旧快照不变，事务失败无残留记录。

- [ ] **T5 实现角色登录与岗位授权**（F3、F4，依赖 T4）
  - 改动范围为 app/main.py、app/store.py、tests/test_auth.py。
  - 验证时运行 `python -m unittest discover -s tests -p test_auth.py -v`，核对下列结果。
  - 验收要求 — 4 种角色分别登录。未登录返回 401，跨岗位或冒用他人档案返回 403，退出后旧会话失效。

### 简历识别与 AI 建档

- [ ] **T6 实现按页解析与 CPU OCR**（F1，依赖 T3）
  - 改动范围为 app/resume.py、tests/test_resume.py。
  - 验证时运行 `python -m unittest discover -s tests -p test_resume.py -v`，核对下列结果。
  - 验收要求 — 真实读取 3 份样例，记录逐页路径与耗时。文字页 OCR 调用 0 次，扫描页和 PNG 走 CPU。空、损坏、加密、超过 10 MiB 或 5 页的文件拒收，付费请求 0 次。

- [ ] **T7 实现模型调用预算与账本**（F8，依赖 T4）
  - 改动范围为 app/ai.py、app/store.py、tests/test_budget.py。
  - 验证时运行 `python -m unittest discover -s tests -p test_budget.py -v`，核对下列结果。
  - 验收要求 — 用模拟响应检验并发、重试、超时、缺用量和重启。已结算额加预留额不超过 10 元。无法确认价格或超预算时发出请求 0 次，超时预留不丢失。

- [ ] **T8 实现字段提取、补问和摘要**（F1、F2、F4，依赖 T3、T6、T7）
  - 改动范围为 app/ai.py、tests/fixtures/、tests/test_ai.py。
  - 验证时运行 `python -m unittest discover -s tests -p test_ai.py -v`，核对下列结果。
  - 验收要求 — 回放 3 个缺项和 1 个冲突，4/4 问题指向待核字段。伪造来源、禁显字段、空白或截断响应均被拦截。回放结果标明来源。

- [ ] **T9 完成候选人建档与核对页**（F1–F4，依赖 T5、T8）
  - 改动范围为 app/main.py、app/store.py、app/static/、tests/test_intake.py。
  - 验证时运行 `python -m unittest discover -s tests -p test_intake.py -v`，核对下列结果。
  - 验收要求 — 浏览器上传、查看进度、补答、修正并确认。确认前正式建档和推送均为 0 次，重复确认仅生成 1 条应聘。预置待补充状态，补交资料沿用原编号，失败可人工补录。

### 审批、跟进与看板

- [ ] **T10 实现 HR 初筛与人工面试流转**（F4、F5，依赖 T9）
  - 改动范围为 app/workflow.py、app/main.py、app/store.py、tests/test_workflow.py。
  - 验证时运行 `python -m unittest discover -s tests -p test_workflow.py -v`，核对下列结果。
  - 验收要求 — 推进、补资料、结束均留痕。并发初筛仅 1 次生效。两类初面反馈缺一不能推进，终面仅主管能决定，模型调用 0 次。

- [ ] **T11 实现 Offer、截止提醒与统计**（F5、F7，依赖 T10）
  - 改动范围为 app/workflow.py、app/main.py、app/store.py、tests/test_offer.py。
  - 验证时运行 `python -m unittest discover -s tests -p test_offer.py -v`，核对下列结果。
  - 验收要求 — 固定测试时钟，同批 4 份模拟 Offer 为接受 1、拒绝 1、待回复 2，含逾期 1，接受率 25%。检查 3 次只有 1 项逾期待办，延期关闭旧待办。空批次显示暂无数据。

- [ ] **T12 实现平台适配与模拟台账**（F4、F6，依赖 T9、T10）
  - 改动范围为 app/integrations.py、app/store.py、app/main.py、tests/test_sync.py。
  - 验证时运行 `python -m unittest discover -s tests -p test_sync.py -v`，核对下列结果。
  - 验收要求 — 用模拟平台回执检查 Webhook 和智能表格请求。新增再更新只有 1 行，HR 备注不变，回执不明不盲目重发，旧版本停止投递，平台失败不撤销本地决定。真实外发 0 次。

- [ ] **T13 完成 HR 工作台与看板**（F4–F7，依赖 T10、T11、T12）
  - 改动范围为 app/static/、app/main.py、tests/test_dashboard.py。
  - 验证时运行 `python -m unittest discover -s tests -p test_dashboard.py -v`，核对下列结果。
  - 验收要求 — 打开两个可见窗口，连续做 5 次合法变更。保存至第二窗口呈现的 5 次耗时各 ≤3 秒。核对岗位分布、待办、Offer 和模拟标识，逐项记录读数。

### 真实调用与平台联调

- [ ] **T14 验收真实模型效果和费用**（F1、F2、F4、F8，依赖 T8、T9）
  - 改动范围为 仅进度文档和本机运行数据。
  - 在预算账本启用、平台外发关闭的情况下，真实运行 3 份样例和城市冲突案例。手工对照预标注答案、逐句核对摘要及供应商账单。
  - 验收要求 — 纠正前至少 14/15 个已知字段正确，缺项 3/3 留空，补问 4/4 正确，3 张摘要均可逐句溯源，禁显字段 0 项。三类 API 各至少 1 次真实成功，账单总额 ≤10 元。缺账单则费用仍标 [未验证]。

- [ ] **T15 验收企微测试群推送**（F4、F6，依赖 T12、T13）
  - 改动范围为 仅进度文档和本机运行数据。
  - 仅在明确授权的内部测试群，确认 1 份虚构档案，重复提交同一请求，检查平台回执和群内实际内容。
  - 验收要求 — 群里恰好 1 张摘要，应聘编号与工作台一致，无禁显字段。未授权或无群内证据时，真实推送标 [未验证]。

- [ ] **T16 验收腾讯文档智能表格同步**（F6，依赖 T12、T13）
  - 改动范围为 仅进度文档和本机运行数据。
  - 验证时仅在授权测试表新增 1 条应聘，写入测试备注，变更阶段。分别计时并回读两次，核对系统列和备注。
  - 验收要求 — 新增、更新各 ≤30 秒。编号、岗位、阶段、负责人和时间一致，仍是 1 行，手填备注不变。没有权限或只有普通表格时，标 [未验证]。

### 回归与交付

- [ ] **T17 回归与提效实测**（F1–F8、业务提效，依赖 T13）
  - 改动范围为 tests/test_regression.py。
  - 验证时运行 `python -m unittest discover -s tests -p test_regression.py -v`，核对下列结果。
  - 验收要求 — 另运行全套离线测试。复现上传补问、并发审批、同步失败重试、Offer 逾期后接受 4 个场景。同一人对 3 份样例分别手工和辅助建档，记录人工用时、纠错、遗漏、等待时间及模式。HR 对已确认字段重录 0 次。无人工计时则提效仍标 [未验证]。

- [ ] **T18 整理交付与复现说明**（交付，依赖 T13、T17）
  - 改动范围为 README.md。
  - 验证时在干净环境按 README 的安装、启动、测试、构建说明操作。运行全套离线测试，检查 Git 跟踪文件与逐任务提交历史。
  - 验收要求 — 网页可打开，离线测试通过，无密钥、数据库或真实简历入库。说明无需前端编译，附完整招聘流程方案、演示路径、实测结果和未验证项。T14–T16 的真实验收状态逐项列出。
