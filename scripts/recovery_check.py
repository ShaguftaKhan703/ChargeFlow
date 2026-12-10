"""Measured store-loss recovery on an explicitly disposable Docker stack.

Called by check_combined.py --recovery. Never connects to either demo store.
Backup archives contain account/session data and stay in ignored backups/.
Published evidence contains counts, digests, operation IDs and timings only.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import time
import uuid

import httpx
import psycopg2

from dev import ROOT, run

PG_IMAGE = "postgres:16@sha256:9e2cf6287f25c3151f4c9421ccce2b17f3e60061c111a29165e0d2cdd9ff0a97"
TABLES = {"users":"user_id", "stations":"station_id", "chargers":"charger_id",
          "reservations":"reservation_id", "queue_entries":"queue_id",
          "schema_migrations":"version", "user_sessions":"session_hash",
          "auth_attempts":"attempt_key"}


def write_json(path, value):
    Path(path).write_bytes((json.dumps(value, indent=2)+"\n").encode("utf-8"))


def sql(database, query):
    return run("docker", "exec", database, "psql", "-U", "chargeflow", "-d", "chargeflow",
               "-tA", "-v", "ON_ERROR_STOP=1", "-c", query, capture=True).strip()


def wait_database(database):
    for _ in range(120):
        result = subprocess.run(["docker","exec",database,"pg_isready","-h","127.0.0.1","-U","chargeflow"], capture_output=True)
        if result.returncode == 0:
            return
        time.sleep(.25)
    raise RuntimeError("Disposable recovery database did not become ready")


def snapshot(database):
    result = {}
    for table, pk in TABLES.items():
        rows = json.loads(sql(database, f"SELECT COALESCE(jsonb_agg(to_jsonb(t) ORDER BY {pk}),'[]'::jsonb) FROM {table} t"))
        digest = hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        result[table] = {"rows":len(rows), "sha256":digest}
    return result


def roles_evidence(containers):
    # Each operation rolls back, even when an unexpected permission is present.
    code = '''import json,os,psycopg2
role=os.environ['DB_USER']
cases={'station_svc':[('station lookup','SELECT count(*) FROM stations',True),('read password hashes','SELECT password_hash FROM users LIMIT 1',False)],
 'reservation_svc':[('read own user table','SELECT count(*) FROM users',True),('change equipment','UPDATE chargers SET status=status WHERE false',False)],
 'queue_svc':[('read display identity','SELECT user_id,name FROM users LIMIT 1',True),('read password hashes','SELECT password_hash FROM users LIMIT 1',False),('read sessions','SELECT session_hash FROM user_sessions LIMIT 1',False)]}[role]
conn=psycopg2.connect(host=os.environ['DB_HOST'],dbname=os.environ['DB_NAME'],user=role,password=os.environ['DB_PASSWORD'])
out=[]
for name,query,expected in cases:
 accepted=True; state=None
 try:
  with conn.cursor() as cur:cur.execute(query)
 except psycopg2.Error as e:accepted=False; state=e.pgcode
 finally:conn.rollback()
 out.append({'operation':name,'accepted':accepted,'expected':expected,'sqlstate':state})
conn.close()
print(json.dumps({'role':role,'operations':out}))
'''
    proofs = [json.loads(run("docker","exec","-i",name,"python","-",data=code,capture=True)) for name in containers]
    assert all(p["accepted"] == p["expected"] for r in proofs for p in r["operations"]), proofs
    return proofs


def wait_api(name):
    probe="import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/ready',timeout=5)"
    for _ in range(100):
        if subprocess.run(["docker","exec",name,"python","-c",probe],capture_output=True).returncode == 0:
            return
        time.sleep(.2)
    raise RuntimeError("API failed to recover: "+name)


def queue_shutdown(database, queue, base, env):
    """Send SIGTERM while an actual queue write is waiting on its user lock."""
    port=run("docker","port",database,"5432/tcp",capture=True).strip().rsplit(":",1)[1]
    conn=psycopg2.connect(host="127.0.0.1",port=port,dbname="chargeflow",user="chargeflow",password=env["DB_PASSWORD"])
    key=(17<<32)|3
    with conn.cursor() as cur:cur.execute("SELECT pg_advisory_xact_lock(%s)",(key,))
    start=datetime.now(timezone.utc)+timedelta(days=1000,hours=uuid.uuid4().int%1000)
    payload={"user_id":17,"start_time":start.isoformat(),"end_time":(start+timedelta(hours=1)).isoformat()}
    headers={"X-Service-Key":env["SERVICE_API_KEY"]}
    with ThreadPoolExecutor(max_workers=1) as pool:
        future=pool.submit(httpx.post,base+"/api/queue/queues/3/join",json=payload,headers=headers,timeout=30)
        try:
            deadline=time.monotonic()+8
            while time.monotonic()<deadline:
                if future.done():
                    early=future.result()
                    raise RuntimeError(f"Queue request finished before the lock observation: HTTP {early.status_code}: {early.text}")
                with conn.cursor() as cur:
                    # Keep our lock transaction, but refresh PostgreSQL's
                    # activity snapshot before looking for the waiting writer.
                    cur.execute("SELECT pg_stat_clear_snapshot()")
                    cur.execute("SELECT count(*) FROM pg_stat_activity WHERE usename='queue_svc' AND wait_event_type='Lock'")
                    if cur.fetchone()[0]:break
                time.sleep(.05)
            else:raise RuntimeError("Did not observe the in-flight Queue write")
            stopped_at=time.time()
            # A synchronous kill command confirms SIGTERM was delivered before
            # releasing the blocked write. Merely spawning `docker stop` does
            # not establish that ordering on a busy Docker Desktop daemon.
            run("docker","kill","--signal=TERM",queue,capture=True)
            signal_confirmed_at=time.time()
            conn.commit()  # Release before Queue's two-second DB lock timeout.
            response=future.result(timeout=30)
            assert response.status_code==201,response.text
            qid=response.json()["queue_entry"]["queue_id"]
            finished_at=time.time()
            for _ in range(200):
                state=json.loads(run("docker","inspect",queue,"--format","{{json .State}}",capture=True))
                if not state["Running"]:break
                time.sleep(.1)
            else:raise RuntimeError("Queue did not exit after SIGTERM")
            # Uvicorn 0.34 re-raises SIGTERM after draining; Docker may report
            # 143 (128+15), which differs from forced SIGKILL's 137.
            assert state["ExitCode"] in (0,143),state["ExitCode"]
            assert sql(database,f"SELECT count(*) FROM queue_entries WHERE queue_id={qid}")=="1"
        finally:
            conn.rollback();conn.close()
    run("docker","start",queue,capture=True)
    wait_api(queue)
    with httpx.Client(base_url=base,headers=headers,timeout=20) as client:
        # Preserve the request as history while removing test-created work.
        client.delete("/api/queue/queues/3/leave?user_id=17")
        for _ in range(100):
            entry=next(e for e in client.get("/api/queue/queues/3/history?user_id=17").json()["entries"] if e["queue_id"]==qid)
            if entry["status"]!="assigning":break
            time.sleep(.1)
        if entry.get("reservation_id"):
            client.delete("/api/reservation/reservations/"+str(entry["reservation_id"]))
    return {"method":"Docker SIGTERM; in-flight Queue write observed blocked on DB lock before signal",
            "request_http_status":response.status_code,"queue_id":qid,"stored_copies":1,
            "signal_to_response_seconds":finished_at-stopped_at,
            "signal_confirmed_before_lock_release":True,
            "confirmed_signal_to_response_seconds":finished_at-signal_confirmed_at,
            "process_exit_code":state["ExitCode"],
            "scope":"Direct SIGTERM drain; Kubernetes preStop/endpoint routing is not exercised"}


def recover(database, network, images, env, passwords, created, base, out):
    if not network.startswith("chargeflow-isolated-") or database!=network+"-postgres":
        raise ValueError("Recovery only accepts this runner's disposable stack")
    out=Path(out)
    out.mkdir(parents=True,exist_ok=True)
    apis=[network+"-"+s for s in ("station","reservation","queue")]
    all_apis=apis+[network+"-queue-second"]
    proof={"scope":"Follow-up validation on disposable Docker data, not the in-class demo or live Kubernetes RTO",
           "captured_at_utc":datetime.now(timezone.utc).isoformat(),"network":network,"images":images}
    proof["queue_shutdown"]=queue_shutdown(database,apis[2],base,env)
    proof["service_role_checks_before"]=roles_evidence(apis)
    assert sql(database,"SELECT count(*) FROM queue_entries WHERE status='assigning' OR (status='waiting' AND requested_start_time IS NOT NULL)")=="0"
    with httpx.Client(base_url=base,headers={"X-ChargeFlow-Request":"1"},timeout=25,trust_env=False) as client:
        user=client.post("/api/reservation/auth/signup",json={"name":"Recovery verification","email":f"restore-{uuid.uuid4().hex}@example.com","password":secrets.token_urlsafe(24)})
        assert user.status_code==201,user.text
        uid=user.json()["user_id"]
        start=datetime.now(timezone.utc)+timedelta(days=2000,hours=uuid.uuid4().int%1000)
        operation=str(uuid.uuid4())

        def reserve(offset, key):
            a=start+timedelta(hours=offset)
            response=client.post("/api/reservation/reservations",headers={"Idempotency-Key":key},json={
                "user_id":uid,"charger_id":1,"start_time":a.isoformat(),"end_time":(a+timedelta(hours=1)).isoformat()})
            assert response.status_code==201,response.text
            return response.json()

        before=reserve(0,operation)
        replay=reserve(0,operation)
        assert replay==before
        before_ack=time.time()
        proof["idempotency"]={"operation_id_not_auth_secret":operation,
            "first_reservation_id":before["reservation_id"],"replay_reservation_id":replay["reservation_id"],
            "stored_copies":int(sql(database,f"SELECT count(*) FROM reservations WHERE assignment_id='{operation}'"))}
        assert proof["idempotency"]["stored_copies"]==1
        expected=snapshot(database)
        archive=ROOT/"backups"/(network+".dump")
        archive.parent.mkdir(exist_ok=True)
        backup_start=time.time()
        with archive.open("xb") as handle:
            subprocess.run(["docker","exec",database,"pg_dump","-U","chargeflow","-d","chargeflow","-Fc"],stdout=handle,stderr=subprocess.PIPE,check=True)
            handle.flush();os.fsync(handle.fileno())
        with archive.open("rb") as handle:
            subprocess.run(["docker","exec","-i",database,"pg_restore","--list"],stdin=handle,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,check=True)
        backup_end=time.time()
        post=[]
        for offset in (2,4):
            row=reserve(offset,str(uuid.uuid4()))
            post.append({"reservation_id":row["reservation_id"],"acknowledged_at_epoch":time.time()})
        failure=time.time()
        run("docker","stop","--time","10",database,capture=True)
        outage=client.get("/api/reservation/reservations/"+str(before["reservation_id"]))
        assert outage.status_code==503,outage.text
        # Only the disposable source store is destroyed; start a blank store.
        run("docker","rm",database,capture=True)
        restored=network+"-restored-postgres"
        run("docker","run","-d","--name",restored,"--network",network,"--network-alias","postgres",
            "--tmpfs","/var/lib/postgresql/data","-e","POSTGRES_USER=chargeflow","-e","POSTGRES_DB=chargeflow",
            "-e","POSTGRES_PASSWORD",PG_IMAGE,env=env,capture=True)
        created.append(restored)
        wait_database(restored)
        for service,password in passwords.items():
            run("docker","exec","-i",restored,"psql","-U","chargeflow","-d","chargeflow","-v","ON_ERROR_STOP=1",
                data=f"\\set pw '{password}'\nCREATE ROLE {service}_svc LOGIN PASSWORD :'pw';\n",capture=True)
        restore_start=time.time()
        with archive.open("rb") as handle:
            subprocess.run(["docker","exec","-i",restored,"pg_restore","-U","chargeflow","-d","chargeflow","--exit-on-error"],stdin=handle,stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True)
        restore_end=time.time()
        actual=snapshot(restored)
        assert actual==expected,"Restored table counts/digests differ from the backup snapshot"
        for name in all_apis:run("docker","restart",name,capture=True)
        for name in all_apis:wait_api(name)
        restored_booking=client.get("/api/reservation/reservations/"+str(before["reservation_id"]))
        assert restored_booking.status_code==200 and restored_booking.json()==before
        assert client.get("/api/reservation/auth/me").json()["user_id"]==uid
        assert client.get("/api/queue/queue-summary").status_code==200
        assert client.get("/api/station/stations").status_code==200
        assert client.get("/").status_code==200
        assert all(client.get("/api/reservation/reservations/"+str(r["reservation_id"])).status_code==404 for r in post)
        proof["service_role_checks_after"]=roles_evidence(apis)
        overlaps=int(sql(restored,"SELECT count(*) FROM reservations a JOIN reservations b ON a.charger_id=b.charger_id AND a.reservation_id<b.reservation_id WHERE a.status='confirmed' AND b.status='confirmed' AND tstzrange(a.start_time,a.end_time,'[)') && tstzrange(b.start_time,b.end_time,'[)')"))
        assert overlaps==0
        verified=time.time()
        proof.update({"backup":{"file":str(archive.relative_to(ROOT)),"bytes":archive.stat().st_size,
                "sha256":hashlib.sha256(archive.read_bytes()).hexdigest(),"usable_copy_seconds":backup_end-backup_start,"format_validated":True},
            "recovery":{"rto_seconds":verified-failure,"restore_command_seconds":restore_end-restore_start,
                "starts":"before stopping the source PostgreSQL store",
                "ends":"after full table digest, record, session, all-service HTTP and permission verification",
                "manual_actions":"replace blank store, recreate login roles, pg_restore, restart APIs, verify data",
                "outage_read_http_status":outage.status_code,"post_restore_http_status":restored_booking.status_code,
                "pre_backup_tables":expected,"restored_tables":actual,"all_table_digests_match":True,
                "overlapping_confirmed_reservations":overlaps},
            "recovery_point":{"acknowledged_writes_lost":len(post),"lost_write_markers":post,
                "last_recovered_marker_ack_epoch":before_ack,"failure_epoch":failure,
                "snapshot_age_seconds_lower_bound":failure-backup_end,
                "snapshot_age_seconds_upper_bound":failure-backup_start,
                "policy":"This experiment takes one manual snapshot; deployed scheduled-backup interval is measured separately",
                "guaranteed_rpo":False},"passed":True})
    write_json(out/"recovery.json",proof)
    print(json.dumps({"recovery_passed":True,"rto_seconds":proof["recovery"]["rto_seconds"],
        "restore_command_seconds":proof["recovery"]["restore_command_seconds"],
        "acknowledged_writes_lost":len(post),"all_table_digests_match":True}))
    return proof
