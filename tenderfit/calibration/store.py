"""Calibration runs: computed offline on the calibration split, stored with what they are valid for, read at serving time."""
from psycopg.types.json import Jsonb

from tenderfit.calibration.conformal import Threshold
from tenderfit.db import Conn, must


class CalibrationError(RuntimeError):
    """The pipeline refuses to serve a threshold it has no calibration for: wrong arm, model, method or alpha."""


def save(conn: Conn, t: Threshold, arm: str, model: str, split_sha256: str, dataset_sha256: str) -> int:
    return must(conn.execute(
        """INSERT INTO calibration_run (arm, model, method, alpha, delta, lambda_hat, packs, split_sha256, dataset_sha256, detail)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
        (arm, model, t.method, t.alpha, t.delta, t.lambda_hat, t.packs, split_sha256, dataset_sha256, Jsonb(t.detail or {}))).fetchone())["id"]


def threshold(conn: Conn, arm: str, model: str, method: str, alpha: float) -> dict:
    row = conn.execute("""SELECT * FROM calibration_run WHERE arm = %s AND model = %s AND method = %s AND alpha = %s
                          ORDER BY created_at DESC, id DESC LIMIT 1""", (arm, model, method, alpha)).fetchone()
    if not row:
        raise CalibrationError(f"no {method} calibration at alpha={alpha} for arm {arm} and model {model}; "
                               "calibrate on the calibration split first, or unset conformal_alpha")
    return row
