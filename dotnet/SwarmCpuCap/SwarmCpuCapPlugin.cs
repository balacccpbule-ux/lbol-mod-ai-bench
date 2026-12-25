using System;
using System.Collections.Generic;
using System.Linq;
using System.Reflection;
using BepInEx;
using LBoL.Core.PlatformHandlers;
using LBoL.Presentation;
using UnityEngine;

[BepInPlugin("com.lbol.bench.swarmcpucap", "LBoL Bench Swarm CPU & Mute Guard", "1.0.0")]
public sealed class SwarmCpuCapPlugin : BaseUnityPlugin
{
    private int targetFps = 30;
    private bool ok;

    private void Awake()
    {
        string fpsEnv = Environment.GetEnvironmentVariable("LBOL_BENCH_FPS");
        if (int.TryParse(fpsEnv, out int parsed) && parsed >= 5 && parsed <= 120)
        {
            targetFps = parsed;
        }

        bool isolated = string.Equals(Environment.GetEnvironmentVariable("LBOL_BENCH_ISOLATED"), "1", StringComparison.Ordinal)
                     || string.Equals(Environment.GetEnvironmentVariable("KG_SWARM_ISOLATED"), "1", StringComparison.Ordinal);
        bool noSound = Environment.GetCommandLineArgs().Any(a => string.Equals(a, "-nosound", StringComparison.OrdinalIgnoreCase));

        var coreAsm = typeof(SteamPlatformHandler).Assembly;
        var presAsm = typeof(GameMaster).Assembly;
        bool coreStamp = coreAsm.GetType("LbolIsolationGuard.IsolationStamp") != null
                      || coreAsm.GetType("KgSwarmIsolation.IsolationStamp") != null;
        bool presStamp = presAsm.GetType("LbolIsolationGuard.PresentationIsolationStamp") != null
                      || presAsm.GetType("KgSwarmIsolation.PresentationIsolationStamp") != null;

        if (!isolated || !noSound || !coreStamp || !presStamp)
        {
            Logger.LogError($"SwarmCpuCap REFUSED startup: isolated={isolated} noSound={noSound} coreStamp={coreStamp} presStamp={presStamp}");
            Application.Quit();
            return;
        }

        string modId = Environment.GetEnvironmentVariable("LBOL_BENCH_MOD_ID");
        string modVer = Environment.GetEnvironmentVariable("LBOL_BENCH_MOD_VER");
        if (GameMaster.ModInfos == null && !string.IsNullOrWhiteSpace(modId))
        {
            GameMaster.SetModInfos(new[] { new ModInfo(modId, string.IsNullOrWhiteSpace(modVer) ? "0.0.0" : modVer) });
        }

        WhitelistOptionalVisualCommands();
        ApplyCaps();
        DontDestroyOnLoad(gameObject);
        ok = true;
        Logger.LogInfo($"SwarmCpuCap active: fps={targetFps}, vsync=0, muted=true, stamps=OK");
    }

    private void WhitelistOptionalVisualCommands()
    {
        string raw = Environment.GetEnvironmentVariable("LBOL_BENCH_VISUAL_CMDS");
        if (string.IsNullOrWhiteSpace(raw)) return;
        string[] cmds = raw.Split(new[] { ',', ';', ' ' }, StringSplitOptions.RemoveEmptyEntries);
        if (cmds.Length == 0) return;

        string typeName = Environment.GetEnvironmentVariable("LBOL_BENCH_HARNESS_TYPE") ?? "LbolBench.AdventureHarness";
        try
        {
            foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
            {
                var t = asm.GetType(typeName, throwOnError: false);
                if (t == null) continue;
                var field = t.GetField("VisualCommands", BindingFlags.Static | BindingFlags.NonPublic | BindingFlags.Public);
                if (field?.GetValue(null) is HashSet<string> set)
                {
                    foreach (var c in cmds)
                    {
                        if (set.Add(c.Trim()))
                            Logger.LogInfo($"Whitelisted visual dialog command: {c.Trim()}");
                    }
                    return;
                }
            }
        }
        catch (Exception ex)
        {
            Logger.LogWarning("WhitelistOptionalVisualCommands failed: " + ex.Message);
        }
    }

    private void LateUpdate()
    {
        if (!ok) return;
        ApplyCaps();
    }

    private void ApplyCaps()
    {
        AudioListener.volume = 0f;
        QualitySettings.vSyncCount = 0;
        Application.targetFrameRate = targetFps;
    }
}
