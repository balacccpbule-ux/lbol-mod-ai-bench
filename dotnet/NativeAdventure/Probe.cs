using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using BepInEx;
using HarmonyLib;
using LBoL.Base;
using LBoL.Core;
using LBoL.Core.SaveData;
using LBoL.Presentation;
using LBoL.Presentation.UI;
using LBoL.Presentation.UI.Panels;
using UnityEngine;
internal static class BattleChecks
{
    internal static string engineError;
    internal static void Assert(bool ok, string text) { if (!ok) throw new InvalidOperationException(text); }
}
internal static class DevelopmentCampaign
{
    internal sealed class TestAchievements : IGameRunAchievementHandler
    {
        public void IncreaseStats(ProfileStatsKey key) { }
        public void UnlockAchievement(AchievementKey key) { }
    }
}
[BepInPlugin("org.lbol.bench.nativeadventure", "LBoL Bench Native Adventure", "1.0.0")]
public sealed class SevenProbe : BaseUnityPlugin
{
    string root;
    public static int tea;
    static IEnumerator NoPanel() { yield break; }
    static bool StoryOnly(System.Reflection.MethodBase __originalMethod, ref IEnumerator __result)
    {
        var dir = Path.Combine(Environment.GetEnvironmentVariable("LBOL_BENCH_OUTPUT"), "runs", Environment.GetEnvironmentVariable("KG_L7_PLAN"));
        File.AppendAllText(Path.Combine(dir, "presentation.tsv"), __originalMethod.DeclaringType.FullName + "\n");
        __result = NoPanel(); return false;
    }
    static bool CaptureTea() { tea++; return false; }
    void Awake()
    {
        root = Environment.GetEnvironmentVariable("LBOL_BENCH_OUTPUT");
        if (string.IsNullOrWhiteSpace(root)) { enabled = false; return; }
        var plan = Environment.GetEnvironmentVariable("KG_L7_PLAN");
        var args = Environment.GetCommandLineArgs();
        if (Environment.GetEnvironmentVariable("LBOL_BENCH_ISOLATED") != "1" ||
           !args.Contains("-nosound") || !args.Contains("-batchmode") ||
           typeof(GameRunController).Assembly.GetType("LbolIsolationGuard.IsolationStamp") == null ||
           typeof(GameMaster).Assembly.GetType("LbolIsolationGuard.PresentationIsolationStamp") == null ||
           !System.Text.RegularExpressions.Regex.IsMatch(plan ?? "", @"\A[A-Za-z0-9_-]+\z") ||
           !Path.IsPathRooted(root) || !File.Exists(Path.Combine(root, "runs", plan, "plan.txt")))
        {
            Logger.LogError("NativeAdventure requires an isolated, muted bench worker with a valid plan.");
            enabled = false; Application.Quit(); return;
        }
        AudioListener.volume = 0; DontDestroyOnLoad(gameObject); StartCoroutine(StartSeries());
    }
    void Update() { if (root != null) AudioListener.volume = 0; }
    void LateUpdate() { if (root != null) AudioListener.volume = 0; }
    void Record(string m, string st, LogType t)
    {
        if (t == LogType.Exception || t == LogType.Error || t == LogType.Assert)
        {
            var msg = m + "\n" + st;
            File.AppendAllText(Path.Combine(root, "runs", Environment.GetEnvironmentVariable("KG_L7_PLAN"), "engine.txt"), msg + "\n");
            if (t == LogType.Exception || t == LogType.Assert) BattleChecks.engineError = msg;
        }
    }
    IEnumerator StartSeries()
    {
        bool ready = false;
        for (int i = 0; i < 480 && !ready; i++)
        {
            yield return new WaitForSecondsRealtime(.5f);
            try { ready = UiManager.GetPanel<MainMenuPanel>()?.IsVisible == true; } catch { }
        }
        var stack = new Stack<IEnumerator>(); string error = null;
        stack.Push(RunSeries(ready));
        Application.logMessageReceived += Record;
        while (stack.Count > 0)
        {
            object o;
            try
            {
                var it = stack.Peek(); if (!it.MoveNext()) { (stack.Pop() as IDisposable)?.Dispose(); continue; }
                o = it.Current; if (o is IEnumerator e && !(e is CustomYieldInstruction)) { stack.Push(e); continue; }
            }
            catch (Exception ex) { error = ex.ToString(); break; }
            yield return o;
        }
        Application.logMessageReceived -= Record;
        var result = Path.Combine(root, "runtime-result.txt");
        File.WriteAllText(result + ".tmp", error == null ? "PASS: native L7 external terminal and silence checks" : "FAIL: " + error);
        File.Move(result + ".tmp", result);
        GameMaster.QuitGame();
    }
    IEnumerator RunSeries(bool ready)
    {
        BattleChecks.Assert(ready && AudioListener.volume == 0 && Environment.GetCommandLineArgs().Contains("-nosound"), "startup");
        var tag = Environment.GetEnvironmentVariable("LBOL_BENCH_PROFILE");
        var folder = Path.Combine(root, "runs", Environment.GetEnvironmentVariable("KG_L7_PLAN"));
        // Enumerate after the main menu and mod registration, never from a hard-coded roster.
        var players = LBoL.ConfigData.PlayerUnitConfig.AllConfig().OrderBy(x => x.Id, StringComparer.Ordinal).ToArray();
        var roster = new List<string> { "playerId\tdeckA\tdeckB\tspellA\tspellB" };
        foreach (var x in players)
            roster.Add(string.Join("\t", x.Id, x.DeckA?.Count ?? 0, x.DeckB?.Count ?? 0, x.UltimateSkillA, x.UltimateSkillB));
        File.WriteAllLines(Path.Combine(folder, "players.tsv"), roster);
        if (Environment.GetEnvironmentVariable("LBOL_BENCH_CONTROLLER") == "List")
            yield break;

        var id = Environment.GetEnvironmentVariable("LBOL_BENCH_PLAYER_ID");
        BattleChecks.Assert(players.Count(x => x.Id == id) == 1, "Expected one loaded character " + id + ". See players.tsv.");
        if (tag == "Tianzi") TianziVisuals.Register();
        // Only these two independent dialogue panel coroutines render story lines.
        // The shop, map, card selections, adventure dialogs and final replacement still run.
        if (tag == "Seija")
        {
            var ui = new Harmony("afires.seven.storydisplay");
            foreach (string name in new[] { "ShopVnDialog", "SagumeVnDialog" })
            {
                var method = AccessTools.Method(AccessTools.TypeByName("KijinSeijaMod.Patches." + name), "Run");
                if (method == null || method.ReturnType != typeof(IEnumerator)) throw new InvalidOperationException("story method changed " + name);
                ui.Patch(method, prefix: new HarmonyMethod(typeof(SevenProbe), nameof(StoryOnly)));
            }
        }
        if (tag == "Youmu")
        {
            var t = AccessTools.TypeByName("KonpakuYoumu.Patches.TentPatch");
            var panel = AccessTools.Method(t, "InternalGetRareCard");
            BattleChecks.Assert(panel != null, "Youmu UI changed");
            new Harmony("afires.seven.tea").Patch(panel, prefix: new HarmonyMethod(typeof(SevenProbe), nameof(CaptureTea)));
        }
        yield return MoonTests.HuntAdventure.Serve(root);
        BattleChecks.Assert(AudioListener.volume == 0, "unmuted");
    }
}
