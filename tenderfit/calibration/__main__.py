"""Calibrate a false-Met threshold from an evaluation report, or measure one on held-out packs. No model calls.

    python -m tenderfit.calibration calibrate eval/reports/<run>.json --arm B8 [--alpha 0.10] [--method crc|ltt] [--delta 0.1] [--save]
    python -m tenderfit.calibration realise   eval/reports/<run>.json --arm B8 --lambda 0.8

calibrate refuses a report that was not run on the calibration split; realise refuses the calibration split, so the data
that set the threshold never measures it. Adversarial packs are a separate dataset and never carry the calibration split."""
import argparse
import json
from pathlib import Path

from tenderfit.calibration.conformal import DEFAULT_ALPHA, Infeasible, Verdict, crc, ltt, realised


def packs(report: dict, arm: str) -> list[list[Verdict]]:
    lots = report["lots"].get(arm)
    if lots is None:
        raise SystemExit(f"arm {arm} is not in this report")
    grouped: dict[str, list[Verdict]] = {}
    for lot in lots:
        unit = lot.get("procurement") or lot["notice"]
        grouped.setdefault(unit, []).extend((i["pred"], i.get("score"), i["gold"]) for i in lot["items"])
    return [grouped[k] for k in sorted(grouped)]


def main() -> None:
    p = argparse.ArgumentParser(prog="python -m tenderfit.calibration")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("calibrate")
    c.add_argument("report", type=Path)
    c.add_argument("--arm", required=True)
    c.add_argument("--alpha", type=float, default=DEFAULT_ALPHA, help="target false-Met risk (default 0.10, preregistered)")
    c.add_argument("--method", choices=("crc", "ltt"), default="crc")
    c.add_argument("--delta", type=float, default=0.1)
    c.add_argument("--save", action="store_true", help="store the threshold in calibration_run for serving")
    r = sub.add_parser("realise")
    r.add_argument("report", type=Path)
    r.add_argument("--arm", required=True)
    r.add_argument("--lambda", dest="lam", type=float, default=None, help="omit to accept no model Met")
    a = p.parse_args()
    report = json.loads(a.report.read_text())
    meta = report["metadata"]
    if a.cmd == "calibrate":
        if meta.get("split") != "calibration" or not meta.get("split_sha256"):
            raise SystemExit("calibrate needs a report run with --split calibration on a frozen split")
        data = packs(report, a.arm)
        try:
            t = crc(data, a.alpha) if a.method == "crc" else ltt(data, a.alpha, a.delta)
        except Infeasible as e:
            raise SystemExit(f"infeasible: {e}") from None
        out = {"method": t.method, "alpha": t.alpha, "delta": t.delta, "lambda_hat": t.lambda_hat, "packs": t.packs,
               "in_sample": realised(data, t.lambda_hat), "detail": t.detail}
        if a.save:
            from tenderfit.calibration.store import save
            from tenderfit.db import connect
            with connect() as conn:
                out["calibration_run_id"] = save(conn, t, a.arm, meta["model"], meta["split_sha256"], meta["dataset_sha256"])
                conn.commit()
        print(json.dumps(out, indent=2, default=str))
        return
    if meta.get("split") == "calibration":
        raise SystemExit("realise measures held-out packs; this report is the calibration split")
    print(json.dumps({"lambda": a.lam, "split": meta.get("split"), **realised(packs(report, a.arm), a.lam)}, indent=2))


if __name__ == "__main__":
    main()
