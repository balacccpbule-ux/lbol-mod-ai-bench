using System;
using System.Collections;
using System.Collections.Generic;
using System.Linq;

using LBoL.Core;
using LBoL.Core.Cards;
using LBoL.Core.Battle;
using LBoL.Core.Battle.Interactions;
using LBoL.Base;

namespace MoonTests
{
    internal sealed partial class HuntAdventure
    {
        IEnumerator ConsultScript(string screen, List<ScriptChoice> choices, ScriptChoice selected)
        {
            string summary = "HP=" + p.Hp + "/" + p.MaxHp + " 金=" + run.Money + " P=" + p.Power + " 牌组=" + Deck();
            if (screen == "map" && mode == "coach" && battles < liveThrough)
            {
                summary += " 可见路线(节点→下一层行号) " + string.Join(" ", run.CurrentMap.AllNodes.Where(n => n.X > (run.CurrentStation?.Level ?? 0) && n.X <= (run.CurrentStation?.Level ?? 0) + 5 && n.FollowerList.Count > 0).Select(n => n.X + "." + n.Y + n.StationType + "→" + string.Join(",", n.FollowerList)));
            }
            var labels = choices.Select(o => o.kind + ":" + o.ID + " " + o.price + " " + (o.card != null ? Show(o.card) : Plain(o.label) + " " + Plain(o.detail))).ToArray();
            yield return Ask(screen, summary, labels, choices.IndexOf(selected), battles < liveThrough || screen == "reward");
        }
        IEnumerator SelectAtTable(SelectCardInteraction i) =>
          SelectAtTable(i, i.PendingCards, i.Min, i.Max, cards => i.SelectedCards = cards);
        IEnumerator SelectAtTable(Interaction i, IEnumerable<Card> pending, int min, int max, Action<Card[]> commit)
        {
            var pool = pending.ToList();
            var hand = i is SelectHandInteraction;
            string source = i.Source?.Id ?? "";
            string hint = Plain(i.Description);
            bool useful = pool.Any(c => c.Zone == CardZone.Exile || c.Zone == CardZone.Discard);
            double Rate(Card card) => useful ? Value(card) : -Value(card);
            var take = new List<Card>();
            while (take.Count < max && pool.Count > 0)
            {
                bool optional = take.Count >= min;
                var dest = pool.OrderByDescending(Rate).First();
                int best = optional && (!useful || Rate(dest) <= 0) ? pool.Count : pool.IndexOf(dest);
                var opts = pool.Select(c => hand ? "手牌" + Array.IndexOf(run.Battle.HandZone.ToArray(), c) + " " + Show(c) : Show(c)).ToList();
                if (optional) opts.Add("不再选取");
                bool cancel = Coaching && i.CanCancel;
                if (cancel) opts.Add("取消出牌");
                yield return Ask(hand ? "选择手牌" : "选择", source + " " + hint + " 最少=" + min + " 最多=" + max + " 已选=" + string.Join(",", take.Select(Key)), opts.ToArray(), best);
                if (cancel && selection == opts.Count - 1) { i.Cancel(); yield break; }
                if (selection == pool.Count) break;
                take.Add(pool[selection]); pool.RemoveAt(selection);
            }
            if (take.Count < min || take.Count > max) throw new InvalidOperationException("selection bounds");
            commit(take.ToArray());
        }
    }
}
