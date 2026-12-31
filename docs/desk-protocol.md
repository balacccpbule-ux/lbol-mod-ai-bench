# `.ask` / `.answer` 决策协议规范（Mod 作者接入指南）

[内置游戏端插件](../dotnet/NativeAdventure/AtTable.cs)已经实现下列协议。先用 [play.ps1](native-adventure.md) 发现角色，再加 `-Driver Desk` 让外部程序接管。选择 Rules 时直接在进程内执行规则动作，PPO 则自带答票程序。自备插件可以沿用下列格式。

---

## 1. 目录布局

每个 Worker 独占一个目录：

```text
<RunsRoot>/<WorkerId>/
├── bench-manifest.json           # 内置桥使用的角色、难度、插件和游戏副本散列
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

---

## 5. 从菜单核对战斗与恢复分支

[2026-12-31 的九精英实测](benchmarks/astra-20261231.md)采用以下核对方式。不同适配器需要先确认是否能输出这些字段。

1. 在同一模组、种子和机体内，按票号把 `menus.tsv` 与原生 `table` 记录逐步匹配。该批菜单前七列依次为票号、类别、幕、层、状态、实际选项和程序建议，其余列为从 0 编号的合法选项。单选可直接执行，多选须比对应答编号和实际执行编号。
2. 同回合预排动作保留指令起点与续项序号。续项执行前重新核对回合、手牌、目标和支付。条件改变就停下并读取当前菜单。伤害、击杀和资源变化以执行后状态为准。
3. 逐战用 `fight` 配对 `won` 或 `lost`，按 `turn` 计玩家回合。核对各幕指定精英战时，只累加获胜记录。终战使用实际角色对应的敌群标识，并与 `end` 和 `progress.tsv` 交叉确认。
4. 恢复技术中断时，为原分支留档，记录判废原因与第一处偏差。逐步比对相同开局到分叉前的菜单、选项与原生动作。只汇总正式路径一次，复用的多选步骤单列。无法忠实重建的角色机制应在结论中注明。
