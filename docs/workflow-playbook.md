# LBoL Mod 社区测试与平衡调试工作流手册（Playbook）

本手册把我们在多轮真实隔离测试（规则基线、Masked PPO、Dory 2.0 4B、Gemini Helium Medium/XHigh、Qwen4-35B-A3B 无思考与 `high` 深度思考）中总结出来的**最省钱、最可靠、真正能找出 Mod Bug 和平衡问题**的完整闭环流程固化下来。

---

## 一、三层分工工作流（别拿昂贵模型干错活！）

```mermaid
flowchart TD
    A["新卡 / 新机制 / 数值改动"] --> B["Tier 0: 编译 + YAML/散列审计 + 单局冒烟"]
    B --> C["Tier 1: 本地规则 / Masked PPO 百局压测 (0 云端费)"]
    C -->|"定位崩溃、无限循环、明显超模/废卡"| D["调整代码与数值"]
    D --> C
    C -->|"基础曲线健康"| E["Tier 2: 前沿强推理 Agent (带整局连续记忆) 10~20 局精玩"]
    E -->|"验证构筑上限、TrueEnd 路线、协同手感"| F["balance_miner.py 挖卡 & 撰写修改单"]
    F --> G["可选 Tier 3: 开源 LLM 混合模式\n(仅接管选路/抓牌/商店/事件 + 战斗交规则/PPO)"]
```

### 为什么不建议让开源 35B LLM 接管每一步出牌？
- 实测表明，即便是 **`Qwen4-35B-A3B-Q8_0` 开满 `high` 思考 + MTP 投机解码**，无状态单步调用在 Lunatic-127 实机中仍以 `12.17` 层惨败给确定性 C# 规则 `Careful`（`25.17` 层）和 `Pure PPO R2`（`27.17` 层）。
- 原因很简单：它有 **29.2% 的截断重试率**、缺乏整局记忆，且在规则冲突时会死背条文（比如濒死 15 HP 捏着 75 P 符卡点结束回合）。
- 如果一定要用云端开源大模型，**只让它接管宏观决策**（每局约 30 次调用而非 150~600 次），战斗交给规则/PPO，能瞬间**提速 10×、省 90% 算力、杜绝战斗教条暴毙**。

---

## 二、6 条用真金白银换来的踩坑实录（必读）

1. **Windows `subprocess.run(PIPE)` 管道继承挂起陷阱**：
   - 若 PowerShell 用 `UseShellExecute = $false` 启动 `LBoL.exe`，子进程会继承 Python 的 `stdout/stderr` 管道句柄。即使启动脚本 0.7s 就退出了，`subprocess.run(..., stdout=PIPE)` 也会傻等游戏结束直到超时！
   - **正解**：一律重定向到普通日志文件 + `close_fds=True`（本仓库 `openai_swarm_driver.py` 已修好）。
2. **`评分=` 启发式标签毒害大模型决策**：
   - 给选项末尾附带裸 `评分=54` 时，无思考的 `Qwen4-35B` 有 **`70.9%`** 直接选最高分，几乎每局 `A1F1 T1` 对白妖精交空 70 P 符卡（累计 22 次）。
   - **正解**：喂给 LLM 前剥离 `评分=`，只留客观数值 `伤≈ / 防≈ / 缓解≈`（剥离后降至 `39.9%`，乱交符卡归零）。
3. **提示词矫枉过正（Prompt Over-constraint）**：
   - 写死「严禁交符卡」后，3B 激活参数的 `Qwen4-35B` 在 `A1F9` 精英战 `T17`、`HP=15/80` 致命伤时居然写「符卡 70P 亏本，结束回合」直接送死。
   - **正解**：必须同时写明「**绝境保命例外条件**」，或者干脆把致命斩杀/必死拦截交给确定性规则守卫。
4. **32 GB 内存本机并发悬崖（8 开 → 5 开）**：
   - 8 个无头 Unity 并发加载瞬间空闲内存可跌至 **`0.45 GB`**，诱发 4/16 局初始化 `NullReferenceException`。
   - **正解**：32 GB 机器建议 **`max_concurrency = 5`、`MinFreeRamGB = 3.5`、`stagger = 10s`**（实测最低空闲内存 `5.70 GB`，启动异常降至 **`0/6`**）。
5. **Colab 无自动停机 = 烧干额度**：
   - 任何云端 GPU 笔记本必须内置：① `20 分钟`空闲超时看门狗；② `POST /__control/shutdown` 远程停机；③ `finally:` 块原生调用 `google.colab.runtime.unassign()`；④ 本地 `colab_cu_ledger.json` 记账 + 定期去 Colab UI「查看资源」校表。
6. **优雅排空机制（`DRAIN_STOP_NEW.flag`）**：
   - 发现耗时或费用超预期时，不要粗暴 `kill` 在跑对局丢数据！在 `RunsRoot` 放一个 `DRAIN_STOP_NEW.flag`，`launch_worker.ps1` 会立刻拦截所有新局，让在跑对局自然打完后触发熔断器并自动关停云端 GPU。
