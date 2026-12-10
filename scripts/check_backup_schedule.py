"""Install the backup schedule and measure one real backup, without logging data.

The dump stays on the dedicated backup PVC. This never stops the live store.
python scripts/check_backup_schedule.py --out results/shared-checks/backup-schedule.json
"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import time

from dev import k


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",required=True)
    args=parser.parse_args()
    k("apply","-f","kubernetes/maintenance/postgres-backup.yaml")
    job="report-backup-"+datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    k("create","job",job,"--from=cronjob/postgres-backup")
    for _ in range(150):
        info=json.loads(k("get","job",job,"-o","json",capture=True))
        status=info.get("status",{})
        if status.get("succeeded"):break
        if status.get("failed") and any(c.get("type")=="Failed" and c.get("status")=="True" for c in status.get("conditions",[])):
            raise RuntimeError("Backup job failed; inspect its pod without exposing secrets")
        time.sleep(2)
    else:raise RuntimeError("Backup job did not complete within five minutes")
    logs=k("logs","job/"+job,capture=True)
    backup=json.loads(next(line for line in logs.splitlines() if line.startswith("{")))
    cron=json.loads(k("get","cronjob","postgres-backup","-o","json",capture=True))
    result={"captured_at_utc":datetime.now(timezone.utc).isoformat(),"namespace":"chargeflow",
        "trigger":"Manually triggered from the installed CronJob template",
        "job":job,"started_at":status.get("startTime"),"completed_at":status.get("completionTime"),
        "schedule":cron["spec"]["schedule"],"interval_seconds":300,
        "starting_deadline_seconds":cron["spec"].get("startingDeadlineSeconds"),
        "concurrency_policy":cron["spec"]["concurrencyPolicy"],"backup":backup,
        "last_automatic_schedule_at_capture":cron.get("status",{}).get("lastScheduleTime"),
        "nominal_interval_plus_observed_copy_seconds":300+backup["duration_seconds"],
        "scope":"Nominal recovery-point target when jobs succeed. Delayed/failed jobs increase the age of the latest usable backup; same-laptop storage is not off-site protection.",
        "passed":True}
    out=Path(args.out);out.parent.mkdir(parents=True,exist_ok=True)
    out.write_bytes((json.dumps(result,indent=2)+"\n").encode("utf-8"))
    print(json.dumps(result,indent=2))


if __name__=="__main__":main()
