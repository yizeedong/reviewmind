"""置信区间与样本量：判定"32/33 够不够说 95%"。

Clopper–Pearson 精确法（推荐，小样本）+ Wilson 近似，纯标准库实现。
用法：
    python scripts/acceptance_ci.py 32/33 12/13 8/15
    python scripts/acceptance_ci.py --need 0.95
"""
import sys
from math import exp, lgamma, log, sqrt


def _betacf(a, b, x):
    maxit, eps, fpmin = 300, 3e-14, 1e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    if abs(d) < fpmin:
        d = fpmin
    d = 1.0 / d
    h = d
    for m in range(1, maxit + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = fpmin if abs(d) < fpmin else d
        c = 1.0 + aa / c
        c = fpmin if abs(c) < fpmin else c
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = fpmin if abs(d) < fpmin else d
        c = 1.0 + aa / c
        c = fpmin if abs(c) < fpmin else c
        d = 1.0 / d
        de = d * c
        h *= de
        if abs(de - 1.0) < eps:
            break
    return h


def _betai(a, b, x):
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    bt = exp(lgamma(a + b) - lgamma(a) - lgamma(b) + a * log(x) + b * log(1 - x))
    if x < (a + 1) / (a + b + 2):
        return bt * _betacf(a, b, x) / a
    return 1 - bt * _betacf(b, a, 1 - x) / b


def cp_interval(k, n, alpha=0.05):
    """返回 Clopper–Pearson (下界, 上界)。"""
    lo = 0.0 if k == 0 else _bisect(lambda p: _betai(k, n - k + 1, p), alpha / 2)
    hi = 1.0 if k == n else _bisect(lambda p: _betai(k + 1, n - k, p), 1 - alpha / 2)
    return lo, hi


def _bisect(f, target, iters=200):
    lo, hi = 0.0, 1.0
    for _ in range(iters):
        mid = (lo + hi) / 2
        if f(mid) < target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def wilson(k, n, z=1.96):
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def main():
    args = sys.argv[1:]
    if not args:
        args = ["32/33", "12/13", "20/20", "14/15", "8/15", "6/15", "3/15"]
    if args[0] == "--need":
        true_p = float(args[1])
        print(f"真实能力 {true_p:.0%} 时，95% 置信下界能说到多少：")
        for n in (33, 60, 80, 100, 120, 150, 200):
            k = int(round(true_p * n))
            print(f"  n={n:3d}  k={k:3d}  →  下界 {cp_interval(k, n)[0]:5.1%}")
        return
    print(f"{'样本':>10}  {'点估计':>7}  {'CP95%CI':>17}  {'Wilson下界':>10}")
    for a in args:
        k, n = (int(x) for x in a.split("/"))
        lo, hi = cp_interval(k, n)
        print(f"{k:>4}/{n:<5}  {k/n:>7.1%}  [{lo:6.1%}, {hi:6.1%}]  {wilson(k, n)[0]:>10.1%}")


if __name__ == "__main__":
    main()
