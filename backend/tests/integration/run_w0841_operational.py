"""Isolated TEST-only physical backup, WAL recovery and loopback notification rehearsal."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken


ROOT = Path(__file__).resolve().parents[3]
PG = "pgvector/pgvector@sha256:484e838076e04939d27d3e176e91c86eea96236126023be8d3059761122e579f"
API = "ghcr.io/phucd3/ai-flower-demo-backend@sha256:42cf8e375fa2a692ecdeb6b4a4a639bb29f5fd5c6ce6850407b42600b4c8f5aa"
DB = "flower_w02_policy"
DATA = "/var/lib/postgresql/data"
RESTORE_POINT = "w0841_frozen_delta"
LABEL = "ai-flower.environment=integration-test"


def docker(*args, data=None, check=True, timeout=45):
    result = subprocess.run(["docker",*args],input=data,capture_output=True,timeout=timeout)
    if check and result.returncode:
        raise RuntimeError(f"Disposable Docker operation failed: {args[:3]}: {result.stderr.decode(errors='replace')[-1800:]}")
    return result


def sql(server, statement, *, check=True):
    return docker("exec",server,"psql","-XqAt","-v","ON_ERROR_STOP=1","-U","postgres","-d",DB,
                  "-c",statement,check=check).stdout.decode().strip()


def proof(server):
    spec=docker("inspect","--format",'{{.HostConfig.NetworkMode}}|{{index .Config.Labels "ai-flower.environment"}}|{{json .HostConfig.PortBindings}}',server).stdout.decode().strip()
    assert spec in {"none|integration-test|null","none|integration-test|{}"}


def create(server, *, source):
    args=["run","--rm","-d","--pull","never","--network","none","--name",server,"--label",LABEL,
          "--pids-limit","95","--memory","512m","--cpus","2","--tmpfs",f"{DATA}:rw,nosuid,nodev,size=256m",
          "--tmpfs","/archive:rw,nosuid,nodev,size=128m,mode=1777"]
    if source:
        args.extend(["--tmpfs","/backup:rw,nosuid,nodev,size=128m,mode=1777",
                     "-e","POSTGRES_HOST_AUTH_METHOD=trust","-e","POSTGRES_DB="+DB,PG,
                     "-c","archive_mode=on","-c","archive_command=test ! -f /archive/%f && cp %p /archive/%f.tmp && mv /archive/%f.tmp /archive/%f"])
    else:
        args.extend(["--entrypoint","/bin/sh",PG,"-ec","exec sleep 300"])
    docker(*args)
    proof(server)


def wait_ready(server):
    for _ in range(50):
        if sql(server,"SELECT NOT pg_is_in_recovery()",check=False)=="t":
            return
        sleep(.2)
    raise RuntimeError("Disposable PostgreSQL did not reach a writable timeline")


def app(server, mode):
    proof(server)
    assert mode in {"seed","delta","verify","alert"}
    launch=r"""
exec env -i PATH=/usr/local/bin:/usr/bin:/bin HOME=/scratch PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/work/backend \
  APP_ENV=integration-test COMMERCIAL_DATA_MODE=TEST MEDIA_ROOT=/scratch/media \
  DATABASE_URL=postgresql+psycopg://postgres@127.0.0.1/flower_w02_policy \
  JWT_SECRET="$(python -c 'import secrets;print(secrets.token_hex(32))')" \
  DELIVERY_OTP_SECRET="$(python -c 'import secrets;print(secrets.token_hex(32))')" \
  DELIVERY_OTP_LEGACY_SECRET="$(python -c 'import secrets;print(secrets.token_hex(32))')" \
  PAYMENT_POLICY_TEST_ENABLED=true FINANCIAL_LEDGER_W03_TEST_ENABLED=true FINANCE_UI_W04_TEST_ENABLED=true \
  FINANCE_CLOSURE_W041_TEST_ENABLED=true FINANCE_SOURCES_W05_TEST_ENABLED=true \
  POLICY_CUSTOMER_FUNDING_ENABLED=true POLICY_RECONCILIATION_ENABLED=true \
  python -B /work/backend/tests/integration/w0841_operational_probe.py "$1"
"""
    result=docker("run","--rm","--pull","never","--network","container:"+server,"--read-only",
        "--cap-drop","ALL","--security-opt","no-new-privileges","--user","65534:65534","--pids-limit","70",
        "--cpus","2","--memory","512m","--tmpfs","/scratch:rw,nosuid,nodev,noexec,size=24m,mode=1777",
        "--mount",f"type=bind,source={ROOT.as_posix()},target=/work,readonly","--entrypoint","/bin/sh",API,"-ec",
        launch,"w0841",mode,timeout=55)
    for line in result.stdout.decode().splitlines():
        if line.startswith(("STATE ","SCHEMA ","ALERTS ")):
            print(line,flush=True)
    return next((json.loads(line[6:]) for line in result.stdout.decode().splitlines() if line.startswith("STATE ")),None)


class Vault:
    def __init__(self, path):
        self.path=Path(path)
        self.cipher=Fernet(Fernet.generate_key())
        self.hashes={}

    def seal(self, name, content):
        assert name not in self.hashes and 0<len(content)<=96*1024*1024
        ciphertext=self.cipher.encrypt(content)
        (self.path/name).write_bytes(ciphertext)
        self.hashes[name]={"encrypted":sha256(ciphertext).hexdigest(), "plain":sha256(content).hexdigest()}

    def open(self, name):
        ciphertext=(self.path/name).read_bytes()
        assert sha256(ciphertext).hexdigest()==self.hashes[name]["encrypted"]
        clear=self.cipher.decrypt(ciphertext)
        assert sha256(clear).hexdigest()==self.hashes[name]["plain"]
        return clear

    def reject_corruption(self, name):
        damaged=bytearray((self.path/name).read_bytes())
        damaged[len(damaged)//2]^=1
        assert sha256(damaged).hexdigest()!=self.hashes[name]["encrypted"]
        try:
            self.cipher.decrypt(bytes(damaged))
        except InvalidToken:
            print("PASS tampered physical checkpoint rejected by checksum and authentication",flush=True)
        else:
            raise AssertionError("Tampered checkpoint authenticated")


def checkpoint(server, vault):
    assert sql(server,"SELECT data_mode FROM public.commercial_provenance")=="TEST"
    assert sql(server,"SELECT NOT release_enabled AND NOT return_enabled FROM public.w084_review_control")=="t"
    docker("exec",server,"pg_basebackup","-h","127.0.0.1","-U","postgres","-D","/backup","-Ft","-X","stream","-c","fast")
    for name in ("base.tar","pg_wal.tar","backup_manifest"):
        vault.seal(name,docker("exec",server,"cat","/backup/"+name).stdout)


def archive_delta(server, vault):
    lsn=sql(server,f"SELECT pg_create_restore_point('{RESTORE_POINT}')")
    watermark_time=monotonic()
    segment=sql(server,f"SELECT pg_walfile_name('{lsn}'::pg_lsn)")
    assert re.fullmatch(r"[A-F0-9]{24}",segment)
    sql(server,"SELECT pg_switch_wal()")
    for _ in range(60):
        if docker("exec",server,"test","-f","/archive/"+segment,check=False).returncode==0:
            break
        sleep(.2)
    else:
        raise RuntimeError("Archive did not reach the frozen watermark")
    files=sorted(name for name in docker("exec",server,"ls","-1","/archive").stdout.decode().splitlines()
                if re.fullmatch(r"[A-F0-9]{24}",name) and name<=segment)
    assert segment in files and 1<=len(files)<=5
    for name in files:
        content=docker("exec",server,"cat","/archive/"+name).stdout
        assert len(content)==16*1024*1024
        vault.seal(name,content)
    return files,lsn,watermark_time


def restore(server, vault, files):
    create(server,source=False)
    docker("exec","-i",server,"tar","-xf","-","-C",DATA,data=vault.open("base.tar"))
    docker("exec","-i",server,"tar","-xf","-","-C",DATA+"/pg_wal",data=vault.open("pg_wal.tar"))
    docker("exec","-i",server,"sh","-ec",f"cat > {DATA}/backup_manifest",data=vault.open("backup_manifest"))
    docker("exec",server,"pg_verifybackup",DATA)
    # Only restricted generated filenames reach the command as argv.
    for name in files:
        assert re.fullmatch(r"[A-F0-9]{24}",name)
        docker("exec","-i",server,"sh","-ec",'cat > "/archive/$1"',"archive",name,data=vault.open(name))
    recovery=f"""
set -eu
cat >> {DATA}/postgresql.auto.conf <<'EOF'
restore_command = 'cp /archive/%f %p'
recovery_target_name = '{RESTORE_POINT}'
recovery_target_action = 'promote'
recovery_target_timeline = 'current'
archive_mode = off
EOF
touch {DATA}/recovery.signal
chown -R postgres:postgres {DATA}
chmod 0700 {DATA}
runuser -u postgres -- pg_ctl -D {DATA} -l /tmp/w0841-postgres.log -w -t 20 start
"""
    docker("exec",server,"sh","-ec",recovery)
    wait_ready(server)
    assert sql(server,"SELECT data_mode FROM public.commercial_provenance")=="TEST"


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    prefix="flower-w0841-"+uuid4().hex
    source,first,second=(prefix+"-"+part for part in ("src","first","second"))
    with TemporaryDirectory(prefix="flower-w0841-sealed-") as folder:
        vault=Vault(folder)
        try:
            create(source,source=True)
            wait_ready(source)
            app(source,"seed")
            checkpoint(source,vault)
            checkpoint_time=monotonic()
            vault.reject_corruption("base.tar")
            expected=app(source,"delta")
            assert expected["receipts"]["rows"]==2 and expected["decisions"]["rows"]==2
            assert expected["wallet_ledger"]["rows"]==1 and expected["verifications"]["rows"]==3
            files,lsn,stop_point_time=archive_delta(source,vault)
            # Discard the isolated active database process after sealing the WAL.
            failure=monotonic()
            docker("kill",source)
            restore(first,vault,files)
            assert app(first,"verify")==expected
            elapsed=monotonic()-failure
            restore(second,vault,files)
            assert app(second,"alert")==expected
            print("RECOVERY "+json.dumps({"restore_point_lsn":lsn,"wal_files":len(files),
                 "checkpoint_to_failure_seconds":round(failure-checkpoint_time,3),
                 "restore_point_to_failure_seconds":round(failure-stop_point_time,3),
                 "first_recovery_to_verified_seconds":round(elapsed,3),"lost_rows":0,
                 "repeat_restores":2,"callback_replays_per_restore":3,"archive_hashes":vault.hashes},sort_keys=True),flush=True)
        finally:
            for name in (first,second,source):
                docker("stop","-t","2",name,check=False)


if __name__=="__main__":
    main()
