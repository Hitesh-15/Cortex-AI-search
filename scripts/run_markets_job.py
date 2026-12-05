"""Windows Task Scheduler entrypoint for isolated Cortex Markets jobs."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from private_assistant.config import AppConfig
from private_assistant.db import get_connection, init_db
from private_assistant.markets.worker import MarketsWorker, check_missed_run_and_alert


def main() -> int:
    parser = argparse.ArgumentParser(description="Run one scheduled Cortex Markets job safely.")
    parser.add_argument(
        "--job",
        required=True,
        choices=("pre_market", "intraday_scan", "eod_digest", "weekly_review", "catchup"),
        help="Job mode to execute.",
    )
    parser.add_argument("--force", action="store_true", help="Run even outside NYSE trading day or Sunday window.")
    args = parser.parse_args()

    cfg = AppConfig.from_env()
    conn = get_connection(cfg.db_path)
    init_db(conn)
    try:
        worker = MarketsWorker(conn, cfg)
        if args.job == "catchup":
            late_info = check_missed_run_and_alert(conn, cfg, worker._resolve_default_user_id())
            if late_info.get("late"):
                res = worker.run_job("eod_digest", force_non_trading=args.force)
                print(json.dumps({"catchup_triggered": True, "late_info": late_info, "job_result": res}, indent=2, default=str))
            else:
                print(json.dumps({"catchup_triggered": False, "late_info": late_info}, indent=2, default=str))
            return 0

        res = worker.run_job(args.job, force_non_trading=args.force)
        print(json.dumps(res, indent=2, default=str))
        return 0 if res.get("ok") else 1
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
