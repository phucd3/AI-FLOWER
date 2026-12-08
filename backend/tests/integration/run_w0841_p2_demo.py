"""Boot the candidate source against a synthetic Commercial P2-only database."""
import json
import secrets
from uuid import uuid4

from run_w0841_operational import API, ROOT, create, docker, proof, wait_ready


COMMERCIAL_DB = "ai_flower_commercial"


def query(server, sql, *, database=COMMERCIAL_DB):
    return docker("exec","-i",server,"psql","-XqAt","-v","ON_ERROR_STOP=1","-U","postgres","-d",database,
                  data=sql.encode()).stdout.decode().strip()


def run():
    server="flower-w0841-"+uuid4().hex+"-demo"
    runtime,migrator=(secrets.token_hex(24) for _ in range(2))
    project,environment=(str(uuid4()) for _ in range(2))
    jwt,otp,legacy,proxy=(secrets.token_hex(24) for _ in range(4))
    env={
        "PATH":"/usr/local/bin:/usr/bin:/bin", "HOME":"/scratch", "PYTHONPATH":"/work/backend",
        "PYTHONDONTWRITEBYTECODE":"1", "PGHOSTADDR":"127.0.0.1", "APP_ENV":"commercial_live",
        "COMMERCIAL_DATA_MODE":"TEST", "COMMERCIAL_DEMO_READ_ONLY":"true", "JWT_EXPIRE_MINUTES":"30",
        "CORS_FRONTEND_ORIGINS":"https://p2-demo.example.invalid", "RAILWAY_ENVIRONMENT_NAME":"commercial-live",
        "MEDIA_ROOT":"/srv/ai-flower-commercial-media", "RAILWAY_VOLUME_MOUNT_PATH":"/srv/ai-flower-commercial-media",
        "DATABASE_URL":f"postgresql://flower_commercial_api:{runtime}@db.railway.internal/{COMMERCIAL_DB}",
        "JWT_SECRET":jwt, "DELIVERY_OTP_SECRET":otp, "DELIVERY_OTP_LEGACY_SECRET":legacy, "COMMERCIAL_PROXY_SECRET":proxy,
        "RAILWAY_PROJECT_ID":project, "FLOWER_COMMERCIAL_PROJECT_ID":project,
        "RAILWAY_ENVIRONMENT_ID":environment, "FLOWER_COMMERCIAL_ENVIRONMENT_ID":environment,
    }
    job={**env, "RECOVERY_MODE":"true", "RAILWAY_SERVICE_NAME":"flower-commercial-migration",
         "COMMERCIAL_MIGRATION_DATABASE_URL":f"postgresql://flower_commercial_migrator:{migrator}@db.railway.internal/{COMMERCIAL_DB}"}

    def execute(values, *command):
        proof(server)
        # Credentials travel only over stdin and live inside the disposable process environment.
        launch="import json,os,sys; values=json.loads(sys.stdin.readline()); os.execve(sys.executable,[sys.executable,*sys.argv[1:]],values)"
        return docker("run","--rm","-i","--pull","never","--network","container:"+server,"--read-only",
                      "--tmpfs","/scratch:rw,nosuid,nodev,noexec,size=16m,mode=1777",
                      "--tmpfs","/srv/ai-flower-commercial-media:rw,nosuid,nodev,noexec,size=16m,mode=1777",
                      "--user","65534:65534","--cap-drop","ALL","--security-opt","no-new-privileges",
                      "--memory","512m","--pids-limit","75","--cpus","2",
                      "--mount",f"type=bind,source={ROOT.as_posix()},target=/work,readonly",
                      "--entrypoint","python",API,"-B","-c",launch,*command,data=(json.dumps(values)+"\n").encode()).stdout

    try:
        create(server,source=True)
        wait_ready(server)
        query(server,f"CREATE ROLE flower_commercial_migrator LOGIN PASSWORD '{migrator}';"
                     f"CREATE ROLE flower_commercial_api LOGIN PASSWORD '{runtime}';"
                     f"CREATE DATABASE {COMMERCIAL_DB} OWNER flower_commercial_migrator;",database="postgres")
        query(server,"CREATE EXTENSION vector;")
        assert b"Commercial bootstrap verified" in execute(job,"-m","app.railway_commercial","bootstrap")
        manifest=json.loads((ROOT/"backend/migrations/commercial_p2_manifest.json").read_text(encoding="utf-8"))
        pinned=("--baseline",manifest["baseline"],"--schema-revision",manifest["schema_revision"])
        assert b"14/14 applied" in execute(job,"-m","app.commercial_p2_migration","up",*pinned)
        assert query(server,"SELECT count(*) FROM commercial_p2_migrations.applied")=="14"
        assert b"Commercial runtime schema verified" in execute(env,"-m","app.railway_commercial","check-schema")
        assert query(server,"""SELECT data_mode='TEST' AND to_regclass('public.w084_review_control') IS NULL
                            AND to_regclass('public.payment_policy_rules') IS NULL FROM public.commercial_provenance""")=="t"
        smoke="""
import asyncio, json, os
from app.main import app, api_app, lifespan

async def smoke():
    async with lifespan(api_app):
        origin=b'https://p2-demo.example.invalid'
        headers=[(b'host',b'p2-demo.example.invalid'),(b'origin',origin),
                 (b'x-academic-client-ip',b'192.0.2.55'),(b'x-commercial-proxy-key',os.environ['COMMERCIAL_PROXY_SECRET'].encode())]

        async def call(method,path):
            messages=[]
            async def recv():
                return {'type':'http.request','body':b'','more_body':False}
            async def send(message): messages.append(message)
            await app(dict(type='http',asgi={'version':'3.0','spec_version':'2.4'},http_version='1.1',method=method,
                scheme='https',path=path,raw_path=path.encode(),query_string=b'',root_path='',
                client=('192.0.2.55',43000),server=('p2-demo.example.invalid',443),headers=headers),recv,send)
            return messages[0]['status'],json.loads(b''.join(m.get('body',b'') for m in messages[1:]))

        assert await call('GET','/ready')==(200,{'status':'ready'})
        assert await call('GET','/api/v1/storefront-mode')==(200,{'demo_read_only':True})
        assert (await call('POST','/api/v1/orders/checkout'))[0]==403
        assert (await call('POST','/api/v1/payments/payos/webhook'))[0]==503

asyncio.run(smoke())
print('PASS candidate lifespan, ready, Demo Read-Only, checkout 403 and callback 503 against TEST P2 journal 14/14 without wallet overlay')
"""
        print(execute(env,"-c",smoke).decode().strip(),flush=True)
    finally:
        docker("stop","-t","2",server,check=False)


if __name__=="__main__":
    run()
