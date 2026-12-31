# LBoL Mod AI Playtest Bench

**面向《东方光耀夜》（Touhou: Lost Branch of Legend）Mod 社区的开源自动化隔离测试、RL/LLM 群玩评测与平衡调试工作流。**

An open-source, isolated playtest & balance-debugging workbench for **LBoL** character/card mods — combining Native-IO headless multi-instance isolation, a simple `.ask`/`.answer` decision protocol, Masked PPO reinforcement learning, OpenAI-compatible LLM swarm drivers (local or Colab GPU), card balance mining, and a **seven-configuration comparison** and a separate [28-run, 483-battle L7 study](docs/benchmarks/astra-20261231.md).

---

## 从自己的游戏里选角色

**新入口会加载本机游戏，列出已注册角色，再用所选机体跑一局。** 游戏负责冒险、战斗和结算。默认使用规则策略，无需模型服务。也可以使用 PPO 或外部模型接管相同的菜单。

1. 准备 Windows、PowerShell 7、.NET 10 SDK、Python 3.11+、正版游戏和 BepInEx。复制 [config.example.json](config.example.json) 为 `config.json`，填写游戏、BepInEx、隔离副本和对局输出路径。原版可保留模组目录为空。使用模组时把角色和依赖目录加入 `modDirectories`。
2. 关闭游戏，在仓库根目录运行下方命令。首次运行会编译插件并准备隔离副本。用第一条命令列出的 ID 替换示例角色。

```powershell
pwsh -File scripts/play.ps1 -ListPlayers
pwsh -File scripts/play.ps1 -PlayerId Reimu -Kit A -Seed 270000
pwsh -File scripts/play.ps1 -PlayerId Marisa -Kit B -Seed 270001 -Driver PPO
```

PPO 需要先运行 `python -m pip install -r python/requirements.txt`。`example_adapter.py` 是四动作离线示例。原生流程使用 [NativeAdventure](dotnet/NativeAdventure/) 与 [native_ppo.py](python/native_ppo.py)。已在灵梦、魔理沙、咲夜、早苗、妖梦和影狼上实测到原生结算。有独立 UI、特殊结算或专属交互的模组可能还需要适配。

[完整接入步骤与排错](docs/native-adventure.md) · [文件协议](docs/desk-protocol.md) · [运行脚本](scripts/play.ps1)

## 实测档案 · GPT、Qwen、Neon 与 Helium

[全部启动和逐局成绩](data/benchmarks/native-l7/README.md) · [逐战 CSV](data/benchmarks/native-l7/battles.csv) · [逐步菜单](data/benchmarks/native-l7/steps/) · [离线核验](python/native_archive.py)

**97 次启动，76 局计分，1,123 场正式战斗，30,767 个正式菜单步骤。** 记录包括 Qwen4-35B 两轮、Qwen3.5-27B、Gemini Helium、Gemini Neon、GPT-6.3 Astra Max 的影狼与六模组实测，以及 615743 换种子复测。区分真结局、普通结局、战败、中断、恢复前缀和技术偏差。档案与下方专题有重叠，汇总时只计一次。

```bash
python python/native_archive.py
python python/native_archive.py --run N11R_270001_A
python python/native_archive.py --run K9FourSeija_270000_B --step 204
```

---

## 最新实测 · 2026-12-31 · L7 九精英

**GPT-6.3 Astra Max 在六模组 24 局中有 9 局进入终战，4 局通关。** 西米版天子、鬼人正邪各通关 2 局。此前单独测试的今泉影狼 1.0.12 四局均通关。每个模组测试两颗种子 × A/B 两套机体，须打赢指定的九场精英战、对应角色的终战并取得 `TrueEnd`。

| 批次 | 达标 | 战斗胜场 / 总场 | 精英胜场 | 玩家操作回合 |
|---|---:|---:|---:|---:|
| 今泉影狼 1.0.12 | 4/4 | 111/111 | 36 | 239 |
| 早苗、妖梦、两版天子、正邪、千亦 | 4/24 | 352/372 | 118 | 1,628 |

[逐局成绩、败局与技术分支复盘](docs/benchmarks/astra-20261231.md) · [28 局 CSV](data/benchmarks/astra-20261231/runs.csv) · [483 战 CSV](data/benchmarks/astra-20261231/battles.csv) · [校验脚本](python/astra_report.py)

千亦两条误入普通商店的分支在结算前已排除。正式四局遇到商店均直接离开，未覆盖赌场。每机体仅两局，结果适合定位失败和机制差异。早期七配置评测另用一组版本和种子，两个批次分开解读。

仅复算这批数据时，在仓库根目录用 Python 3.11+ 运行以下命令即可，无需安装游戏或第三方库。

```bash
python python/astra_report.py
```

---

## 核心亮点

- **隔离多开与运行前后核验**：通过 `Mono.Cecil` 对独立副本的 `LBoL.Core.dll` / `LBoL.Presentation.dll` 注入存档重定向与 `PlayerPrefs` 写入静音，配合 `SwarmCpuCap` BepInEx 插件锁死 `-nosound` + `AudioListener.volume = 0f` + 30 FPS。运行前后对比玩家文件与配置。Unity 可能更新会话记录，本轮按快照恢复后核验差异为零。
- **极简文件 IPC 协议（`.ask` / `.answer`）**：任何脚本、规则引擎、RL 策略、本地大模型或云端 Agent 只需读写制表符分隔的文本文件即可接管真实 Unity 游戏对局（支持 `desk_replay.py` 确定性快进续跑）。
- **全栈可复用工具链**：
  - C# 隔离补丁与限帧静音插件（`dotnet/`）
  - PowerShell 编排与安全排空门禁 `DRAIN_STOP_NEW.flag`（`scripts/`）
  - 通用 OpenAI 兼容 LLM 群玩驱动（剥离误导性 `评分=`、原生 `reasoning_effort`、防管道继承挂起、3 级重试、启动 NRE 自动重试、`ctypes` 零开销内存采样）
  - Masked PPO 强化学习引擎（支持本地多核 CPU / 本地 CUDA GPU / Colab 云端 GPU，`python/rl_ppo/`）
  - 单卡抓取率、胜率增量、死亡热点与行动级符卡/删牌审计工具（`audit_runs.py`、`balance_miner.py`）
- **真金白银跑出来的 7 配置实测数据结论**：包含完整参数、逐种子 CSV、R1→R2 消融实验、Colab 算力账本以及「为什么开满 `high` 深度思考的 35B 开源模型还是没打过规则引擎」的深度复盘。

---

## 整体架构

```mermaid
flowchart LR
    subgraph Host["本地测试机 (Windows)"]
        Steam["Steam 原版 LBoL (只读)"] -->|"Setup 副本拷贝 (无软链)"| RT["隔离运行时\n(IsolationPatcher)"]
        RT -->|"Mono.Cecil IO 重定向\n+ SwarmCpuCap 静音限帧"| W1["Headless Worker #1\n(-batchmode -nosound)"]
        RT --> W2["Headless Worker #2..N"]
        W1 <-->|"desk/*.ask ↔ *.answer"| DRV["决策驱动层\n(规则 / PPO / OpenAI LLM / Agent)"]
        W2 <--> DRV
        DRV --> AUDIT["审计 & 平衡挖掘\naudit_runs.py / balance_miner.py"]
        SNAP["host_snapshot.py\n存档+注册表 SHA-256 门禁"] -.->|"0 changes 校验"| W1
    end
    subgraph Cloud["可选云端 GPU (Google Colab)"]
        DRV <-->|"Bearer 鉴权 + CF Tunnel"| LLM["vLLM FP8 / llama.cpp + MTP\n(20min 空闲自动 unassign)"]
    end
```

---

## 早期七配置评测（Lunatic-127 · 同种子配对）

在同一个 Mod 版本（`v1.0.2`，`LBoL 1.8.1.11075`，Lunatic-127，种子 `270000..270007` × A/B 双机体）上的真实无头对局对比：

| 配置 | 口径 | 胜局 | 平均总层 | A 机 / B 机 | 单步延迟 `p50` | 关键结论 |
| :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| `Careful` 规则基线 | `n=12` 配对 | `0/12` | `17.75` | `19.86 / 14.80` | `< 0.05s` | 零成本稳定，绝不犯低级暴毙 |
| `Pure PPO R2`（规则底座 + RL 残差） | `n=12` 配对 | `0/12` | `23.75` | `30.14 / 14.80` | `< 0.05s` | 极高性价比基础压测底座 |
| `Dory-Fused R2`（4B 离线蒸馏 + PPO） | `n=12` 配对 | `0/12` | `24.08` | `30.43 / 15.20` | `< 0.05s` | 与 Pure PPO 基本持平 |
| **`Gemini Helium`**（优先 `XHigh`） | `n=12` 配对 | **`7/12`**（含快照） | **`43.58`** | **`48.00 / 37.40`** | `6~7s` | 本组配对中唯一录得真结局的配置 |
| `Qwen4-35B-A3B-Q8_0` R1 (`think=off`) | `12/16` 有效 | `0/12` | `11.00` | `10.71 / 11.40` | `4.54s` | `70.9%` 盲从 `评分=`，一幕乱交 22 次符卡 |
| `Qwen4-35B-A3B-Q8_0` R2 (`high` + MTP) | `6/6` 完整配对 | `0/6` | `12.17` | `11.33 / 13.00` | `39.34s` | **0 乱交符卡、0 误删牌、三月精 4W/2L**，但死于教条拒交符卡与双精英路线短视 |

> 注：同 `n=6` 配对（`270000..270002` A/B）中，`Q4T` 为 `12.17` 层，`Careful` `25.17`、`Pure PPO R2` `27.17`、`Dory-Fused R2` `26.50`、`Gemini Helium` `38.33`。详见 [docs/benchmarks/full-comparison-report.md](docs/benchmarks/full-comparison-report.md)。

### 推荐的社区三层测试工作流

| 层级 | 目标 | 推荐方案 | 成本与速度 |
| :--- | :--- | :--- | :--- |
| **Tier 1 · 大规模回归 & 基础平衡** | 几百局筛崩坏牌、查空引用、测初始曲线 | 本地隔离多开 + 规则/`Masked PPO` | **0 云端费用**，分钟级百局 |
| **Tier 2 · 上限验证 & 真结局实玩** | 验证高难构筑上限、机制联动与路线手感 | 强推理 + **连续整局记忆**前沿 Agent | 按模组单列终战与 TrueEnd |
| **Tier 3 · 开源 LLM 混合降本** | 让云端开源大模型参与测 Mod 又不暴毙 | **LLM 只做宏观选路/抓牌/商店/事件** + 战斗交给规则/PPO | 比全接管快 **10×**、省 **90%** 额度 |

---

## 目录结构

```text
lbol-mod-ai-bench/
├── config.example.json               # 本机路径配置模板
├── dotnet/
│   ├── NativeAdventure/              # 原生角色发现、组牌、事件、战斗、菜单与终局
│   ├── LbolIsolationGuard/           # 路径边界、防逃逸与反软链守卫库
│   ├── IsolationPatcher/             # Mono.Cecil Native-IO 隔离与 PlayerPrefs 静音器
│   └── SwarmCpuCap/                  # BepInEx 静音、30 FPS 限帧与启动守卫插件
├── scripts/
│   ├── play.ps1                      # 选角色后运行 Rules、PPO 或 Desk
│   ├── build_native.ps1              # 从本地游戏引用编译原生桥
│   ├── setup_isolated_runtime.ps1    # 一键构建零污染隔离运行时
│   ├── launch_worker.ps1             # 单 Worker 静音无头启动（含 DRAIN 排空门禁）
│   └── swarm_supervisor.ps1          # 多 Worker 启动与内存遥测监督器
├── python/
│   ├── native_archive.py             # 实战归档与逐步选择核验
│   ├── native_ppo.py                 # 原生菜单 PPO、续训和评估
│   ├── desk_step.py                  # .ask / .answer 单步读写桥
│   ├── desk_replay.py                # 确定性断点快进重放器
│   ├── host_snapshot.py              # 存档 + Profile + 注册表 SHA-256 校验
│   ├── openai_swarm_driver.py        # 通用 OpenAI 兼容多并发驱动（思考/重试/熔断）
│   ├── astra_report.py               # 复算 L7 九精英逐局成绩与败局分布
│   ├── audit_runs.py                 # 胜率/均层/死因/行动级符卡与删牌审计
│   ├── balance_miner.py              # 单卡抓取率、胜率增量与幕间存活漏斗挖掘
│   ├── rl_ppo/                       # 通用 Masked PPO 引擎（CPU / CUDA / Colab）
│   └── cloud/                        # Colab GPU 一键服务端 + Jupyter Notebook
├── data/benchmarks/                  # 七配置实测与消融数据、L7 逐局和逐战 CSV
├── docs/
│   ├── architecture.md               # 四层隔离架构详解
│   ├── desk-protocol.md              # .ask / .answer 协议规范（Mod 作者接入指南）
│   ├── workflow-playbook.md          # 三层测试工作流与 6 条踩坑实录
│   ├── rl-and-gpu-workflow.md        # Masked PPO 与本地/云端 GPU 省钱流程
│   └── benchmarks/                   # L7 九精英、七配置对比、参数账本与 35B 复盘
└── tests/test_suite.py               # 离线自检 + 隐私/零二进制门禁
```

## 安全与开源声明

- 本仓库**不包含任何游戏本体文件、Mod DLL、玩家存档、模型权重或密钥**；请勿向任何公开分支提交 `config.json`、`*endpoint*.json`、`*.dll`、`*.sav` 或真实账号凭据。
- 本仓库仅供 Mod 作者进行本地测试与技术交流使用，请遵守《东方光耀夜》原作及社区 Mod 的发布许可。
- 代码与文档以 **MIT License** 开源（Copyright © 2026 Afires）。
