# 专利附图编号视觉模型实验

在 Linux CPU 上对比看板现用的两次 Tesseract 识别和 RapidOCR 1.4.4 自带的 PP-OCRv4 文本检测、识别 ONNX 模型。两种方法接收同一页渲染图，单线程运行，跳过 PDF 文字层。正式看板仍优先读取文字层。实验只评估图面编号及位置。

| 文献及 PDF 页 | 人工核对的编号位置 | Tesseract 命中 / 额外候选 / 秒 | PP-OCRv4 命中 / 额外候选 / 秒 |
|---|---:|---:|---:|
| US10211630B1 第 3 页 | 15 | 12 / 8 / 1.69 | 13 / 0 / 3.57 |
| CN119853429A 第 20 页 | 20 | 14 / 6 / 0.95 | 18 / 1 / 2.79 |
| 合成后缀对照图，单列 | 16 | 8 / 7 / 0.37 | 16 / 0 / 0.72 |

在运行推理前，按页面图像记录每处部件编号的原文和中心点。相同编号出现在两个位置时分别计数。命中要求编号完整一致，框中心距离人工中心横向不超过页宽的 1.5%，纵向不超过页高的 1%。每个预测框至多匹配一个位置，剩余预测框计为额外候选。两种方法都限制编号格式和页面纵向范围，保留各自识别器的检测结果及默认置信度规则。计时含识别和候选筛选，模型加载、PDF 渲染及写图另计。两页样本仅用于验证可行性。

下图节选自 CN119853429A 第 20 页图 2D，绿框为命中，橙圈为漏检，红框为额外候选。PP-OCRv4 找回了左侧的 10、20 和 131。该页两处 1a 分别与 BOTTOM、TOP 合并为整行，纯编号筛选没有留下这两处。美国页的 128 则仅由 Tesseract 命中。

![图 2D 两种方法的定位结果](drawing-model-comparison.png)

后缀对照图由脚本生成，含 116B、118A、118B、122A、122B、120A、120B、102B，两种字号，并交替设置引线贴近或留缝。此对照不代表 US20200286670A1 原件的识别率。

## 复现与试用

实验依赖装在独立 Python 环境中。使用 Python 3.12、PyMuPDF、Tesseract 英文模型、Pillow 10.1+、rapidocr-onnxruntime==1.4.4。本次使用 ONNX Runtime 1.32.0。模型随 RapidOCR wheel 提供，推理从本机读取 PDF。正式版按需调用同一模型并缓存候选框，扫描正文继续使用 Tesseract。

在 tools/local_patent_dashboard 目录运行以下命令。回归样本放置方式见 tests/fixtures/patents/README.md。

```sh
python experiments/compare_drawing_models.py --output ./vision-results
```

试其他 PDF 可指定本机文件和实际页码。输出两张叠框图及 results.json。自选页蓝框为候选位置，需要对照原图核对。

```sh
python experiments/compare_drawing_models.py --pdf "publication.pdf" --page 3 --output ./vision-results
```
