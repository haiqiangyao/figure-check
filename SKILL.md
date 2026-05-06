---
name: figure-check
description: 论文图片完整性自动检测 — 检测图片重复、区域重叠、WB条带拼接等学术不端问题。所有图片自动转为无损PNG后检测。集成 imagehash（dHash/pHash/aHash/wHash）多哈希交叉验证 + MD5精确匹配 + 像素差异定量。适用于审稿、自查、投稿前检查。触发场景：(1) 用户提供论文PDF/图片要求检查图片问题 (2) 审稿人需要检查投稿论文的图片完整性 (3) 学生/研究者投稿前自查 (4) 任何需要检测图片重复、拼接、区域复用的场景
compatibility: 需要 Python 3.10+, imagehash, Pillow, numpy, pymupdf (可选，PDF支持)
---

# figure-check — 论文图片完整性检测

使用 `scripts/figure_check.py` 对论文图片做多级自动化检测。

## 快速使用

```bash
# 单文件或目录
python3 scripts/figure_check.py Fig1.pdf Fig2.png Fig3.jpg -o result/

# 检测整个目录（支持 jpg/png/tif/pdf）
python3 scripts/figure_check.py figures/ --output check_report/
```

**第一步永远是将所有图片转为无损 PNG**，后续所有检测在无损域进行。

## 检测能力

### 1. 精确重复 (MD5)
逐像素 MD5 比对，检测完全相同的图片区域——直接复制粘贴。

### 2. 感知相似 (多哈希交叉验证)
dHash + pHash + aHash + wHash 四种感知哈希，至少 3 种命中才标记为可疑，再以像素差定量确认。覆盖 JPEG 压缩后复用、轻微亮度调整复用。

### 3. 跨图区域重叠
对所有 128×128 非空白分块做跨图像素差比对，检测不同 figure 间的病理图片、细胞图片重复。

### 4. WB 条带拼接
识别 WB 图片特征（水平连续暗色条带 + 行内均匀），检测条带间的人工拼接边界。

## 报告解读

报告以"问题优先"结构呈现：
1. **核心发现** — 总体评估和问题数量表
2. **问题详情** — 每处可疑的坐标、像素差、哈希距离
3. **证据图片** — 自动标注红框的问题区域截图

## 阈值调整

编辑 `scripts/figure_check.py` 顶部的配置常量：

- `HASH_THRESHOLDS` — 各哈希算法的 Hamming 距离阈值，降低 = 更敏感
- `PIXEL_DIFF_EXACT` — 像素差临界值，< 1.0 视为几乎完全一致
- `PIXEL_DIFF_SUSPECT` — 像素差可疑阈值，< 5.0 视为高度相似

## 环境准备

```bash
pip install imagehash Pillow numpy
pip install pymupdf    # 可选，PDF 支持
```

## 设计原则

- **无损优先**：所有图片先转 PNG，避免二次压缩干扰检测信号
- **多信号交叉**：单一哈希不可靠，四种哈希 + MD5 + 像素差构成多级证据链
- **假阳性控制**：空白过滤 + 非重叠分块 + 3/4 哈希命中才标记
- **问题附证据**：报告嵌入选框标注的异常区域截图，一目了然
- **零配置可用**：默认阈值覆盖常见场景，阈值集中在一处方便调整
