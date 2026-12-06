param([switch]$W03, [switch]$W04, [switch]$W041, [switch]$W041Browser, [switch]$W05, [switch]$W05Browser, [switch]$W06Browser, [switch]$W084,
    [ValidatePattern('^(sha256:[a-f0-9]{64}|ghcr\.io/phucd3/ai-flower-demo-backend@sha256:498493d18a688b71f5b9b3053ceca3eb87524426034b28d5eae872affc6ec7cf)$')]
    [string]$CandidateRuntimeImage='ghcr.io/phucd3/ai-flower-demo-backend@sha256:498493d18a688b71f5b9b3053ceca3eb87524426034b28d5eae872affc6ec7cf')

$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../../..')).Path
$databaseContainer = 'flower-w02-policy-' + [guid]::NewGuid().ToString('N')
$databaseImage = 'pgvector/pgvector:0.8.7-pg16-bookworm'
$runtimeImage = $CandidateRuntimeImage
$runtimeMetadata = docker image inspect $runtimeImage | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or @($runtimeMetadata).Count -ne 1 -or $runtimeMetadata.Os -ne 'linux' -or $runtimeMetadata.Architecture -ne 'amd64') {
    throw 'An existing immutable linux/amd64 TEST runtime image is required'
}

$seedContainer = $databaseContainer
$restoredDatabase = $null
if ($W06Browser) { $W05Browser = $true }
$apiContainer = $databaseContainer + '-api'
if ($W05Browser) { $W05 = $true; $W041Browser = $true }
if ($W041Browser -or $W05) { $W041 = $true }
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
    if ($W03 -or $W04 -or $W041) {
        $program = $program.Replace('python -B tests/integration/wallet_policy_w02_rehearsal.py',
            'FINANCIAL_LEDGER_W03_TEST_ENABLED=true W03_PAYOS_WALLET_REFUNDS_TEST_ENABLED=true W03_COD_WALLET_REFUNDS_TEST_ENABLED=true python -B tests/integration/financial_ledger_w03_rehearsal.py')
    }
    if ($W04 -or $W041) {
        $program = $program.Replace('python -B tests/integration/financial_ledger_w03_rehearsal.py',
            'FINANCE_UI_W04_TEST_ENABLED=true python -B tests/integration/finance_ui_w04_rehearsal.py')
    }
    if ($W041) {
        $program = $program.Replace('python -B tests/integration/finance_ui_w04_rehearsal.py',
            'FINANCE_CLOSURE_W041_TEST_ENABLED=true python -B tests/integration/financial_closure_w041_rehearsal.py')
    }
    if ($W05) {
        $program = $program.Replace('python -B tests/integration/financial_closure_w041_rehearsal.py',
            'FINANCE_SOURCES_W05_TEST_ENABLED=true python -B tests/integration/commercial_rc_w05.py')
    }
    if ($W084) {
        $program = $program.Replace('python -B tests/integration/wallet_policy_w02_rehearsal.py',
            'FINANCIAL_LEDGER_W03_TEST_ENABLED=true python -B tests/integration/review_controls_w084_rehearsal.py')
    }
    if ($W041Browser) {
        if ($W06Browser) {
            docker @client ($program.Replace([string][char]13, ''))
            if ($LASTEXITCODE -ne 0) { throw 'W05 fixture preparation failed' }
            $restoredDatabase = 'flower-w02-policy-' + [guid]::NewGuid().ToString('N')
            python (Join-Path $PSScriptRoot 'w06_browser_restore.py') $seedContainer $restoredDatabase $runtimeImage $databaseImage
            if ($LASTEXITCODE -ne 0) { throw 'W06 Browser fixture restore failed' }
            $client = $client | ForEach-Object { $_.Replace("container:$seedContainer", "container:$restoredDatabase") }
            $databaseContainer = $restoredDatabase
            $apiContainer = $databaseContainer + '-api'
            $program += ' --serve-restored'
        } else {
            $program += ' --serve'
        }
        $containerArgs = @($client[0],'-d','--name',$apiContainer) + $client[2..($client.Length-1)]
        docker @containerArgs ($program.Replace([string][char]13, '')) | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'Could not start the W04.1 fixture' }
        for ($i=0; $i -lt 50; $i++) {
            docker exec $apiContainer python -c 'from urllib.request import urlopen; assert urlopen("http://127.0.0.1:8000/health",timeout=1).status==200' *> $null
            if ($LASTEXITCODE -eq 0) { break }
            if ((docker inspect --format '{{.State.Running}}' $apiContainer) -eq 'false') { break }
            Start-Sleep -Milliseconds 500
        }
        docker exec $apiContainer python -c 'from urllib.request import urlopen; assert urlopen("http://127.0.0.1:8000/health",timeout=1).status==200' *> $null
        if ($LASTEXITCODE -ne 0) { docker logs $apiContainer; throw 'W04.1 fixture HTTP not ready' }
        $env:FLOWER_W05_BROWSER = if ($W05Browser) {'true'} else {'false'}
        $env:W041_API_CONTAINER = $apiContainer
        $env:W041_PG_CONTAINER = $databaseContainer
        $env:VITE_COMMERCIAL_LIVE = 'true'
        $env:VITE_ACADEMIC_DEMO = 'false'
        $env:VITE_FINANCE_W04_TEST = 'true'
        Push-Location (Join-Path $repo 'frontend')
        try {
            node node_modules/vite/bin/vite.js build --logLevel error --outDir dist/w041-test
            if ($LASTEXITCODE -ne 0) { throw 'W04.1 Vite build failed' }
            node --test e2e/finance-w041-full-stack.mjs
            if ($LASTEXITCODE -ne 0) { docker logs --tail 25 $apiContainer; throw 'W04.1 browser failed' }
        }
        finally { Pop-Location }
    } else {
        docker @client ($program.Replace([string][char]13, ''))
        if ($LASTEXITCODE -ne 0) { throw 'Wallet policy rehearsal failed' }
    }
}
finally {
    if ($W041Browser) { docker rm -f $apiContainer 2>$null | Out-Null }
    if ($restoredDatabase) { docker stop $restoredDatabase 2>$null | Out-Null }
    docker stop $seedContainer | Out-Null
}
