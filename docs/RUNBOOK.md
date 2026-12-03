# 运行与发布规范

本文件是给"另一台机器/另一个 agent"的契约：按这里跑，按这里更新站点。执行前先读 `docs/CONTRACTS.md`。

## 0. 选择题包

运行前将 `$pack` 设为待评测题包清单的路径，将 `$runDir` 设为新运行目录。私有题目和运行收据保存在对应私仓或仓库外。

## 1. 题库版本

- 每个 pack 的 `pack.json` 必须有 `version` 字段：`YYYYMMDD`（当天第一版）或 `YYYYMMDD-vN`（同一天第 N 次修改，N 从 2 开始）。
- 任何 case、检查脚本、controls、pack 列表的修改，都必须在同一次提交里 bump 版本：

  ```powershell
  python scripts/pack_version.py --pack $pack --bump
  ```

- 版本号会进入 `pack_sha256` 的计算，并记录到 run 的 `manifest.json`、`summary.json`（`pack_version`）和报告里。
- **新运行必须用当前最新版本**；旧版本结果保留原身份，不覆盖、不合并进同一行。
- 版本字段引入前的历史结果可按其使用的快照日期回填 `pack_version`，但必须在 provenance/报告里注明“回填”，并以 `pack_sha256` 为权威身份。
- 同一张结果表可以混多个题库版本，但每一行必须显示自己的版本。

## 2. 测试规范

### 2.1 矩阵

每个模型固定跑 `low`、`high`、`max` 三个 `reasoning_effort`（服务端只保证这三档；`xhigh` 仅在模型声明支持时使用）；同一批次内 pack 版本、执行器、judge、预算必须一致。

### 2.2 题包与预算

按所选题包固定重复次数、修复次数和超时预算，并与同组比较的模型保持一致。

- judge：`codex` / `gpt-6.1-sol` / `reasoning_effort: low`（仅含 `llm_rubric` 的题需要）。
- 运行命名：`<model>-<effort>-<pack_version>-r1`；产物放 `.bench-runs/`（公开仓忽略）或私仓忽略目录，**不要提交到公开仓**。
- 每档之间不要并发跑；并发会放大超时，超时类证据必须串行复测才算数。

### 2.3 命令

```powershell
python -m llmagentbench validate --pack $pack
python -m llmagentbench run --pack $pack --config local/<model>-<effort>.json --out $runDir
python -m llmagentbench report --run $runDir
```

配置骨架：

```json
{
  "schema_version": 1, "repeats": 2, "max_repair_rounds": 1,
  "timeout_seconds": 240, "check_timeout_seconds": 15, "order_seed": 42,
  "candidates": [{"id": "codex-<model>-<effort>", "adapter": "codex",
                  "model": "gpt-6.1-terra", "reasoning_effort": "max"}],
  "judge": {"adapter": "codex", "model": "gpt-6.1-sol", "reasoning_effort": "low"}
}
```

## 3. 站点更新规范

`index.html` 展示算子性能建模榜单。发布前逐行核对模型名称、试评得分、排序和分数档位。归档的聚合报告保留对应的题包版本、执行条件及来源收据。

### 校验与合并

```powershell
python -m pytest
node tests/site_contract.test.cjs
python -m llmagentbench validate --pack $pack
```

- 新运行必须是完整 receipt；缺失的尝试按 unscored/error/timeout 计入分母。
- 私有题目的总体计数需要明确授权；公开仓只放聚合，不放题号、题目内容或逐题明细。
- 变更通过 PR 合并；不要把 `.bench-runs/`、`local/`、凭据或原始输出提交进公开仓。

## 4. 检查清单

- [ ] `pack.json` 的 `version` 已 bump，且与本次运行记录一致
- [ ] 本次计划的 effort 全部完成，串行运行
- [ ] summary 含 `pack_version`，public/overall label 一致
- [ ] `pytest` 与 site contract 测试通过
- [ ] 隐私/凭据/原始输出未进入公开仓

## 5. 已退役的模型

`ds-v4.1-flash-1017`（非 flex）自 2026-11-11 起不再出现在 18900 端点的 `/v1/models` 中，历史行已从结果表删除，
其旧结果目录 `results/engineering-1017-efforts/` 已移除；替代模型 `ds-v4.1-flash-1017-flex` 的结果在
`results/exp-20261111/flex/`。
