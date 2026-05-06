# figure-check

[![Python 3.10+](https://img.shields.io/badge/python-3.10+-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![imagehash](https://img.shields.io/badge/imagehash-4.3.2-orange.svg)](https://github.com/JohannesBuchner/imagehash)

**论文图片完整性自动检测工具** — 检测图片重复、区域重叠、WB 条带拼接等学术不端问题。面向审稿人、研究者、学生的投稿前自查。

> 所有图片自动转为无损 PNG 后检测，避免 JPEG 压缩污染检测信号。

## 快速开始

```bash
pip install imagehash Pillow numpy pymupdf
python figure_check.py your_figures/ -o report/
```

## 检测能力

| 检测类型 | 方法 | 覆盖场景 |
|---------|------|---------|
| **精确重复** | MD5 逐像素比对 | 直接复制粘贴的图片区域 |
| **感知相似** | dHash + pHash + aHash + wHash 四重交叉验证 | JPEG 压缩后复用、轻微亮度调整 |
| **跨图区域重叠** | 128px 非重叠分块像素差比对 | 不同 figure 间复用同一病理/细胞图片 |
| **WB 条带拼接** | 行内均匀性分析 + 纵向梯度扫描 | Western blot 条带人工拼接、裁切 |

### 验证策略

- **MD5 精确匹配**：位级一致，假阳性趋近于零
- **感知哈希**：4 种算法至少 3 种命中 + 像素差定量确认，单哈希误报被滤除
- **非重叠分块**：块与块之间无像素共享，消除滑动窗口相邻重合导致的假阳性
- **空白预过滤**：灰度 > 235 且占比 > 70% 的分块跳过，纯背景不参与检测

## 输出示例

```markdown
# 图片完整性检测报告

## 🎯 核心发现
✅ 未发现明显问题

| 问题类型 | 数量 |
|---|---|
| 完全重复 (MD5) | 0 |
| 高度相似 (多哈希确认) | 0 |
| 跨图区域重叠 | 0 |
| WB 条带拼接可疑 | 0 |
```

问题区域会自动标注红框并生成证据截图，嵌入报告。

## 支持格式

| 格式 | 说明 |
|------|------|
| PNG / JPG / JPEG / TIFF | 直接检测 |
| PDF | 通过 pymupdf 逐页提取（需要 `pip install pymupdf`） |

## 使用方式

```bash
# 检测整个目录
python figure_check.py Figures/ -o check_result/

# 检测指定文件
python figure_check.py Fig1.pdf Fig2.png Fig3.jpg -o result/

# 自定义输出目录
python figure_check.py *.png --output my_report/
```

## 阈值调整

编辑 `figure_check.py` 顶部的配置常量：

```python
BLOCK_SIZES = [250, 128]          # 分块大小
HASH_THRESHOLDS = {
    "dhash": 8,                   # Hamming 距离 ≤ 8 → 可疑（降低更敏感）
    "phash": 6,
    "ahash": 6,
    "whash": 8,
}
PIXEL_DIFF_EXACT   = 1.0         # 像素差 < 1.0 → 几乎完全一致
PIXEL_DIFF_SUSPECT = 5.0         # 像素差 < 5.0 → 高度相似
```

## 检测流程

```
输入文件（任意格式）
    │
    ▼
[Phase 1] 格式归一化 → 全部转 PNG
    │
    ▼
[Phase 2] MD5 精确匹配 → 非重叠 250px/128px 分块
    │
    ▼
[Phase 3] 感知哈希粗筛 → 4 种哈希，≥3 命中 → 像素差验证
    │
    ▼
[Phase 4] 病理区域重叠 → 128px 分块跨图比对
    │
    ▼
[Phase 5] WB 条带拼接 → 行均匀性 + 梯度突变
    │
    ▼
[Phase 6] 报告生成 → Markdown + 红框标注证据图
```

## 依赖

- Python ≥ 3.10
- [imagehash](https://github.com/JohannesBuchner/imagehash) — 感知哈希算法库
- Pillow — 图片 I/O
- NumPy — 像素级运算
- pymupdf (可选) — PDF 支持

## 局限性与规划

- ✅ 精确复制检测
- ✅ 轻微亮度/压缩复制检测
- ❌ 几何变换（旋转、翻转、缩放）— 规划中 (SIFT+RANSAC)
- ❌ 自动面板分割 — 规划中 (灰度投影)

## 许可

MIT License — 详见 [LICENSE](LICENSE)
