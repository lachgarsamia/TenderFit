"""Market corpus commands. No model call unless a build is asked to summarise with the configured model.

    python -m tenderfit.market refresh-awards                 # normalise stored award notices (local, no network)
    python -m tenderfit.market build [--lazy] [--no-summaries] # corpus graph, two Leiden levels, fact sheets
    python -m tenderfit.market backfill --months 12 --confirm  # fetch months of Find a Tender releases (hours of paging)

backfill refuses to run without --confirm: a 12-month window pages through every release published in that time."""
import argparse
import json

from tenderfit.agent.loop import Budget
from tenderfit.config import settings
from tenderfit.db import connect, must
from tenderfit.market import awards, communities


def main() -> None:
    p = argparse.ArgumentParser(prog="python -m tenderfit.market")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("refresh-awards")
    b = sub.add_parser("build")
    b.add_argument("--lazy", action="store_true", default=None, help="no summaries at build time; summarise on first use")
    b.add_argument("--no-summaries", action="store_true", help="fact sheets only, no model call")
    b.add_argument("--cost-cap", type=float, default=1.0, help="USD cap on summaries for this build")
    f = sub.add_parser("backfill")
    f.add_argument("--months", type=int, required=True)
    f.add_argument("--confirm", action="store_true", help="required: the backfill pages through every release in the window")
    a = p.parse_args()
    with connect() as conn:
        if a.cmd == "refresh-awards":
            out = awards.refresh(conn)
        elif a.cmd == "build":
            lazy = settings.market_lazy_summaries if a.lazy is None else a.lazy
            llm = None
            if not a.no_summaries and not lazy:
                from tenderfit.llm import default_llm
                llm = default_llm()
            build_id = communities.build(conn, llm, lazy=lazy, budget=Budget(cost_cap=a.cost_cap))
            out = dict(must(conn.execute("""SELECT b.id, b.nodes, b.edges, b.lazy, b.summary_cost_usd::float AS cost,
                    count(c.id) FILTER (WHERE c.level = 0) AS level0, count(c.id) FILTER (WHERE c.level = 1) AS level1
                FROM corpus_build b LEFT JOIN corpus_community c ON c.build_id = b.id WHERE b.id = %s GROUP BY b.id""", (build_id,)).fetchone()))
        else:
            if not a.confirm:
                raise SystemExit(f"a {a.months}-month backfill pages through every release in the window; rerun with --confirm")
            from tenderfit.ingest.client import FtsClient
            out = awards.backfill(conn, FtsClient(), a.months)
        conn.commit()
    print(json.dumps(out, default=str, indent=2))


if __name__ == "__main__":
    main()
