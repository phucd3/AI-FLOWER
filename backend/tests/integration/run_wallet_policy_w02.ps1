param([switch]$W03, [switch]$W04)

$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../../..')).Path
$databaseContainer = 'flower-w02-policy-' + [guid]::NewGuid().ToString('N')
$databaseImage = 'pgvector/pgvector:0.8.7-pg16-bookworm'
$runtimeImage = 'ghcr.io/phucd3/ai-flower-demo-backend@sha256:498493d18a688b71f5b9b3053ceca3eb87524426034b28d5eae872affc6ec7cf'

$server = @('run','-d','--rm','--pull=never','--network','none','--name',$databaseContainer,
    '--label','ai-flower.environment=integration-test','--pids-limit','120','--memory','512m',
    '-e','POSTGRES_HOST_AUTH_METHOD=trust','-e','POSTGRES_DB=flower_w02_policy','-e','POSTGRES_USER=postgres',$databaseImage)
docker @server | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Could not start the disposable database' }
try {
    for ($attempt = 0; $attempt -lt 20; $attempt++) {
        docker exec $databaseContainer pg_isready -h 127.0.0.1 -d flower_w02_policy -U postgres *> $null
        if ($LASTEXITCODE -eq 0) { break }
        Start-Sleep -Milliseconds 800
    }
    if ($LASTEXITCODE -ne 0) { throw 'Disposable PostgreSQL is not ready' }

    $client = @('run','--rm','--pull=never','--network',"container:$databaseContainer",'--read-only',
        '--tmpfs','/scratch:rw,nosuid,nodev,noexec,size=32m,mode=1777','--cap-drop','ALL','--security-opt','no-new-privileges','--pids-limit','100','--memory','600m','--cpus','2',
        '--user','65534:65534','--mount',"type=bind,source=$repo,target=/work,readonly",'--workdir','/work/backend',
        '--entrypoint','/bin/sh',$runtimeImage,'-ec')
    $program = @'
exec env -i PATH=/usr/local/bin:/usr/bin:/bin PYTHONPATH=/work/backend HOME=/nonexistent PYTHONDONTWRITEBYTECODE=1 \
    APP_ENV=integration-test MEDIA_ROOT=/scratch/media DATABASE_URL=postgresql+psycopg://postgres@127.0.0.1/flower_w02_policy \
    JWT_SECRET="$(python -c 'import secrets;print(secrets.token_hex(32))')" \
    DELIVERY_OTP_SECRET="$(python -c 'import secrets;print(secrets.token_hex(32))')" \
    DELIVERY_OTP_LEGACY_SECRET="$(python -c 'import secrets;print(secrets.token_hex(32))')" \
    PAYMENT_POLICY_TEST_ENABLED=true POLICY_CUSTOMER_FUNDING_ENABLED=true POLICY_SELLER_FUNDING_ENABLED=true \
    POLICY_WALLET_SPENDING_ENABLED=true POLICY_RECONCILIATION_ENABLED=true POLICY_REFUND_ENABLED=true \
    python -B tests/integration/wallet_policy_w02_rehearsal.py
'@
    if ($W03 -or $W04) {
        $program = $program.Replace('python -B tests/integration/wallet_policy_w02_rehearsal.py',
            'FINANCIAL_LEDGER_W03_TEST_ENABLED=true W03_PAYOS_WALLET_REFUNDS_TEST_ENABLED=true W03_COD_WALLET_REFUNDS_TEST_ENABLED=true python -B tests/integration/financial_ledger_w03_rehearsal.py')
    }
    if ($W04) {
        $program = $program.Replace('python -B tests/integration/financial_ledger_w03_rehearsal.py',
            'FINANCE_UI_W04_TEST_ENABLED=true python -B tests/integration/finance_ui_w04_rehearsal.py')
    }
    docker @client ($program.Replace([string][char]13, ''))
    if ($LASTEXITCODE -ne 0) { throw 'W02 rehearsal failed' }
}
finally {
    docker stop $databaseContainer | Out-Null
}
