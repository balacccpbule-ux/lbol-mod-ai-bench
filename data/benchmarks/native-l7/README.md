# 原生 L7 对局档案

[仓库首页](../../../README.md) · [逐局总表](runs.csv) · [逐战表](battles.csv) · [逐步菜单](steps/) · [复算程序](../../../python/native_archive.py) · [真实游戏接入](../../../docs/native-adventure.md)

截至 2026-12-31，本地无头工作目录有 **97 次启动**，其中 **76 局计分、1123 场结算战斗、30767 个正式菜单步骤**。其余启动记录也列在总表，保留中断、分支和恢复关系。表中只统计 `role=scored`。一局可以包括多场战斗，一个玩家回合也可以有多次选择。

| 批次 | 计分局 | 真结局 | 普通结局 | 战败 | 战斗 | 玩家回合 | 菜单步骤 | 多选 | 复用多选 | 回退 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Qwen4-35B · off | 12 | 0 | 0 | 12 | 67 | 231 | 1281 | 1051 | 0 | 0 |
| Qwen4-35B · high | 6 | 0 | 0 | 6 | 35 | 161 | 917 | 764 | 0 | 0 |
| Qwen3.5-27B · off | 6 | 0 | 0 | 6 | 39 | 161 | 981 | 800 | 0 | 7 |
| Gemini Helium · Medium | 5 | 1 | 2 | 2 | 95 | 383 | 2526 | 2232 | 0 | 0 |
| Gemini Helium · XHigh | 11 | 4 | 0 | 7 | 244 | 1161 | 7909 | 7105 | 3096 | 0 |
| Gemini Neon · XHigh | 4 | 3 | 0 | 1 | 104 | 348 | 3068 | 2726 | 778 | 0 |
| GPT-6.3 Astra Max · 影狼 | 4 | 4 | 0 | 0 | 111 | 239 | 2344 | 2003 | 2 | 0 |
| GPT-6.3 Astra Max · 六模组 | 24 | 4 | 0 | 20 | 372 | 1628 | 9969 | 8379 | 274 | 0 |
| 换种子复测 · 615743 | 4 | 1 | 0 | 3 | 56 | 301 | 1772 | 1526 | 0 | 0 |

**三组数据要分开读。** Helium 和 Qwen 使用影狼 1.0.2，Neon 使用 1.0.11。GPT 的影狼独立组使用 1.0.12，另有六模组共 24 局。九精英约束和各自终战见 [Astra 复盘](../../../docs/benchmarks/astra-20261231.md)。最后一组沿用相同难度和精英路线，用新种子复测四个机体，独立列出。每批路线、角色、版本和可见菜单均可能不同。新档案包含以前发布的对局，合并分析时请按组和种子去重。

### 新种子 615743

正式四局共有 1,772 个菜单步骤，其中 854 个指令起点、659 个续招、13 个预设和 246 个单选。四局没有续跑。早苗 A 在 1-16 战败，妖梦 B 在 2-16 战败，千亦 A 在 1-9 战败。[YYDZ 版天子 B](steps/K9LearnYYDZ_615743_B.csv) 击败九场精英，终战第八回合以 36/54 通关。开局前用旧菜单做了三轮复盘，没有更新模型参数。指令来源按角色、种子、机体和票号关联，相同种子和机体在不同角色间可能出现相同票号。

## 快速查一局

从仓库根目录运行。只需 Python 3.11+ 标准库，以下命令不会启动游戏。

```bash
python python/native_archive.py
python python/native_archive.py --run N11R_270001_A
python python/native_archive.py --run K9FourSeija_270000_B --step 204
```

最后一条能看到正邪 B 在第二幕第 4 层用《封口费》结束妖梦战的步骤，游戏把敌方离场记为胜场。Qwen3.5-27B 的 `fallback` 可以筛出越界后回退的具体步骤。Neon 两个续跑分别复用 395 和 383 次多选，算作沿用的历史决定。

## 怎样复算

- [runs.csv](runs.csv) 每行对应一条原生运行记录。使用 `run_id` 关联 [battles.csv](battles.csv) 和 `steps/<run_id>.csv`。`group` 区分模型、推理设置和批次，`character` 中 `Tianzi` 指西米版天子，`YYDZ` 为另一独立模组。`NormalEnd` 与 `TrueEnd` 分列，旧配对表的胜局列可能包含普通结局，快照口径也不同。
- 逐战表记录幕层、敌群、胜败、玩家回合、战前战后生命与 P、菜单起止步骤和原生战斗动作。动作串中的 `/` 分隔回合，`US` 表示符卡。`Elite` 且 `won` 才计一次精英胜利。旧版进度文件的精英数包含入场后战败的情况。
- 步骤从 1 开始，`pick` 和 `suggested` 分别是实际编号与规则建议编号，均从 0 开始。`options` 用 `|` 按原顺序保留每个选项的简写，`action` 是实际选中项。`play` 为打牌，`end` 为结束回合，`spell` 为符卡，`>` 指向目标。动作标识可能包含手牌位置、卡牌 ID、支付组合和路线坐标。多个选项可能有相同简写，必须按原编号区分。无法提取标识的项记作 `other`。`observation_sha256` 和 `ordered_options_sha256` 可用于比对本地记录，分别取状态列及原始选项按制表符拼接后的 UTF-8 摘要。
- `auto` 是原生唯一选项，`model` 是模型应答，`direct` 为可核对的指令起点，`planned` 是已指定连招的续项，`preset` 为预设路线。`manual` 表示有外部答票但原始批次未细分来源。`replay` 表示恢复后的复用答票，`fallback` 表示驱动回退。多选包含后两者，不能把它们重复相加或换算成模型推理次数。
- 归档从原生 `table`、`coach`、`fight`、`turn`、`won/lost`、`end`、菜单和应答抽取。仅发布结构化观测与选择。完整牌面描述、对话文本、私人决策理由、账号、端点和游戏文件留在原环境。可据此复查选择及结算，无法用这些简写还原完整引擎状态、重放未来随机数或替代在线训练。

## 排除记录

| 标记 | 启动数 | 排除原因 |
|---|---:|---|
| technical | 7 | 测试器错误 |
| restart-source | 8 | 中断并由后续运行接替 |
| shop-deviation | 2 | 千亦普通商店偏差 |
| snapshot | 1 | 已停止的中途快照 |
| preflight | 2 | 开局前被种子白名单拒绝 |
| smoke | 1 | 规则冒烟 |

`continued_by` 指向唯一保留的后续运行。千亦的两个技术分支在普通商店购物或升级，均于结局揭晓前作废。正式路径只允许离店。首步中断与续跑原件保留以便追溯，按启动记录统计时会重复计算相同前缀。中断时未结算的战斗不计入逐战表。启动预检没有进入冒险，最早的规则冒烟没有逐步菜单，这些行不提供步骤文件。

## 逐局入口

点击局号打开该局的逐步菜单。以下列出全部计分局，其余记录按 [总表](runs.csv) 的 `run_id` 查找。

| 批次 | 机体与步骤 | 结果 | 终点 | 战斗 | 回合 | 菜单 |
|---|---|---|---|---:|---:|---:|
| Qwen4-35B · off | [Q4_270001_A](steps/Q4_270001_A.csv) | Failure | 1-16 | 7 | 34 | 183 |
| Qwen4-35B · off | [Q4_270001_B](steps/Q4_270001_B.csv) | Failure | 1-9 | 4 | 10 | 56 |
| Qwen4-35B · off | [Q4_270002_A](steps/Q4_270002_A.csv) | Failure | 1-14 | 7 | 25 | 145 |
| Qwen4-35B · off | [Q4_270002_B](steps/Q4_270002_B.csv) | Failure | 1-16 | 8 | 27 | 158 |
| Qwen4-35B · off | [Q4_270003_A](steps/Q4_270003_A.csv) | Failure | 1-4 | 3 | 9 | 40 |
| Qwen4-35B · off | [Q4_270004_A](steps/Q4_270004_A.csv) | Failure | 1-14 | 6 | 16 | 107 |
| Qwen4-35B · off | [Q4_270004_B](steps/Q4_270004_B.csv) | Failure | 1-14 | 6 | 19 | 117 |
| Qwen4-35B · off | [Q4_270005_A](steps/Q4_270005_A.csv) | Failure | 1-7 | 5 | 24 | 99 |
| Qwen4-35B · off | [Q4_270005_B](steps/Q4_270005_B.csv) | Failure | 1-14 | 6 | 20 | 134 |
| Qwen4-35B · off | [Q4_270006_A](steps/Q4_270006_A.csv) | Failure | 1-4 | 4 | 13 | 59 |
| Qwen4-35B · off | [Q4_270006_B](steps/Q4_270006_B.csv) | Failure | 1-4 | 4 | 11 | 50 |
| Qwen4-35B · off | [Q4_270007_A](steps/Q4_270007_A.csv) | Failure | 1-16 | 7 | 23 | 133 |
| Qwen4-35B · high | [Q4T_270000_A](steps/Q4T_270000_A.csv) | Failure | 1-9 | 5 | 28 | 139 |
| Qwen4-35B · high | [Q4T_270000_B](steps/Q4T_270000_B.csv) | Failure | 1-14 | 6 | 31 | 181 |
| Qwen4-35B · high | [Q4T_270001_A](steps/Q4T_270001_A.csv) | Failure | 1-9 | 4 | 22 | 118 |
| Qwen4-35B · high | [Q4T_270001_B](steps/Q4T_270001_B.csv) | Failure | 1-16 | 7 | 29 | 179 |
| Qwen4-35B · high | [Q4T_270002_A](steps/Q4T_270002_A.csv) | Failure | 1-16 | 8 | 33 | 208 |
| Qwen4-35B · high | [Q4T_270002_B](steps/Q4T_270002_B.csv) | Failure | 1-9 | 5 | 18 | 92 |
| Qwen3.5-27B · off | [Q27_270000_A](steps/Q27_270000_A.csv) | Failure | 1-16 | 7 | 25 | 149 |
| Qwen3.5-27B · off | [Q27_270000_B](steps/Q27_270000_B.csv) | Failure | 1-16 | 7 | 31 | 206 |
| Qwen3.5-27B · off | [Q27_270001_A](steps/Q27_270001_A.csv) | Failure | 1-14 | 6 | 21 | 128 |
| Qwen3.5-27B · off | [Q27_270001_B](steps/Q27_270001_B.csv) | Failure | 1-16 | 7 | 25 | 169 |
| Qwen3.5-27B · off | [Q27_270002_A](steps/Q27_270002_A.csv) | Failure | 1-16 | 8 | 38 | 206 |
| Qwen3.5-27B · off | [Q27_270002_B](steps/Q27_270002_B.csv) | Failure | 1-9 | 4 | 21 | 123 |
| Gemini Helium · Medium | [HS_270000_A](steps/HS_270000_A.csv) | NormalEnd | 3-16 | 31 | 93 | 690 |
| Gemini Helium · Medium | [HS_270000_B](steps/HS_270000_B.csv) | Failure | 1-16 | 9 | 58 | 299 |
| Gemini Helium · Medium | [HS_270001_A](steps/HS_270001_A.csv) | TrueEnd | 4-3 | 25 | 97 | 653 |
| Gemini Helium · Medium | [HS_270003_A](steps/HS_270003_A.csv) | NormalEnd | 3-16 | 22 | 89 | 640 |
| Gemini Helium · Medium | [HS_270003_B](steps/HS_270003_B.csv) | Failure | 1-16 | 8 | 46 | 244 |
| Gemini Helium · XHigh | [HS2R_270001_B](steps/HS2R_270001_B.csv) | TrueEnd | 4-3 | 25 | 131 | 885 |
| Gemini Helium · XHigh | [HS2R_270002_A](steps/HS2R_270002_A.csv) | Failure | 3-16 | 23 | 145 | 1020 |
| Gemini Helium · XHigh | [HS2_270002_B](steps/HS2_270002_B.csv) | Failure | 1-16 | 9 | 56 | 301 |
| Gemini Helium · XHigh | [HS2_270004_A](steps/HS2_270004_A.csv) | Failure | 4-3 | 23 | 86 | 607 |
| Gemini Helium · XHigh | [HS2_270004_B](steps/HS2_270004_B.csv) | Failure | 4-3 | 24 | 121 | 863 |
| Gemini Helium · XHigh | [HS2R_270005_A](steps/HS2R_270005_A.csv) | TrueEnd | 4-3 | 30 | 171 | 1087 |
| Gemini Helium · XHigh | [HS2R_270005_B](steps/HS2R_270005_B.csv) | TrueEnd | 4-3 | 29 | 120 | 873 |
| Gemini Helium · XHigh | [HS3_270006_A](steps/HS3_270006_A.csv) | TrueEnd | 4-3 | 27 | 99 | 695 |
| Gemini Helium · XHigh | [HS3_270006_B](steps/HS3_270006_B.csv) | Failure | 2-2 | 10 | 46 | 262 |
| Gemini Helium · XHigh | [HS3_270007_A](steps/HS3_270007_A.csv) | Failure | 3-4 | 22 | 108 | 708 |
| Gemini Helium · XHigh | [HS3_270008_B](steps/HS3_270008_B.csv) | Failure | 4-3 | 22 | 78 | 608 |
| Gemini Neon · XHigh | [N11_270000_A](steps/N11_270000_A.csv) | TrueEnd | 4-3 | 28 | 79 | 727 |
| Gemini Neon · XHigh | [N11_270000_B](steps/N11_270000_B.csv) | Failure | 4-3 | 25 | 74 | 777 |
| Gemini Neon · XHigh | [N11R_270001_A](steps/N11R_270001_A.csv) | TrueEnd | 4-3 | 26 | 80 | 599 |
| Gemini Neon · XHigh | [N11R_270001_B](steps/N11R_270001_B.csv) | TrueEnd | 4-3 | 25 | 115 | 965 |
| GPT-6.3 Astra Max · 影狼 | [K9Review1231Fix_270000_A](steps/K9Review1231Fix_270000_A.csv) | TrueEnd | 4-3 | 28 | 55 | 589 |
| GPT-6.3 Astra Max · 影狼 | [K9Review1231Fix_270000_B](steps/K9Review1231Fix_270000_B.csv) | TrueEnd | 4-3 | 29 | 86 | 725 |
| GPT-6.3 Astra Max · 影狼 | [K9Review1231Max_270001_A](steps/K9Review1231Max_270001_A.csv) | TrueEnd | 4-3 | 27 | 53 | 499 |
| GPT-6.3 Astra Max · 影狼 | [K9Review1231Max_270001_B](steps/K9Review1231Max_270001_B.csv) | TrueEnd | 4-3 | 27 | 45 | 531 |
| GPT-6.3 Astra Max · 六模组 | [K9FourChimata_270000_A](steps/K9FourChimata_270000_A.csv) | Failure | 1-9 | 6 | 48 | 215 |
| GPT-6.3 Astra Max · 六模组 | [K9FourChimataClean_270000_B](steps/K9FourChimataClean_270000_B.csv) | Failure | 1-14 | 9 | 51 | 250 |
| GPT-6.3 Astra Max · 六模组 | [K9FourChimataClean_270001_A](steps/K9FourChimataClean_270001_A.csv) | Failure | 4-3 | 25 | 86 | 687 |
| GPT-6.3 Astra Max · 六模组 | [K9FourChimata_270001_B](steps/K9FourChimata_270001_B.csv) | Failure | 1-16 | 7 | 26 | 161 |
| GPT-6.3 Astra Max · 六模组 | [K9FourSanae_270000_A](steps/K9FourSanae_270000_A.csv) | Failure | 4-3 | 28 | 103 | 717 |
| GPT-6.3 Astra Max · 六模组 | [K9FourSanae_270000_B](steps/K9FourSanae_270000_B.csv) | Failure | 2-7 | 12 | 45 | 246 |
| GPT-6.3 Astra Max · 六模组 | [K9FourSanae_270001_A](steps/K9FourSanae_270001_A.csv) | Failure | 3-4 | 22 | 91 | 543 |
| GPT-6.3 Astra Max · 六模组 | [K9FourSanae_270001_B](steps/K9FourSanae_270001_B.csv) | Failure | 1-16 | 8 | 41 | 186 |
| GPT-6.3 Astra Max · 六模组 | [K9FourSeija_270000_A](steps/K9FourSeija_270000_A.csv) | Failure | 1-4 | 2 | 4 | 38 |
| GPT-6.3 Astra Max · 六模组 | [K9FourSeija_270000_B](steps/K9FourSeija_270000_B.csv) | TrueEnd | 4-3 | 26 | 76 | 473 |
| GPT-6.3 Astra Max · 六模组 | [K9FourSeija_270001_A](steps/K9FourSeija_270001_A.csv) | TrueEnd | 4-3 | 26 | 90 | 663 |
| GPT-6.3 Astra Max · 六模组 | [K9FourSeija_270001_B](steps/K9FourSeija_270001_B.csv) | Failure | 4-3 | 27 | 95 | 536 |
| GPT-6.3 Astra Max · 六模组 | [K9FourTianzi_270000_A](steps/K9FourTianzi_270000_A.csv) | Failure | 3-4 | 19 | 119 | 631 |
| GPT-6.3 Astra Max · 六模组 | [K9FourTianzi_270000_B](steps/K9FourTianzi_270000_B.csv) | TrueEnd | 4-3 | 25 | 128 | 784 |
| GPT-6.3 Astra Max · 六模组 | [K9FourTianzi_270001_A](steps/K9FourTianzi_270001_A.csv) | TrueEnd | 4-3 | 27 | 125 | 845 |
| GPT-6.3 Astra Max · 六模组 | [K9FourTianzi_270001_B](steps/K9FourTianzi_270001_B.csv) | Failure | 4-3 | 26 | 156 | 1021 |
| GPT-6.3 Astra Max · 六模组 | [K9FourYYDZ_270000_A](steps/K9FourYYDZ_270000_A.csv) | Failure | 1-9 | 5 | 15 | 87 |
| GPT-6.3 Astra Max · 六模组 | [K9FourYYDZ_270000_B](steps/K9FourYYDZ_270000_B.csv) | Failure | 1-4 | 3 | 12 | 58 |
| GPT-6.3 Astra Max · 六模组 | [K9FourYYDZ_270001_A](steps/K9FourYYDZ_270001_A.csv) | Failure | 1-4 | 2 | 7 | 36 |
| GPT-6.3 Astra Max · 六模组 | [K9FourYYDZ_270001_B](steps/K9FourYYDZ_270001_B.csv) | Failure | 3-9 | 23 | 119 | 733 |
| GPT-6.3 Astra Max · 六模组 | [K9FourYoumu_270000_A](steps/K9FourYoumu_270000_A.csv) | Failure | 1-16 | 10 | 46 | 210 |
| GPT-6.3 Astra Max · 六模组 | [K9FourYoumu_270000_B](steps/K9FourYoumu_270000_B.csv) | Failure | 4-3 | 28 | 118 | 729 |
| GPT-6.3 Astra Max · 六模组 | [K9FourYoumu_270001_A](steps/K9FourYoumu_270001_A.csv) | Failure | 1-7 | 4 | 17 | 75 |
| GPT-6.3 Astra Max · 六模组 | [K9FourYoumu_270001_B](steps/K9FourYoumu_270001_B.csv) | Failure | 1-4 | 2 | 10 | 45 |
| 换种子复测 · 615743 | [K9LearnChimata_615743_A](steps/K9LearnChimata_615743_A.csv) | Failure | 1-9 | 6 | 50 | 257 |
| 换种子复测 · 615743 | [K9LearnSanae_615743_A](steps/K9LearnSanae_615743_A.csv) | Failure | 1-16 | 8 | 31 | 194 |
| 换种子复测 · 615743 | [K9LearnYYDZ_615743_B](steps/K9LearnYYDZ_615743_B.csv) | TrueEnd | 4-3 | 27 | 141 | 912 |
| 换种子复测 · 615743 | [K9LearnYoumu_615743_B](steps/K9LearnYoumu_615743_B.csv) | Failure | 2-16 | 15 | 79 | 409 |
