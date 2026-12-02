"""Gap Strategist on generated instances: exact solver and CP-SAT against brute force, and against greedy set cover.

    python scripts/gap_experiment.py [--n 200] [--seed 0]

No model is called and no supplier is involved: the instances are SYNTHETIC set-cover problems shaped like closing a
supplier's gaps (5-15 candidate actions, 3-10 unmet requirements, costs from £50 to £5,000, some actions not allowed).
Brute force over every subset is the ground truth. Writes eval/reports/<date>-gap.md.
"""
import argparse
import random
import statistics
import sys
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tenderfit.agents.gap import Action, brute_force, greedy, optimality_gap, solve, solve_cpsat  # noqa: E402


def instance(rng: random.Random) -> tuple[list[Action], set[int], list[bool]]:
    n_actions, n_targets = rng.randint(5, 15), rng.randint(3, 10)
    wanted = set(range(n_targets))
    actions = []
    for j in range(n_actions):
        covers = set(rng.sample(sorted(wanted), rng.randint(1, min(4, n_targets))))
        cost = round(rng.choice([50, 120, 250, 400, 800, 1500, 2500, 5000]) * rng.uniform(0.8, 1.2), 2)
        actions.append(Action({"id": j}, cost, rng.randint(1, 60), covers=covers))
    allowed = [rng.random() > 0.1 for _ in actions]
    for t in wanted:  # every target can be closed by at least one allowed action, so every instance is feasible
        if not any(allowed[j] and t in actions[j].covers for j in range(n_actions)):
            j = rng.choice([j for j in range(n_actions) if allowed[j]] or [0])
            allowed[j] = True
            actions[j].covers.add(t)
    return actions, wanted, allowed


def cost(actions: list[Action], chosen) -> float:
    return sum(actions[j].cost for j in chosen)


def bootstrap_mean(xs: list[float], n: int = 10000, seed: int = 0) -> tuple[float, float]:
    rng = random.Random(seed)
    means = sorted(statistics.fmean(rng.choices(xs, k=len(xs))) for _ in range(n))
    return means[int(0.025 * n)], means[int(0.975 * n) - 1]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    rng = random.Random(a.seed)
    rows = []
    for _ in range(a.n):
        actions, wanted, allowed = instance(rng)
        t0 = time.perf_counter()
        opt_set, opt = brute_force(actions, wanted, allowed)
        t_bf = time.perf_counter() - t0
        t0 = time.perf_counter()
        ex = solve(actions, wanted, allowed, [])
        t_ex = time.perf_counter() - t0
        t0 = time.perf_counter()
        cp = solve_cpsat(actions, wanted, allowed, [])
        t_cp = time.perf_counter() - t0
        gr = greedy(actions, wanted, allowed)
        assert opt_set is not None and ex is not None and cp is not None and gr is not None
        rows.append({"actions": len(actions), "targets": len(wanted), "opt": opt,
                     "exact_gap": optimality_gap(cost(actions, ex), opt), "cpsat_gap": optimality_gap(cost(actions, cp), opt),
                     "greedy_gap": optimality_gap(cost(actions, gr), opt), "greedy_extra": cost(actions, gr) - opt,
                     "t_bf": t_bf, "t_ex": t_ex, "t_cp": t_cp})
    write(rows, a)


def write(rows: list[dict], a) -> None:
    n = len(rows)
    g = [r["greedy_gap"] for r in rows]
    lo, hi = bootstrap_mean(g)
    worse = [r for r in rows if r["greedy_gap"] > 1e-9]
    ms = lambda k: statistics.median(r[k] for r in rows) * 1000  # noqa: E731
    lines = [
        f"# Gap Strategist on {n} generated instances", "",
        "**SYNTHETIC instances; no model call, no supplier.** Each is a set-cover problem shaped like closing a supplier's gaps: "
        "5-15 candidate actions, 3-10 unmet requirements, costs £50-£5,000, about 10% of actions not allowed. Brute force over "
        f"every subset is the ground truth. Seed {a.seed}; `python scripts/gap_experiment.py --n {n} --seed {a.seed}` reproduces it.", "",
        "| Solver | Instances at the optimum | Mean optimality gap | Max gap | Median time |", "| --- | --- | --- | --- | --- |",
        f"| Exact branch and bound (`solve`) | {sum(r['exact_gap'] < 1e-9 for r in rows)} / {n} | "
        f"{statistics.fmean(r['exact_gap'] for r in rows):.4f} | {max(r['exact_gap'] for r in rows):.4f} | {ms('t_ex'):.2f} ms |",
        f"| CP-SAT (`solve_cpsat`, pence) | {sum(r['cpsat_gap'] < 1e-9 for r in rows)} / {n} | "
        f"{statistics.fmean(r['cpsat_gap'] for r in rows):.4f} | {max(r['cpsat_gap'] for r in rows):.4f} | {ms('t_cp'):.2f} ms |",
        f"| Greedy set cover | {n - len(worse)} / {n} | {statistics.fmean(g):.4f} (95% CI {lo:.4f} to {hi:.4f}) | "
        f"{max(g):.4f} | — |",
        f"| Brute force (ground truth) | {n} / {n} | 0 | 0 | {ms('t_bf'):.2f} ms |", "",
        f"Where greedy is not optimal ({len(worse)} instances), it costs a median £{statistics.median(r['greedy_extra'] for r in worse) if worse else 0:.2f} "
        f"more than the optimum (mean relative gap {statistics.fmean(r['greedy_gap'] for r in worse) if worse else 0:.3f}). "
        "The confidence interval is a percentile bootstrap over instances, 10,000 resamples.", "",
        "CP-SAT minimises whole pence, so rounding could in principle cost it the optimum; "
        + ("it reached the optimum on every instance." if all(r["cpsat_gap"] < 1e-9 for r in rows) else
           f"it missed the optimum on {sum(r['cpsat_gap'] >= 1e-9 for r in rows)} instances."),
        "", "Not measured here: the LLM-only planner (`gap_llm_only`), which needs a paid model call.",
    ]
    out = ROOT / "eval/reports" / f"{date.today().isoformat()}-gap.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    print(f"\nreport: {out}")


if __name__ == "__main__":
    main()
