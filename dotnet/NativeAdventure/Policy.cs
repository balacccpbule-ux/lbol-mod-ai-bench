using System;
using System.Collections;
using System.Collections.Generic;
using System.Linq;
using LBoL.Base;
using LBoL.Core;
using LBoL.Core.Battle;
using LBoL.Core.Battle.Interactions;
using LBoL.Core.Cards;
using LBoL.Core.Intentions;
using LBoL.Core.Stations;
using LBoL.Core.Units;

using KgNativeBridge;
using UnityEngine;
namespace MoonTests
{
    internal sealed partial class HuntAdventure
    {
        sealed class ScriptChoice
        {
            internal string kind, label, detail; internal Card card; internal int price; internal double weight; internal Func<IEnumerator> call;
            internal string ID => card == null ? label : card.Id + (card.IsUpgraded ? "+" : "");
        }
        ScriptChoice Choice(string kind, string label, Func<IEnumerator> execute, string detail = null, Card card = null, int? price = null, double weight = 0) => new ScriptChoice { kind = kind, label = label, call = execute, detail = detail, card = card, price = price ?? 0, weight = weight };
        readonly string policy = Environment.GetEnvironmentVariable("KG_L7_STRATEGY") ?? "Fixed";
        string strategy => (policy == "Careful") ? "Draft" : policy;
        double Route(MapNode n, int look = 4)
        {
            double ratio = (double)p.Hp / p.MaxHp;
            double val = n.StationType switch
            {
                StationType.Supply => 100,
                StationType.Trade => 100,
                StationType.Shop => run.Money >= 140 ? 16 : 4,
                StationType.EliteEnemy => ratio > .8 && p.Power >= 70 && n.X >= 8 ? 9 : ratio > .69 && p.Power >= 70 ? 2 : -15,
                StationType.Gap => ratio < .67 ? 24 : 9,
                StationType.Enemy => act == 1 ? 4 : 1,
                StationType.Adventure => 8,
                _ => 3
            };
            if (look > 0 && n.FollowerList.Count > 0 && n.X + 1 < n.Map.Levels) val += .76 * n.FollowerList.Max(y => Route(n.Map.Nodes[n.X + 1, y], look - 1));
            return val;
        }
        int Value(Card c)
        {
            if (c.Negative) return -100;
            int val = c.IsBasic ? 7 : c.CardType == CardType.Friend ? 16 : c.CardType == CardType.Ability ? 20 : c.CardType == CardType.Attack ? 14 : 12;
            if (c.Config.Owner == p.Id && !c.IsBasic) val += 4;
            if (c.Cost.Amount <= 1 && c.Config.Damage.GetValueOrDefault() >= 9) val += 3;
            if (c.IsUpgraded) val += 3;
            if (c.Config.Rarity == Rarity.Rare && val > 0) val += 3;
            if (c.Cost.Amount == 0) val += 2;
            return val;
        }
        double Rank(string screen, ScriptChoice o)
        {
            int count = run.BaseDeck.Count();
            double v = o.card == null ? 0 : Value(o.card);
            switch (o.kind)
            {
                case "route": return o.weight;
                case "dialog":
                    {
                        string t = o.label + " " + o.detail;
                        // In BackgroundDancers every offer, including exit, has a life cost.
                        // Re-selecting the first tie repeatedly spends life until defeat.
                        if ((policy == "Careful") && screen == "dialog:Adventure/BackgroundDancers" && o.label.Contains("离开")) return 1000;
                        // Keep the normal trade chain and the rest of stage 3. No other change for Long.
                        if (strategy != "Fixed" && screen.Contains("DoremyPortal") && o.label.Contains("利用通道")) return -1000;
                        if (o.label.Contains("无效")) return -1000;
                        if (o.label.Contains("同意交易") || o.label.Contains("赠予") || o.label.Contains("高科技眼镜") || o.label.Contains("境界感知仪")) return 500;
                        if (screen.Contains("RinnosukeTrade") && o.label.Contains("卖出")) return -10;
                        if (screen.Contains("Supply") && t.Contains("眼镜")) return 500;
                        if (screen.Contains("Debut"))
                        {
                            if (t.Contains("红色药丸")) return 80; if (t.Contains("修行") || t.Contains("回想") || t.Contains("赞助")) return 40;
                            if (t.Contains("调换")) return -40;
                        }
                        if (screen.Contains("YachieOppression") && o.label.Contains("退治") && p.Power < 70) return -80;
                        if (o.label.Contains("同意交易")) return 600;
                        if (o.label.Contains("失去") || o.label.Contains("接受伤害")) return -20;
                        if (t.Contains("无事发生") || t.Contains("离开")) return 3;
                        if (t.Contains("不幸") || t.Contains("失去生命")) return -6;
                        return 5;
                    }
                case "boss_exhibit": return o.detail != null && o.detail.StartsWith("Kg") ? 32 : o.label.Contains("炉") ? 23 : 15;
                case "skip_reward":
                    if (strategy == "Draft") return count >= 21 ? 29 : count >= 17 ? 24 : 19;
                    return count >= 21 ? 24 : count >= 17 ? 20 : 16;
                case "reward_card":
                case "buy_card":
                    if (o.card.CardType == CardType.Ability && run.BaseDeck.Any(x => x.Id == o.card.Id)) v -= 8;
                    if (o.card.CardType == CardType.Ability && run.BaseDeck.Count(x => x.CardType == CardType.Ability) >= 4) v -= 9;
                    if (o.card.CardType == CardType.Attack && run.BaseDeck.Count(x => x.CardType == CardType.Attack) * 3 < count) v += 5;
                    if (strategy == "Draft")
                    {
                        if (o.kind == "buy_card" && count >= 18) v -= 7;
                        if (o.card.CardType != CardType.Ability && run.BaseDeck.Any(x => x.Id == o.card.Id)) v -= 6;
                    }
                    return v - (o.kind == "buy_card" ? o.price * .025 + 5 : 0);
                case "leave_shop": return 10;
                case "buy_exhibit": return 19 - o.price * .022;
                case "upgrade": case "UpgradeCardInteraction": return v * .65 + 5 - o.price * .02 + (o.ID == "KgI03" || o.ID == "KgU28" || o.ID == "KgU27" || o.ID == "KgI06" ? 8 : 0);
                case "remove": case "reward_remove": case "RemoveCardInteraction": case "TransformCardInteraction": return 21 - v;
                case "find_exhibit": return 17;
                case "recharge": return 10;
                case "leave_gap": return .1;
                case "rest": return p.Hp < p.MaxHp * .77 ? 55 : 5;
                case "rare_card": return 17;
                case "money": return 12;
                case "cancel": return -1;
                default: return 1;
            }
        }
        string lastSelection;
        IEnumerator ChooseScript(string screen, List<ScriptChoice> choices)
        {
            if (choices.Count == 0) throw new Exception("empty choices: " + screen);
            var prior = choices.OrderByDescending(x => Rank(screen, x)).First();
            yield return ConsultScript(screen, choices, prior);
            var o = choices[selection];
            Log("choose", screen, o.kind + ":" + o.ID, string.Join(" | ", choices.Select(x => x.kind + ":" + x.ID)));
            if (screen == "gap") gapAction = o.kind; lastSelection = o.kind; yield return o.call();
        }
        IEnumerator Pick(SelectCardInteraction i) => SelectAtTable(i);
        IEnumerator Hand(SelectHandInteraction i) => SelectAtTable(i, i.PendingCards, i.Min, i.Max, cards => i.SelectedCards = cards);
        IEnumerator Mini(MiniSelectCardInteraction i)
        {
            var cards = i.PendingCards.ToArray();
            if (cards.Length == 0) throw new InvalidOperationException("empty mini");
            yield return Ask("小选项", i.Source?.Id + " " + Plain(i.Description), cards.Select(Show).ToArray(), 0);
            i.SelectedCard = cards[selection]; trace.Add(">" + Key(i.SelectedCard));
        }
        readonly List<string> trace = new List<string>();
        BattleController b;
        IEnumerator ScriptBattle(EnemyGroup group)
        {
            trace.Clear(); run.EnterBattle(group); b = run.Battle;
            bool ended = false; b.BattleEnded.AddHandler(e => ended = true, GameEventPriority.Lowest);
            bool elite = run.CurrentStation.Type == StationType.EliteEnemy;
            battles++; if (elite) elites++; bool final = run.CurrentStage.IsTrueEndFinalStage && group.EnemyType == EnemyType.Boss;
            if (final) { seija = true; Log("final", group.Id, string.Join(" ", group.Select(e => e.Id)), Ex()); }
            Log("fight", group.Id, group.EnemyType.ToString(), Deck());
            // Passive counters only. Do not change card ratings, RNG or damage events.
            int attacks = 0, grazed = 0, accurate = 0, stacks = 0, peak = 0, hits = 0;
            void ObserveHit(DamageEventArgs e)
            {
                if (e.IsCanceled || !(e.Source is EnemyUnit) || e.DamageInfo.DamageType != DamageType.Attack) return;
                attacks++;
                if (e.DamageInfo.IsGrazed) grazed++;
                if (e.DamageInfo.IsAccuracy) accurate++;
                if (e.DamageInfo.Damage > 0) hits++;
            }
            void ObserveGraze(StatusEffectApplyEventArgs e)
            {
                if (e.IsCanceled || !(e.Effect is LBoL.Core.StatusEffects.Graze)) return;
                if (e.AddResult == LBoL.Core.StatusEffects.StatusEffectAddResult.Added || e.AddResult == LBoL.Core.StatusEffects.StatusEffectAddResult.Stacked)
                    stacks += e.Level ?? 1;
                peak = Math.Max(peak, p.GetStatusEffect<LBoL.Core.StatusEffects.Graze>()?.Level ?? 0);
            }
            p.DamageReceived.AddHandler(ObserveHit, GameEventPriority.Lowest);
            p.StatusEffectAdded.AddHandler(ObserveGraze, GameEventPriority.Lowest);
            string Enemy() => string.Join(" ", group.Select(x => x.Id + "@" + x.Hp));
            var st = new Stack<IEnumerator>(); st.Push(b.Flow()); int ticks = 0, tr = 0;
            while (st.Count > 0)
            {
                ValidateNative();
                if ((!awaiting && ++ticks > 500000) || trace.Count > 1000) throw new Exception("input limit " + string.Join(" ", trace.TakeLast(20)));
                var it = st.Peek();
                if (!it.MoveNext()) { (st.Pop() as IDisposable)?.Dispose(); continue; }
                if (it.Current is WaitUntil && b.IsWaitingPlayerInput) { if (tr != p.TurnCounter) { tr = p.TurnCounter; Log("turn", tr.ToString(), Enemy(), string.Join(" ", b.HandZone.Select(Key))); } yield return TableDecision(); }
                else if (it.Current is IEnumerator nested) st.Push(nested);
                else if (awaiting) yield return null;
            }
            if (!ended || !b.BattleShouldEnd) throw new Exception("unterminated battle");
            p.DamageReceived.RemoveHandler(ObserveHit, GameEventPriority.Lowest);
            p.StatusEffectAdded.RemoveHandler(ObserveGraze, GameEventPriority.Lowest);
            Log("defense", group.Id, attacks + " " + grazed + " " + accurate + " " + hits, stacks + " " + peak);
            if (final && !p.IsDead) beat = true;
            Log(p.IsDead ? "lost" : "won", group.Id, tr.ToString(), string.Join(" ", trace));
            run.LeaveBattle(group);
            yield break;
        }
    }
}
