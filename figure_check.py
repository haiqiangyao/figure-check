#!/usr/bin/env python3
"""figure-check: 论文图片完整性自动检测工具
检测图片重复、区域重叠、WB条带拼接等学术问题。
所有图片自动转换为PNG后再做检测。
"""

import argparse
import hashlib
import json
import os
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import List, Tuple, Optional, Dict

import imagehash
import numpy as np
from PIL import Image, ImageDraw, ImageFont

# ── 配置常量 ──────────────────────────────────────────────
BLOCK_SIZES = [250, 128]          # 分块大小（粗/细）
HASH_THRESHOLDS = {
    "dhash": 8,                   # dHash Hamming ≤ 8 → 可疑
    "phash": 6,                   # pHash Hamming ≤ 6 → 可疑
    "ahash": 6,                   # aHash Hamming ≤ 6 → 可疑
    "whash": 8,                   # wHash Hamming ≤ 8 → 可疑
}
PIXEL_DIFF_EXACT   = 1.0         # 均值像素差 < 1 → 几乎完全一致
PIXEL_DIFF_SUSPECT = 5.0         # 均值像素差 < 5 → 高度相似
BLANK_GRAY = 235                 # 灰度 > 235 视为空白
BLANK_RATIO = 0.70               # 空白比例 > 70% → 跳过
SUB_REGION = 50                  # 子区域细粒度扫描窗口
WB_BAND_THRESHOLD = 0.85         # WB 条带相似度阈值

# ── 工具函数 ──────────────────────────────────────────────

def to_png(input_path: Path, output_dir: Path) -> Path:
    """将任意图片/PDF 转换为 PNG。PDF 逐页提取。"""
    suffix = input_path.suffix.lower()
    if suffix == ".pdf":
        try:
            import fitz
        except ImportError:
            raise ImportError("PDF 支持需要 pymupdf: pip install pymupdf")
        doc = fitz.open(input_path)
        pages = []
        for i, page in enumerate(doc):
            pix = page.get_pixmap(dpi=150)
            out = output_dir / f"{input_path.stem}_p{i+1}.png"
            pix.save(out)
            pages.append(out)
        doc.close()
        return pages[0] if len(pages) == 1 else pages
    else:
        img = Image.open(input_path).convert("RGB")
        out = output_dir / f"{input_path.stem}.png"
        img.save(out, format="PNG")
        return out


def is_blank(arr: np.ndarray, threshold: int = BLANK_GRAY) -> bool:
    gray = np.mean(arr, axis=2) if arr.ndim == 3 else arr
    return np.mean(gray > threshold) > BLANK_RATIO


def md5_hash(arr: np.ndarray) -> str:
    return hashlib.md5(arr.tobytes()).hexdigest()


def compute_hashes(img: Image.Image, block_size: int) -> dict:
    return {
        "dhash": str(imagehash.dhash(img, hash_size=16)),
        "phash": str(imagehash.phash(img, hash_size=8)),
        "ahash": str(imagehash.average_hash(img, hash_size=8)),
        "whash": str(imagehash.whash(img, hash_size=8)),
    }


def hamming(h1: str, h2: str) -> int:
    n1 = int(h1, 16)
    n2 = int(h2, 16)
    return bin(n1 ^ n2).count("1")


def pixel_diff(a1: np.ndarray, a2: np.ndarray) -> float:
    return float(np.mean(np.abs(a1.astype(float) - a2.astype(float))))


def detect_wb_splicing(arr: np.ndarray) -> List[dict]:
    """检测 WB 图片的条带拼接痕迹。
    先判断图片区域是否具有 WB 特征（水平连续暗色条带 + 行内均匀），
    再对条带上下边缘做连续性检测查找拼接边界。
    """
    h, w = arr.shape[:2]
    if h < 80 or w < 80:
        return []
    gray = np.mean(arr, axis=2) if arr.ndim == 3 else arr

    # ── WB 特征识别 ──
    # WB 条带: 一整行像素同时变暗 (row-wise std 低)
    # 普通图表: 文本/线条导致部分像素暗 (row-wise std 高)
    row_mean = np.mean(gray, axis=1)             # 每行平均亮度
    row_std  = np.std(gray, axis=1)              # 每行亮度标准差
    bg_mean  = np.percentile(row_mean, 85)

    # 条带候选: 整行偏暗 + 行内均匀 (std < 20)
    band_mask = (row_mean < bg_mean - 35) & (row_std < 20)
    band_indices = np.where(band_mask)[0]
    if len(band_indices) < h * 0.03:
        return []
    if len(band_indices) > h * 0.45:
        return []

    # 将连续暗色行聚合成条带
    gaps = np.where(np.diff(band_indices) > 3)[0]
    clusters = np.split(band_indices, gaps + 1)
    bands_wide_enough = [c for c in clusters if len(c) >= 5]
    if len(bands_wide_enough) < 2:
        return []

    # ── 条带间拼接检测 ──
    gradient = np.abs(np.diff(row_mean))
    strong_grad = np.where(gradient > np.percentile(gradient, 97))[0]
    regions = []
    if len(strong_grad) > 0:
        grad_clusters = np.split(strong_grad, np.where(np.diff(strong_grad) > 3)[0] + 1)
        for c in grad_clusters:
            if 2 <= len(c) <= 15:
                regions.append({"y_start": int(c[0]), "y_end": int(c[-1]),
                                "gradient": round(float(gradient[c[0]]), 2)})
    return regions if len(regions) > 0 else []


# ── 核心检测器 ─────────────────────────────────────────────

class FigureChecker:
    def __init__(self, input_paths: List[str], output_dir: str = "figure_check_report"):
        self.input_paths = [Path(p) for p in input_paths]
        self.output_dir = Path(output_dir)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.png_dir = self.output_dir / "png"
        self.png_dir.mkdir(exist_ok=True)
        self.evidence_dir = self.output_dir / "evidence"
        self.evidence_dir.mkdir(exist_ok=True)
        self.images: Dict[str, np.ndarray] = {}
        self.pil_images: Dict[str, Image.Image] = {}
        self.report = {
            "start_time": datetime.now().isoformat(),
            "files": [],
            "exact_duplicates": [],
            "similar_regions": [],
            "pathology_overlap": [],
            "wb_splicing": [],
            "summary": {},
        }

    def load_all(self):
        """Phase 1: 加载所有图片，统一转 PNG"""
        for p in self.input_paths:
            if not p.exists():
                print(f"⚠ 跳过不存在的文件: {p}")
                continue
            result = to_png(p, self.png_dir)
            if isinstance(result, list):
                for r in result:
                    self._register(r)
            else:
                self._register(result)

    def _register(self, png_path: Path):
        name = png_path.stem
        pil = Image.open(png_path).convert("RGB")
        arr = np.array(pil)
        self.images[name] = arr
        self.pil_images[name] = pil
        self.report["files"].append({"name": name, "size": list(arr.shape[:2]),
                                     "path": str(png_path.relative_to(self.output_dir))})

    def check_exact_duplicates(self):
        """Phase 2: MD5 精确匹配 — 检测完全相同的图片或区域"""
        md5_map = defaultdict(list)
        for name, arr in self.images.items():
            h, w = arr.shape[:2]
            for bs in BLOCK_SIZES:
                for y in range(0, h - bs + 1, bs):
                    for x in range(0, w - bs + 1, bs):
                        region = arr[y:y+bs, x:x+bs]
                        if is_blank(region):
                            continue
                        m = md5_hash(region)
                        md5_map[m].append((name, x, y, bs))
        dupes = []
        seen_pairs = set()
        for m, entries in md5_map.items():
            if len(entries) < 2:
                continue
            for i in range(len(entries)):
                for j in range(i + 1, len(entries)):
                    n1, x1, y1, bs1 = entries[i]
                    n2, x2, y2, bs2 = entries[j]
                    key = tuple(sorted([(n1, x1, y1), (n2, x2, y2)]))
                    if key in seen_pairs:
                        continue
                    seen_pairs.add(key)
                    dupes.append({
                        "fig1": n1, "pos1": f"{x1},{y1}", "block": bs1,
                        "fig2": n2, "pos2": f"{x2},{y2}", "severity": "critical",
                        "detail": "完全相同的像素区域 (MD5 匹配)"
                    })
        self.report["exact_duplicates"] = dupes

    def check_perceptual_similarity(self):
        """Phase 3: 感知哈希粗筛 + 像素差验证"""
        all_panels = []
        for name, arr in self.images.items():
            h, w = arr.shape[:2]
            for bs in BLOCK_SIZES:
                for y in range(0, h - bs + 1, bs):
                    for x in range(0, w - bs + 1, bs):
                        region = arr[y:y+bs, x:x+bs]
                        if is_blank(region):
                            continue
                        pil = Image.fromarray(region)
                        hashes = compute_hashes(pil, bs)
                        all_panels.append((name, x, y, bs, hashes, pil))
        matches = []
        for i in range(len(all_panels)):
            for j in range(i + 1, len(all_panels)):
                n1, x1, y1, bs1, h1, pil1 = all_panels[i]
                n2, x2, y2, bs2, h2, pil2 = all_panels[j]
                if n1 == n2 and (abs(x1 - x2) < bs1 and abs(y1 - y2) < bs1):
                    continue
                scores = {}
                for algo, thresh in HASH_THRESHOLDS.items():
                    scores[algo] = hamming(h1[algo], h2[algo])
                hit_count = sum(1 for a, t in HASH_THRESHOLDS.items() if scores[a] <= t)
                if hit_count >= 3:
                    diff = pixel_diff(np.array(pil1), np.array(pil2))
                    if diff < PIXEL_DIFF_SUSPECT:
                        severity = "critical" if diff < PIXEL_DIFF_EXACT else "high"
                        matches.append({
                            "fig1": n1, "pos1": f"{x1},{y1}", "block": bs1,
                            "fig2": n2, "pos2": f"{x2},{y2}", "pixel_diff": round(diff, 2),
                            "hash_scores": scores, "severity": severity,
                            "detail": self._describe(diff, scores)
                        })
        self.report["similar_regions"] = matches

    def check_pathology_overlap(self):
        """Phase 4: 病理/细胞/IF 图片跨图比对"""
        # 对所有 non-blank 128x128 分块做跨图像素差比对
        panels_by_file = defaultdict(list)
        for name, arr in self.images.items():
            h, w = arr.shape[:2]
            bs = 128
            for y in range(0, h - bs + 1, bs):
                for x in range(0, w - bs + 1, bs):
                    region = arr[y:y+bs, x:x+bs]
                    if is_blank(region):
                        continue
                    panels_by_file[name].append((x, y, region))
        overlaps = []
        names = list(panels_by_file.keys())
        for i in range(len(names)):
            for j in range(i + 1, len(names)):
                for x1, y1, r1 in panels_by_file[names[i]]:
                    for x2, y2, r2 in panels_by_file[names[j]]:
                        diff = pixel_diff(r1, r2)
                        if diff < PIXEL_DIFF_SUSPECT:
                            overlaps.append({
                                "fig1": names[i], "pos1": f"{x1},{y1}",
                                "fig2": names[j], "pos2": f"{x2},{y2}",
                                "pixel_diff": round(diff, 2),
                                "severity": "critical" if diff < PIXEL_DIFF_EXACT else "medium",
                            })
        self.report["pathology_overlap"] = overlaps

    def check_wb_splicing(self):
        """Phase 5: WB 条带拼接检测"""
        for name, arr in self.images.items():
            suspicious = detect_wb_splicing(arr)
            if suspicious:
                self.report["wb_splicing"].append({
                    "image": name,
                    "suspicious_regions": suspicious,
                    "detail": f"检测到 {len(suspicious)} 处可疑梯度突变，可能为条带拼接"
                })

    def run_full(self):
        self.load_all()
        print(f"[1/5] 已加载 {len(self.images)} 张图片")
        self.check_exact_duplicates()
        print(f"[2/5] 精确匹配完成: {len(self.report['exact_duplicates'])} 对完全重复")
        self.check_perceptual_similarity()
        print(f"[3/5] 感知哈希完成: {len(self.report['similar_regions'])} 对高度相似")
        self.check_pathology_overlap()
        print(f"[4/5] 病理区域比对完成: {len(self.report['pathology_overlap'])} 对重叠")
        self.check_wb_splicing()
        print(f"[5/5] WB 拼接检测完成: {len(self.report['wb_splicing'])} 张可疑")
        self._summarize()
        return self.report

    def _summarize(self):
        issues = {
            "exact_duplicates": len(self.report["exact_duplicates"]),
            "similar_regions": len(self.report["similar_regions"]),
            "pathology_overlap": len(self.report["pathology_overlap"]),
            "wb_splicing": len(self.report["wb_splicing"]),
        }
        total = sum(issues.values())
        if total == 0:
            verdict = "✅ 未发现明显问题"
        elif issues["exact_duplicates"] > 0:
            verdict = "🚨 发现完全重复区域，存在论文图片造假高风险"
        else:
            verdict = "⚠️ 发现可疑区域，建议人工复核"
        self.report["summary"] = {"issues": issues, "total": total, "verdict": verdict}

    def _describe(self, diff: float, scores: dict) -> str:
        if diff < 1.0:
            return "几乎完全一致 — 极可能为复制粘贴"
        if diff < 3.0:
            return "高度相似 — 需人工确认是否为同一图片经轻微修改"
        return f"感知哈希高度匹配 ({', '.join(f'{k}={v}' for k,v in scores.items())}) — 建议复核"

    def _annotate_problem_image(self, name: str, positions: List[Tuple[int, int, int]], label: str) -> Path:
        """在问题图片上画框标注，保存到 evidence/"""
        if name not in self.pil_images:
            return None
        img = self.pil_images[name].copy()
        draw = ImageDraw.Draw(img)
        for x, y, bs in positions:
            try:
                draw.rectangle([x, y, x + bs, y + bs], outline="red", width=3)
            except Exception:
                draw.rectangle([x, y, x + bs, y + bs], outline="red")
        out_path = self.evidence_dir / f"{name}_{label}.png"
        img.save(out_path)
        return Path(out_path).relative_to(self.output_dir)

    def generate_report(self) -> Path:
        """Phase 6: 生成 Markdown 报告（问题优先 + 证据图片嵌入）"""
        lines = []
        r = self.report
        s = r["summary"]
        lines.append("# 图片完整性检测报告")
        lines.append(f"**检测时间**：{r['start_time'][:19]}")
        lines.append(f"**检测文件**：{len(self.images)} 张")
        lines.append(f"**方法**：MD5精确匹配 + 感知哈希(dHash/pHash/aHash/wHash) + 像素差异 + WB拼接检测\n")

        # ── 问题摘要 ──
        lines.append("## 🎯 核心发现")
        lines.append(f"**{s['verdict']}**")
        lines.append(f"| 问题类型 | 数量 |")
        lines.append(f"|---|---|")
        lines.append(f"| 完全重复 (MD5) | {s['issues']['exact_duplicates']} |")
        lines.append(f"| 高度相似 (多哈希确认) | {s['issues']['similar_regions']} |")
        lines.append(f"| 跨图区域重叠 | {s['issues']['pathology_overlap']} |")
        lines.append(f"| WB 条带拼接可疑 | {s['issues']['wb_splicing']} |")
        if s["total"] == 0:
            lines.append("\n✅ 所有检查项通过，未发现图片重复、区域重叠或条带拼接等学术问题。")

        # ── 问题详情 ──
        evidence_refs = self._collect_evidence()
        if evidence_refs:
            lines.append("\n## 🚨 问题证据")
        for cat, title in [("exact_duplicates", "完全重复区域 (MD5 精确匹配)"),
                           ("similar_regions", "高度相似区域 (多哈希确认)"),
                           ("pathology_overlap", "跨图病理区域重叠"),
                           ("wb_splicing", "WB 条带拼接可疑")]:
            items = r[cat]
            if not items:
                continue
            lines.append(f"\n### {title}（{len(items)} 处）")
            for idx, item in enumerate(items):
                if cat == "wb_splicing":
                    lines.append(f"\n**{idx+1}. {item['image']}**")
                    lines.append(f"  - {item['detail']}")
                    for reg in item["suspicious_regions"]:
                        lines.append(f"  - 可疑条带边界: y={reg['y_start']}-{reg['y_end']}, 梯度={reg['gradient']}")
                else:
                    sev = item.get("severity", "medium")
                    icon = "🚨" if sev == "critical" else "⚠️"
                    lines.append(f"\n{icon} **{idx+1}. {item['fig1']} ↔ {item['fig2']}**")
                    lines.append(f"  - 位置: ({item['pos1']}) ↔ ({item['pos2']}), 分块={item.get('block','?')}px")
                    if "pixel_diff" in item:
                        lines.append(f"  - 像素差: {item['pixel_diff']}")
                    if "hash_scores" in item:
                        lines.append(f"  - 哈希: {item['hash_scores']}")
                    if "detail" in item:
                        lines.append(f"  - {item['detail']}")

        # ── 证据图片 ──
        if evidence_refs:
            lines.append("\n## 📷 证据图片")
            for ref_path in evidence_refs:
                lines.append(f"\n![{ref_path}]({ref_path})")

        # ── 方法说明 ──
        lines.append("\n---\n## 检测方法")
        lines.append("- **MD5 精确匹配**：逐像素比对，检测完全相同的图片区域")
        lines.append("- **多哈希交叉验证**：dHash + pHash + aHash + wHash 四种感知哈希，至少 3 种命中才标记")
        lines.append("- **像素差定量**：均值绝对像素差，< 1.0 为极高风险")
        lines.append("- **WB 拼接检测**：水平梯度连续性扫描，检测条带间的人工拼接痕迹")
        lines.append(f"\n*报告由 figure-check v1.0 自动生成 | {datetime.now().strftime('%Y-%m-%d %H:%M')}*")

        report_path = self.output_dir / "report.md"
        with open(report_path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        return report_path

    def _collect_evidence(self) -> List[str]:
        """为每个问题生成标注证据图"""
        refs = []
        dedup = set()
        for cat in ["exact_duplicates", "similar_regions", "pathology_overlap"]:
            for item in self.report[cat]:
                for fig_key in ["fig1", "fig2"]:
                    name = item.get(fig_key)
                    pos = item.get(f"pos{fig_key[-1]}", "0,0")
                    if not name:
                        continue
                    ev_key = f"{name}_{pos}"
                    if ev_key in dedup:
                        continue
                    dedup.add(ev_key)
                    bs = item.get("block", 250)
                    try:
                        x, y = map(int, pos.split(","))
                    except Exception:
                        x, y = 0, 0
                    ep = self._annotate_problem_image(name, [(x, y, bs)], f"dup_{ev_key}")
                    if ep:
                        refs.append(str(ep))
        return refs


# ── CLI ────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="figure-check: 论文图片完整性自动检测",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  figure-check Fig1.pdf Fig2.png Fig3.jpg
  figure-check figures/ -o report/
  figure-check *.png --output check_result/
        """
    )
    parser.add_argument("files", nargs="+", help="图片或 PDF 文件路径（支持 jpg/png/tif/pdf）")
    parser.add_argument("-o", "--output", default="figure_check_report",
                        help="输出目录 (默认: figure_check_report)")
    args = parser.parse_args()

    # 展开目录
    expanded = []
    for f in args.files:
        p = Path(f)
        if p.is_dir():
            for ext in [".png", ".jpg", ".jpeg", ".tif", ".tiff", ".pdf"]:
                expanded.extend(p.glob(f"*{ext}"))
        else:
            expanded.append(f)
    if not expanded:
        print("未找到可检测的图片文件")
        sys.exit(1)
    print(f"检测 {len(expanded)} 个文件...")
    checker = FigureChecker([str(f) for f in expanded], args.output)
    checker.run_full()
    report = checker.generate_report()
    print(f"\n📄 报告已生成: {report}")


if __name__ == "__main__":
    main()
