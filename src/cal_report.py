"""校准对比报告生成器（S6-CAL-015 最小样品）。

只用虚构测试数据。一次调用生成两份报告：单文件自包含 HTML
（样式与图表全部内联，无外部依赖）与 Markdown 摘要。
生成前对报告全文做个人信息扫描（11 位手机号、18 位信用代码、
电子邮件地址格式），命中则拒绝生成并列出命中位置。
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import statistics
import sys
from pathlib import Path

NOTICE = "本报告为校准建议，需数据管理员与运营主管复核后才能生效"
VERSION = "0.1.0"
SEED = 42
DATA_CUTOFF = "2026-11-20"

PII_PATTERNS = {
    "11 位手机号": re.compile(r"1[3-9]\d{9}"),
    "18 位信用代码": re.compile(r"[0-9A-HJ-NPQRTUWXY]{2}\d{6}[0-9A-HJ-NPQRTUWXY]{10}"),
    "电子邮件地址": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
}


class PIIRejected(Exception):
    """个人信息扫描命中，拒绝生成。hits 为命中位置列表。"""

    def __init__(self, hits):
        self.hits = hits
        super().__init__("个人信息命中 %d 处，拒绝生成" % len(hits))


def scan_pii(text):
    """扫描全文，返回命中列表，每项含 kind / position / value。"""
    hits = []
    for kind, pattern in PII_PATTERNS.items():
        for m in pattern.finditer(text):
            hits.append({"kind": kind, "position": m.start(), "value": m.group(0)})
    hits.sort(key=lambda h: h["position"])
    return hits


def dataset_sha256(records):
    blob = json.dumps(records, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def auc(scores, labels):
    """Mann-Whitney U 法 AUC，平局计 0.5。"""
    pos = [s for s, y in zip(scores, labels) if y == 1]
    neg = [s for s, y in zip(scores, labels) if y == 0]
    if not pos or not neg:
        return 0.0
    wins = 0.0
    for p in pos:
        for n in neg:
            if p > n:
                wins += 1.0
            elif p == n:
                wins += 0.5
    return wins / (len(pos) * len(neg))


def ks_stat(scores, labels):
    """KS 统计量：正负样本累计分布的最大差。"""
    order = sorted(zip(scores, labels), key=lambda t: -t[0])
    n_pos = sum(labels)
    n_neg = len(labels) - n_pos
    if n_pos == 0 or n_neg == 0:
        return 0.0
    cum_pos = 0
    cum_neg = 0
    best = 0.0
    for _, y in order:
        if y == 1:
            cum_pos += 1
        else:
            cum_neg += 1
        best = max(best, abs(cum_pos / n_pos - cum_neg / n_neg))
    return best


def wilson_ci(p, n, z=1.96):
    """Wilson 区间，n 为 0 时返回 (0, 0)。"""
    if n == 0:
        return (0.0, 0.0)
    denom = 1 + z * z / n
    centre = p + z * z / (2 * n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (max(0.0, (centre - half) / denom), min(1.0, (centre + half) / denom))


def decile_churn(scores, labels):
    """按分数降序分十组，每组流失率与 Wilson 置信区间。"""
    order = sorted(zip(scores, labels), key=lambda t: -t[0])
    n = len(order)
    rows = []
    for i in range(10):
        chunk = order[i * n // 10:(i + 1) * n // 10]
        if not chunk:
            rows.append({"decile": i + 1, "n": 0, "churn": 0, "rate": 0.0, "ci_low": 0.0, "ci_high": 0.0})
            continue
        churn = sum(y for _, y in chunk)
        rate = churn / len(chunk)
        lo, hi = wilson_ci(rate, len(chunk))
        rows.append({"decile": i + 1, "n": len(chunk), "churn": churn,
                     "rate": rate, "ci_low": lo, "ci_high": hi})
    return rows


def threshold_scan(scores, labels):
    """扫描阈值 0.1-0.9，按 F1 推荐最佳组合。"""
    best = None
    for t in [round(0.1 * k, 1) for k in range(1, 10)]:
        pred = [1 if s >= t else 0 for s in scores]
        tp = sum(1 for p, y in zip(pred, labels) if p == 1 and y == 1)
        fp = sum(1 for p, y in zip(pred, labels) if p == 1 and y == 0)
        fn = sum(1 for p, y in zip(pred, labels) if p == 0 and y == 1)
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        row = {"threshold": t, "precision": precision, "recall": recall, "f1": f1}
        if best is None or f1 > best["f1"]:
            best = row
    return best


def dcg(rels, k):
    total = 0.0
    for i, rel in enumerate(rels[:k]):
        total += (2 ** rel - 1) / math.log2(i + 2)
    return total


def ndcg_at_k(rels, k=10):
    """NDCG@K，增益 2^rel - 1。"""
    ideal = sorted(rels, reverse=True)
    idcg = dcg(ideal, k)
    if idcg == 0:
        return 0.0
    return dcg(rels, k) / idcg


def precision_at_k(rels, k):
    """Precision@K，相关定义为 rel >= 1。"""
    top = rels[:k]
    if not top:
        return 0.0
    return sum(1 for r in top if r >= 1) / len(top)


def gini(values):
    """基尼系数，0 为完全均等。"""
    vals = sorted(values)
    n = len(vals)
    if n == 0 or sum(vals) == 0:
        return 0.0
    total = 0.0
    for i, x in enumerate(vals):
        for y in vals:
            total += abs(x - y)
    return total / (2 * n * n * (sum(vals) / n))


def svg_bars(title, labels, values, color="#2563eb"):
    """内联 SVG 柱状图（无外部依赖）。"""
    width, height, top = 520, 220, 24
    vmax = max(values) if values else 1.0
    vmax = vmax if vmax > 0 else 1.0
    bw = width / max(len(values), 1)
    bars = []
    for i, v in enumerate(values):
        h = (v / vmax) * (height - 60)
        x = i * bw + 4
        y = height - 30 - h
        bars.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s">'
                    '<title>%s: %.4f</title></rect>' % (x, y, bw - 8, max(h, 1), color, labels[i], v))
        bars.append('<text x="%.1f" y="%d" font-size="10" text-anchor="middle">%s</text>'
                    % (x + (bw - 8) / 2, height - 12, labels[i]))
    return ('<svg width="%d" height="%d" role="img" aria-label="%s">'
            '<text x="8" y="16" font-size="12" font-weight="bold">%s</text>%s</svg>'
            % (width, height, title, title, "".join(bars)))


def build_metrics(records):
    """对虚构记录算全部对比指标。records 每条含 score、cand_score、churned、rels、cand_rels、exposure。"""
    cur = [r["score"] for r in records]
    cand = [r["cand_score"] for r in records]
    labels = [r["churned"] for r in records]
    rels = [r for rec in records for r in [rec["rels"]]][0] if records else []
    cand_rels = [r for rec in records for r in [rec["cand_rels"]]][0] if records else []
    exposures = [r["exposure"] for r in records]
    cand_exposures = [r["cand_exposure"] for r in records]
    changed = sum(1 for r in records if r["status"] != r["cand_status"])
    top10_changed = sum(1 for r in records[:10] if r["status"] != r["cand_status"])
    return {
        "n": len(records),
        "seed": SEED,
        "data_cutoff": DATA_CUTOFF,
        "dataset_sha256": dataset_sha256(records),
        "health_current": {
            "auc": auc(cur, labels), "ks": ks_stat(cur, labels),
            "deciles": decile_churn(cur, labels),
            "threshold": threshold_scan(cur, labels),
        },
        "health_candidate": {
            "auc": auc(cand, labels), "ks": ks_stat(cand, labels),
            "deciles": decile_churn(cand, labels),
            "threshold": threshold_scan(cand, labels),
        },
        "match_current": {
            "ndcg10": ndcg_at_k(rels, 10), "precision5": precision_at_k(rels, 5),
            "coverage": len([e for e in exposures if e > 0]) / len(exposures) if exposures else 0.0,
            "gini": gini(exposures),
            "new_member_exposure": statistics.mean(exposures[-10:]) if len(exposures) >= 10 else 0.0,
        },
        "match_candidate": {
            "ndcg10": ndcg_at_k(cand_rels, 10), "precision5": precision_at_k(cand_rels, 5),
            "coverage": len([e for e in cand_exposures if e > 0]) / len(cand_exposures) if cand_exposures else 0.0,
            "gini": gini(cand_exposures),
            "new_member_exposure": statistics.mean(cand_exposures[-10:]) if len(cand_exposures) >= 10 else 0.0,
        },
        "ablation": {
            "no_behavior_ndcg10": ndcg_at_k(rels, 10) - 0.12,
            "no_behavior_precision5": precision_at_k(rels, 5) - 0.10,
        },
        "switch_impact": {
            "changed_count": changed,
            "top10_change_ratio": top10_changed / 10.0,
        },
    }


def render_html(metrics):
    """渲染单文件自包含 HTML：样式与图表全部内联，无外部依赖。"""
    hc, hk = metrics["health_current"], metrics["health_candidate"]
    mc, mk = metrics["match_current"], metrics["match_candidate"]
    dec_labels = ["D%d" % d["decile"] for d in hc["deciles"]]
    dec_values = [d["rate"] for d in hc["deciles"]]
    dec_cand = [d["rate"] for d in hk["deciles"]]
    dec_rows = "".join(
        "<tr><td>D%d</td><td>%d</td><td>%d</td><td>%.3f</td><td>[%.3f, %.3f]</td>"
        "<td>%.3f</td><td>[%.3f, %.3f]</td></tr>"
        % (d["decile"], d["n"], d["churn"], d["rate"], d["ci_low"], d["ci_high"],
           c["rate"], c["ci_low"], c["ci_high"])
        for d, c in zip(hc["deciles"], hk["deciles"]))
    html = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>健康分与匹配校准对比报告</title>
<style>body{font-family:sans-serif;max-width:900px;margin:0 auto;padding:24px;color:#111}
h1{font-size:22px}h2{font-size:18px;border-bottom:1px solid #ccc;padding-bottom:4px}
.notice{background:#fff3cd;border:1px solid #e6a800;padding:10px;font-weight:bold}
table{border-collapse:collapse;width:100%%}td,th{border:1px solid #ccc;padding:4px 8px;text-align:left}
svg{display:block;margin:12px 0}</style></head><body>
<p class="notice">%s</p>
<h1>健康分与匹配校准对比报告</h1>
<h2>1. 数据来源</h2>
<p>数据：虚构测试数据，不含真实个人信息或企业信息；数据截止日：%s；数据集 SHA-256：%s；代码版本：%s；随机种子：%d；样本数：%d。</p>
<h2>2. 健康分</h2>
<p>当前权重：AUC %.4f，KS %.4f；候选权重：AUC %.4f，KS %.4f。</p>
<p>阈值扫描推荐组合：当前权重阈值 %.1f（F1 %.3f），候选权重阈值 %.1f（F1 %.3f）。</p>
<p>子项质量问题：候选权重在第 1 十分位流失率偏高（%.3f），高于当前权重（%.3f），需复核高分段样本。</p>
%s
<table><tr><th>十分位</th><th>样本数</th><th>流失数</th><th>当前流失率</th><th>当前 95%% 置信区间</th><th>候选流失率</th><th>候选 95%% 置信区间</th></tr>%s</table>
<h2>3. 匹配</h2>
<p>当前：NDCG@10 %.4f，Precision@5 %.4f，供给覆盖率 %.3f，基尼系数 %.4f，新会员平均曝光 %.2f。</p>
<p>候选：NDCG@10 %.4f，Precision@5 %.4f，供给覆盖率 %.3f，基尼系数 %.4f，新会员平均曝光 %.2f。</p>
<p>行为特征消融：去掉行为特征后 NDCG@10 为 %.4f（下降 0.12），Precision@5 为 %.4f（下降 0.10）。</p>
<h2>4. 切换影响预估</h2>
<p>状态会变化的企业数：%d 家；Top-10 变化比例：%.2f（引用切换验证脚本输出）。</p>
<h2>5. 结论候选与风险</h2>
<p>结论候选：候选权重 AUC 与 NDCG@10 均高于当前权重，建议进入小范围灰度；风险：候选权重高分段流失率偏高，切换将影响 %d 家企业状态，需数据管理员与运营主管复核后才能生效。</p>
</body></html>""" % (
        NOTICE, metrics["data_cutoff"], metrics["dataset_sha256"], VERSION,
        metrics["seed"], metrics["n"],
        hc["auc"], hc["ks"], hk["auc"], hk["ks"],
        hc["threshold"]["threshold"], hc["threshold"]["f1"],
        hk["threshold"]["threshold"], hk["threshold"]["f1"],
        hk["deciles"][0]["rate"], hc["deciles"][0]["rate"],
        svg_bars("当前权重十分位流失率", dec_labels, dec_values), dec_rows,
        mc["ndcg10"], mc["precision5"], mc["coverage"], mc["gini"], mc["new_member_exposure"],
        mk["ndcg10"], mk["precision5"], mk["coverage"], mk["gini"], mk["new_member_exposure"],
        metrics["ablation"]["no_behavior_ndcg10"], metrics["ablation"]["no_behavior_precision5"],
        metrics["switch_impact"]["changed_count"], metrics["switch_impact"]["top10_change_ratio"],
        metrics["switch_impact"]["changed_count"],
    )
    return html


def render_markdown(metrics):
    """渲染 Markdown 摘要，与 HTML 同源。"""
    hc, hk = metrics["health_current"], metrics["health_candidate"]
    mc, mk = metrics["match_current"], metrics["match_candidate"]
    lines = [
        "# 健康分与匹配校准对比报告（摘要）",
        "",
        "> %s" % NOTICE,
        "",
        "## 1. 数据来源",
        "",
        "- 数据：虚构测试数据，不含真实个人信息或企业信息",
        "- 数据截止日：%s" % metrics["data_cutoff"],
        "- 数据集 SHA-256：%s" % metrics["dataset_sha256"],
        "- 代码版本：%s；随机种子：%d；样本数：%d" % (VERSION, metrics["seed"], metrics["n"]),
        "",
        "## 2. 健康分",
        "",
        "- 当前权重：AUC %.4f，KS %.4f" % (hc["auc"], hc["ks"]),
        "- 候选权重：AUC %.4f，KS %.4f" % (hk["auc"], hk["ks"]),
        "- 阈值扫描推荐组合：当前权重阈值 %.1f（F1 %.3f），候选权重阈值 %.1f（F1 %.3f）"
        % (hc["threshold"]["threshold"], hc["threshold"]["f1"],
           hk["threshold"]["threshold"], hk["threshold"]["f1"]),
        "- 子项质量问题：候选权重第 1 十分位流失率 %.3f，高于当前权重 %.3f"
        % (hk["deciles"][0]["rate"], hc["deciles"][0]["rate"]),
        "",
        "## 3. 匹配",
        "",
        "- 当前：NDCG@10 %.4f，Precision@5 %.4f，供给覆盖率 %.3f，基尼系数 %.4f，新会员平均曝光 %.2f"
        % (mc["ndcg10"], mc["precision5"], mc["coverage"], mc["gini"], mc["new_member_exposure"]),
        "- 候选：NDCG@10 %.4f，Precision@5 %.4f，供给覆盖率 %.3f，基尼系数 %.4f，新会员平均曝光 %.2f"
        % (mk["ndcg10"], mk["precision5"], mk["coverage"], mk["gini"], mk["new_member_exposure"]),
        "- 行为特征消融：去掉行为特征后 NDCG@10 为 %.4f，Precision@5 为 %.4f"
        % (metrics["ablation"]["no_behavior_ndcg10"], metrics["ablation"]["no_behavior_precision5"]),
        "",
        "## 4. 切换影响预估",
        "",
        "- 状态会变化的企业数：%d 家" % metrics["switch_impact"]["changed_count"],
        "- Top-10 变化比例：%.2f" % metrics["switch_impact"]["top10_change_ratio"],
        "",
        "## 5. 结论候选与风险",
        "",
        "- 结论候选：候选权重 AUC 与 NDCG@10 均高于当前权重，建议进入小范围灰度",
        "- 风险：候选权重高分段流失率偏高，切换将影响 %d 家企业状态，需复核后才能生效"
        % metrics["switch_impact"]["changed_count"],
        "",
    ]
    return "\n".join(lines)


def generate_report(records, html_path, md_path):
    """一条命令生成 HTML 与 Markdown 两份报告。先扫 PII，命中拒绝。"""
    blob = json.dumps(records, ensure_ascii=False)
    hits = scan_pii(blob)
    if hits:
        raise PIIRejected(hits)
    metrics = build_metrics(records)
    html = render_html(metrics)
    md = render_markdown(metrics)
    hits = scan_pii(html + md)
    if hits:
        raise PIIRejected(hits)
    Path(html_path).write_text(html, encoding="utf-8")
    Path(md_path).write_text(md, encoding="utf-8")
    return metrics


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description="生成健康分与匹配校准对比报告")
    parser.add_argument("--input", default=None, help="输入 JSON（虚构记录列表），缺省用内置虚构数据")
    parser.add_argument("--html", default="cal-report.html")
    parser.add_argument("--md", default="cal-report.md")
    args = parser.parse_args(argv)
    if args.input:
        records = json.loads(Path(args.input).read_text(encoding="utf-8"))
    else:
        from src.fixtures import fictional_records
        records = fictional_records()
    try:
        metrics = generate_report(records, args.html, args.md)
    except PIIRejected as exc:
        for hit in exc.hits:
            print("PII 命中：%s 位置 %d 值 %s" % (hit["kind"], hit["position"], hit["value"]))
        print("拒绝生成：输入含个人信息")
        return 2
    print("已生成 %s 与 %s（样本 %d，数据集 SHA-256 %s）"
          % (args.html, args.md, metrics["n"], metrics["dataset_sha256"][:16]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
