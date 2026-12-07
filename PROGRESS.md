# HR_AI 开发任务与验证记录

已确认 [规格](SPEC.md)、[设计](DESIGN.md) 和任务列表。**已完成并核对 18/21 项。** 完整招聘流程仍为 **[未验证]**。演示只用虚构数据。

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

核验 T1 时主分支只有 1 条提交，文件列表与 T1 范围一致。核验时工作区干净，未配置远程。本段记录及 T1 勾选在提交后补写，不在 `7bd07e5` 中。

### 文件变更

- `.gitignore` 排除运行数据、环境、凭据、日志和缓存，保留虚构测试文件。
- `requirements.txt` 列出 9 项直接依赖和 68 项传递依赖，标注来源、锁定版本、wheel 文件名及哈希。
- `PROGRESS.md` 登记检查证据、首次暂存失败及后续提交核验结果。规格与设计原文保持不变。

## T2 验证记录 · 2026-12-05

**状态：通过。** 已核对本地提交 `27d399c`。 用户创建项目内的 Conda 环境、安装依赖并下载解压模型。本次仅验证和记录，未重装依赖。环境、压缩包、解压文件和模型缓存均不纳入 Git。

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

首次暂存时，`git add -- PROGRESS.md` 返回 128。以下是当时的错误。

```text
fatal: Unable to create 'D:/pythonDemo/HR_AI/.git/index.lock': Permission denied
```

用户随后在本机完成提交。补写本段前运行 `git --no-optional-locks status -sb`、`git log -2 --format='%h %s'`、`git show --format= --numstat HEAD`、`git diff --check HEAD^ HEAD`、`git ls-files` 和前述忽略规则检查。输出如下。

```text
## main
27d399c [T2] 验证 Conda 环境和 CPU OCR 模型
7bd07e5 [T1] 核对开发环境并锁定 CPU 依赖清单
76	6	PROGRESS.md
.gitignore
DESIGN.md
PROGRESS.md
SPEC.md
requirements.txt
.venv/python.exe
data/PP-OCRv5_mobile_det_infer/inference.json
data/PP-OCRv5_mobile_rec_infer/inference.json
```

`27d399c` 仅变更本文件，增加 76 行、删除 6 行。差异检查通过，核验时工作区干净，环境和模型均未入库。本段及 T2 勾选在提交之后补写。

## T3 验证记录 · 2026-12-05

**自动化检查通过，提交已核对，待人工复核。** 4 份虚构资料位于 `tests/fixtures/`。已逐页渲染查看，核对姓名、学校、学历、专业、求职方向、意向城市。以下为助手核对结果，用户人工复核 **[未验证]**。

### 用于比对的答案

| 文件 | 姓名 | 学校 | 学历 | 专业 | 求职方向 | 意向城市 | 补答示例 |
|---|---|---|---|---|---|---|---|
| resume_text.pdf | 林清禾 | 青岚理工学院 | 本科 | 缺失 | 后端开发 | 苏州 | 计算机科学与技术 |
| resume_scan.pdf | 陈星宇 | 明川学院 | 硕士 | 应用统计 | 数据分析 | 缺失 | 南京 |
| resume_image.png | 周亦安 | 云桥工学院 | 缺失 | 软件工程 | 软件测试 | 杭州 | 本科 |
| resume_conflict.pdf | 宋明远 | 远汀学院 | 本科 | 计算机科学与技术 | 前端开发 | 南京、苏州冲突 | 南京 |

前三份用于 F1，共 15 个已知字段、3 个缺项。扫描件中的合肥是学校所在地。第四份仅用于冲突补问，两项均写作唯一意向城市，确认前不得选择其中之一。扫描 PDF 是由虚构简历渲染成图片后制作的清晰扫描样例。

`expected.json` 中的 `fields` 是补答前的答案，缺失或未解决的冲突设为 null。`issue.reason` 区分两种情况，`issue.values` 保留冲突选项。补答示例 `candidate_reply` 仅供模拟候选人使用。识别与补问模块不得读取本文件或本记录。后续先保存识别输出，再单独评分。识别模块隔离和真实效果 **[未验证]**，在 T6、T8 和 T14 核对。

### 固定版本

SHA-256 对应项目目录中的原件。JSON 比对前统一换行符为 LF。测试在验收前检查答案与样例未发生变化。

| 文件 | SHA-256 |
|---|---|
| resume_text.pdf | `68fd3fa36bfdc84a7627a28a4a97d67d45cf635e682f98278ea376668d2620d4` |
| resume_scan.pdf | `9ec469f0ced516804792dd547979f1d808c272d038212f310c6d707b6a8d9b1b` |
| resume_image.png | `073a4230b5c99efd02d5f6b7053740878ccc1b84e05a06389ebbfa7138703307` |
| resume_conflict.pdf | `2e049718a8ddb68c9c781740d0ac148343fe9d9d0b71fc1ba412adfd5152db3f` |
| expected.json | `01e6af8a8147e97d1b3d0c38344200542ecef603dd1e8784f3ac7aa6337df6b5` |

### 测试与提交

在项目 Conda 环境运行 `python -m unittest discover -s tests -p test_fixtures.py -v`，退出码 0。未安装新依赖，未调用 OCR 或付费模型。图片内容由助手逐页核对，自动化测试只检查文件类型、可读性、文字层、答案结构及校验值。

```text
test_conflict_has_two_exclusive_claims (test_fixtures.FixtureTests.test_conflict_has_two_exclusive_claims) ... ok
test_frozen_files (test_fixtures.FixtureTests.test_frozen_files) ... ok
test_png_decodes (test_fixtures.FixtureTests.test_png_decodes) ... ok
test_scan_is_image_only (test_fixtures.FixtureTests.test_scan_is_image_only) ... ok
test_text_pdf (test_fixtures.FixtureTests.test_text_pdf) ... ok
test_three_missing_fields (test_fixtures.FixtureTests.test_three_missing_fields) ... ok

----------------------------------------------------------------------
Ran 6 tests in 0.056s

OK
```

改动为 4 份输入文件、1 份独立答案文件、`tests/test_fixtures.py` 和本记录。首次暂存退出码 128。以下是本地工作区与错误输出。

```text
M PROGRESS.md
?? tests/fixtures/expected.json
?? tests/fixtures/resume_conflict.pdf
?? tests/fixtures/resume_image.png
?? tests/fixtures/resume_scan.pdf
?? tests/fixtures/resume_text.pdf
?? tests/test_fixtures.py
fatal: Unable to create 'D:/pythonDemo/HR_AI/.git/index.lock': Permission denied
```

2026-12-07 核对了 T3 提交 `a8d75b7`，共 7 个文件，与上述清单一致。固定样例的人工复核待确认。

### T3 补充测试 · 三份较复杂的简历

用户提供 3 份标为测试样例的单页文字 PDF，留在 Git 已忽略的 `data/incoming_resumes/`。外部模型调用 0 次。只在进度文件记录汇总，未将原文、联系方式或图片写入仓库。测试并未替换原有 4 个固定样例和答案。

**比较方式。** 助手查看渲染页面，在运行文字与 OCR 对照前记录答案。每份的 5 个已知字段为姓名、完整求职方向、硕士阶段学校、学历、专业。另比较硕士和本科的学校、学历、专业、起止时间是否整组一致。统一全半角、忽略空白后逐项精确比较。两项指标有重叠，不相加。

姓名和求职意向位于页首，但直接读取文字层时，求职意向分别落在第 39、35、35 行。文字层按字符坐标还原顺序。对照组把同一页渲染为 200 DPI 图片，仅将像素传入本地 PP-OCRv5 mobile 模型，CPU 双线程、关闭 MKL-DNN 和方向矫正。两组均按纵向中心相差不超过 4 个 PDF 点聚合为行，再从左到右排序。使用同一套针对本版式的临时规则提取页首字段、配对教育经历。规则未读取文件名或标准答案。

| 样例编号 | 文字层与排序（秒） | 渲染（秒） | OCR 与排序（秒） | 已知字段正确数（文字、OCR） | 教育经历正确数（文字、OCR） |
|---|---:|---:|---:|---|---|
| 01 | 0.050 | 0.068 | 38.894 | 5/5、5/5 | 2/2、2/2 |
| 02 | 0.047 | 0.067 | 35.245 | 5/5、5/5 | 2/2、2/2 |
| 03 | 0.047 | 0.066 | 35.212 | 5/5、5/5 | 2/2、2/2 |

12 月 5 日测试时，两组各读出 15/15 个已知字段、6/6 段教育经历和 3/3 个页首城市原值。当时的规则将意向工作地留空。此处保留当次结果，新口径见下文。

每份各运行一次。模型初始化另耗 2.563 秒，各列时间均不含字段匹配和评分。此组均为同一模板，渲染图来自清晰的 PDF。实际手机拍摄、跨模板、全文准确率和大模型提取与补问均为 **[未验证]**，需要独立样例及真实 API 结果。这一组不计入既定 F1、F2 验收。

原样例回归命令为 `python -B -m unittest discover -s tests -p test_fixtures.py -v`。输出节选如下。该命令只覆盖原样例，上表来自独立的本地对照测试。

```text
Ran 6 tests in 0.053s

OK
```

### 2026-12-07 城市字段口径与样例复核

按用户确认的业务口径，简历个人信息栏独立标为「城市」且只有一个值时，将该值预填为意向工作地，保留原文来源，标记为 extracted（待候选人确认）。候选人可在核对页直接确认或修改。可用一句简短提示，例如「意向工作地先填了杭州，需要改吗？」。确认后停止追问。

明确写出的意向工作地优先。例如同页有「城市：杭州」和「期望工作地：上海」时，预填上海。学校所在地、实习地点和现居地仅作对应背景资料。两处互斥的明确意向交给候选人确定。

在 3 份有文字层的原始 PDF 上用临时规则读取页首，得到如下输出。另行检查了学校所在地、现居地、明确意向优先、两个互斥意向四种情况。

```text
01 city=杭州 state=extracted
02 city=上海 state=extracted
03 city=深圳 state=extracted
header prefill: 3/3; rule examples: 4/4
```

上述结果验证了样例的预填规则。候选人确认页面及大模型补问为 **[未验证]**，需在对应任务中验证。固定样例回归共 6 项通过。

### 2026-12-07 主测试改用用户提供的三份原件

主测试入口 `tests/test_fixtures.py` 分别读取 `data/incoming_resumes/` 中的后端开发、数据分析、前端开发 PDF。对照答案为同目录的 `primary_expected.json`。复现时需要该目录中的三份原件和答案；测试会核对文件摘要，缺件或文件不匹配会报错。原来的四份虚构样例由 `tests/test_edge_fixtures.py` 单独覆盖。

三份均核对姓名、完整求职方向、最高学历及同一段教育经历中的学校和专业，并核对页首城市，共 18 个标注值。页首城市供预填，确认状态由候选人操作决定。上述 12 月 5 日的数字保留为当时的对照记录。

2026-12-07 用户确认三份简历的对照答案。更新主测试的本地提交为 `f307fd1`，已核对提交的 5 个文件。主样例原件和对照答案留在 Git 忽略目录 `data/incoming_resumes/`。

| 本次离线验证 | 结果 |
|---|---|
| `python -B -m unittest discover -s tests -p test_fixtures.py -v` | Ran 3 tests in 0.045s · OK |
| `python -B -m unittest discover -s tests -v` | Ran 9 tests in 0.104s · OK |

本次通过的是原件和标注核对。识别模块的输出准确率、CPU OCR 路由、候选人确认及真实模型效果由后续任务验证。

## T4 验证记录 · 2026-12-07

数据契约、SQLite 表结构、存储事务及测试已通过验证。本地提交为 `e962382`，已核对提交包含 `app/contracts.py`、`app/schema.sql`、`app/store.py`、`tests/test_store.py`。

| 项目 | 验证结果 |
|---|---|
| 同人两岗与同名两人 | 同一候选人为 1 份档案、2 条独立应聘。两位同名候选人有 2 份档案 |
| 版本与重复请求 | 同版本并发操作只有 1 次生效。重复请求返回原结果，补充资料后旧快照仍可读取 |
| 事务回滚 | 最后一条写入报错时，本次操作涉及的档案、应聘、历史、待办、看板版本和同步事件均回滚 |
| `python -B -m unittest discover -s tests -p test_store.py -v` | Ran 9 tests · OK |
| `python -B -m unittest discover -s tests -v` | Ran 18 tests · OK |

本次在临时 SQLite 数据库验证存储层。角色会话和岗位授权接口由 T5 验证。

## T5 验证记录 · 2026-12-07

**接口测试通过，已核对本地提交 `648d41f`。** 服务端根据会话识别候选人、HR、面试官和主管。候选人只能读取自己的应聘记录，HR 的岗位权限每次从数据库核对，面试官和主管按预设岗位读取必要字段。退出、切换账号和会话到期后，旧会话均失效。

演示口令通过进程环境变量 `HR_AI_DEMO_PASSWORDS` 提供，值为账号到口令的 JSON 对象。四类演示账号分别可用 `candidate-01`、`hr-1`、`interviewer-1`、`manager-1`。会话在本服务进程内有效。运行 `python -m app.main` 时，服务监听 `127.0.0.1:8000`。

| 项目 | 验证结果 |
|---|---|
| `python -B -m unittest discover -s tests -p test_auth.py -v` | Ran 10 tests in 5.265s · OK |
| `python -B -m unittest discover -s tests -v` | Ran 28 tests in 5.882s · OK |
| 接口权限 | 四类角色登录成功。未登录返回 401，越权返回 403。撤销岗位授权后，已登录的 HR 随即失去该岗位权限 |
| 会话与写操作 | 退出后旧 Cookie 返回 401。跨源写请求返回 403。授权 HR 重复提交同一请求只写入一次 |

本次验证使用 FastAPI 测试客户端和临时 SQLite 数据库，未验收浏览器页面。

提交包含 `app/main.py`、`app/store.py`、`tests/test_auth.py` 和本进度记录。提交差异检查通过，补写提交号前工作区干净。

## T6 验证记录 · 2026-12-07

**验证通过，已核对本地提交 `24d3052`。** 解析入口 `app/resume.py::parse_resume` 接收简历字节和 MIME，逐页返回页码、处理路径、文字和耗时。有可读文字的 PDF 页按坐标还原阅读顺序，扫描页按 200 DPI 渲染后用本机 PP-OCRv5 mobile 识别。PNG 和 JPEG 直接走同一套 CPU OCR。模型首次用于图片识别时加载，使用两个 CPU 线程。

| 输入 | 页码 | 路径 | 耗时 | 对照答案中的已知值出现在页面文字中 |
|---|---:|---|---:|---:|
| 主样例 01 后端开发 | 1 | 文字层 | 22 ms | 6/6 |
| 主样例 02 数据分析 | 1 | 文字层 | 22 ms | 6/6 |
| 主样例 03 前端开发 | 1 | 文字层 | 22 ms | 6/6 |
| 专项扫描 PDF | 1 | CPU OCR | 17,217 ms | 5/5 |
| 专项 PNG | 1 | CPU OCR | 9,799 ms | 5/5 |

专项扫描 PDF 先运行，耗时包含模型初始化。主样例 OCR 调用 0 次。真实 OCR 验证拦截 Python 网络连接，付费请求 0 次。对照答案只用于解析后的比对，页面文字未写入测试日志。结构化字段提取准确率由 T8 和 T14 验证。

| 项目 | 验证结果 |
|---|---|
| `python -B -m unittest discover -s tests -p test_resume.py -v` | Ran 9 tests in 0.309s · OK |
| `python -B -m unittest discover -s tests -v` | Ran 37 tests in 6.437s · OK |
| 输入校验 | 空、损坏、加密、格式不符或超过 10 MiB、5 页、2,500 万像素、20,000 字符的输入均拒收。识别为空返回可手工录入的错误 |

## T7 验证记录 · 2026-12-07

**验证通过，已核对本地提交 `b42b1e8`。** [app/ai.py](app/ai.py) 实现预算预留、真实调用、结算与失败保留；[app/store.py](app/store.py) 与 [app/schema.sql](app/schema.sql) 增加 `ai_calls` 账本表。提取、补问、摘要的请求构造和结果校验同在 `app/ai.py`，因此该文件随 T7 提交，T8 的样例与测试在后续提交。

- 单次预留按官方高峰价上限计算：提取 2,113,536 微元，补问和摘要各 2,101,248 微元；账本总额上限 10,000,000 微元。
- 扣费状态分 `reserved`、`settled`、`unverified`。超时、缺用量、实际用量超过预留时保留全额预留，等待账单核实。
- 模型默认 `deepseek-flash`，Base URL 默认 `https://api.deepseek.com`，请求路径 `/chat/completions`；密钥按 `DEEPSEEK_API_KEY`、`HR_AI_DEEPSEEK_API_KEY`、`DS_API_KEY` 顺序读取，只记录变量名，不记录值。
- 2026-12-07 本机最小真实调用成功：输入 44 tokens、输出 12 tokens，结算 184 微元（约 0.000184 元），耗时约 1.1 秒。该探针只验证连通与计费，不计入 T14 的简历效果验收。

| 项目 | 验证结果 |
|---|---|
| `python -B -m unittest discover -s tests -p test_budget.py -v` | Ran 10 tests in 0.349s · OK |
| `python -B -m unittest discover -s tests -v` | Ran 60 tests in 7.483s · OK |
| 并发 | 两个线程同时预留 6,000,000 微元时仅一个成功，另一个被 `BudgetExceeded` 拒绝 |
| 重试与重启 | 两次调用各记一条账本，重启后已结算额不变 |
| 超预算与价格不明 | 请求发送次数为 0，不写入账本 |
| 超时、缺用量 | 状态为 `unverified`，预留额保留 |

## T8 验证记录 · 2026-12-07

**验证通过，已核对本地提交 `9164dbf`。** 回放样例位于 `tests/fixtures/ai/`，自动化用例为 [tests/test_ai.py](tests/test_ai.py)。提取、补问和摘要函数在 T7 提交的 `app/ai.py` 中，已逐项核对。

- 字段提取逐项校验页码、原文片段与取值包含关系；伪造页码或片段被拒收。同字段出现不同取值记为 `conflict` 并保留全部来源；未提及字段记为 `missing`，不从学校所在地推断意向城市。
- 补问用 3 个缺项和 1 个城市冲突回放，得到 4/4 个指向待核字段的问题；问题集合与待核字段不一致、重复或越界均被拒绝。未提及的到岗时间也会追问，候选人可标记暂未提供。
- 摘要只接受学校、学历、专业、求职方向、意向城市和到岗时间；姓名等禁显字段在调用前拒绝。已确认城市必须引用，重复引用、未知来源、非法句式均被拒绝。
- 回放结果在返回对象和问题来源中标记 `replay`；真实 API 结果标记 `api`。真实提取准确率与摘要质量仍由 T14 验证。

| 项目 | 验证结果 |
|---|---|
| `python -B -m unittest discover -s tests -p test_ai.py -v` | Ran 13 tests in 0.456s · OK |
| `python -B -m unittest discover -s tests -v` | Ran 60 tests in 7.483s · OK |
| 伪造来源 | `invalid_source`，不生成字段 |
| 空白或截断 | `empty_output`、`invalid_json` |
| 补问键集合 | `missing_question`、`unexpected_question` |
| 摘要禁显与城市 | `forbidden_fact`、`missing_city`、`duplicate_fact`、`invalid_phrasing` |

## T9 验证记录 · 2026-12-07

**验证通过，已核对本地提交 `281977f`，补问对话在 `bd12343`。** 浏览器登录、上传测试简历和字段核对已由用户实际执行；确认流程由接口测试覆盖。

- `drafts` 表保存草稿、版本、处理步骤、字段、补问、提取来源与失败代码；服务启动时把未完成的草稿标为 `interrupted`。
- 新增 `POST /api/drafts`、`GET /api/drafts/{id}`、`PATCH /api/drafts/{id}`、`POST /api/drafts/{id}/confirm` 和 `POST /api/applications/{id}/supplement`。上传返回 202，后台串行执行读取、提取和补问；测试用同步执行器。
- 候选人只能读取、修改和确认自己的草稿；HR 上传和读取草稿均返回 403。确认前 `applications` 与 `sync_events` 均为 0 条。
- 重复确认使用按草稿固定的请求编号，返回同一应聘记录，数据库仍只有 1 条。补交沿用原应聘编号，确认后回到 `screening`。
- 解析或模型失败时草稿进入 `error`，候选人可手工填写必填字段后确认；未填写的选填字段在确认时标为 `withheld`。
- 静态页面为 `app/static/index.html`、`app.js`、`style.css`，提供登录、岗位选择、上传、轮询进度、字段修正和确认。
- 补问以对话形式逐条进行：页面显示一个待核问题，候选人回答后写入对应字段，该问题从草稿移除，再显示下一个；回答仍可在下方字段表直接修改。已回答问题不会重复追问。

| 项目 | 验证结果 |
|---|---|
| `python -B -m unittest discover -s tests -p test_intake.py -v` | Ran 8 tests in 3.312s · OK |
| `python -B -m unittest discover -s tests -v` | Ran 68 tests in 11.319s · OK |
| 补问对话 | 两条待核问题先答城市，返回结果只剩学校问题，已回答城市写入字段 |
| 浏览器登录 | 页面 200，`candidate-01` 登录成功，上传面板和岗位下拉框可见，含“后端开发” |
| 浏览器上传与核对 | 上传 `测试简历_02_数据分析_许知夏.pdf` 后显示姓名、学校、学历、专业、求职方向和意向工作地，字段可修改 |
| 浏览器确认 | 按钮流程由 `test_intake.py` 覆盖；多段学历与方向提示修正后重新提取通过 |

## T10 验证记录 · 2026-12-07

**验证通过。** 人工流转定义在 [app/workflow.py](app/workflow.py)，接口为 `POST /api/applications/{id}/actions`，自动化用例为 [tests/test_workflow.py](tests/test_workflow.py)。

- 动作按阶段分发：初筛支持 `invite`、`request_info`、`close`；测评支持 `assessment_pass`、`close`；人工初面支持技术面试官 `technical_feedback`、HR `hr_feedback`、HR 汇总后 `advance` 或 `close`；主管终面支持 `final_pass` 或 `close`。
- 权限按服务端会话角色和岗位授权判断：HR 需当前 `job_hr_access`，面试官和主管需被分配该岗位，候选人不能执行审批动作。阶段不符返回 409，越权返回 403。
- 每次动作在同一事务内写入阶段、版本、历史、待办、看板版本和同步事件；重复请求编号返回原结果，版本竞争只有 1 次生效。
- `advance` 会检查自进入人工初面以来是否同时存在 `technical_feedback` 和 `hr_feedback`，缺少任意一类返回 409 且不改变阶段。
- 终面仅主管可执行 `final_pass` 或 `close`；HR 与面试官尝试均返回 403。终面与整个流转不调用模型，账本 `ai_calls` 为 0。

| 项目 | 验证结果 |
|---|---|
| `python -B -m unittest discover -s tests -p test_workflow.py -v` | Ran 7 tests in 5.591s · OK |
| `python -B -m unittest discover -s tests -v` | Ran 75 tests in 17.022s · OK |
| 并发初筛 | 2 个并发请求仅 1 个成功，另 1 个返回 409 和最新版本 |
| 两类初面反馈 | 只登记一类时 `advance` 返回 409；两类齐全后可进入终面 |
| 终面权限 | HR、面试官 `final_pass` 均为 403；主管通过后进入 `negotiation` |
| 模型调用 | 全流程结束后 `ai_calls` 计数为 0 |

## T11 验证记录 · 2026-12-07

**验证通过。** Offer 动作与统计在 [app/workflow.py](app/workflow.py) 和 [app/store.py](app/store.py)，自动化用例为 [tests/test_offer.py](tests/test_offer.py)。

- 谈薪阶段新增 `issue`（模拟发出）和 `close`；待回复阶段新增 `accept`、`decline` 和 `extend`。发出必须有未来回复期限，延期必须晚于当前期限且晚于当前时间，非法期限返回 422。
- `Offer` 保存批次、发出时间、回复期限、回复状态和回复时间，`simulated` 固定为 `true`。批次按北京时间发出日期划分，延期不改变原批次，不记录具体薪资。
- 接受和拒绝为终态；逾期只增加待办，不改变回复状态。`check_offer_deadlines` 按“应聘编号＋待办类型”去重，服务启动时补查，默认服务每 30 秒检查一次。
- 延期、接受或拒绝会清除旧待办。统计按批次返回发出、接受、拒绝、待回复、逾期数量和接受率；分母为 0 时接受率为 `null`，页面显示“暂无数据”。

| 项目 | 验证结果 |
|---|---|
| `python -B -m unittest discover -s tests -p test_offer.py -v` | Ran 5 tests in 1.897s · OK |
| `python -B -m unittest discover -s tests -v` | Ran 80 tests in 19.511s · OK |
| 同批 4 份 Offer | 接受 1、拒绝 1、待回复 2，其中逾期 1，接受率 0.25 |
| 重复检查 3 次 | 逾期待办新增数为 1、0、0，库中仅 1 条 |
| 延期 | 待回复保持 2、逾期降为 0，旧逾期待办关闭，批次仍为 `2026-12-07` |
| 空批次 | 发出数为 0，接受率为 `null` |

## T12 验证记录 · 2026-12-07

**验证通过。** 平台模拟与台账在 [app/integrations.py](app/integrations.py) 和 [app/store.py](app/store.py)，自动化用例为 [tests/test_sync.py](tests/test_sync.py)。

- 新增内存模拟平台，分别记录企微消息和腾讯文档台账，不引入网络请求。可用脚本预设成功、失败或回执不明。
- 候选人确认版本可排队一次模拟群推送；消息只含应聘编号、岗位、学校、学历、专业、方向、城市和到岗时间，不含姓名。
- 腾讯台账按应聘编号只保留 1 行。首次投递新增，后续版本更新同一行；更新载荷不含 HR 备注，备注保持不变。写前核对版本，旧事件标为 `superseded`，不再投递。
- 投递前先领取事件并置为 `sending`，避免重复发送。回执不明标为 `unknown` 且不自动重发；腾讯文档会先回读，能对上版本才改为成功。失败事件可由 HR 重试，重试要求当前版本。
- 平台失败只更新同步状态，不撤销已提交的本地阶段决定。真实外发为 0，事件模式固定为 `simulation`。
- 新增 `GET /api/simulation`、`PATCH /api/simulation/rows/{id}` 和 `POST /api/sync/{id}/retry`；群推送自动触发留给 T13 工作台接线。

| 项目 | 验证结果 |
|---|---|
| `python -B -m unittest discover -s tests -p test_sync.py -v` | Ran 5 tests in 2.087s · OK |
| `python -B -m unittest discover -s tests -v` | Ran 85 tests in 22.000s · OK |
| Webhook | 模拟成功 1 条消息，含岗位与学校，不含姓名 |
| 台账新增再更新 | 始终 1 行，阶段和版本更新，HR 备注保持“重点候选人” |
| 回执不明 | 状态 `unknown`，再次刷新不增加平台调用，重试返回 409 |
| 平台失败 | 阶段仍为 `assessment`，同步事件为 `failed`，重试成功后恢复 |
| 旧版本 | 旧事件为 `superseded`，重试旧版本返回 409 |

## T13 验证记录 · 2026-12-07

**验证通过。** 工作台页面在 [app/static/](app/static/)，看板接口在 [app/main.py](app/main.py)，数据汇总在 [app/store.py](app/store.py) 的 `dashboard`，自动化用例为 [tests/test_dashboard.py](tests/test_dashboard.py)。

- 页面按角色分支：候选人保留建档页；HR、面试官和主管进入工作台，显示授权岗位的应聘记录、详情、历史、外部同步状态和按阶段生成的操作。
- HR 额外显示看板与模拟台账。看板包含岗位阶段分布、待办、Offer 批次统计和“模拟”标识；台账可编辑独立备注并显示模拟群消息。
- 操作覆盖邀请、要求补充、结束、测评通过、两类初面反馈、推进终面、终面通过、Offer 发出/接受/拒绝/延期；写请求携带 `Idempotency-Key`。
- `GET /api/dashboard` 支持 `job_id`、`batch`、`since`。筛选不变且版本未变返回 204；跨岗位 403，岗位不存在 404，非 HR 403。看板数据来自已提交的本地事务。
- 页面每秒轮询：HR 使用 `since=revision`，其他角色轮询应聘列表；版本变化后自动刷新列表、详情、看板和台账。
- 启动时补发遗留的待同步事件，修复进程重启后模拟台账为空的问题。

| 项目 | 验证结果 |
|---|---|
| `python -B -m unittest discover -s tests -p test_dashboard.py -v` | Ran 3 tests in 1.728s · OK |
| `python -B -m unittest discover -s tests -v` | Ran 88 tests in 28.318s · OK |
| 双会话 5 次变更 | 一方连续 5 次合法变更，另一方带 `since` 轮询 5/5 均在 3 秒内取得新版本 |
| 浏览器登录 | `hr-1` 登录成功，显示“HR · hr-1”，工作台与看板可见 |
| 应聘记录 | 4 条，含初筛、待补充、测评、Offer 待回复 |
| 岗位阶段分布 | 后端开发：初筛 1、待补充 1、测评 1、Offer 待回复 1 |
| 待办 | 3 条（初筛、测评、待补充），负责人分别为 hr-1、hr-1、candidate-02 |
| Offer 统计 | 批次 2026-12-07：发出 1、接受 0、拒绝 0、待回复 1、逾期 0、接受率 0% |
| 模拟标识 | 页头“模拟数据”，看板和台账“模拟”标记均可见 |
| 模拟群与台账 | 1 条群消息（含岗位、学校，不含姓名），4 行台账，备注列可编辑 |

## T14 验证记录 · 2026-12-07

**部分通过，费用账单待核对。** 使用真实 DeepSeek 客户端（`mode=live`、`origin=api`、模型 `deepseek-flash`）对 3 份主简历和 4 份专项样例执行验收，验收脚本仅在本机临时目录运行，未改业务代码。

- 3 份主简历提取：逐字 12/15，去除 PDF 文本层插入的空白后 15/15；页首城市 3/3。差异仅为空格或括号前空格，例如 `J ava 后端开发工程师`、`数据分析师 （…）`，没有字段错配或跨段串值。
- 专项：3 个缺项均留空（专业、城市、学历）；城市冲突未检出，模型只返回“苏州”一个取值，未形成 `conflict`。按预标注冲突构造的 4 个问题全部生成，4/4 正确。
- 摘要 3/3：均包含已确认城市、不含姓名、引用的 `fact_id` 均可追溯。示例：`应聘编号：T14-01；岗位：后端开发。学校：浙江理工大学；学历：硕士；专业：软件工程；求职方向：Java 后端开发工程师；意向工作地：杭州。待办：等待 HR 初筛。`
- 账本：14 次真实调用，其中提取 7 次、补问 4 次、摘要 3 次，全部 `settled`；实际合计 22,190 微元（0.02219 元），单次预留约 2.113536 元，无 `unverified`。
- 首次诊断运行出现 1 次来源片段校验失败，重跑后 7/7 次提取通过；生产逻辑没有自动重试。
- 供应商账单尚未核对，费用按约定仍标 **[未验证]**；城市冲突的真实模型检出也未通过。

| 项目 | 验证结果 |
|---|---|
| 主简历字段 | 逐字 12/15，去空白后 15/15 |
| 页首城市 | 3/3 正确 |
| 专项缺项 | 3/3 留空 |
| 补问 | 4/4，键为 major、city、degree、city |
| 摘要 | 3/3 可逐句溯源，禁显字段 0 项 |
| 真实 API | 提取 7 次、补问 4 次、摘要 3 次，全部成功 |
| 账本费用 | 22,190 微元（0.02219 元）；供应商账单 **[未验证]** |
| 城市冲突 | 未检出，模型只返回“苏州” |

## T17 验证记录 · 2026-12-07

**自动化回归通过，人工提效计时仍为 [未验证]。** 新增 [tests/test_regression.py](tests/test_regression.py)，覆盖 4 个端到端场景。

- 上传补问：上传简历、生成城市补问、回答后确认，生成 `screening` 应聘记录。
- 并发审批：两个 HR 对同一版本同时操作，仅 1 次生效，另 1 次返回冲突。
- 同步失败重试：腾讯台账首次失败时本地阶段保留，重试成功后台账恢复且只有 1 行。
- Offer 逾期后接受：超过截止时间生成 1 条逾期待办，登记接受后待办关闭，统计变为接受 1、待回复 0、逾期 0、接受率 1.0。

| 项目 | 验证结果 |
|---|---|
| `python -B -m unittest discover -s tests -p test_regression.py -v` | Ran 4 tests in 0.816s · OK |
| `python -B -m unittest discover -s tests -v` | Ran 92 tests in 25.100s · OK |
| 同一人 3 份样例手工/辅助建档计时 | 未执行，提效仍标 [未验证] |
| HR 对已确认字段重录 | 由确认流程保证为 0 次，未做人工计时 |

## T18 验证记录 · 2026-12-07

**文档交付通过，干净机从零复现 [未验证]。** 新增 [README.md](README.md)，含方案概览、技术栈、目录结构、安装、配置、启动、测试、构建、演示路径、实测读数、T14–T16 验收状态、未验证项与合规说明。已核对本地提交 `a34839c`。

- 安装段给出 Python 3.12 独立环境、`pip install -r requirements.txt`、`pip check` 命令；说明 OCR 模型需放入 `data/PP-OCRv5_mobile_det_infer/` 与 `data/PP-OCRv5_mobile_rec_infer/`，缺失时仅扫描页受影响。
- 启动段给出 `HR_AI_DEMO_PASSWORDS` 示例与 `uvicorn app.main:create_app --factory`，并说明模型密钥可缺省；未配置时候选人可手工补录。
- 测试段记录 `Ran 92 tests in 27.723s`、`OK`；注明 `test_fixtures` 与 `test_resume` 的 4 项依赖不入库的 `data/incoming_resumes/`，缺件时属预期。
- 构建段说明前端无需编译；演示路径按候选人建档、补问核对、HR 流转、Offer 跟进、看板台账、权限校验排列。
- 实测读数取自 T9、T13、T14、T17 记录；T14 标部分通过，T15、T16 标 [未验证]，并单列未验证项。
- 合规段声明仅虚构数据、模拟外发、密钥不入库；`git ls-files` 核对无数据库、真实简历、模型或凭据。

| 项目 | 验证结果 |
|---|---|
| `python -B -m unittest discover -s tests -v` | `Ran 92 tests in 27.723s` · `OK` |
| Git 跟踪文件 | 38 项（含本次新增 README.md），均为代码、文档、测试与虚构样例；`data/`、`.venv/`、数据库、主简历均未入库 |
| 网页可打开 | 由 T9、T13 浏览器记录覆盖；本次未重新启动浏览器 |
| 干净机按 README 安装复现 | 未执行，仍标 [未验证] |
| 页面入口与命令 | 已与 `app/main.py`、`app/resume.py`、`app/ai.py` 及 `requirements.txt` 核对 |

## T19 验证记录 · 2026-12-07

**验证通过，真实模型的端到端确认未重跑。** 接通确认后的 AI 摘要与模拟群推送，已完成核对本地提交 `d5ceb7c`。

- `applications` 新增 `summary_text`、`summary_origin`、`summary_state`。新库由 `schema.sql` 建列；旧库在 `Store` 启动时检查 `PRAGMA table_info` 并补列，本地演示库迁移后 4 条记录均为 `pending`。
- 候选人确认后，接口读取当前快照中已确认的学校、学历、专业、方向、城市、到岗时间，调用 `build_summary` 生成摘要并保存来源；`Detail.summary`、`summary_origin`、`summary_state` 返回真实值，工作台详情页展示“摘要”区块。
- 摘要通过校验后自动排队 1 条模拟企微消息，消息正文直接使用摘要文本，不再单独拼接字段；重复确认不重复计费或新增消息。
- 未配置模型、无可用事实或摘要校验失败时，状态记为 `failed`，不排队群消息，仅保留腾讯台账事件；阶段流转不受影响。补交资料确认时摘要重置为 `pending` 并重新生成。
- 补问、提取与摘要调用均写入 `ai_calls`，摘要调用带应聘编号。真实模型经该接口的完整确认未重跑，摘要效果仍以 T14 的 3/3 结果为准；供应商账单仍 [未验证]。
- 浏览器实操发现工作台操作按钮返回 422。根因是 `app.js` 的 `api()` 中 `...options` 位于 `headers` 之后，覆盖了合并结果，操作请求因此丢失 `Content-Type`；该版本 FastAPI 默认 `strict_content_type`，不解析无 JSON 类型的正文。用数据库副本复现：无 `Content-Type` 的 invite 请求返回 422，带该头返回 200。修复为先展开 `options` 再合并 `headers`，浏览器完成邀请测评、测评通过、HR 面反馈。

| 项目 | 验证结果 |
|---|---|
| `python -B -m unittest discover -s tests -p test_intake.py -v` | `Ran 9 tests in 4.597s` · `OK` |
| `python -B -m unittest discover -s tests -p test_regression.py -v` | `Ran 4 tests in 0.897s` · `OK` |
| `python -B -m unittest discover -s tests -v` | `Ran 93 tests in 25.998s` · `OK` |
| 摘要与群消息 | 状态 `ready`、来源 `replay`；正文含应聘编号与“意向工作地：杭州”，不含姓名；模拟群消息正文与摘要一致 |
| 重复确认 | 应聘记录仍 1 条，`ai_calls` 保持 3 条，不重复生成摘要 |
| 无模型确认 | 摘要 `failed`，群消息 0 条，`sync_events` 仅 1 条腾讯台账事件 |
| 本地库迁移 | 新增 3 列成功，历史记录为 `pending` |
| 浏览器操作 422 | 修复前无 `Content-Type` 的操作请求 422；修复后邀请测评、测评通过、HR 面反馈成功；全套 93 项通过（25.416s） |

## T20 验证记录 · 2026-12-07

**验证通过，浏览器单账号流程待用户刷新后复测。** 按用户确认的业务口径，HR 统一管理招聘流程，技术人员与主管只参加面试、不再强制单独登录登记。已核对本地提交 `4809462`。

- 流转权限调整：人工初面的 `technical_feedback` 增加 HR；主管终面的 `final_pass` 和 `close` 增加 HR。面试官、主管原有权限保留，但不再是必经角色。
- 前端同步：HR 在人工初面看到“登记技术面反馈、登记 HR 面反馈、推进终面、结束流程”；在主管终面看到“终面通过、结束流程”。登录页提示 HR 可完成全部流程。
- 业务规则不变：推进终面仍要求技术面与 HR 面两类反馈齐全，HR 可分两次登记；终面与谈薪仍不调用模型。
- 文档同步：SPEC F5、DESIGN 阶段表、README 演示路径改为 HR 单账号说明。T10 记录中“终面仅主管可决定、HR 返回 403”的行为由本任务取代。
- 测试调整：原 HR `final_pass` 403 用例改为 HR 200、面试官 403；HR 登记技术面反馈改为通过。其余权限、并发和幂等用例保持不变。

| 项目 | 验证结果 |
|---|---|
| `python -B -m unittest discover -s tests -p test_workflow.py -v` | `Ran 7 tests in 6.917s` · `OK` |
| `python -B -m unittest discover -s tests -v` | `Ran 93 tests in 26.758s` · `OK` |
| HR 终面通过 | 返回 200，进入谈薪；面试官 `final_pass` 仍返回 403 |
| HR 终面结束 | 返回 200；主管结束仍可用 |
| HR 技术面反馈 | 返回 200，记录角色为 hr |
| 浏览器单账号全流程 | 本次未重跑，需 Ctrl+F5 加载新前端后由用户复测 |

## T21 验证记录 · 2026-12-07

**前端检查通过，浏览器显示待复测。** 详情页新增阶段进度线，已核对本地提交 `8a6ef58`。

- 进度线节点为：初筛 → 测评 → 人工初面 → 主管终面 → 谈薪 → Offer。已走过节点为绿色，当前节点为蓝色，终态追加“已接受 / 已拒绝 / 已结束”。
- 待补充阶段显示“初筛 → 待补充资料 → 测评 …”分支，其余节点置灰。
- 仅改 `app/static/` 三个文件，无接口、数据或权限变化；浏览器 Ctrl+F5 即可生效，无需重启服务。

| 项目 | 验证结果 |
|---|---|
| `node --check app/static/app.js` | 语法通过 |
| `python -B -m unittest discover -s tests -p test_intake.py -v` | `Ran 9 tests in 4.389s` · `OK` |
| 浏览器显示 | 本次未截图，待用户 Ctrl+F5 后复测 |
| 全套测试 | 本次未重跑；上一次 93 项通过，静态改动不影响后端用例 |

## 任务列表

### 开发环境与数据

- [x] **T1 核对开发环境与依赖清单**（项目准备，无前置任务）
  - 改动范围为 .gitignore、requirements.txt。首次本地提交同时收录已确认的 SPEC.md、DESIGN.md，二者不改内容。
  - 验证时检查 Python 版本，解析 Windows x64 的依赖版本与依赖关系，列出已有 OCR 模型及还需下载的文件。核查 Git 仓库和提交身份，初始化本地仓库后运行 `git check-ignore data/demo.db .env .venv/`。
  - 验收要求 — 3 个路径全部列出，直接依赖与设计一致，传递依赖及版本可核对，安装包数为 0。若解析或本地提交受阻，记录原始错误，不编造版本或提交。

- [x] **T2 建立独立 CPU 环境**（F1，依赖 T1）
  - 改动范围为 独立 .venv/ 和 data/ 模型缓存，不纳入 Git。
  - 验证时先确认依赖版本，再按清单安装。运行 `python -m pip check` 和 `python -c "import paddle, paddleocr, pypdfium2, fastapi; print(paddle.is_compiled_with_cuda())"`，检查检测、识别模型文件。
  - 验收要求 — 依赖检查输出 `No broken requirements found.`，CUDA 检查输出 `False`，两套模型均可读取。既有 paddle 环境保持不变。

- [x] **T3 固定样例和答案**（F1、F2，依赖 T2）
  - 改动范围为 data/incoming_resumes/ 的本地主样例和答案、tests/fixtures/、tests/test_fixtures.py、tests/test_edge_fixtures.py。
  - 验证时运行 `python -m unittest discover -s tests -p test_fixtures.py -v`，核对下列结果。
  - 验收要求 — 对三份主测试文字 PDF 逐份复核 6 个字段并固定摘要值；专项样例覆盖扫描 PDF、PNG、3 个缺项和 1 个城市冲突。后续识别不能读取标准答案。

- [x] **T4 实现数据契约、版本与事务**（F3、F4，依赖 T2）
  - 改动范围为 app/contracts.py、app/schema.sql、app/store.py、tests/test_store.py。
  - 验证时运行 `python -m unittest discover -s tests -p test_store.py -v`，核对下列结果。
  - 验收要求 — 同人两岗为 1 份档案、2 条应聘。同名不同人不合并。两次竞争写入仅 1 次生效，旧快照不变，事务失败无残留记录。

- [x] **T5 实现角色登录与岗位授权**（F3、F4，依赖 T4）
  - 改动范围为 app/main.py、app/store.py、tests/test_auth.py。
  - 验证时运行 `python -m unittest discover -s tests -p test_auth.py -v`，核对下列结果。
  - 验收要求 — 4 种角色分别登录。未登录返回 401，跨岗位或冒用他人档案返回 403，退出后旧会话失效。

### 简历识别与 AI 建档

- [x] **T6 实现按页解析与 CPU OCR**（F1，依赖 T3）
  - 改动范围为 app/resume.py、tests/test_resume.py。
  - 验证时运行 `python -m unittest discover -s tests -p test_resume.py -v`，核对下列结果。
  - 验收要求 — 读取三份主测试 PDF，记录逐页路径与耗时，文字页 OCR 调用 0 次。另用专项扫描页和 PNG 验证 CPU OCR。空、损坏、加密、超过 10 MiB 或 5 页的文件拒收，付费请求 0 次。

- [x] **T7 实现模型调用预算与账本**（F8，依赖 T4）
  - 改动范围为 app/ai.py、app/store.py、tests/test_budget.py。
  - 验证时运行 `python -m unittest discover -s tests -p test_budget.py -v`，核对下列结果。
  - 验收要求 — 用模拟响应检验并发、重试、超时、缺用量和重启。已结算额加预留额不超过 10 元。无法确认价格或超预算时发出请求 0 次，超时预留不丢失。

- [x] **T8 实现字段提取、补问和摘要**（F1、F2、F4，依赖 T3、T6、T7）
  - 改动范围为 app/ai.py、tests/fixtures/、tests/test_ai.py。
  - 验证时运行 `python -m unittest discover -s tests -p test_ai.py -v`，核对下列结果。
  - 验收要求 — 回放 3 个缺项和 1 个冲突，4/4 问题指向待核字段。伪造来源、禁显字段、空白或截断响应均被拦截。回放结果标明来源。

- [x] **T9 完成候选人建档与核对页**（F1–F4，依赖 T5、T8）
  - 改动范围为 app/main.py、app/store.py、app/static/、tests/test_intake.py。
  - 验证时运行 `python -m unittest discover -s tests -p test_intake.py -v`，核对下列结果。
  - 验收要求 — 浏览器上传、查看进度、补答、修正并确认。确认前正式建档和推送均为 0 次，重复确认仅生成 1 条应聘。预置待补充状态，补交资料沿用原编号，失败可人工补录。

### 审批、跟进与看板

- [x] **T10 实现 HR 初筛与人工面试流转**（F4、F5，依赖 T9）
  - 改动范围为 app/workflow.py、app/main.py、app/store.py、tests/test_workflow.py。
  - 验证时运行 `python -m unittest discover -s tests -p test_workflow.py -v`，核对下列结果。
  - 验收要求 — 推进、补资料、结束均留痕。并发初筛仅 1 次生效。两类初面反馈缺一不能推进，终面仅主管能决定，模型调用 0 次。

- [x] **T11 实现 Offer、截止提醒与统计**（F5、F7，依赖 T10）
  - 改动范围为 app/workflow.py、app/main.py、app/store.py、tests/test_offer.py。
  - 验证时运行 `python -m unittest discover -s tests -p test_offer.py -v`，核对下列结果。
  - 验收要求 — 固定测试时钟，同批 4 份模拟 Offer 为接受 1、拒绝 1、待回复 2，含逾期 1，接受率 25%。检查 3 次只有 1 项逾期待办，延期关闭旧待办。空批次显示暂无数据。

- [x] **T12 实现平台适配与模拟台账**（F4、F6，依赖 T9、T10）
  - 改动范围为 app/integrations.py、app/store.py、app/main.py、tests/test_sync.py。
  - 验证时运行 `python -m unittest discover -s tests -p test_sync.py -v`，核对下列结果。
  - 验收要求 — 用模拟平台回执检查 Webhook 和智能表格请求。新增再更新只有 1 行，HR 备注不变，回执不明不盲目重发，旧版本停止投递，平台失败不撤销本地决定。真实外发 0 次。

- [x] **T13 完成 HR 工作台与看板**（F4–F7，依赖 T10、T11、T12）
  - 改动范围为 app/static/、app/main.py、tests/test_dashboard.py。
  - 验证时运行 `python -m unittest discover -s tests -p test_dashboard.py -v`，核对下列结果。
  - 验收要求 — 打开两个可见窗口，连续做 5 次合法变更。保存至第二窗口呈现的 5 次耗时各 ≤3 秒。核对岗位分布、待办、Offer 和模拟标识，逐项记录读数。

### 真实调用与平台联调

- [ ] **T14 验收真实模型效果和费用**（F1、F2、F4、F8，依赖 T8、T9）
  - 改动范围为 仅进度文档和本机运行数据。
  - 用三份主测试简历对照预标注答案并逐句核对摘要，另测专项缺项与城市冲突。真实 API 验收沿用虚构文本、预算账本启用、平台外发关闭的约束，核对供应商账单。
  - 验收要求 — 主样例纠正前至少 14/15 个履历字段正确，页首城市 3/3 正确预填待确认。专项缺项 3/3 留空，补问 4/4 正确。3 张摘要均可逐句溯源，禁显字段 0 项。三类 API 各至少 1 次真实成功，账单总额 ≤10 元。缺账单则费用仍标 [未验证]。

- [ ] **T15 验收企微测试群推送**（F4、F6，依赖 T12、T13）
  - 改动范围为 仅进度文档和本机运行数据。
  - 仅在明确授权的内部测试群，确认 1 份虚构档案，重复提交同一请求，检查平台回执和群内实际内容。
  - 验收要求 — 群里恰好 1 张摘要，应聘编号与工作台一致，无禁显字段。未授权或无群内证据时，真实推送标 [未验证]。

- [ ] **T16 验收腾讯文档智能表格同步**（F6，依赖 T12、T13）
  - 改动范围为 仅进度文档和本机运行数据。
  - 验证时仅在授权测试表新增 1 条应聘，写入测试备注，变更阶段。分别计时并回读两次，核对系统列和备注。
  - 验收要求 — 新增、更新各 ≤30 秒。编号、岗位、阶段、负责人和时间一致，仍是 1 行，手填备注不变。没有权限或只有普通表格时，标 [未验证]。

### 回归与交付

- [x] **T17 回归与提效实测**（F1–F8、业务提效，依赖 T13）
  - 改动范围为 tests/test_regression.py。
  - 验证时运行 `python -m unittest discover -s tests -p test_regression.py -v`，核对下列结果。
  - 验收要求 — 另运行全套离线测试。复现上传补问、并发审批、同步失败重试、Offer 逾期后接受 4 个场景。同一人对 3 份样例分别手工和辅助建档，记录人工用时、纠错、遗漏、等待时间及模式。HR 对已确认字段重录 0 次。无人工计时则提效仍标 [未验证]。

- [x] **T18 整理交付与复现说明**（交付，依赖 T13、T17）
  - 改动范围为 README.md。
  - 验证时在干净环境按 README 的安装、启动、测试、构建说明操作。运行全套离线测试，检查 Git 跟踪文件与逐任务提交历史。
  - 验收要求 — 网页可打开，离线测试通过，无密钥、数据库或真实简历入库。说明无需前端编译，附完整招聘流程方案、演示路径、实测结果和未验证项。T14–T16 的真实验收状态逐项列出。

- [x] **T19 接通 AI 摘要与模拟群推送**（F2、F4、F6，依赖 T8、T12、T18）
  - 改动范围为 app/schema.sql、app/store.py、app/main.py、app/ai.py、app/static/、tests/test_intake.py、tests/test_regression.py、README.md。
  - 验证时运行单项与全套测试，确认确认后摘要可溯源并自动排队模拟群消息；无模型或摘要失败时不推送；重复确认不重复计费。
  - 验收要求 — 摘要状态为 `ready` 且正文含应聘编号与已确认城市；模拟群消息与摘要一致；失败路径仅保留台账事件；全套离线测试通过。

- [x] **T20 允许 HR 统一推进面试与终面**（F5，依赖 T10、T13）
  - 改动范围为 app/workflow.py、app/static/、tests/test_workflow.py、SPEC.md、DESIGN.md、README.md。
  - 验证时运行审批流转与全套测试，确认 HR 可登记技术面反馈、终面通过和结束，面试官越权仍被拒绝。
  - 验收要求 — HR 单账号可从初面走到终面；面试官不能代为终面结论；文档、前端按钮与测试同步更新。

- [x] **T21 在详情页增加阶段进度线**（界面，依赖 T13、T20）
  - 改动范围为 app/static/index.html、app.js、style.css。
  - 验证时检查脚本语法与静态页面测试，并在浏览器确认当前阶段高亮、终态标识正确。
  - 验收要求 — 进度线按阶段顺序显示，当前节点高亮，待补充和终态有明确标识，无接口或权限变化。
