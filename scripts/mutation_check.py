#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""变异自证：证明测试真能抓住回归，不是恒绿。

A 相：原样跑 pytest 全过。
B 相：依次注入 3 个变异（每次只改一处，跑完立即恢复并核对 SHA256）：
  M1 关掉个人信息扫描，预期 test_phone_injection_rejected_with_position 失败；
  M2 AUC 改成恒返回 0.5，预期 test_auc_matches_hand_calculation 失败；
  M3 删掉内联 SVG 柱状图，预期 test_html_contains_inline_svg_chart 失败。
任一相不符合预期即 exit 1；全部符合打印 MUTATION CHECK: PASS。
用法：python3 scripts/mutation_check.py [pytest解释器]
"""
from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "src" / "cal_report.py"

MUTANTS = [
    (
        "M1-disable-pii-scan",
        '    hits = scan_pii(blob)\n    if hits:\n        raise PIIRejected(hits)',
        '    hits = []  # MUTATED: PII scan disabled',
        ["tests/test_cal_report.py::test_phone_injection_rejected_with_position"],
    ),
    (
        "M2-auc-constant",
        "    return wins / (len(pos) * len(neg))",
        "    return 0.5  # MUTATED: AUC constant",
        ["tests/test_cal_report.py::test_auc_matches_hand_calculation"],
    ),
    (
        "M3-drop-inline-svg",
        '    return (\'<svg width="%d" height="%d" role="img" aria-label="%s">\'',
        '    return (\'<!-- MUTATED: chart removed -->\'',
        ["tests/test_cal_report.py::test_html_contains_inline_svg_chart"],
    ),
]


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(py: str, args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        [py, "-m", "pytest", "-q", *args],
        cwd=ROOT, capture_output=True, text=True, timeout=600,
    )


def main() -> int:
    py = sys.argv[1] if len(sys.argv) > 1 else sys.executable
    original = TARGET.read_text(encoding="utf-8")
    sha_before = sha(TARGET)

    a = run(py, ["tests/"])
    last = a.stdout.strip().splitlines()[-1] if a.stdout.strip() else ""
    print("A-phase:", last)
    if a.returncode != 0:
        print("MUTATION CHECK: FAIL (A phase did not pass)")
        print(a.stdout[-2000:], a.stderr[-2000:])
        return 1

    caught = 0
    for name, anchor, mutated, tests in MUTANTS:
        assert anchor in original, "mutation anchor not found: %s" % name
        TARGET.write_text(original.replace(anchor, mutated, 1), encoding="utf-8")
        try:
            b = run(py, tests)
            failed = b.returncode != 0 and ("failed" in b.stdout or "FAILED" in b.stdout)
            print("%s: returncode=%d restored_sha_ok=%s" % (name, b.returncode, "pending"))
            if b.returncode == 0:
                print("MUTATION CHECK: FAIL (%s not caught)" % name)
                print(b.stdout[-2000:])
                return 1
            caught += 1
        finally:
            TARGET.write_text(original, encoding="utf-8")
        ok = sha(TARGET) == sha_before
        print("%s: restored_sha_ok=%s" % (name, ok))
        if not ok:
            print("MUTATION CHECK: FAIL (source not restored after %s)" % name)
            return 1

    c = run(py, ["tests/"])
    last = c.stdout.strip().splitlines()[-1] if c.stdout.strip() else ""
    print("C-phase:", last)
    if c.returncode != 0:
        print("MUTATION CHECK: FAIL (C phase did not pass)")
        return 1
    print("MUTATION CHECK: PASS (mutants caught %d/%d)" % (caught, len(MUTANTS)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
