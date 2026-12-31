using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using LBoL.Base;
using LBoL.Core;
using LBoL.Core.Adventures;
using LBoL.Core.Battle;
using LBoL.Core.Battle.Interactions;
using LBoL.Core.Cards;
using LBoL.Core.Dialogs;
using LBoL.Core.SaveData;
using LBoL.Core.Stations;
using LBoL.Core.Units;
using LBoL.Presentation;
using LBoL.Presentation.UI.Panels;

using KgNativeBridge;
using UnityEngine;
using static BattleChecks;
namespace MoonTests
{
    internal sealed partial class HuntAdventure
    {
        GameRunController run;
        PlayerUnit p;
        bool moon;
        ulong seed;
        int act => run?.CurrentStage?.Level ?? 0;
        StreamWriter writer;
        int battles, elites, stationCount;
        bool seija, beat, exceptionOnDeath;
        void ValidateNative()
        {
            if (engineError == null) return;
            // Wait for the native terminal on a dying player's pending reactor.
            // Never advance a live player past an engine exception.
            if (p == null || p.Hp != 0 || !p.IsDead || !engineError.Contains("NullReferenceException") || !engineError.Contains("Reactor")) throw new Exception(engineError);
            exceptionOnDeath = true;
            Log("death_callback", engineError.Split('\n').Skip(1).FirstOrDefault(), engineError);
            engineError = null;
        }
        readonly HashSet<StationReward> claimedRewards = new HashSet<StationReward>();
        string Kit => moon ? "B" : "A";
        string Key(Card c) => c.Id + (c.IsUpgraded ? "+" : "");
        string Deck() => string.Join(" ", run.BaseDeck.Select(Key));
        string Ex() => string.Join(" ", p.Exhibits.Select(e => e.Id));
        void Log(string kind, string name = "", string detail = "", string more = "")
        {
            string Safe(string s) => (s ?? "").Replace("\t", " ").Replace("\r", " ").Replace("\n", " ");
            writer.WriteLine(string.Join("\t", seed, Kit, act, run?.CurrentStation?.Level ?? 0, kind, Safe(name), p?.Hp ?? 0, p?.MaxHp ?? 0, run?.Money ?? 0, p?.Power ?? 0, Safe(detail), Safe(more)));
            writer.Flush();
        }
        static IEnumerator Do(Action action) { action(); yield break; }
        static PropertyInfo host = typeof(GameMaster).GetProperty("CurrentGameRun", BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);
        internal static IEnumerator Serve(string output)
        {
            var id = Environment.GetEnvironmentVariable("KG_L7_PLAN");
            var dir = Path.Combine(output, "runs", id);
            var plans = File.ReadAllLines(Path.Combine(dir, "plan.txt"));
            if (plans.Length != 1 || !System.Text.RegularExpressions.Regex.IsMatch(plans[0], "^(0|[1-9][0-9]{0,9}) [AB]$")) throw new InvalidOperationException("unexpected plan");
            File.WriteAllLines(Path.Combine(dir, "requested.txt"), plans);
            foreach (var line in plans)
            {
                var fields = line.Split(' ');
                var sim = new HuntAdventure { runDir = dir, moon = fields[1] == "B", seed = ulong.Parse(fields[0]) };
                if (!sim.Coaching || sim.liveThrough != 999) throw new InvalidOperationException("live only");
                string path = Path.Combine(dir, sim.seed + "-" + sim.Kit + ".tsv");
                var st = new Stack<IEnumerator>();
                engineError = null; st.Push(sim.AdventureFlow()); string crash = null;
                using (sim.writer = new StreamWriter(path, false, new System.Text.UTF8Encoding(false)))
                {
                    sim.writer.WriteLine("seed\tkit\tact\tfloor\tkind\tname\thp\tmax\tmoney\tpower\tdetail\tmore");
                    int steps = 0;
                    while (st.Count > 0)
                    {
                        object item = null;
                        try
                        {
                            sim.ValidateNative();
                            if (!sim.awaiting && ++steps > 1000000) throw new Exception("station loop");
                            var it = st.Peek();
                            if (!it.MoveNext()) { (st.Pop() as IDisposable)?.Dispose(); continue; }
                            item = it.Current;
                            if (item is IEnumerator sub && !(item is CustomYieldInstruction)) { st.Push(sub); continue; }
                        }
                        catch (Exception ex) { crash = ex.ToString(); break; }
                        yield return item;
                    }
                    if (crash != null) { sim.Log("error", "technical", crash); File.AppendAllText(Path.Combine(dir, "excluded.txt"), line + " " + crash + "\n"); }
                    else
                    {
                        sim.ValidateNative();
                        if (sim.exceptionOnDeath && (sim.run.Status != GameRunStatus.Failure || sim.p.Hp != 0 || !sim.p.IsDead)) throw new InvalidOperationException("missing native defeat");
                        if ((sim.run.Status == GameRunStatus.TrueEnd) != sim.beat) throw new InvalidOperationException("Final opponent mismatch " + sim.run.Status);
                        sim.Log("end", sim.run.Status.ToString(), sim.Deck(), sim.Ex());
                    }
                    string row = string.Join("\t", sim.seed, sim.Kit, sim.act, sim.run?.CurrentStation?.Level ?? 0, crash != null ? "error" : sim.run.Status.ToString(), sim.elites, sim.battles, sim.seija, sim.beat, sim.p?.Hp ?? 0) + "\n";
                    if (crash != null) throw new Exception(crash);
                    File.AppendAllText(Path.Combine(dir, "progress.tsv"), row);
                }
                while (st.Count > 0) (st.Pop() as IDisposable)?.Dispose();
                TianziVisuals.Reset(); host.SetValue(GameMaster.Instance, null);
                engineError = null;
                yield return null;
            }
        }
        IEnumerator AdventureFlow()
        {
            var defaults = (StartGameData)typeof(MainMenuPanel).GetProperty("DefaultMode", BindingFlags.NonPublic | BindingFlags.Static).GetValue(null);
            var id = Environment.GetEnvironmentVariable("LBOL_BENCH_PLAYER_ID");
            var cfg = LBoL.ConfigData.PlayerUnitConfig.FromId(id);
            if (cfg == null) throw new InvalidOperationException("Missing " + id);
            p = Library.CreatePlayerUnit(id);
            p.SetUs(Library.CreateUs(moon ? cfg.UltimateSkillB : cfg.UltimateSkillA));
            var deck = moon ? cfg.DeckB : cfg.DeckA;
            if (deck == null || deck.Count == 0) throw new InvalidOperationException("empty starter " + id + " " + Kit);
            run = GameRunController.Create(new GameRunStartupParameters
            {
                Mode = GameMode.FreeMode,
                ShowRandomResult = true,
                Seed = seed,
                Difficulty = GameDifficulty.Lunatic,
                Puzzles = (PuzzleFlag)127,
                Player = p,
                PlayerType = moon ? PlayerType.TypeB : PlayerType.TypeA,
                InitExhibit = Library.CreateExhibit(moon ? cfg.ExhibitB : cfg.ExhibitA),
                Deck = deck.Select(k => Library.CreateCard(k.TrimEnd('+'), k.EndsWith("+"))),
                Stages = defaults.StagesCreateFunc(),
                DebutAdventureType = defaults.DebutAdventure,
                UserProfile = new ProfileSaveData(),
                UnlockLevel = 5,
                JadeBoxes = Array.Empty<JadeBox>()
            });
            if (run.Difficulty != GameDifficulty.Lunatic || (int)run.Puzzles != 127 || !run.Stages.Any(x => x.IsTrueEndFinalStage)) throw new Exception("mode");
            run.VisualTrigger = new SilentVisuals(); run.AchievementHandler = new DevelopmentCampaign.TestAchievements();
            host.SetValue(GameMaster.Instance, run);
            var v = run.InteractionViewer;
            v.Register<SelectCardInteraction>(Pick); v.Register<SelectHandInteraction>(Hand); v.Register<MiniSelectCardInteraction>(Mini);
            v.Register<SelectBaseManaInteraction>(ScriptInteraction); v.Register<RewardInteraction>(ScriptInteraction);
            v.Register<UpgradeCardInteraction>(ScriptInteraction); v.Register<RemoveCardInteraction>(ScriptInteraction); v.Register<TransformCardInteraction>(ScriptInteraction);
            run.EnterNextStage(); run.EnterMapNode(run.CurrentMap.StartNode, true);
            Log("start", "Lunatic-127", Deck(), Ex()); Log("opening", p.Us.Name, Plain(p.Us.Description), string.Join(" ", p.Exhibits.Select(e => e.Name + " " + Plain(e.Description)))); Log("player", p.Id, p.Us.Id, string.Join(" ", deck));
            Log("host-list", "adventures", string.Join(" ", LBoL.ConfigData.AdventureConfig.AllConfig().Where(x => string.IsNullOrEmpty(x.HostId)).Select(x => x.Id)), string.Join(" ", LBoL.ConfigData.EnemyUnitConfig.AllConfig().Where(x => x.Id.Contains("Kagerou") || x.Id.Contains("Rig") || x.Id.Contains("Wrig") || x.Id.Contains("Misti") || x.Id.Contains("Mystia")).Select(x => x.Id)));
            while (run.Status == GameRunStatus.Running)
            {
                if (++stationCount > 110) throw new InvalidOperationException("map loop");
                var station = run.CurrentStation;
                Log("node", station.Type.ToString(), Deck(), Ex());
                foreach (var d in station.PreDialogs) yield return ScriptDialog(d.DialogName, new DialogStorage(), RuntimeCommandHandler.Create(d.CommandHandler));
                if (station is BattleStation bs) yield return ScriptBattleStation(bs);
                else if (station is SelectStation select) yield return ScriptOpponent(select);
                else if (station is GapStation gap) yield return ScriptGap(gap);
                else if (station is ShopStation shop) { station.Finish(); yield return ScriptShop(shop); }
                else if (station is IAdventureStation adv) yield return ScriptEvent(station, adv.Adventure);
                else if (station is EntryStation entry) { if (entry.DebutAdventure != null) yield return ScriptEvent(station, entry.DebutAdventure); else station.Finish(); }
                else throw new InvalidOperationException("unsupported_station: " + station.GetType().FullName);
                if (run.Status != GameRunStatus.Running) break;
                if (station.Status != StationStatus.Finished) throw new InvalidOperationException("Station did not finish natively");
                if (station is BossStation boss) { boss.GenerateBossRewards(); yield return ScriptBossRewards(boss); }
                if (station is BattleStation rewards) rewards.GenerateRewards();
                yield return ScriptRewards(station);

                if (station.IsStageEnd) { Log("stage-clear", run.CurrentStage.Id, Deck(), Ex()); run.EnterNextStage(); run.EnterMapNode(run.CurrentMap.StartNode, true); }
                else
                {
                    var routes = run.CurrentMap.AllNodes.Where(n => run.MapMode == GameRunMapMode.TeleportBoss ? n.StationType == StationType.Boss : n.Status == MapNodeStatus.Active || (run.MapMode == GameRunMapMode.Crossing && n.Status == MapNodeStatus.CrossActive)).Select(n => Choice("route", n.StationType + " (" + n.X + "," + n.Y + ")", () => Do(() => run.EnterMapNode(n)), weight: Route(n))).ToList();
                    yield return ChooseScript("map", routes);
                }
                yield return null;
            }
        }
        IEnumerator ScriptBattleStation(BattleStation s)
        {
            var group = s.EnemyGroup; var storage = new DialogStorage(); var handler = RuntimeCommandHandler.Create(s);
            bool Show(string name) => !string.IsNullOrWhiteSpace(name) && (!name.StartsWith("Story") || run.Mode == GameMode.StoryMode);
            if (Show(group.PreBattleDialogName)) yield return ScriptDialog("Battle/" + group.PreBattleDialogName, storage, handler);
            yield return ScriptBattle(group);
            if (run.Player.IsDead || run.Status == GameRunStatus.Failure) yield break;
            if (Show(group.PostBattleDialogName)) yield return ScriptDialog("Battle/" + group.PostBattleDialogName, storage, handler);
            else if (s is BossStation && s.Stage.IsNormalFinalStage && run.Stages.Any(t => t.IsTrueEndFinalStage)) yield return ScriptDialog("Battle/IntoFinal", storage, handler);
            s.Finish();
        }
        IEnumerator ScriptOpponent(SelectStation s)
        {
            var storage = new DialogStorage(); for (int n = 0; n < s.Opponents.Length; n++) { storage.SetValue("$opponent" + (n + 1), s.Opponents[n].Name); storage.SetValue("$name" + (n + 1), s.Opponents[n].GetName().ToString(true)); }
            int random = run.RootRng.NextInt(1, s.Opponents.Length); storage.SetValue("$randomIndex", random); storage.SetValue("$randomName", s.Opponents[random - 1].GetName().ToString(true));
            yield return ScriptDialog("SelectOpponent", storage, null);
            if (!storage.TryGetValue<float>("$selection", out var result) || (int)result < 1 || (int)result > s.Opponents.Length) throw new InvalidOperationException("Invalid native boss selection");
            s.Finish(); s.Stage.SetBoss(s.Opponents[(int)result - 1].Config.Id);
        }
        IEnumerator ScriptEvent(Station s, Adventure a)
        {
            Log("event", a.Id, "host=" + LBoL.ConfigData.AdventureConfig.FromId(a.Id)?.HostId, string.Join(" ", run.AdventureHistory.Select(x => x.Name + "@" + LBoL.ConfigData.AdventureConfig.FromId(x.Name)?.HostId)));
            var storage = new DialogStorage(); a.SetStorage(storage); var handler = RuntimeCommandHandler.Create(a);
            // Extra handlers may contain UI code: only the audited native Adventure commands run here.
            // Unhandled commands fail explicitly in ScriptDialog instead of silently changing the event.
            yield return ScriptDialog("Adventure/" + a.DialogName, storage, handler);
            if (s.Type == StationType.Adventure && !(a is FakeAdventure)) { s.Stage.AdventureHistory.Add(a.GetType()); run.AdventureHistory.Add(a.GetType()); }
            s.Finish();
        }
    }
}
