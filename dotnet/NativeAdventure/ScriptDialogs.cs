using System;
using System.Collections;
using System.Collections.Generic;
using System.Linq;
using Cysharp.Threading.Tasks;
using LBoL.Core;
using LBoL.Core.Dialogs;

using KgNativeBridge;
namespace MoonTests
{
    internal sealed partial class HuntAdventure
    {
        // Only presentation-only commands audited from installed 1.8.0 VnPanel are no-ops.
        static readonly HashSet<string> VisualCommands = new HashSet<string>(("kgMystiaMusic enableSkipAll wait showInstantly noWait shakeText showUsInSupply sfx uiSound shake setAdventureImage setAdventureImageAlpha fadeAdventureImageAlpha setAdventureImageScale zoomAdventureImage crossfadeAdventureImage clearAdventureImage showPlayer showEnemy hide l r r2 highlight lPlayerName rPlayerName lEnemyName rEnemyName center large enemyTitle enemyTitleR playFinalStageEffect enemyAppear stopBgm bgm bgmStage bgmElite bgmBoss setVisible hideBackground nextComic log").Split(' '));
        IEnumerator ScriptDialog(string name, DialogStorage storage, RuntimeCommandHandler native)
        {
            DialogRunner runner = null; Exception loadError = null;
            yield return UniTask.ToCoroutine(async () => { try { runner = await DialogRunner.LoadAsync(name, storage, run.DialogLibrary); } catch (Exception e) { loadError = e; } });
            if (loadError != null) throw loadError;
            var context = new ScriptDialogContext(this, runner, storage); var handler = RuntimeCommandHandler.Create(context);
            runner.LineArgumentHandler = (arg, format) =>
            {
                if (arg == "@PlayerName" || arg == "@PlayerShortName") return run.Player.Name;
                if (arg.StartsWith("@Card-")) return Library.CreateCard(arg.Substring(6)).Name;
                if (arg.StartsWith("@Exhibit-")) return Library.CreateExhibit(arg.Substring(9)).Name;
                return arg;
            };
            int count = 0;
            foreach (var phase in runner.Phases())
            {
                if (++count > 10000) throw new InvalidOperationException("max_actions: dialog phase cap " + name);
                if (run.Player.IsDead) yield break;
                if (phase is DialogLinePhase line) { var text = line.GetLocalizedText(runner); if (context.varLine != null) { storage.SetValue(context.varLine, text); context.varLine = null; } else { } }
                else if (phase is DialogOptionsPhase options)
                {
                    int index = 0; var choices = new List<ScriptChoice>();
                    foreach (var option in options.Options)
                    {
                        var data = context.Data(++index); if (!option.Available || !data.IsActive) continue;
                        var detail = string.Join("\n", data.GetCards(run.ShowRandomResult).Select(c => c.Name + ": " + c.Description).Concat(data.GetExhibits(run.ShowRandomResult).Select(e => e.Name + ": " + e.Description)).Concat(new[] { data.Title, data.Content }.Where(t => t != null)));
                        choices.Add(Choice("dialog", option.GetLocalizedText(runner), () => Do(() => runner.SelectOption(option.Id)), detail));
                    }
                    yield return ChooseScript("dialog:" + name, choices); context.cache.Clear();
                }
                else if (phase is DialogCommandPhase command)
                {
                    IEnumerator result;
                    if (native != null && native.TryHandleCommand(command.Text, out result)) { if (result != null) yield return result; }
                    else if (handler.TryHandleCommand(command.Text, out result)) { if (result != null) yield return result; }
                    else
                    {
                        string key = command.Text.Split(new[] { ' ', '\t' }, StringSplitOptions.RemoveEmptyEntries)[0];
                        if (!(name == "Adventure/NazrinDetect" && (key == "showWheel" || key == "hideWheel" || key == "roll")) && !VisualCommands.Contains(key)) throw new InvalidOperationException("unsupported_dialog_command: " + name + " :: " + command.Text);
                    }
                }
                else throw new InvalidOperationException("unsupported_dialog_phase: " + phase.GetType().FullName);

            }
        }
        sealed class ScriptDialogContext
        {
            readonly HuntAdventure p; readonly DialogRunner runner; readonly DialogStorage storage;
            public string varLine; public readonly Dictionary<int, DialogOptionData> cache = new Dictionary<int, DialogOptionData>();
            public ScriptDialogContext(HuntAdventure p, DialogRunner runner, DialogStorage storage) { this.p = p; this.runner = runner; this.storage = storage; }
            public DialogOptionData Data(int index) { if (!cache.TryGetValue(index, out var d)) cache[index] = d = new DialogOptionData(); return d; }
            [RuntimeCommand("jump")] public void Jump(string node) => runner.Jump(node);
            [RuntimeCommand("saveAndJump")] public void SaveAndJump(string node) { runner.Jump(node); }
            [RuntimeCommand("varLine")] public void VarLine(string name) => varLine = "$" + name;
            [RuntimeCommand("optionActive")] public void OptionActive(int index, bool active) => Data(index).IsActive = active;
            [RuntimeCommand("optionTooltip")] public void OptionTooltip(int index, string title, string content) => Data(index).AddTooltip(title, content);
            [RuntimeCommand("optionCard")] public void OptionCard(int index, string id, bool? isUpgraded = null) { var c = Library.CreateCard(id); if (isUpgraded == null) p.run.UpgradeNewDeckCardOnFlags(c); else if (isUpgraded.Value) c.Upgrade(); Data(index).AddCard(c, false); }
            [RuntimeCommand("optionRandomCard")] public void OptionRandomCard(int index, string id, bool isUpgraded = false) { var c = Library.CreateCard(id, isUpgraded); p.run.UpgradeNewDeckCardOnFlags(c); Data(index).AddCard(c, true); }
            [RuntimeCommand("optionExhibit")] public void OptionExhibit(int index, string id, string message = null) { var e = Library.CreateExhibit(id); if (message != null) e.GetType().GetMethod(message)?.Invoke(e, null); Data(index).AddExhibit(e, false); }
            [RuntimeCommand("optionRandomExhibit")] public void OptionRandomExhibit(int index, string id) => Data(index).AddExhibit(Library.CreateExhibit(id), true);
            [RuntimeCommand("battle")] public IEnumerator Battle(string group, bool reopen = true) => p.ScriptBattle(Library.GenerateEnemyGroup(p.run, group));
            [RuntimeCommand("showRewards")] public IEnumerator ShowRewards() => p.ScriptRewards(p.run.CurrentStation);
            [RuntimeCommand("gainPower")] public void GainPower(int amount) => p.run.GainPower(amount);
        }
    }
}
