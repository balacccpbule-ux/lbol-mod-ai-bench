# `.ask` / `.answer` 决策协议规范（Mod 作者接入指南）

本框架通过极简的**文件系统原子交换协议**将「Unity 游戏引擎」与「AI / 规则 / Agent 决策器」彻底解耦。任何 LBoL Mod 只要在自己的 BepInEx Smoke 测试插件里按此格式写出 `.ask` 并轮询 `.answer`，就能直接复用本仓库的全部 Python 驱动、断点重放、审计与平衡挖掘工具。

---

## 1. 目录布局

每个 Worker 独占一个目录：

```text
<RunsRoot>/<WorkerId>/
├── process.json                  # launch_worker.ps1 写入：pid、seed、kit、startedUtc
├── unity.log                     # Unity 无头日志
├── llm_decisions.jsonl           # 驱动写入的每步决策/延迟/思考字符日志
└── out/
    ├── runtime-environment.json  # 游戏版本、Mod DLL SHA-256 等
    ├── runtime-result.txt        # 结束写入：PASS: ... 或 FAIL: ...
    └── runs/<WorkerId>/
        ├── plan.txt              # 输入种子与机体：例如 "270000 A"
        ├── progress.tsv          # 终局汇总行
        ├── <seed>-<kit>.tsv      # 完整对局事件轨迹
        └── desk/
            ├── 270000-A-1.ask
            └── 270000-A-1.answer
```

---

## 2. `.ask` 文件格式（UTF-8，制表符分隔）

- **第 1 行（局面头，5 列 `\t`）**：
  `<ticket>\t<category>\t<act>\t<floor>\t<board_summary>`
- **第 2..N 行（合法选项，2 列 `\t`）**：
  `<option_id>\t<option_text>`

### 真实示例（战斗回合）

```text
270001-A-4	打牌	1	1	T1 HP=80/80 防=0+0 P=70 费=UURRG 敌=0.WhiteFairy 55+0 Attack 来袭=9+9 预计漏伤=18 手牌=...
0	结束回合 伤≈0 防≈0 缓解≈0 评分=0
1	符卡 →0.WhiteFairy 伤≈0 防≈0 缓解≈0 评分=54
2	1.BuffCard RG 伤≈0 防≈0 缓解≈0 评分=26.79
3	2.AttackCard RRG →0.WhiteFairy 伤≈11 防≈0 缓解≈0 评分=18.5
```

> **踩坑提醒**：如果将 `.ask` 喂给通用大模型（尤其无思考或小激活参数模型），**强烈建议在发送前剥离末尾的静态 `评分=...` 字段**（`openai_swarm_driver.py` 默认自动剥离，同时保留客观 `伤≈ / 防≈ / 缓解≈`），防止模型盲目追高分导致 `A1F1 T1` 滥交符卡！

---

## 3. `.answer` 文件格式（UTF-8，原子写入）

先写入 `<ticket>.answer.tmp`，再使用 `os.replace()` 原子重命名为 `<ticket>.answer`：

```text
270001-A-4	2	先增益过牌再爆发，保留70P符卡给精英
```

3 列制表符分隔：`<ticket>\t<option_id>\t<reason_single_line>`（`reason` 内不得包含 `\t`、`\r`、`\n`）。

---

## 4. `progress.tsv` 与 `<seed>-<kit>.tsv`

`progress.tsv` 每行 10 列：
`seed \t kit \t act \t floor \t status \t elites \t battles \t true_boss_flag \t beat_flag \t hp`

其中 `status` 合法终局值为：`TrueEnd` / `NormalEnd` / `Victory` / `Failure`（异常中断为 `error`）。
`audit_runs.py` 与 `balance_miner.py` 会自动读取这些标准列进行跨模型配对统计与单卡胜率增量计算。
