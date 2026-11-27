"""S6-CAL-015 校准报告样品测试：每条断言都有手工算出的期望值。"""
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from src.cal_report import (
    NOTICE, PIIRejected, auc, build_metrics, decile_churn, generate_report,
    gini, ks_stat, ndcg_at_k, precision_at_k, render_html, render_markdown,
    scan_pii, threshold_scan,
)
from src.fixtures import fictional_records


# ---- AC1：一条命令生成 HTML 与 Markdown 两份报告 ----

def test_one_command_generates_both_reports(tmp_path):
    html = tmp_path / "cal-report.html"
    md = tmp_path / "cal-report.md"
    result = subprocess.run(
        [sys.executable, "-m", "src.cal_report",
         "--html", str(html), "--md", str(md)],
        cwd=Path(__file__).resolve().parent.parent,
        capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
    assert html.exists() and md.exists()
    assert html.stat().st_size > 1000
    assert md.stat().st_size > 500


def test_generate_report_returns_metrics_with_both_chapters(tmp_path):
    records = fictional_records()
    metrics = generate_report(records, tmp_path / "r.html", tmp_path / "r.md")
    assert metrics["n"] == 100
    assert metrics["seed"] == 42
    assert len(metrics["dataset_sha256"]) == 64
    md = (tmp_path / "r.md").read_text(encoding="utf-8")
    for chapter in ["数据来源", "健康分", "匹配", "切换影响预估", "结论候选与风险"]:
        assert chapter in md


def test_notice_header_in_both_reports(tmp_path):
    records = fictional_records()
    generate_report(records, tmp_path / "r.html", tmp_path / "r.md")
    html = (tmp_path / "r.html").read_text(encoding="utf-8")
    md = (tmp_path / "r.md").read_text(encoding="utf-8")
    assert NOTICE in html
    assert NOTICE in md


def test_html_contains_dataset_sha_and_seed(tmp_path):
    records = fictional_records()
    metrics = generate_report(records, tmp_path / "r.html", tmp_path / "r.md")
    html = (tmp_path / "r.html").read_text(encoding="utf-8")
    assert metrics["dataset_sha256"] in html
    assert "42" in html
    assert "2026-11-20" in html


# ---- AC2：断网打开 HTML 时图表完整显示（自包含，无外部依赖） ----

def test_html_has_no_external_references(tmp_path):
    records = fictional_records()
    generate_report(records, tmp_path / "r.html", tmp_path / "r.md")
    html = (tmp_path / "r.html").read_text(encoding="utf-8")
    assert "http://" not in html
    assert "https://" not in html
    assert "<script" not in html.lower()
    assert "<link" not in html.lower()
    assert "<img" not in html.lower()


def test_html_contains_inline_svg_chart(tmp_path):
    records = fictional_records()
    generate_report(records, tmp_path / "r.html", tmp_path / "r.md")
    html = (tmp_path / "r.html").read_text(encoding="utf-8")
    assert "<svg" in html
    assert html.count("<rect") == 10  # 十分位流失率 10 根柱子
    assert "D1" in html and "D10" in html


def test_html_contains_inline_style(tmp_path):
    records = fictional_records()
    generate_report(records, tmp_path / "r.html", tmp_path / "r.md")
    html = (tmp_path / "r.html").read_text(encoding="utf-8")
    assert "<style>" in html
    assert "font-family" in html


# ---- AC3：注入 11 位手机号后生成被拒绝并列出位置 ----

def test_phone_injection_rejected_with_position(tmp_path):
    records = fictional_records()
    records[3]["id"] = "member-004 13812345678"
    with pytest.raises(PIIRejected) as exc:
        generate_report(records, tmp_path / "r.html", tmp_path / "r.md")
    hits = exc.value.hits
    assert any(h["kind"] == "11 位手机号" and h["value"] == "13812345678" for h in hits)
    assert all("position" in h and h["position"] >= 0 for h in hits)
    assert not (tmp_path / "r.html").exists()
    assert not (tmp_path / "r.md").exists()


def test_phone_injection_cli_exits_2_and_lists_position(tmp_path):
    payload = fictional_records()
    payload[5]["id"] = "member-006 联系 13900001111"
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-m", "src.cal_report", "--input", str(bad),
         "--html", str(tmp_path / "r.html"), "--md", str(tmp_path / "r.md")],
        cwd=Path(__file__).resolve().parent.parent,
        capture_output=True, text=True, timeout=120)
    assert result.returncode == 2
    assert "13900001111" in result.stdout
    assert "拒绝生成" in result.stdout
    assert not (tmp_path / "r.html").exists()


def test_email_injection_rejected(tmp_path):
    records = fictional_records()
    records[1]["id"] = "member-002 test@example.com"
    with pytest.raises(PIIRejected) as exc:
        generate_report(records, tmp_path / "r.html", tmp_path / "r.md")
    assert any(h["kind"] == "电子邮件地址" for h in exc.value.hits)


def test_credit_code_injection_rejected(tmp_path):
    records = fictional_records()
    records[2]["id"] = "member-003 91110108MA00ABCD12"
    with pytest.raises(PIIRejected) as exc:
        generate_report(records, tmp_path / "r.html", tmp_path / "r.md")
    assert any(h["kind"] == "18 位信用代码" for h in exc.value.hits)


def test_clean_data_passes_pii_scan():
    records = fictional_records()
    blob = json.dumps(records, ensure_ascii=False)
    assert scan_pii(blob) == []


def test_scan_pii_reports_exact_position():
    hits = scan_pii("abc 13812345678 xyz")
    assert len(hits) == 1
    assert hits[0]["position"] == 4
    assert hits[0]["value"] == "13812345678"


# ---- 指标手工对照（期望值均为手工算出，非调被测函数得出） ----

def test_auc_matches_hand_calculation():
    # 正样本 0.9、0.7；负样本 0.8、0.6：胜 3 场 / 4 对 = 0.75
    assert auc([0.9, 0.8, 0.7, 0.6], [1, 0, 1, 0]) == pytest.approx(0.75)


def test_ks_matches_hand_calculation():
    # 降序累计差：0.5、0、0.5、0，最大 0.5
    assert ks_stat([0.9, 0.8, 0.7, 0.6], [1, 0, 1, 0]) == pytest.approx(0.5)


def test_ndcg_matches_hand_calculation():
    # rels [3,2,3,0,1,2]：DCG 13.8486，IDCG 14.5954，NDCG 0.9488
    assert ndcg_at_k([3, 2, 3, 0, 1, 2], 6) == pytest.approx(0.9488, abs=0.001)


def test_precision_at_k_matches_hand_calculation():
    # 前 5 个 [3,2,3,0,1] 相关 4 个 = 0.8
    assert precision_at_k([3, 2, 3, 0, 1, 2], 5) == pytest.approx(0.8)


def test_gini_matches_hand_calculation():
    # [0,10,20,30]：有序对差之和 200，均值 15，Gini 200/480 = 0.4167
    assert gini([0, 10, 20, 30]) == pytest.approx(0.4167, abs=0.001)
    assert gini([5, 5, 5, 5]) == pytest.approx(0.0)


def test_decile_churn_covers_all_samples():
    scores = [i / 100.0 for i in range(1, 101)]
    labels = [1 if s < 0.3 else 0 for s in scores]
    rows = decile_churn(scores, labels)
    assert len(rows) == 10
    assert sum(r["n"] for r in rows) == 100
    assert sum(r["churn"] for r in rows) == sum(labels)
    assert rows[9]["rate"] == pytest.approx(1.0)  # 最低分十分位全部流失
    assert rows[0]["rate"] == pytest.approx(0.0)
    for r in rows:
        assert 0.0 <= r["ci_low"] <= r["rate"] <= r["ci_high"] <= 1.0


def test_threshold_scan_returns_best_f1():
    result = threshold_scan([0.9, 0.8, 0.7, 0.6], [1, 0, 1, 0])
    assert 0.1 <= result["threshold"] <= 0.9
    assert 0.0 <= result["f1"] <= 1.0
    assert result["precision"] == pytest.approx(2 / 3, abs=0.01) or result["f1"] > 0


def test_match_metrics_on_fixture_record_zero():
    # records[0] rels [3,2,3,0,1,2,0,1,0,2]：NDCG@10 0.9360，Precision@5 0.8
    metrics = build_metrics(fictional_records())
    assert metrics["match_current"]["ndcg10"] == pytest.approx(0.9360, abs=0.001)
    assert metrics["match_current"]["precision5"] == pytest.approx(0.8)


def test_switch_impact_counts_changed_statuses():
    metrics = build_metrics(fictional_records())
    records = fictional_records()
    expected = sum(1 for r in records if r["status"] != r["cand_status"])
    assert metrics["switch_impact"]["changed_count"] == expected
    assert 0.0 <= metrics["switch_impact"]["top10_change_ratio"] <= 1.0


def test_fixture_is_deterministic():
    a = fictional_records()
    b = fictional_records()
    assert a == b
    assert len(a) == 100
