"""虚构测试数据：100 家虚构会员企业，随机种子 42，全部可复现。

字段：score 当前健康分，cand_score 候选健康分，churned 是否流失，
rels / cand_rels 匹配相关度（0-3），exposure / cand_exposure 曝光次数，
status / cand_status 企业状态。无任何真实个人信息或企业信息。
"""
from __future__ import annotations

import random

SEED = 42
STATUSES = ["active", "at_risk", "dormant"]


def fictional_records(n=100):
    rng = random.Random(SEED)
    records = []
    for i in range(n):
        score = round(rng.uniform(0.05, 0.98), 4)
        cand_score = round(min(0.99, max(0.01, score + rng.uniform(-0.08, 0.12))), 4)
        churned = 1 if rng.random() < (1.0 - score) * 0.55 else 0
        rels = [rng.choice([0, 1, 2, 3]) for _ in range(10)]
        cand_rels = [min(3, r + rng.choice([0, 0, 1])) for r in rels]
        exposure = rng.choice([0, 1, 2, 3, 5, 8, 12, 20])
        cand_exposure = rng.choice([0, 1, 2, 4, 6, 9, 13, 21])
        status = STATUSES[0] if score >= 0.6 else (STATUSES[1] if score >= 0.35 else STATUSES[2])
        cand_status = STATUSES[0] if cand_score >= 0.6 else (STATUSES[1] if cand_score >= 0.35 else STATUSES[2])
        records.append({
            "id": "member-%03d" % (i + 1),
            "score": score,
            "cand_score": cand_score,
            "churned": churned,
            "rels": rels,
            "cand_rels": cand_rels,
            "exposure": exposure,
            "cand_exposure": cand_exposure,
            "status": status,
            "cand_status": cand_status,
        })
    # 固定两条匹配列表，供 NDCG 手工对照：第一条为全量记录的代表列表
    records[0]["rels"] = [3, 2, 3, 0, 1, 2, 0, 1, 0, 2]
    records[0]["cand_rels"] = [3, 3, 2, 2, 1, 2, 0, 1, 0, 2]
    return records
