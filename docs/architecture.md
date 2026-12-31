# 四层隔离架构详解（Architecture & Isolation Guarantees）

在 Windows 上并发运行多个无头 Unity 版《东方光耀夜》（LBoL）实例用于自动化测试时，直接多开原版目录会立刻遇到四大灾难：

1. **单实例锁**：`LBoL_Data/boot.config` 含 `single-instance=`，第二进程会直接退出。
2. **存档与配置互相覆盖**：所有进程默认写入 `%USERPROFILE%\AppData\LocalLow\AliothStudio\LBoL\` 与 `HKCU\Software\AliothStudio\LBoL`。
3. **Steam 客户端副作用**：`SteamPlatformHandler` 会上报成就、在线状态或连接 Steam 客户端。
4. **音频与高帧率占满桌面资源**：多个 1000+ FPS 空转渲染的 Unity 进程会让 CPU、内存和声卡瞬间爆满。

本框架用四层相互独立的机制根除全部四个问题：

---

## Layer 1 · 编译期隔离补丁（`dotnet/IsolationPatcher` + `LbolIsolationGuard`）

- 仅允许作用于**独立拷贝且无软链接**的副本目录，代码硬拒绝任何包含 `steamapps\common\LBoL` 或 `--steam-dir` 的目标路径。
- 通过 `Mono.Cecil` 精确修改两个 DLL（**绝不修改任何战斗逻辑方法**，`combatMethodsChanged = false`）：
  - `LBoL.Core.dll`：`SteamPlatformHandler.GetSaveDataFolder()` → `LbolIsolationGuard.IsolationGuard.ResolveSaveRoot()`；`Init()` 只校验环境变量；`SetAchievement` / `ClearAchievement` / `SetMainMenuInfo` / `SetGameRunInfo` / `Update` / `Shutdown` 全改为空操作；固定默认语言。
  - `LBoL.Presentation.dll`：在 `GameMaster.WriteSaveData` / `DeleteSaveData` / `TryDeleteSaveData` 入口插入 `CheckSaveFileName()` 拦截路径穿越；将所有 `UnityEngine.PlayerPrefs.{SetInt,SetFloat,SetString,DeleteKey,DeleteAll,Save}` 写入调用替换为空弹栈（不碰注册表）。
- 向两个 DLL 分别写入密封类型戳 `IsolationStamp` 与 `PresentationIsolationStamp`，并在副本根目录生成 `native-io-patch-manifest.json` 记录 SHA-256。

## Layer 2 · 运行期启动守卫插件（`dotnet/SwarmCpuCap`）

- 在 `Awake()` 强制校验四项条件同时成立：隔离环境变量（`LBOL_BENCH_ISOLATED=1` 或兼容别名 `KG_SWARM_ISOLATED=1`）、命令行 `-nosound`、`IsolationStamp`、`PresentationIsolationStamp`。任一缺失立即 `Application.Quit()`，杜绝插件被误放到正式游戏目录。
- 在 `LateUpdate()` 持续锁死 `AudioListener.volume = 0f`、`QualitySettings.vSyncCount = 0`、`Application.targetFrameRate = 30`（可用 `LBOL_BENCH_FPS` 调整）。
- 可通过 `LBOL_BENCH_VISUAL_CMDS` 按需把 Mod 自定义演出命令加入无头白名单。

### 游戏内的冒险流程

[NativeAdventure](../dotnet/NativeAdventure/) 在主菜单就绪后读取已注册的玩家配置，输出 `players.tsv`。列角色模式在这里结束。对局模式按内部 ID、机体和种子创建原生 `GameRunController`。地图、事件、商店、出牌和支付经过同一个适配器，规则驱动在进程内选择，PPO 和其他程序通过文件协议应答。事件与战斗结算仍由游戏完成。见[运行指南](native-adventure.md)。

## Layer 3 · 主机编排与零改动核验（`scripts/` + `python/host_snapshot.py`）

- `launch_worker.ps1` 每次启动前依次检查：`DRAIN_STOP_NEW.flag` 排空门禁 → 补丁清单 SHA-256 校验 → 拒绝与玩家 Steam 版 `LBoL.exe` 并发 → 物理空闲内存门槛（`MinFreeRamGB`）。
- 进程以 `-batchmode -nographics -nosound`、`CreateNoWindow = true`、`BelowNormal` 优先级启动，确保前台桌面可正常操作。
- 结束前后通过 `host_snapshot.py` 对存档目录、`Profile.txt` 和 `HKCU\Software\AliothStudio\LBoL` 注册表项做逐字节 SHA-256 对比，确保 `VERIFY_PASS: 0 changes`。

## Layer 4 · 决策解耦与数据层（`python/`）

- 真实游戏进程只负责执行合法规则与导出 `.ask` 盘面；决策进程通过 `.answer` 原子写回（先写 `.tmp` 再 `os.replace()`），完全避免半写文件竞争。
- 支持随时切换规则、本地 PPO、OpenAI 兼容 LLM（本地或 Colab）、或人工/子代理 Agent，并统一落盘结构化日志供 `audit_runs.py` 与 `balance_miner.py` 消费。
