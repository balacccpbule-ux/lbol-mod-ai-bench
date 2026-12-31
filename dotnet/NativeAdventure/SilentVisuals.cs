using System.Collections;
using LBoL.Base;
using LBoL.Core;
using LBoL.Core.Cards;

namespace KgNativeBridge
{
    public sealed class SilentVisuals : IGameRunVisualTrigger
    {
        public void OnGainMaxHp(int amount, bool visual) { }
        public void OnLoseMaxHp(int amount, bool visual) { }
        public void OnSetHpAndMaxHp(int hp, int maxHp, bool visual) { }
        public void OnEnemySetHpAndMaxHp(int index, int hp, int maxHp, bool visual) { }
        public void OnDamage(DamageInfo damage, bool visual) { }
        public void OnHeal(int amount, bool visual, string audio) { }
        public void OnGainMoney(int amount, bool visual, VisualSourceData source) { }
        public void OnConsumeMoney(int amount) { }
        public void OnLoseMoney(int amount) { }
        public void OnGainPower(int amount, bool visual) { }
        public void OnConsumePower(int amount, bool visual) { }
        public void OnLosePower(int amount, bool visual) { }
        public void OnAddDeckCards(Card[] cards, bool visual, VisualSourceData source) { }
        public void OnRemoveDeckCards(Card[] cards, bool visual) { }
        public void OnUpgradeDeckCards(Card[] cards, bool visual) { }
        public IEnumerator OnGainExhibit(Exhibit exhibit, bool visual, VisualSourceData source) { yield break; }
        public void OnLoseExhibit(Exhibit exhibit, bool visual) { }
        public void OnSetBaseMana(ManaGroup mana, bool visual) { }
        public void OnGainBaseMana(ManaGroup mana, bool visual) { }
        public void OnLoseBaseMana(ManaGroup mana, bool visual) { }
        public void CustomVisual(string name, bool visual) { }
    }
}
