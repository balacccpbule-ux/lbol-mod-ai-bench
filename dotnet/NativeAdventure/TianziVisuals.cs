using System;
using System.Collections.Generic;
using System.Linq;
using HarmonyLib;
using LBoL.Core.Units;
using LBoL.Presentation.Units;
using UnityEngine;
internal static class TianziVisuals
{
    static readonly Dictionary<Unit, UnitView> map = new Dictionary<Unit, UnitView>();
    static GameObject origin;
    internal static void Register()
    {
        var h = new Harmony("afires.seven.inactive.views");
        h.Patch(AccessTools.Method(typeof(GameDirector), "GetUnit", new[] { typeof(Unit) }), prefix: new HarmonyMethod(typeof(TianziVisuals), nameof(Resolve)));
        h.Patch(AccessTools.Method(typeof(UnitView), "SetGunByAnimation", new[] { typeof(LBoL.Presentation.Bullet.Gun) }), prefix: new HarmonyMethod(typeof(TianziVisuals), nameof(NoSkeleton)));
        h.Patch(AccessTools.Method(typeof(LBoL.Presentation.Bullet.GunManager), "GunShoot", new[] { typeof(LBoL.Presentation.Bullet.Gun), typeof(bool) }), prefix: new HarmonyMethod(typeof(TianziVisuals), nameof(NoBullets)));
        var move = AccessTools.Method(AccessTools.TypeByName("TianziMod.Cards.UnitViewMoveAction"), "MoveRoutine");
        if (move == null || move.ReturnType != typeof(System.Collections.IEnumerator)) throw new InvalidOperationException("move signature changed");
        h.Patch(move, prefix: new HarmonyMethod(typeof(TianziVisuals), nameof(EndPosition)));
        var fx = AccessTools.Method(AccessTools.TypeByName("TianziMod.StatusEffects.TianziFlamesDanceSe"), "CreatePermanentGun");
        if (fx == null || fx.ReturnType.FullName != "LBoL.Presentation.Bullet.Gun") throw new InvalidOperationException("FX signature changed");
        h.Patch(fx, prefix: new HarmonyMethod(typeof(TianziVisuals), nameof(NoOrbitParticles)));
    }
    // Only the test process has no scene. Preserve nonvisual actions and all event callbacks.
    static System.Collections.IEnumerator SetPosition(UnitView view, Vector3 target)
    {
        if (view != null) view.transform.localPosition = target;
        yield break;
    }
    static bool EndPosition(UnitView ____view, Vector3 ____target, ref System.Collections.IEnumerator __result)
    {
        __result = SetPosition(____view, ____target); return false;
    }
    static bool NoSkeleton(UnitView __instance) => !map.ContainsValue(__instance);
    static bool NoBullets(LBoL.Presentation.Bullet.Gun __0, ref LBoL.Presentation.Bullet.Gun __result)
    {
        __result = __0; return false;
    }
    static bool NoOrbitParticles(ref LBoL.Presentation.Bullet.Gun __result)
    {
        if (!origin) { origin = new GameObject("Seven - offscreen positions"); origin.SetActive(false); }
        var go = new GameObject("Offscreen orbit"); go.transform.SetParent(origin.transform, false);
        __result = go.AddComponent<LBoL.Presentation.Bullet.Gun>(); return false;
    }
    static bool Resolve(Unit __0, ref UnitView __result)
    {
        if (__0 == null) return false;
        if (!origin) { origin = new GameObject("Seven - offscreen positions"); origin.SetActive(false); }
        if (!map.TryGetValue(__0, out var v))
        {
            var go = new GameObject("offscreen " + __0.Id);
            go.transform.SetParent(origin.transform, false);
            go.transform.localPosition = new Vector3(__0 is PlayerUnit ? -4 : 4, 0, 0);
            v = go.AddComponent<UnitView>(); v.Unit = __0;
            var pivot = new GameObject("offscreen rotation pivot").transform; pivot.SetParent(go.transform, false);
            AccessTools.Field(typeof(UnitView), "rendererParent").SetValue(v, pivot);
            map.Add(__0, v);
        }
        __result = v; return false;
    }
    internal static void Reset()
    {
        if (!origin) return;
        foreach (var v in map.Values) DG.Tweening.ShortcutExtensions.DOKill(v.transform, false);
        map.Clear(); UnityEngine.Object.Destroy(origin); origin = null;
    }
}
