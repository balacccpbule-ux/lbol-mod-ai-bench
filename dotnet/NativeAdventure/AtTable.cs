using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using LBoL.Base;
using LBoL.Core;
using LBoL.Core.Battle;
using LBoL.Core.Cards;
using LBoL.Core.Intentions;
using LBoL.Core.Stations;
using LBoL.Core.StatusEffects;
using LBoL.Core.Units;

using KgNativeBridge;

namespace MoonTests
{
    internal sealed partial class HuntAdventure
    {
        // Test harness only. The board exposes just the current choice, never future RNG or deck order.
        readonly string mode = Environment.GetEnvironmentVariable("KG_TABLE_MODE") ?? "";
        readonly int liveThrough = int.TryParse(Environment.GetEnvironmentVariable("KG_TABLE_FIGHTS"), out var limit) ? limit : 0;
        bool Table => mode == "reserve" || mode == "table" || mode == "coach" || mode == "combat";
        bool SmartDraft => mode == "reserve" || mode == "table" || mode == "coach";
        int step;
        string runDir;
        int selection;
        bool awaiting;
        bool Coaching => mode == "coach" && battles <= liveThrough;
        readonly int answerTimeout = int.TryParse(Environment.GetEnvironmentVariable("KG_COACH_WAIT_SECONDS"), out var seconds)
          && seconds >= 130 && seconds <= 3600 ? seconds : 130;
        static string SafeText(string s) => (s ?? "").Replace("\t", " ").Replace("\r", " ").Replace("\n", " ");
        static string N(double s) => s.ToString("0.##", CultureInfo.InvariantCulture);
        // UiUtils emits TMP sprites for both regular and base mana, including hybrids.
        static string Plain(string s)
        {
            var visible = System.Text.RegularExpressions.Regex.Replace(SafeText(s),
              @"<sprite=""(?:Base)?ManaSprite""\s+name=""([^""]+)""\s*/?>", "[$1]");
            return System.Text.RegularExpressions.Regex.Replace(visible, "<[^>]+>", "");
        }
        string Show(Card c) => Key(c) + " " + c.Name + " [" + c.Cost + "]" + (mode == "coach" && battles <= liveThrough ? " " + Plain(c.Description) : "");
        IEnumerator Ask(string category, string board, string[] lines, int autoPick, bool consult = true)
        {
            selection = autoPick;
            if (!Coaching || !consult) throw new InvalidOperationException("not consulted");
            if (lines.Length == 0 || autoPick < 0 || autoPick >= lines.Length) throw new InvalidDataException("empty table " + category);
            int id = ++step;
            bool rules = Environment.GetEnvironmentVariable("LBOL_BENCH_CONTROLLER") == "Rules";
            bool manual = !rules && Coaching && consult && lines.Length > 1;
            var ticket = seed + "-" + Kit + "-" + id;
            string dir = Path.Combine(runDir, "desk");
            string line = string.Join("\t", ticket, category, act, run.CurrentStation?.Level ?? 0, board);
            if (manual)
            {
                Directory.CreateDirectory(dir);
                string prompt = Path.Combine(dir, ticket + ".ask");
                string response = Path.Combine(dir, ticket + ".answer");
                File.WriteAllLines(prompt + ".tmp", new[] { line }.Concat(lines.Select((x, i) => i + "\t" + SafeText(x))));
                File.Move(prompt + ".tmp", prompt);
                var sw = System.Diagnostics.Stopwatch.StartNew();
                awaiting = true;
                try
                {
                    while (!File.Exists(response))
                    {
                        if (sw.Elapsed.TotalSeconds > answerTimeout) throw new TimeoutException("missing table choice " + ticket);
                        yield return null;
                    }
                }
                finally { awaiting = false; }
                var r = File.ReadAllText(response).Trim().Split('\t');
                if (r.Length != 3 || r[0] != ticket || !int.TryParse(r[1], out selection) || selection < 0 || selection >= lines.Length || string.IsNullOrWhiteSpace(r[2]))
                    throw new InvalidDataException("invalid response " + ticket);
                Log("coach", ticket, selection + " " + lines[selection], r[2]);
            }
            Log("table", ticket, category + " " + (manual ? "manual" : lines.Length == 1 ? "auto" : "rules") + " " + selection + "/" + autoPick + " " + SafeText(lines[selection]), board);
            // Preserve every possible payment and target without polluting the frozen model's training labels.
            using var file = File.AppendText(Path.Combine(runDir, "menus.tsv"));
            file.WriteLine(line + "\t" + selection + "\t" + autoPick + "\t" + string.Join("\t", lines.Select(SafeText)));
        }
        static string Status(Unit u) => string.Join(",", u.StatusEffects.Select(x => x.Id + (x.HasLevel ? "=" + x.Level : "") + (x.HasDuration ? "持续" + x.Duration : "") + (x.HasCount ? "计数" + x.Count : "")));
        struct Impact { internal EnemyUnit source; internal int value; internal bool precise; }
        List<Impact> IncomingHits()
        {
            var impacts = new List<Impact>();
            foreach (var enemy in b.AllAliveEnemies) foreach (var it in enemy.Intentions)
                {
                    int n, damage; bool precise;
                    if (it is AttackIntention atk)
                    {
                        n = Math.Max(1, atk.Times ?? 1); damage = atk.TotalDamage / n; precise = atk.IsAccuracy;
                    }
                    else if (it is SpellCardIntention sp && sp.Damage.HasValue)
                    {
                        n = Math.Max(1, sp.Times ?? 1); precise = sp.IsAccuracy;
                        if (!int.TryParse(sp.DamageText?.Split('x')[0], out damage)) throw new InvalidDataException("Unknown visible spell damage " + sp.DamageText);
                    }
                    else continue;
                    for (int j = 0; j < n; j++) impacts.Add(new Impact { source = enemy, value = Math.Max(0, damage), precise = precise });
                }
            return impacts;
        }
        int Pressure(List<Impact> hits, int gain = 0, int avoid = 0, int moreGuards = 0, EnemyUnit removed = null)
        {
            int layers = (p.GetStatusEffect<Graze>()?.Level ?? 0) + avoid;
            int armor = p.Block + p.Shield + gain, leak = 0;
            var guards = new Queue<int>();
            foreach (var h in hits)
            {
                if (h.source == removed) continue;
                if (h.precise && layers > 0) layers--;
                if (h.value <= 0) continue;
                if (!h.precise && layers > 0) { layers--; continue; }
                int used = Math.Min(armor, h.value); armor -= used;
                int rest = h.value - used;
                if (rest > 0 && guards.Count > 0) rest = Math.Max(0, rest - guards.Dequeue());
                leak += rest;
            }
            return leak;
        }
        string Board(List<Impact> hits, EnemyUnit[] foes)
        {
            string units = string.Join(" / ", foes.Select((e, i) => i + "." + e.Id + " " + e.Hp + "+" + (e.Block + e.Shield) + " " + Status(e) + " " + string.Join(",", e.Intentions.Select(a => a.Type.ToString())) + " 来袭=" + string.Join("+", hits.Where(h => h.source == e).Select(h => h.value + (h.precise ? "准" : "")))));
            return "T" + p.TurnCounter + " HP=" + p.Hp + "/" + p.MaxHp + " 防=" + p.Block + "+" + p.Shield + " P=" + p.Power + " 费=" + b.BattleMana + " 状态=" + Status(p) + " 敌=" + units + " 预计漏伤=" + Pressure(hits) + " 手牌=" + string.Join(",", b.HandZone.Select(Key));
        }
        sealed class Playable
        {
            internal Card card; internal EnemyUnit foe; internal TargetType type;
            internal ManaGroup cost, pay; internal int slot, hit, block, saved; internal double merit;
            internal bool spell;
            internal string key;
            internal string Describe() => key + " 单段≈" + hit + " 防≈" + block + " 缓解≈" + saved + " 评分=" + N(merit);
        }
        string CoachLabel(Playable x)
        {
            // Keep the policy's estimate out of the decision input when it only priced
            // one strike, skipped RandomEnemy or cannot see a debuff applied mid-play.
            if (x.slot == -2) return x.key;
            if (x.card?.Id == "DoremyDuplicate")
                return x.key + " 可复制=" + string.Join(",", b.HandZone.Where(c => c != x.card && c.CanBeDuplicated).Select(Key));
            if (x.type == TargetType.RandomEnemy) return x.key + " 随机目标，按牌面逐段结算";
            return x.key + (x.hit > 0 ? " 单段≈" + x.hit : "") + (x.block > 0 ? " 防≈" + x.block : "") + (x.saved > 0 ? " 缓解≈" + x.saved : "");
        }
        bool MayOffer(Card c)
        {
            // Negative denotes card category, not legality. Keep the old opt-out in scripted runs.
            if ((!Coaching && c.Negative) || c.IsForbidden || !c.CanUse || b.DoesHandCardPreventUse(c, out _) || b.DoesPlayerStatusEffectForbidUse(c, out _)) return false;
            return (c.Config.MoneyCost ?? 0) <= run.Money && !(c.CardType == CardType.Friend && c.Summoned && c.Loyalty < c.MinLoyaltyToUseSkill);
        }
        UnitSelector Aim(Playable x) => x.type switch
        {
            TargetType.SingleEnemy => new UnitSelector(x.foe),
            TargetType.AllEnemies => UnitSelector.AllEnemies,
            TargetType.RandomEnemy => UnitSelector.RandomEnemy,
            TargetType.Self => UnitSelector.Self,
            TargetType.All => UnitSelector.All,
            _ => UnitSelector.Nobody
        };
        void Price(Playable x, EnemyUnit[] foes, List<Impact> hits, int danger, bool hard)
        {
            var c = x.card;
            if (c == null) { x.merit = hard ? 12 : 0; return; }
            if (c.CardType == CardType.Attack && x.foe != null && c.Config.Damage.HasValue)
                x.hit = Math.Max(0, b.CalculateDamage(c, p, x.foe, c.Damage));
            if (c.Config.Block.HasValue) x.block = Math.Max(0, c.Block.Block);
            x.saved = danger - Pressure(hits, x.block);
            x.merit = x.hit + x.saved + (c.CardType == CardType.Ability ? 5 : 0);
        }
        IEnumerator TableDecision()
        {
            var foes = b.AllAliveEnemies.Where(y => !y.IsInvalidTarget).ToArray();
            var hits = IncomingHits(); int danger = Pressure(hits);
            bool hard = b.EnemyGroup.EnemyType == EnemyType.Boss || run.CurrentStation.Type == StationType.EliteEnemy;
            var acts = new List<Playable> { new Playable { key = "结束回合", slot = -2 } };
            IEnumerable<EnemyUnit> Targets(TargetType type) => type == TargetType.SingleEnemy ? foes : new EnemyUnit[] { null };
            string Mark(EnemyUnit e) => e == null ? "" : " →" + Array.IndexOf(foes, e) + "." + e.Id;
            if (b.CanUseUs()) foreach (var e in Targets(p.Us.TargetType))
                {
                    var spell = new Playable { spell = true, key = "符卡" + Mark(e), type = p.Us.TargetType, foe = e, slot = -1 };
                    Price(spell, foes, hits, danger, hard); acts.Add(spell);
                }
            var hand = b.HandZone.ToArray();
            for (int i = 0; i < hand.Length; i++)
            {
                var c = hand[i];
                if (!MayOffer(c)) continue;
                var cost = c.IsXCost ? c.XCostRequiredMana : c.Cost;
                var payments = NativePayment.Enumerate(b.BattleMana, cost, c.IsXCost, 65536);

                var type = c.Config.TargetType ?? TargetType.Nobody;
                foreach (var e in Targets(type)) foreach (var payment in payments)
                    {
                        var x = new Playable { card = c, slot = i, foe = e, type = type, cost = cost, pay = payment, key = i + "." + Key(c) + " " + c.Name + " " + payment + Mark(e) };
                        Price(x, foes, hits, danger, hard); acts.Add(x);
                    }
            }
            var best = Enumerable.Range(0, acts.Count).OrderByDescending(i => acts[i].merit).First();
            string board = Board(hits, foes) + " | " + string.Join(" / ", hand.Select((c, i) => i + "." + Show(c)));
            yield return Ask("打牌", board, acts.Select(CoachLabel).ToArray(), best);
            var move = acts[selection];
            if (move.spell) { trace.Add("US"); b.RequestUseUs(Aim(move)); }
            else if (move.card != null) { trace.Add(Key(move.card)); b.RequestUseCard(move.card, Aim(move), move.pay, false); }
            else { trace.Add("/"); b.RequestEndPlayerTurn(); }
        }
    }
}
