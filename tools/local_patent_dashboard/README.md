# 企业专利统计看板（单机版）

## 源码开发

在本目录执行 `python3 local_dashboard.py` 启动服务，默认监听 `127.0.0.1:8765`。
需要 Python 3.10+。台账使用标准库，PDF 解析依赖 PyMuPDF；先执行
`python -m pip install -r requirements.txt`。无桌面环境时可以用
`BROWSER=true python3 local_dashboard.py` 跳过自动打开浏览器。
`/health` 返回 `ok: true`、`mode: local` 表示服务已启动。

后端按职责拆分，模块位于启动脚本同目录，PyInstaller 仍使用原有 spec：

- `local_dashboard.py`：程序入口，供源码运行及 EXE 打包使用。
- `dashboard_config.py`：本地配置、数据与静态资源路径。
- `dashboard_validation.py`：共享字段整理与格式处理，不访问数据库或 HTTP。
- `dashboard_database.py`：SQLite 表结构、迁移和专利/费用持久化。
- `dashboard_excel.py`：Excel 解析与生成，保留现有导入规则。
- `dashboard_notifications.py`：企业微信通知及 Windows 定时任务。
- `dashboard_server.py`：台账 HTTP 路由及服务生命周期。
- `dashboard_document_routes.py`：PDF 上传、读取、重识别和校对接口。
- `dashboard_documents.py`：本地文件存储、后台 OCR、附图编号匹配。
- `dashboard_patent_text.py`：中美专利版面阅读顺序、章节边界、权利要求和 INID 字段解析。

依赖方向为：配置与字段处理 → 数据库/Excel → 通知 → HTTP 服务 → 入口。
模块使用 `dashboard_config` 中的统一路径，避免各自保存可变路径副本。
源码模式的 Windows 定时任务始终调用 `local_dashboard.py`。

在本目录执行 `python3 -m unittest discover -v` 运行测试。HTTP 回归测试使用
独立临时数据库和随机本地端口，不读写实际台账、不发送企业微信消息。
当前已知 Excel 费用国家归属的往返测试失败，结构整理未改变该业务规则。

## 使用说明

- 双击 EXE 后在本机 `127.0.0.1:8765` 启动。
- SQLite 数据库保存在 EXE 同目录的 `data` 文件夹；上传的 PDF 与识别结果保存在 `data/documents/<专利号>/_原文/<版本>/`，不发送到外部识别服务。备份时请保存整个 `data` 目录。
- 默认只允许本机访问；以后把 `local_config.json` 的 `host` 改为 `0.0.0.0`，并配置 Windows 防火墙后可扩展为公司内网版。
- “专利台账”支持国家/地区、代理编号、公开/授权/到期日、发明人、权项数量、稿件状态等字段，提供 Excel 模板、批量导入、手动增删改查，以及勾选或按筛选结果批量导出。
- Excel 导入兼容系统下载的“专利台账”模板，也兼容既有的“专利家族”工作表；合并单元格会按专利族自动继承，“申请号+公开号”和多行日期会自动拆分。
- 既有“费用”工作表会按国家和费用项目拆成逐条记录，导入“缴费管理”；金额、原始值和可识别的缴费日期都会保留。没有明确期限的历史费用不会触发临期提醒。
- 批量导出的 Excel 同时包含“专利台账”和“费用汇总”工作表；费用按一个专利一行展示。
- 月度、季度、年度统计集中在“统计分析”页；专利按族归集展示。
- “缴费管理”保存年费等费用，并在总览提醒 90 天内临期和逾期事项。
- “消息通知”可配置企业微信群机器人 Webhook；保存后由 Windows 定时任务每天检查，并在 90 天、30 天、7 天、当天和逾期阶段各推送一次。
- Webhook 仅保存在本机 `data/notification_config.json`，不会写入 Excel；自动推送要求电脑在设定时间处于开机登录状态并能访问企业微信。

## PDF 阅读与 OCR

点击台账中的专利名称或“打开专利”，进入阅读工作台，再上传 PDF。
支持最大 50 MB、150 页的未加密 PDF，每件专利保存一个当前版本。
更换文件会替换旧文件及校对结果，台账字段和费用不变。

- 左右栏可以独立查看基本信息、权利要求、说明书、附图、原 PDF 和本专利费用。
- 可拖动中间分隔条调整栏宽，“第二屏窗口”打开独立窗口，手动拖到第二块屏幕即可。
  同源窗口间通过 BroadcastChannel 同步部件选择、费用与校对结果。
- 独权和从权按引用文本区分，可分别筛选。从权展示识别出的引用编号；此分类应对照原文校对。
- 年费和其他费用分别作为专利的子项，可直接增删改；原有全局缴费台账保留作为汇总入口。
- 文字版 PDF 优先提取文字；整页扫描优先保留原始像素比例，避免不必要的插值降低文字质量；扫描页使用 Tesseract 高精度中文模型及英文 OCR，低置信度文字片段会单独提示核对。
  原 PDF 始终可读，OCR 缺失或未识别的页面会提示核对。
- 图号使用两种页面分割方式进行 OCR，并保留文字坐标；点击权利要求中的部件编号，
  另一栏高亮相同编号的候选位置。黄色虚线是候选、绿色是人工补标。
  这是编号匹配，不代表已理解附图引线或完成部件语义确认，不应当作无误的识别结论。
- 可用“校对识别文字”修改基本信息、权利要求和说明书；用“手工标注图号”在图中补标。
  这些结果不会自动覆盖台账。重新识别会替换人工校对结果，界面会先提示。
- 识别在后台逐页执行，服务中断后可“重新识别”。并发上传排队上限为 4 个文件。

### 安装 OCR

1. 安装 Tesseract 5（Linux 通常为系统包 `tesseract-ocr`；Windows 安装说明见
   <https://tesseract-ocr.github.io/tessdoc/Installation.html>）。
2. 在本目录执行 `python setup_ocr.py` 下载官方固定版本的中文和英文模型。
   脚本校验 SHA-256，并保留 TLS 校验；有效模型会复用。
3. 启动 `python local_dashboard.py`。访问 `/api/patents/document/capabilities` 可检查
   `pdf`、`ocr` 是否为 `true`，`languages` 是否包含 `chi_sim` 和 `eng`。

可通过 `PATENT_TESSERACT_CMD` 指定 Tesseract 可执行文件，或通过
`PATENT_TESSDATA_DIR` 指定已有模型目录。Windows 默认也会检查
`C:\Program Files\Tesseract-OCR\tesseract.exe`。

PyInstaller 打包前，应在同一 Python 环境安装 `requirements.txt` 并运行 `setup_ocr.py`；
直接调用 spec 时会收集本地 OCR 模型，但仍需外部 Tesseract。
推荐使用下文的 `build.bat` 生成完整便携目录，它会一起收集引擎、DLL 和模型。

### 验证

在本目录运行 `python -m unittest discover -v`。`test_documents.py` 使用生成的中文文字版和
扫描版 PDF 验证上传、页面分类、独权/从权、图号坐标、人工校对、文件读取和错误处理；
需要先安装上述 PDF/OCR 依赖。所有测试使用临时台账，不访问真实业务数据。

可选的浏览器回归：安装 `playwright` 与 Chromium 后执行 `python browser_smoke.py`。
该脚本使用临时数据验证台账入口、分栏、图号高亮、手工补标/撤销、第二窗口同步、
费用子项增删改、识别文字校对、PDF 更换及手机窄屏布局；不会修改业务台账。

## 解析规则 v2：中美真实 PDF 验证

PDF 自动识别章节，无需逐页手工指定类别。美国专利按左栏到底、再读右栏的顺序提取，
移除运行页眉、栏号及中缝行号；`Sheet N of M` 标识实际附图页，
`DESCRIPTION OF DRAWINGS` 属于说明书正文。`What is claimed is:` 可在页中切换章节，
同一 PDF 页可以同时包含说明书与权利要求，跨栏和跨页的权利要求会接续。
中文页面保留已有可用文字，短续页不会仅因文字少就强制 OCR。
INID 字段支持中英文标签；部件名称支持带括号和不带括号的编号。

会将提取项数、章节页数与首页声明交叉检查；不一致时明确提示核对，不会补造内容。
这些规则不是专利局结构化全文的替代品，也不能保证各种扫描质量、排版都无需校对。

升级时先退出旧服务，再更新源码并重新启动。已有 PDF 的旧识别结果会提示规则更新，
点击“重新识别”应用新解析。原 PDF、台账及费用不需要重建；已人工校对的识别文字
会在重新识别时被替换，界面会先提示。

实际验证了用户提供的 `CN119853429A`（28 页）与 `US10211630B1`（22 页）。
前者提取 19 项权利要求（1 项独权），后者提取 24 项（4 项独权），分别验证了 11 页与
7 页附图及图号定位。真实样本回归的使用方式及逐页预期见
[fixtures README](tests/fixtures/patents/README.md)。PDF 原文件不随代码提交。

### Windows EXE 出现 WinError 2

识别模型（`chi_sim.traineddata`、`eng.traineddata`）与 OCR 引擎是不同的依赖。
直接调用 spec 时只收集模型；新版 `build.bat` 会将 Tesseract 与 DLL 收集到 EXE 旁边的便携目录，不会塞入单个 EXE。
手工打包且未携带引擎的旧 EXE 运行扫描件及附图 OCR 时需安装 Tesseract 5；默认查找 PATH 及
`C:\Program Files\Tesseract-OCR\tesseract.exe`，也支持 EXE 同目录的
`ocr/tesseract/tesseract.exe`。便携分发需要复制完整运行目录及依赖 DLL，不能只复制一个 EXE。
通过 `PATENT_TESSERACT_CMD` 指定其他安装路径时，应在设置该变量的同一终端启动看板。

程序上传 PDF 后将其保存为 `data/documents/<专利号>/_原文/<版本>/original.pdf`，并将该路径写入 SQLite。
上传前的中文名称、空格及括号不需要手工处理；请保留系统管理的 _原文 目录。审查文件、通知书可放在同一专利目录，缴费凭证可从缴费明细进入“年费文件”上传。文件实验室支持全库文件名搜索、新建文件夹、上传、下载和删除。删除最后一项后会回收空的父目录。旧版 PDF 会在首次访问该专利时连同识别结果一起迁移。
若已改名，应按数据库记录恢复原路径或通过页面重新上传，保留一份外部原件。
更新后的报错会区分缺少 OCR 引擎、引擎/DLL 无法启动以及原始 PDF 路径缺失。
Windows 路径查找和缺少引擎的情况已有模拟回归测试，尚未在 Windows 实机上执行打包验证。

OCR 引擎缺失时，不再逐页栅格化并重复同一错误：全扫描文件的空结果会标记为识别失败，
可用的原 PDF 保留；包含可提取文字的 PDF 仍可阅读，并提示部分 OCR 未完成。
旧版本缓存中“全部文字为空但状态成功”的结果也会在读取时提示失败，人工校对过的内容保留。
运行诊断接口 `/api/patents/document/capabilities` 的 `engineFound` 表示是否找到引擎，
`ocr` 还要求具备中英文模型。安装或配置引擎后需重新识别，更新提示逻辑不能代替安装引擎。

## 一键构建 Windows 完整便携版

### 从 Git 仓库获得源码与依赖

`trial/patent-reader` 的 `.offline-build` 目录保存 Python、PyInstaller、PyMuPDF、OCR 引擎、DLL 和模型的 ZIP 分卷及 SHA-256 清单。正常 `git clone` 或 `git pull` 后双击根目录 `build.bat`，脚本在本地校验、合并、解压依赖，再编译源码。无需另行下载安装包，也无需 Git LFS。

首次解压后的 Python 位于 `.build-python`，OCR 依赖位于源码目录的 `ocr`。解压目录不会重复提交到 Git。修改 Python、HTML、JS、CSS 后再次运行 `build.bat` 即可。

GitHub Windows 工作流生成分卷后，会移除验证目录中的已解压依赖，通过正常构建入口重新恢复并编译，检查通过才将依赖提交到当前分支。编译检查限制系统 PATH、用户 Python 包路径和下载代理。

首次拉取约额外传输 146 MB，之后未更新的依赖由 Git 复用。源码依赖 ZIP 仍可在成功的 Actions 运行中下载，用于整包复制。

### 在已有依赖的电脑离线编译源码

在 64 位 Windows 上双击项目根目录的 `build.bat`：

1. 优先使用 `.build-python`，其次复用项目 `.build-venv`、`.venv` 或指定的 Python 3.10+（64 位）环境。
2. 检查本地 PyInstaller 和 PyMuPDF，不运行 pip，不安装或下载依赖。
3. 寻找本地 Tesseract；缺少时明确报错，不运行 WinGet 或下载安装器。
4. 校验本地中英文模型，将 Tesseract、依赖 DLL 和许可文件一起收集到输出；模型缺失或损坏时停止，不联网下载。
5. 将包移到另一个含空格及中文的目录，以不含原安装目录的 PATH 验证引擎启动、模型加载、
   两个模型的实际识别，以及打包后的应用运行依赖。检查不通过会停止发布输出。
6. 生成 `outputs/单机版专利看板`。更新输出只替换程序管理的文件，既有 `data` 目录保持原样。

离线编译后生成的应用目录可以单独分发：

```text
outputs/单机版专利看板/
  企业专利统计看板.exe
  ocr/
    tesseract/  # 引擎及依赖 DLL
    tessdata/   # chi_sim、eng 及模型许可证
```

运行编译出的应用时双击 EXE，移动应用目录时保留相邻的 `ocr` 和已有 `data`。
源码依赖包用于修改源码后再次编译，编译后的应用目录用于运行看板。

可选参数（在项目根目录的 PowerShell 中运行）：

```powershell
# 指定已有的本地 OCR 引擎
.\build.bat -TesseractExe "D:\Tesseract-OCR\tesseract.exe"

# 指定 Python，结束时不等待按键
.\build.bat -Python "C:\Path\To\python.exe" -NoPause
```

旧版的 `-PipIndex`、`-OcrInstaller` 和 `-NoInstallOcr` 参数已移除，构建流程默认离线。

`--check-runtime` 是打包工具使用的无服务诊断参数，不会初始化台账或监听端口。
便携文件收集、移位检查调用、失败回滚、数据保护和运行时查找已有回归测试。
已在 Windows 执行离线构建，并验证移位后的 OCR 和直接启动 EXE 的依赖检查。


## 独立阅读工作台与 PPUBS 全文

启动后的 `/` 是独立文献库，支持直接上传 PDF 或添加公开号。阅读条目与文件使用独立数据库表，无需创建专利台账或费用。已有台账附件仍可从文献库访问；年费与台账位于 `/index.html`，阅读页不再包含费用标签。

在文献库添加美国公开号，例如 `US20250337340A1`、`US10211630B1`，也可只输入 `US10211630` 或 `20250337340`，添加并打开后自动获取。省略类型码时会根据检索结果解析；查到多个版本会显示选择按钮，选定后保存完整公开号。连接器按公开号及文献类型精确匹配 PPUBS 结果，缓存摘要、IPC、权利要求、说明书、来源与获取时间。获取由后台单线程队列执行，刷新浏览器后仍可查看状态。可在“PDF 提取”和“电子全文”之间切换；人工校对结果属于 PDF 提取内容。

PPUBS 使用公开检索会话，无需 USPTO ODP Key。连接器参考 Apache-2.0 的 patent-client-agents 协议，以标准库适配当前 Python 3.11，许可证随程序放在 third_party。无需新增 Python 包或重新下载编译依赖。每次只查用户指定的一篇文献，服务拒绝、限流、网络不可达和文献不匹配会明确报错。

当前云环境的网络白名单未包含 `ppubs.uspto.gov`，真实在线请求被代理拦截，因此尚未验证该环境或中国内地访问的可用性。会话协议、版本匹配、失败保留缓存、独立文件存储和浏览器流程有本地测试。浏览器成功全文场景使用模拟服务数据，不能作为线上取回成功的证明。

验证命令：

```sh
python -m unittest discover -s tools/local_patent_dashboard -p test_reader.py
python tools/local_patent_dashboard/browser_reader_smoke.py
```


选定版本并取得全文后，后台会自动获取缺少的原文 PDF。已有全文的美国公开号条目也会在打开时补取 PDF。失败后可以单独点击重试。PPUBS 的图像服务会创建打印任务，生成原始 PDF，再下载至本机。PDF 保存后即可打开原件。下载的美国文献使用电子全文，附图目录和编号位置优先读取 PDF 文字层。查看附图时，只有候选扫描页需要识别页眉。点击缺少坐标的部件编号时，再对附图页运行 OCR。可用「完整提取 PDF 文字」单独提取本地正文。手动上传的文件仍使用完整识别流程。下载可能需要数分钟；服务不提供图像信息、生成失败或下载超时时会单独提示，已缓存全文仍可阅读。

下载前后都会核对文献版本。后台任务不会覆盖已有 PDF，也不会在文献删除后恢复文件。已有 PDF 时可直接使用附图面板或“原 PDF”；需要替换时使用上传入口。当前环境无法直连 PPUBS，图片下载流程通过本地模拟服务验证，线上成功情况需要在可连接 USPTO 的网络中确认。


说明书按原始段号和段落显示，支持 `[0003]`、带空格或全角括号的段号以及粘在上一段末尾的段号。电子全文保留 HTML 段落标签和换行边界，旧缓存可按现有段号、换行重新排版。没有原文段号的段落显示自动生成的阅读编号，并明确提示编号用途；章节标题单独显示。PDF 的物理换行会在段内合并。

可运行 `python tools/local_patent_dashboard/browser_description_smoke.py` 验证原始编号、粘连段号、段内引用、旧缓存、自动阅读编号和手机布局。若旧缓存已失去全部段号和段落分隔，请重新获取全文以恢复 HTML 段落边界。
