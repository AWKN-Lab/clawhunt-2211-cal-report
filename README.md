# clawhunt-2211-cal-report

ClawHunt #2211 样品仓（任务编码 S6-CAL-015）：会员空间平台 · 健康分与匹配校准对比报告自动生成。

实现 `cal report`：把一次校准运行的全部结果汇总为单文件自包含 HTML
（样式与图表内联，无外部依赖）和 Markdown 摘要。章节：①数据来源
（虚构数据、数据截止日、数据集 SHA-256、代码版本、随机种子）；
②健康分（当前权重与候选权重的 AUC、KS、十分位流失率对比带置信区间、
阈值扫描推荐组合、子项质量问题）；③匹配（当前与候选的 NDCG@10、
Precision@K、供给覆盖率、基尼系数、新会员曝光对比、行为特征消融结果）；
④切换影响预估（状态会变化的企业数、Top-10 变化比例）；
⑤结论候选与风险。页首固定标注「本报告为校准建议，需数据管理员与运营主管复核后才能生效」。
生成前对报告全文做个人信息扫描（11 位手机号、18 位信用代码、
电子邮件地址格式），命中则拒绝生成并列出命中位置。

只用虚构测试数据，不含任何真实个人信息、企业信息与客户名称。

## 一条命令生成两份报告

```bash
python3 -m src.cal_report --html cal-report.html --md cal-report.md
```

指定输入（虚构记录 JSON 列表）：

```bash
python3 -m src.cal_report --input input.json --html cal-report.html --md cal-report.md
```

输入含个人信息时退出码为 2，并逐条列出命中种类、位置与值，不生成任何文件。

## 一键自测

```bash
bash setup.sh
```

三步：pytest 回归、变异自证（3 个变异全部被测试抓住）、MANIFEST 核验，
全部通过打印 `SELFTEST: PASS`。

## 指标口径

- AUC：Mann-Whitney U 法，平局计 0.5；KS：正负样本累计分布最大差。
- 十分位流失率：按分数降序分十组，置信区间为 Wilson 区间。
- 阈值扫描：阈值 0.1–0.9，按 F1 推荐最佳组合。
- NDCG@K：增益 2^rel − 1；Precision@K：相关定义为 rel ≥ 1。
- 基尼系数：曝光分布的不均等程度，0 为完全均等。
- 切换影响：状态会变化的企业数与 Top-10 变化比例。

## 验收标准对照

1. 在虚构数据上一条命令生成 HTML 与 Markdown 两份报告——`test_one_command_generates_both_reports` 通过。
2. 断网状态打开 HTML 时图表完整显示——HTML 无任何外部引用、图表为内联 SVG，`test_html_has_no_external_references` 与 `test_html_contains_inline_svg_chart` 通过。
3. 输入中注入 11 位手机号格式字符串后生成被拒绝并列出位置——`test_phone_injection_rejected_with_position` 与 `test_phone_injection_cli_exits_2_and_lists_position` 通过。
