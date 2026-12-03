# 本机专利家族档案

在本目录执行 `python local_dashboard.py`，浏览器默认打开 `http://127.0.0.1:8765`。源码运行需要 Python 3.10+，附图自动识别使用 `requirements.txt` 中的本机模型。旧式二进制 Word 容器读取组件 olefile 0.47 及其许可证位于 `third_party/word_ole`。

首页、归档步骤和 Windows 打包方式见[仓库使用说明](../../README.md)。程序和源文件都在本机处理。数据库与专利资料保存在 `data` 下，备份时复制完整目录。

本版使用 `dashboard_families.py` 管理家族、主稿与前案选择；`dashboard_word.py` 读取 Word 主文档、编号及内嵌位图，并比较段落；`dashboard_word_reader.py` 组织阅读分节和本机附图标号；`dashboard_file_lab.py` 管理文件、目录和预览。旧 PDF 保留在原有记录下。`dashboard_drawing_model.py` 通过本机 PP-OCRv4 定位原图中的标号。

在本目录运行 `python -m unittest test_family_board test_backend` 验证离线工作流程，运行 `python local_dashboard.py --check-runtime` 检查 Word 解析和静态资源。运行 `python local_dashboard.py --check-drawing-model` 验证识别模型和坐标输出。
