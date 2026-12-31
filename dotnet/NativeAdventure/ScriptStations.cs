using System;
using System.Collections;
using System.Collections.Generic;
using System.Linq;
using LBoL.Base;
using LBoL.Core;
using LBoL.Core.Randoms;
using LBoL.Core.Battle;
using LBoL.Core.Battle.Interactions;
using LBoL.Core.Cards;
using LBoL.Core.Dialogs;
using LBoL.Core.GapOptions;
using LBoL.Core.Stations;
using LBoL.EntityLib.Exhibits.Common;

using KgNativeBridge;
namespace MoonTests
{
    internal sealed partial class HuntAdventure
    {
        IEnumerator ScriptRewards(Station s)
        {
            // Native station rewards remain in the station after collection; UI ordinarily tracks claims.
            // Track their identity here, so a repeated showRewards command cannot grant them twice.
            foreach (var reward in s.Rewards.ToArray())
            {
                if (claimedRewards.Contains(reward)) continue;
                var choices = new List<ScriptChoice>();
                if (reward.Type == StationRewardType.Card)
                {
                    choices.AddRange(reward.Cards.Select(c => Choice("reward_card", c.Name, () => Do(() => s.AcquireCardReward(reward, c)), c.Description, c)));
                    choices.Add(Choice("skip_reward", "放弃奖励", () => Do(() => run.AbandonReward(reward))));
                }
                else if (reward.Type == StationRewardType.RemoveCard)
                {
                    choices.AddRange(run.BaseDeckInBossRemoveReward.Select(c => Choice("reward_remove", c.Name, () => Do(() => run.RemoveDeckCard(c)), c.Description, c)));
                    choices.Add(Choice("skip_reward", "不移除", () => Do(() => { })));
                }
                else choices.Add(Choice("reward", reward.ToString(), () => s.AcquireRewardRunner(reward), reward.Exhibit?.Description));
                yield return ChooseScript("reward", choices); claimedRewards.Add(reward);
            }
        }
        IEnumerator ScriptBossRewards(BossStation s)
        {
            if (s.BossRewards == null || s.BossRewards.Length == 0) yield break;
            var choices = s.BossRewards.Select(e => Choice("boss_exhibit", e.Name, () => run.GainExhibitRunner(e), e.Id + " " + e.Description)).ToList();
            yield return ChooseScript("boss_reward", choices);
        }
        IEnumerator ScriptShop(ShopStation s)
        {
            bool leave = false; int count = 0;
            while (!leave)
            {
                if (++count > 100) throw new InvalidOperationException("max_actions: shop action cap");
                var choices = new List<ScriptChoice>();
                foreach (var item in s.ShopCards.Where(i => !i.IsSoldOut && i.Price <= run.Money)) choices.Add(Choice("buy_card", item.Content.Name, () => Do(() => s.BuyCard(item)), item.Content.Description, item.Content, item.Price));
                foreach (var item in s.ShopExhibits.Where(i => !i.IsSoldOut && i.Price <= run.Money)) choices.Add(Choice("buy_exhibit", item.Content.Name, () => s.BuyExhibitRunner(item), item.Content.Id + " " + item.Content.Description, price: item.Price));
                if (s.CanUseCardService)
                {
                    if (run.Money >= s.UpgradeDeckCardPrice) foreach (var c in run.BaseDeck.Where(c => c.CanUpgrade)) choices.Add(Choice("upgrade", c.Name, () => Do(() => s.UpgradeDeckCard(c)), c.Description, c, s.UpgradeDeckCardPrice));
                    if (run.Money >= s.RemoveDeckCardPrice) foreach (var c in run.BaseDeckWithoutUnremovable) choices.Add(Choice("remove", c.Name, () => Do(() => s.RemoveDeckCard(c)), c.Description, c, s.RemoveDeckCardPrice));
                }
                // The normal shop cannot stand in for Chimata's graphical casino.
                if (Environment.GetEnvironmentVariable("LBOL_BENCH_PROFILE") == "Chimata") choices.Clear();
                choices.Add(Choice("leave_shop", "离开商店", () => Do(() => leave = true)));
                yield return ChooseScript("shop", choices);
            }
        }
        IEnumerator ScriptGap(GapStation s)
        {
            var used = new HashSet<Type>();
            bool tent = p.Exhibits.Any(e => e.Id == "Tent");
            while (true)
            {
                var choices = new List<ScriptChoice>(); var types = new Dictionary<string, Type>();
                foreach (var option in s.GapOptions)
                {
                    if (used.Contains(option.GetType())) continue;
                    int before = choices.Count;

                    if (option is DrinkTea tea) choices.Add(Choice("rest", option.Name, () => Tea(s, tea), option.Description));
                    else if (option is UpgradeCard up)
                    {
                        foreach (var c in run.BaseDeck.Where(c => c.CanUpgrade && (c.IsBasic || up.Price <= run.Money))) choices.Add(Choice("upgrade", c.Name, () => Do(() => { run.UpgradeDeckCard(c); if (!c.IsBasic && up.Price > 0) run.ConsumeMoney(up.Price); }), c.Description, c, c.IsBasic ? 0 : up.Price));
                    }
                    else if (option is FindExhibit) choices.Add(Choice("find_exhibit", option.Name, () => s.FindExhibitRunner(), option.Description));
                    else if (option is GetMoney money) choices.Add(Choice("money", option.Name, () => Do(() => run.GainMoney(money.Value)), option.Description));
                    else if (option is RemoveCard) { foreach (var c in run.BaseDeckWithoutUnremovable) choices.Add(Choice("remove", c.Name, () => Do(() => run.RemoveDeckCard(c)), c.Description, c)); }
                    else if (option is GetRareCard rare) choices.Add(Choice("rare_card", option.Name, () => ScriptGapRare(rare), option.Description));
                    else if (option is UpgradeBaota) choices.Add(Choice("upgrade_baota", option.Name, () => Do(() => run.Player.GetExhibit<Baota>().GapOption()), option.Description));
                    else if (option.GetType().FullName == "TianziMod.Exhibits.TianziCustomGapOption")
                    {
                        var item = p.Exhibits.Single(e => e.GetType().Name == "TianziGoldenCudgel");
                        choices.Add(Choice("recharge", item.Name, () => Do(() =>
                        {
                            var value = (int)HarmonyLib.AccessTools.Property(item.GetType(), "Value2").GetValue(item);
                            HarmonyLib.AccessTools.Property(item.GetType(), "Counter").SetValue(item, value);
                            HarmonyLib.AccessTools.Method(item.GetType(), "NotifyActivating", Type.EmptyTypes).Invoke(item, null);
                            Log("recharge", item.Id, value.ToString());
                        })));
                    }
                    else if (option.GetType().FullName == "TianziMod.Exhibits.TianziCustomGapOption")
                    {
                        var item = p.Exhibits.Single(e => e.GetType().Name == "TianziGoldenCudgel");
                        choices.Add(Choice("recharge", "如意金箍棒", () => Do(() =>
                        {
                            var value = (int)HarmonyLib.AccessTools.Property(item.GetType(), "Value2").GetValue(item);
                            HarmonyLib.AccessTools.Property(item.GetType(), "Counter").SetValue(item, value);
                            HarmonyLib.AccessTools.Method(item.GetType(), "NotifyActivating", Type.EmptyTypes).Invoke(item, null);
                            Log("recharge", item.Id, value.ToString());
                        })));
                    }
                    else throw new InvalidOperationException("unsupported_gap_option: " + option.GetType().FullName);
                    foreach (var o in choices.Skip(before)) types[o.kind] = option.GetType();
                }
                if (tent) choices.Add(Choice("leave_gap", "离开", () => Do(() => { })));
                yield return ChooseScript("gap", choices);
                if (!tent || gapAction == "leave_gap") break;
                if (!used.Add(types[gapAction])) throw new InvalidOperationException("duplicate tent option");
                Log("tent", gapAction, Deck(), Ex());
            }
            foreach (var d in s.PostDialogs) yield return ScriptDialog(d.DialogName, new DialogStorage(), RuntimeCommandHandler.Create(d.CommandHandler));
            s.Finish();
        }
        string gapAction;
        IEnumerator Tea(GapStation s, DrinkTea tea)
        {
            SevenProbe.tea = 0;
            s.DrinkTea(tea);
            if (Environment.GetEnvironmentVariable("LBOL_BENCH_PROFILE") != "Youmu" || tea.AdditionalCardReward <= 0) yield break;
            if (SevenProbe.tea != 1) throw new InvalidOperationException("tea hook count " + SevenProbe.tea);
            // Installed Youmu 1.0.0 uses these four stage tables after the native tea reward.
            var stage = run.CurrentStage;
            object Table(string name) => HarmonyLib.AccessTools.Property(typeof(Stage), name).GetValue(stage);
            var cards = (Card[])HarmonyLib.AccessTools.Method(typeof(GameRunController), "GetRewardCards").Invoke(run, new object[] { Table("EnemyCardOnlyPlayerWeight"), Table("EnemyCardWithFriendWeight"), Table("EnemyCardNeutralWeight"), Table("DrinkTeaAdditionalCardWeight"), 5, false });
            run.UpgradeNewDeckCardOnFlags(cards);
            if (cards.Length != 5) throw new InvalidOperationException("tea menu");
            var menu = cards.Select(c => Choice("reward_card", c.Name, () => Do(() => run.AddDeckCard(c, true, new VisualSourceData { SourceType = (VisualSourceType)8 })), c.Description, c)).ToList();
            menu.Add(Choice("skip_reward", "跳过", () => Do(() => { })));
            int n = run.BaseDeck.Count(); yield return ChooseScript("gap_rare", menu);
            if (run.BaseDeck.Count() != n + (lastSelection == "skip_reward" ? 0 : 1)) throw new InvalidOperationException("tea result");
            Log("tea", lastSelection, string.Join(" ", cards.Select(Key)), Deck());
        }
        IEnumerator ScriptGapRare(GetRareCard option)
        {
            var cards = run.RollCards(run.AdventureRng, new CardWeightTable(RarityWeightTable.OnlyRare, OwnerWeightTable.Valid, CardTypeWeightTable.CanBeLoot), option.Value, applyFactors: true); run.UpgradeNewDeckCardOnFlags(cards);
            var choices = cards.Select(c => Choice("reward_card", c.Name, () => Do(() => run.AddDeckCard(c)), c.Description, c)).ToList();
            choices.Add(Choice("skip_reward", "放弃", () => Do(() => { }))); yield return ChooseScript("gap_rare", choices);
        }
        IEnumerator ScriptInteraction(Interaction i)
        {
            if (i is SelectBaseManaInteraction mana)
            {
                var choices = NativePayment.Enumerate(mana.PendingMana, ManaGroup.Empty, true, 1024).Where(m => m.Amount >= mana.Min && m.Amount <= mana.Max).Select(m => Choice("base_mana", m.ToString(), () => Do(() => mana.SelectedMana = m), mana.Description)).ToList();
                if (i.CanCancel) choices.Add(Choice("cancel", "取消", () => Do(i.Cancel)));
                yield return ChooseScript("select_base_mana", choices); yield break;
            }
            if (i is RewardInteraction rewards) { foreach (var exhibit in rewards.PendingExhibits) yield return run.GainExhibitRunner(exhibit); yield break; }
            IReadOnlyList<Card> cards = null; Action<Card> select = null;
            if (i is UpgradeCardInteraction up) { cards = up.PendingCards; select = c => up.SelectedCard = c; }
            else if (i is RemoveCardInteraction rm) { cards = rm.PendingCards; select = c => rm.SelectedCard = c; }
            else if (i is TransformCardInteraction tr) { cards = tr.PendingCards; select = c => tr.SelectedCard = c; }
            if (cards == null) throw new InvalidOperationException("unknown_interaction: " + i.GetType().FullName);
            var options = cards.Select(c => Choice(i.GetType().Name, c.Name, () => Do(() => select(c)), c.Description, c)).ToList();
            if (i.CanCancel) options.Add(Choice("cancel", "取消", () => Do(i.Cancel)));
            yield return ChooseScript("interaction", options);
        }
    }
}
