# 在自己的游戏里选角色并运行

[首页](../README.md) · [游戏端源码](../dotnet/NativeAdventure/) · [运行脚本](../scripts/play.ps1) · [训练驱动](../python/native_ppo.py) · [历史战报](../data/benchmarks/native-l7/)

## 先跑通原版

在 Windows 上准备 PowerShell 7、.NET 10 SDK、Python 3.11+、正版游戏以及安装好的 BepInEx 和 Doorstop。关闭正常游戏。仓库不含游戏和第三方模组文件。进入仓库根目录。

```powershell
if (!(Test-Path config.json)) { Copy-Item config.example.json config.json }
python -m pip install -r python/requirements.txt
```

填写本地 `config.json`。默认选原版灵梦，无需角色 DLL 或模型服务。

| 字段 | 填什么 |
|---|---|
| `steamGameDir` | 本机包含 `LBoL.exe`、`LBoL_Data`、`winhttp.dll` 和 `doorstop_config.ini` 的目录 |
| `workshopBepInExDir`、`workshopBepInExCoreSubdir` | BepInEx 目录和版本子目录，后者能找到 BepInEx、Harmony、Mono.Cecil |
| `runtimeRoot`、`runsRoot` | 两个独立的可写物理目录。使用全新目录，避开 Steam、玩家存档、联接和同步盘 |
| `modDirectories` | 默认空列表。每项是一个可信的插件包目录，包含 DLL、资源和它自己的子目录 |
| `playerId`、`probeProfile` | 默认 `Reimu`、`Auto`。命令行 `-PlayerId` 可覆盖角色。无需编辑源码中的名单 |
| `smokePluginDll` | 保持为空，使用内置 NativeAdventure。自备旧版插件时使用底层脚本，单独遵循该插件的启动协议 |

以下为 PowerShell 7 命令。启动前先记录玩家目录与配置状态。快照只供本地核验，请勿公开。

```powershell
$c = Get-Content config.json -Raw -Encoding utf8 | ConvertFrom-Json
$profileFile = Join-Path $c.steamGameDir 'Profile.txt'
python python/host_snapshot.py --save runs/host_before.json --profile-txt $profileFile
./scripts/play.ps1 -ListPlayers
./scripts/play.ps1 -PlayerId Reimu -Kit A -Seed 270000
```

第一次调用会编译隔离补丁、静音限帧插件和游戏端桥，创建独立副本，加载游戏后读取 `PlayerUnitConfig`。`-ListPlayers` 输出角色 ID、A/B 的起始牌数和符卡 ID。它不开始冒险。选择有起始牌和符卡的机体，使用输出里的原始 ID，大小写保持一致。

每次运行打印独立的 `WORKER_DIR`。默认规则驱动会用本局的可选动作自动走图、打牌、拿奖励和选事件。正常结局和战败都会给出 `RESULT`。`LAUNCHED` 仅表示进程启动。难度是 Lunatic，七难题掩码 127。历史九精英组的指定路线由当时操作者决定，通用入口不会替模型强行走同一路线。

## 加入自定义角色

将角色和依赖放在各自独立的本地插件目录。只加入信任的代码，BepInEx 会执行这些插件。填写 `workshopSideloaderDir`，在 `modDirectories` 中按需列出角色和依赖，保存配置。示例片段如下。

```json
{
  "probeProfile": "Auto",
  "modDirectories": [
    "D:/MyLbolMods/Character",
    "D:/MyLbolMods/Dependency"
  ]
}
```

```powershell
./scripts/play.ps1 -ListPlayers -Refresh
./scripts/play.ps1 -PlayerId PlayerYoumu -Kit B -Seed 270002
```

把 `PlayerYoumu` 换成本机列表里的角色。原版、普通角色模组及自制角色使用同一入口。插件按 ID 读取角色、牌组、起始展品和符卡。只想测单个发布目录时，也支持旧配置的 `modBuildDir`、`modDllName` 和可选的 `expectedModSha256`。不要把同一插件同时放进两种配置。更换 DLL 或修改源代码后加 `-Refresh`，游戏本体升级后换用新 `runtimeRoot`。

## 选择控制方式

| 方式 | 用途 |
|---|---|
| `-Driver Rules` | 默认。自动选择当前规则候选，适合先查开局、交互和流程中断 |
| `-Driver PPO` | 在本机通过真实可选菜单采样，原生终局核对通过后更新模型 |
| `-Driver Desk` | 启动后将当前决策交给你自己的外部程序，手动接入 `python/desk_step.py` 或按 [文件协议](desk-protocol.md) 接管 |

### 用 PPO 训练

```powershell
./scripts/play.ps1 -PlayerId Reimu -Kit A -Driver PPO -Seed 270000
./scripts/play.ps1 -PlayerId Reimu -Kit A -Driver PPO -Seed 270001
./scripts/play.ps1 -PlayerId Reimu -Kit A -Driver PPO -Seed 820001 -Evaluate
```

权重环境和种子在启动游戏前检查。同角色、同机体默认复用 `runsRoot/models/<ID>-<kit>.npz`。也可以指定 `-Weights`。每个文件只允许一个写入者。初始模型另存 `.initial.npz`。一次新冒险从上次成功保存的局间检查点开始。中途退出时不会从半局还原，保留最后一次完成更新的检查点。只有初始化时使用 `-PolicySeed`，后续恢复策略的 RNG、Adam、一二阶矩、网络参数和累计步数。更换运行环境、代码或 NumPy 后请使用单独的权重文件。

用未见过的地图种子评估。评估按种子排除历史档案及当前训练记录，同种子 A/B 机、续跑和分支视为同组。`-Evaluate` 只做贪心评估，不更新。历史轨迹、技术中断和其他程序的选择不参与在线 PPO 更新。评估不会写回检查点，请自行保留评估种子清单，后续训练不会自动排除先前只做过评估的种子。

本仓库使用 NumPy 的 CPU 策略基线。模型将状态和有序选项映射到 1,024 维特征，剔除规则评分并屏蔽菜单以外的动作，最大支持 4,096 项。原生终局奖励为真结局 +1、普通结局 +0.5、失败 −1，每场胜利另加 0.02。每局核对后更新三轮。该方法适合验证训练流程，哈希碰撞、稀疏奖励和动作槽含义变化都会影响学习。它与早期 Pure PPO R2 的规则残差模型分开统计。`python/rl_ppo/example_adapter.py` 只供离线自检。

### 让语言模型操作

模型驱动自行开局，避免再对同一局启动 PPO。下方使用本地 OpenAI 兼容服务，请按实际服务替换 URL 和模型名。先运行一次 `-ListPlayers` 完成构建与角色检查。外部服务会收到对局状态和候选动作，密钥和服务配置只在本地设置。

```powershell
python python/openai_swarm_driver.py --config-path config.json --runs-root $c.runsRoot --player-id Reimu --url "http://127.0.0.1:8080" --model "your-model" --prefix Example --seeds 270000 --kits A --max-concurrency 1
```

## 检查结果和排错

- **角色不在列表**　查看工作目录中 `BepInEx/LogOutput.log` 和 `out/runs/<WorkerId>/players.tsv`。检查 Sideloader、依赖、插件目录和版本。不要用角色中文名替代内部 ID。
- **等不到答票**　Desk 模式需要一个外部控制器。多选菜单在 `desk/*.ask`，应答在 `desk/*.answer`。每张票默认等待 600 秒。只有一个选择时游戏直接执行。规则模式无需外部答票。
- **运行中断**　检查 `out/runtime-result.txt`、`unity.log`、`engine.txt` 与 `excluded.txt`。第三方模组可能要求专用 UI、额外选项或自定义地图。内置天子、妖梦和正邪的部分 UI 适配，千亦普通商店只允许离开，赌场未接入。未知交互需要补充适配。角色能被枚举不能证明全部专属机制都能无头执行。
- **核对结果**　`progress.tsv` 是原生终局，`<seed>-<kit>.tsv` 是事件与战斗，`menus.tsv` 是有序选项和实际编号。`bench-manifest.json` 记录插件和副本散列。不要将游戏资源、原始菜单、运行目录和玩家快照上传到公开仓库。

等所有进程退出后验证玩家目录、Profile 和注册表。Unity 可能自行更新会话计数和会话 ID，快照工具只报告差异。发现意外差异时先保留报告并排查，不要覆盖玩家存档。测试插件只用于隔离的单机副本。

```powershell
python python/host_snapshot.py --verify runs/host_before.json --profile-txt $profileFile
```

## 实际跑过的角色

2026-12-31 在 Windows 的独立副本中，用上面的入口做了以下流程验证。原版列出 7 名角色，加上早苗和妖梦后列出 9 名，单独加载影狼后列出 8 名。均以种子 270000、Lunatic 和七难题掩码 127 开局。每行只列一次完整的验证运行，不加入模型实测档案。

| 玩家 ID | 机体 | 驱动 | 战斗 | 菜单 / 多选 | 实际终点 |
|---|---|---|---:|---:|---|
| Reimu | A | PPO | 1 | 18 / 16 | 1-1 战败 |
| Marisa | B | Rules | 4 | 83 / 75 | 1-7 战败 |
| Sakuya | A | PPO | 2 | 31 / 24 | 1-2 战败 |
| SanaeMod | A | Rules | 8 | 176 / 155 | 1-16 战败 |
| PlayerYoumu | B | Rules | 4 | 97 / 89 | 1-7 战败 |
| KgImaizumiKagerou | B | Rules | 6 | 169 / 156 | 1-11 战败 |

所有行都取得了原生终局。两个 PPO 例子各完成 3 次 Adam 更新并落盘。进程内静音与隔离标记都已核对，退出后 17 个存档目录文件、Profile 和 30 条注册表设置与启动前一致。

这些短局用于确认角色加载、菜单、结算和训练连接。没有验证所有角色、全部事件、局中读档或平衡强度。无窗口运行出现过 Unity 窗口及日志警告。早苗与妖梦共载时有本地化重复键及加载异常，影狼出现过额外进度写入错误。排查时建议先单独加载角色及必要依赖，检查 `BepInEx/LogOutput.log`。

## 离线检查

```powershell
python tests/test_suite.py
python python/native_archive.py --run N11R_270001_A
```

离线测试包含菜单、终局、CPU 短训和局间续训一致性检查。在相同软件环境核对动作、奖励、张量及优化器状态。测试不启动游戏，也不承诺不同硬件、GPU 或外部模型能给出完全相同的操作。
