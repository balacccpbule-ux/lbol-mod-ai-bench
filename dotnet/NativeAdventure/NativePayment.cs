using System;
using System.Collections.Generic;
using LBoL.Base;

namespace KgNativeBridge
{
    public static class NativePayment
    {
        static readonly ManaColor[] Colors =
        {
            ManaColor.White,
            ManaColor.Blue,
            ManaColor.Black,
            ManaColor.Red,
            ManaColor.Green,
            ManaColor.Colorless,
            ManaColor.Philosophy
        };

        public static List<ManaGroup> Enumerate(ManaGroup available, ManaGroup required, bool xCost, int limit)
        {
            if (available.Any != 0 || available.Hybrid != 0)
                throw new InvalidOperationException("unsupported payment pool");

            var result = new List<ManaGroup>();
            int min = required.Amount;
            int max = xCost ? available.Amount : min;
            if (min > available.Amount) return result;

            for (int total = min; total <= max; total++)
                Walk(0, total, ManaGroup.Empty, available, required, result, limit);
            return result;
        }

        static void Walk(int index, int remaining, ManaGroup pay, ManaGroup available, ManaGroup required, List<ManaGroup> result, int limit)
        {
            if (index == Colors.Length)
            {
                if (remaining == 0 && available.CanAffordExact(pay) && pay.CanAfford(required))
                {
                    if (result.Count >= limit)
                        throw new InvalidOperationException("enumeration_limit: payment set exceeds budget");
                    result.Add(pay);
                }
                return;
            }

            var color = Colors[index];
            int cap = Math.Min(remaining, available[color]);
            for (int n = 0; n <= cap; n++)
            {
                var next = pay;
                next[color] = n;
                Walk(index + 1, remaining - n, next, available, required, result, limit);
            }
        }
    }
}
