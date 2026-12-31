# 强化学习（Masked PPO）与本地 / 云端 GPU 调用指南

**真实游戏训练**请使用[角色发现与原生对局](native-adventure.md)。下方四动作示例只验证通用训练引擎。

本仓库 `python/rl_ppo/` 内置了与具体 Mod 完全解耦的 **离散动作掩码 PPO Actor-Critic 引擎**（`numpy` 多核 CPU + `torch-gpu` CUDA + `colab-pack` 单文件打包），适用于快速模拟战斗或三幕 Roguelike 整局数值平衡。

---

## 1. 算力选型原则（先本地，再上云）

| 场景 | 推荐后端 | 原因 |
| :--- | :--- | :--- |
| 轻离散回合制模拟（MLP ≤ 128） | 本地多核 CPU（`--backend numpy`） | 零延迟、零费用，自动设 `OMP_NUM_THREADS=1` 避免多核争用 |
| 低压 / 中压 GPU（显存 ≤ 8 GB） | 本地 NVIDIA GPU（`--backend torch-gpu`） | **优先使用本机显卡（如 RTX 4060），0 云端额度** |
| 高压 GPU（显存 > 8 GB、BF16 大批训练） | Google Colab A100 / G4 / H100 | 80~96 GB VRAM，务必带自动 `runtime.unassign()` |

---

## 2. 快速验证与运行

```powershell
# 从 python/ 目录以模块方式运行（支持相对导入）
cd python
python -m rl_ppo.cli doctor
python -m rl_ppo.cli gradcheck
python -m rl_ppo.cli selftest --out ../runs/selftest.json

# 运行示例 Adapter（可复制 example_adapter.py 到你的 Mod 仓库定制）
python -m rl_ppo.cli run --adapter rl_ppo/example_adapter.py --out ../runs/baseline.json

# 传入候选参数并做 A/B 对比
python -m rl_ppo.cli run --adapter rl_ppo/example_adapter.py --config-json '{"enemy_hp": 45}' --out ../runs/candidate.json
python -m rl_ppo.cli compare ../runs/baseline.json ../runs/candidate.json
```

---

## 3. Colab OpenAI LLM 服务端（`python/cloud/`）

若需在 Colab 部署兼容 OpenAI 接口的开源大模型配合 `openai_swarm_driver.py`：

1. 将 `python/cloud/Colab_OpenAI_LLM_Server.ipynb` 上传至 Google Colab。
2. 运行时选择 **A100 High RAM (80 GB)** / **G4 (96 GB)** / **H100 (80 GB)**。
3. Cell 1 可通过环境变量覆盖模型与参数：
   - `MODEL_VLLM`（当 `compute_cap >= 8.9` 且 `VRAM >= 78 GB` 时自动启用 vLLM FP8）
   - `MODEL_GGUF_REPO` / `GGUF_QUANT`（A100 自动走官方预编译 `llama.cpp CUDA 12.8`，节省 12 分钟编译时间）
   - `ENABLE_MTP=1`（支持 Qwen4 MTP 投机解码 sidecar）
   - `LLAMA_PARALLEL=5`、`LLAMA_CTX=40960`
4. Cell 2 启动后，**打开左侧「文件」栏直接读取 `/content/endpoint.json`**（避开跨源输出 iframe 屏蔽）。
5. 跑完由 `openai_swarm_driver.py --shutdown-on-exit` 自动停机并释放 GPU。

> **重要提示**：Colab VM 内没有官方公开的精确余额 API，请以 Colab 网页端 **右上角下拉 →「查看资源」(View resources)** 为准，并用 `python -m rl_ppo.cli quota` 维护本地估算账本。
