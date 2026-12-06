"""Restore only the W05 fixture for Playwright using a second loopback-only PG16 cluster."""
from base64 import urlsafe_b64encode
from hashlib import sha256
import json
import os
import re
import secrets
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep


source, target, app_image, db_image = sys.argv[1:]
assert source != target and all(re.fullmatch("flower-w02-policy-[a-f0-9]{32}", name) for name in (source, target))
if not re.fullmatch(r"sha256:[a-f0-9]{64}|ghcr\.io/phucd3/ai-flower-demo-backend@sha256:498493d18a688b71f5b9b3053ceca3eb87524426034b28d5eae872affc6ec7cf", app_image):
    raise RuntimeError('Only an immutable local candidate or the historical approved runtime is accepted')
image_metadata = json.loads(subprocess.check_output(['docker', 'image', 'inspect', app_image]))
if len(image_metadata) != 1 or (image_metadata[0]['Os'], image_metadata[0]['Architecture']) != ('linux', 'amd64'):
    raise RuntimeError('TEST runtime platform mismatch')
assert db_image == "pgvector/pgvector:0.8.7-pg16-bookworm"
database = "flower_w02_policy"


def docker(*args, data=None, check=True, env=None):
    result = subprocess.run(["docker",*args],input=data,capture_output=True,timeout=45,
                            env={**os.environ,**(env or {})})
    if check and result.returncode:
        raise RuntimeError("Isolated W06 Docker operation failed: "+args[0])
    return result


def sql(host, statement):
    return docker("exec",host,"psql","-XqAt","-v","ON_ERROR_STOP=1","-U","postgres","-d",database,
                  "-c",statement).stdout.strip()


def assert_container(name):
    assert docker("inspect","--format",
                  '{{.HostConfig.NetworkMode}} {{index .Config.Labels "ai-flower.environment"}}',name
                  ).stdout.strip() == b"none integration-test"


def cipher(value,operation):
    command=("import os,sys; from cryptography.fernet import Fernet; "
             f"sys.stdout.buffer.write(Fernet(os.environ['BACKUP_KEY']).{operation}(sys.stdin.buffer.read()))")
    return docker("run","--rm","--pull","never","--network","none","-i","-e","BACKUP_KEY",
                  "--entrypoint","python",app_image,"-c",command,data=value,env=key).stdout


assert_container(source)
assert sql(source,"SELECT data_mode FROM public.commercial_provenance")==b"TEST"
assert sql(source,"SELECT count(*)>0 FROM public.w05_cod_surplus")==b"t"
assert sql(source,"SELECT count(*)>0 FROM public.w084_review_verification")==b"t"
sql(source,"UPDATE public.w084_review_control SET release_enabled=false,return_enabled=false")
archive=docker("exec",source,"pg_dump","-Fc","-U","postgres","-d",database).stdout
key={"BACKUP_KEY":urlsafe_b64encode(secrets.token_bytes(32)).decode()}
ciphertext=cipher(archive,"encrypt")
digest=sha256(ciphertext).hexdigest()
with TemporaryDirectory(prefix="flower-w06-browser-") as folder:
    file=Path(folder)/"fixture.fernet"
    file.write_bytes(ciphertext)
    assert sha256(file.read_bytes()).hexdigest()==digest
    decoded=cipher(file.read_bytes(),"decrypt")
    assert sha256(decoded).digest()==sha256(archive).digest()

started=monotonic()
docker("run","--rm","-d","--pull","never","--network","none","--name",target,
       "--label","ai-flower.environment=integration-test","-e","POSTGRES_HOST_AUTH_METHOD=trust",
       "-e","POSTGRES_DB="+database,db_image)
assert_container(target)
for _ in range(40):
    if docker("exec",target,"pg_isready","-h","127.0.0.1","-U","postgres","-d",database,check=False).returncode==0:
        break
    sleep(.4)
else:
    raise RuntimeError("Independent Browser restore target failed to start")
sql(target,"CREATE ROLE flower_commercial_api NOLOGIN; CREATE ROLE flower_staging_api NOLOGIN;")
docker("exec","-i",target,"pg_restore","--exit-on-error","--single-transaction","-U","postgres","-d",database,data=decoded)
assert sql(source,"SELECT system_identifier FROM pg_control_system()")!=sql(target,"SELECT system_identifier FROM pg_control_system()")
ledger = "SELECT to_jsonb(j) FROM public.w03_journal j ORDER BY event, source_ref"
assert sql(source,ledger)==sql(target,ledger)
assert sql(source,"SELECT id,balance FROM public.wallets ORDER BY id")==sql(target,"SELECT id,balance FROM public.wallets ORDER BY id")
assert sql(target,"SELECT data_mode FROM public.commercial_provenance")==b"TEST"
for projection in (
    "SELECT to_jsonb(v) FROM public.w084_review_verification v ORDER BY case_id,version",
    "SELECT to_jsonb(r) FROM public.w03_funding_resolution r ORDER BY id",
    "SELECT to_jsonb(r) FROM public.external_payment_receipts r ORDER BY provider,transaction_id",
):
    assert sql(source,projection)==sql(target,projection)
assert sql(target,"SELECT NOT release_enabled AND NOT return_enabled FROM public.w084_review_control")==b"t"
print(f"PASS W08.4 retained pause, receipt, verification and decision history; restore-to-verify {monotonic()-started:.3f}s; missing rows 0 in compared projections",flush=True)
# Only the independently verified disposable browser target is reopened.
sql(target,"UPDATE public.w084_review_control SET release_enabled=true,return_enabled=true")
print("PASS W06 Playwright encrypted PostgreSQL restore, new cluster, checksum "+digest,flush=True)
