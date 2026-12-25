# 全量测试参数规格与 Colab GPU 算力账本分析

## 一、7 套配置完整参数对比

| 参数 | `Careful` / `PPO R2` / `Dory R2` | `Gemini Helium` | `Qwen4 R1 (Q4)` | `Qwen4 R2 (Q4T)` |
| :--- | :--- | :--- | :--- | :--- |
| 计算硬件 | 本地 CPU / RTX 4060 | 托管前沿 API | Colab `A100-SXM4-80GB` | Colab `A100-SXM4-80GB` |
| 模型 / 量化 | 规则 / 2,625 参数残差 PPO | Helium (`Medium`/`XHigh`) | `Qwen4-35B-A3B-Q8_0` | `Qwen4-35B-A3B-Q8_0` |
| 后端引擎 | C# / PyTorch CUDA | 托管 | `llama.cpp b13710` (CUDA 12.8) | `llama.cpp b13710` + **MTP Q8_0** |
| MTP 投机解码 | — | — | 无 | `--spec-type draft-mtp --spec-draft-n-max 3` |
| 服务端槽位 / 上下文 | — | — | `-np 8 -c 32768 --flash-attn on --jinja -ctk q8_0 -ctv q8_0 --cache-reuse 256` | `-np 5 -c 40960 --flash-attn on --jinja -ctk q8_0 -ctv q8_0 --cache-reuse 256` |
| 反代超时 | — | — | `180s` | `240s` |
| 思考控制 | — | Medium / XHigh | `enable_thinking=False` | `reasoning_effort="high", enable_thinking=True, preserve_thinking=False` |
| 采样参数 | — | 默认 | `temp=0.2, max_tokens=192` | `temp=1.0, top_p=0.95, top_k=20, min_p=0.0, presence_penalty=0.0` |
| `think_max_tokens` / HTTP 超时 | — | — | `192` / `50s` | `3,072` / `210s` |
| 重试降级链 | — | 手动续跑 | `off@192 → off@192 → fallback` | `high@3072 → low@1536 → off@192 → fallback` |
| 选项是否保留裸 `评分=` | 是 | 是 | **是** | **否（已剥离）** |
| 本机并发 / `MinFreeRamGB` / `stagger` | — | 5~8 | `8 / 2.0 GB / 4s` | `5 / 3.5 GB / 10s` |
| 启动异常自动重试 | — | — | 无 | 1 次（120s 内有 `errors.txt`） |

---

## 二、Colab A100 实测算力账本（基准费率 `11.77 CU/hr`）

| 会话 | GPU / 量化 | 估时 | 估算 CU | 请求数 | 结束原因 |
| :--- | :--- | :---: | :---: | :---: | :--- |
| S1（初始 `--fa` 参数排错） | `A100-SXM4-40GB` / `Q4_K_M` | `18 min` | `3.5310 CU` | — | 参数错误自动 `unassign()` |
| S2（Q8 冒烟 + 本地管道挂起） | `A100-SXM4-80GB` / `Q8_0` | `39 min` | `7.6505 CU` | — | 20min 空闲看门狗自动释机 |
| S3（R1 `Q4` 16 局 `think=off`） | `A100-SXM4-80GB` / `Q8_0` | `26 min` | `5.1003 CU` | `1,080` | `control_shutdown (200)` |
| S4（R2 `Q4T` 6 局 `high` + MTP） | `A100-SXM4-80GB` / `Q8_0` | `137 min` | `26.8748 CU` | `775` | 排空收官 `control_shutdown (200)` |
| **合计估算** | — | **`220 min`** | **`43.1566 CU`** | **`1,855+`** | **全部已安全释放（530 确认）** |

> 精确扣费（尤其 A100-80GB High-RAM 是否按更高系数计费）请以 Colab 网页端「查看资源」为准。

## 三、吞吐与 ROI 结论

- **R1 (`think=off`)**：`16` 局仅 `14m16s` / **`5.10 CU`**（快且便宜，但无策略价值）。
- **R2 (`high` + MTP)**：`6` 局耗时 `2h06m` / **`26.87 CU`**（平均 **`~4.48 CU/局`**；若硬跑 16 局打穿三幕，估算将耗 **`165~235 CU`**，且易触发 Colab 会话断连）。
- **ROI 最优解**：常规回归走 **Tier 1（本地 0 费用规则/PPO）**；高阶上限验局走 **Tier 2（带连续记忆的强推理 Agent）**；若复测云端开源大模型，请改用 **`vLLM FP8`**（高吞吐前缀缓存）并仅接管 **宏观决策（每局 ~30 次调用）**。
