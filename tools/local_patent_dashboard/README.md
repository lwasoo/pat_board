# 本机专利家族档案

在本目录执行 `python local_dashboard.py`，浏览器默认打开 `http://127.0.0.1:8765`。源码运行需要 Python 3.10+，可从 `requirements.txt` 安装本机附图识别所需依赖。Windows 离线构建和用户操作见[仓库使用说明](../../README.md)。

## 代码目录

| 路径 | 负责什么 |
| --- | --- |
| `local_dashboard.py` | 源码和 Windows EXE 共用的启动入口 |
| `patent_dashboard/main.py` | 启动服务、打开浏览器和运行打包自检 |
| `patent_dashboard/web/` | HTTP 请求、API 路由和静态资源响应 |
| `patent_dashboard/documents/` | 家族目录、附件和旧 PDF 的存储与查找 |
| `patent_dashboard/reading/` | Word 解析、主稿与前案比对、附图识别和标注 |
| `patent_dashboard/excel/` | Excel 文件读写、预览和导入 |
| `patent_dashboard/` | 配置、SQLite 操作和家族业务 |
| `static/` | 台账、家族、文件管理、阅读页及共享的网页资源 |
| `build_tools/` | Windows 打包、源码离线包和 OCR 准备工具 |
| `tests/` | 服务、文档、Excel、识别和构建测试 |

源码模式的数据库与专利资料位于本目录的 `data/`。打包后位于 EXE 旁的 `data/`。备份时复制完整目录。旧式 Word 容器由 `third_party/word_ole/` 内的 olefile 0.47 读取。

## 验证

在本目录运行以下命令。

```sh
python -m unittest discover -q
python local_dashboard.py --check-runtime
python local_dashboard.py --check-drawing-model
```

附图模型自检需要本机识别依赖。Windows 打包从仓库根目录运行 `build.bat`。
