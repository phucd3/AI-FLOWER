"""Owned, network-isolated PostgreSQL prerequisites; preserves existing target guards.

Usage after application-source freeze:
  python backend/tests/run_refund_prerequisites.py dispatch
  python backend/tests/run_refund_prerequisites.py payos
  python backend/tests/run_refund_prerequisites.py operations
No DSN, remote host, image pull, provider or shared database is accepted.
"""
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from uuid import uuid4
import argparse
import json
import os
import secrets
import subprocess as sp
import time

PG_IMAGE = 'pgvector/pgvector:0.8.7-pg16-bookworm'
TOOLS_IMAGE = 'ai-flower-w07-ci04:test-tools'
LIVE_SYSTEM_ID = '7710514030705856546'
PROFILES = {
    'dispatch': dict(user='flower_dispatch_fixture', database='ai_flower_dispatch_cutoff_test', port=55432,
                     tests=['tests/test_dispatch_cutoff.py', 'tests/test_commercial_cod_fence.py',
                            'tests/test_commercial_demo_read_only.py', 'tests/test_pending_refund_dispatch.py']),
    'payos': dict(user='postgres', database='ai_flower_staging', port=55432,
                  tests=['tests/test_payos_checkout.py']),
    'operations': dict(user='operations_fixture', database='operations_upgrade_test', port=5432,
                       tests=['tests/test_operations_capabilities.py']),
}


def source_hashes(root):
    files = [p for p in (root / 'backend').rglob('*.py') if '__pycache__' not in p.parts]
    files += list((root / 'backend/migrations').glob('20261215*sql'))
    files += list((root / 'backend/tests/fixtures').glob('*.sql'))
    files += list((root / 'backend/tests/fixtures').glob('image_match_calibration.json'))
    files += list((root / 'backend/app/services').glob('image_match_policy.json'))
    return {p.relative_to(root).as_posix(): sha256(p.read_bytes()).hexdigest() for p in sorted(set(files))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('profile', choices=sorted(PROFILES))
    profile_name = parser.parse_args().profile
    profile = PROFILES[profile_name]
    root = Path(__file__).resolve().parents[2]
    # A copied draft outside backend/tests must never act as a runner.
    assert (root / 'backend/tests/run_refund_prerequisites.py').resolve() == Path(__file__).resolve()
    assert (root / 'AGENTS.md').is_file() and (root / '.git').exists()
    evidence_root = root / 'output/marketplace-upgrade'
    out = evidence_root / ('refund-prerequisites-' + profile_name + '-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid4().hex[:12])
    out.mkdir(parents=True)
    assert out.resolve().is_relative_to(evidence_root.resolve())
    name, ownership = 'flower-refund-prereq-' + uuid4().hex[:12], uuid4().hex
    password, marker = secrets.token_hex(24), secrets.token_hex(24)
    env = dict(APP_ENV='test', DATABASE_URL='sqlite:///:memory:', MEDIA_ROOT='/tmp/media',
               PYTHONDONTWRITEBYTECODE='1', PYTHONPATH='/source:/opt/ci-tools')
    for key in ('JWT_SECRET', 'DELIVERY_OTP_SECRET', 'DELIVERY_OTP_LEGACY_SECRET'):
        env[key] = secrets.token_hex(32)
    dsn = f"postgresql://{profile['user']}:{password}@127.0.0.1:{profile['port']}/{profile['database']}"
    if profile_name == 'dispatch':
        env.update(FLOWER_DISPATCH_DISPOSABLE_DSN=dsn, FLOWER_REQUIRE_DISPATCH_POSTGRES='1')
    elif profile_name == 'payos':
        env.update(FLOWER_PAYOS_TEST_DSN=dsn, FLOWER_PAYOS_TEST_MARKER=marker)
    else:
        # Preserve the fixture's exact hostname, without DNS or external network.
        env['OPERATIONS_UPGRADE_POSTGRES_URL'] = dsn.replace('@127.0.0.1:', '@operations-upgrade-test-db:')
    redact = [password.encode(), marker.encode(), *[env[key].encode() for key in ('JWT_SECRET', 'DELIVERY_OTP_SECRET', 'DELIVERY_OTP_LEGACY_SECRET')]]
    before = source_hashes(root)
    receipt = dict(started=datetime.now(timezone.utc).isoformat(), profile=profile_name,
                   scope='Current-source prerequisite PostgreSQL tests; no provider/Railway/LIVE or immutable certification',
                   head=sp.check_output(['git', '-C', str(root), 'rev-parse', 'HEAD'], text=True).strip(),
                   certified_baseline='7aa6c000bf5a6616af007e7fb95456369251c0ab', tests=profile['tests'],
                   source_before=before, resources=dict(postgres=name, ownership=ownership, network='none', ports=[],
                                                       storage='owned tmpfs only', spend_usd=0), cloud_actions=False)

    def clean(data):
        for value in redact:
            data = data.replace(value, b'[REDACTED_GENERATED_TEST_SECRET]')
        return data

    def command(*args, timeout=120, **kwargs):
        result = sp.run(['docker', *args], capture_output=True, timeout=timeout, **kwargs)
        if result.returncode:
            with (out / 'setup-error.log').open('ab') as log:
                log.write(clean(result.stderr))
            # Do not include command arguments, DSN, SQL or environment values.
            raise RuntimeError('Owned Docker operation failed: ' + args[0])
        return result

    try:
        receipt['postgres_image'] = json.loads(command('image', 'inspect', PG_IMAGE).stdout)[0]['Id']
        receipt['tools_image'] = json.loads(command('image', 'inspect', TOOLS_IMAGE).stdout)[0]['Id']
        db_env = dict(POSTGRES_PASSWORD=password, POSTGRES_USER=profile['user'], POSTGRES_DB=profile['database'])
        # The payOS fixture creates passwordless local roles. Trust exists only
        # inside this new network-none cluster, exactly matching that fixture.
        if profile_name == 'payos':
            db_env['POSTGRES_HOST_AUTH_METHOD'] = 'trust'
        args = ['run', '-d', '--pull=never', '--name', name, '--label', 'ai-flower.refund-prerequisite=' + ownership,
                '--network', 'none', '--memory', '512m', '--cpus', '1', '--pids-limit', '100',
                '--tmpfs', '/var/lib/postgresql/data:rw,nosuid,size=512m']
        for key in db_env:
            args += ['--env', key]
        args += [PG_IMAGE, 'postgres', '-p', str(profile['port'])]
        if profile_name == 'dispatch':
            args += ['-c', 'flower.dispatch_fixture=disposable_cutoff_v1']
        command(*args, env={**os.environ, **db_env})
        for _ in range(80):
            ready = sp.run(['docker', 'exec', name, 'pg_isready', '-h', '127.0.0.1', '-p', str(profile['port']),
                            '-U', profile['user'], '-d', profile['database']], capture_output=True, timeout=10)
            if ready.returncode == 0:
                break
            time.sleep(.2)
        else:
            raise RuntimeError('Owned TEST PostgreSQL not ready')
        metadata = json.loads(command('inspect', name).stdout)[0]
        assert metadata['HostConfig']['NetworkMode'] == 'none' and not metadata['HostConfig'].get('PortBindings')
        assert metadata['Config']['Labels']['ai-flower.refund-prerequisite'] == ownership
        psql = ['exec', '-i', name, 'psql', '-XqAt', '-v', 'ON_ERROR_STOP=1', '-p', str(profile['port']),
                '-U', profile['user'], '-d', profile['database']]
        sql = "SELECT json_build_object('database',current_database(),'user',current_user,'system',(pg_control_system()).system_identifier::text,'tables',(SELECT count(*) FROM pg_tables WHERE schemaname='public'),'server_version_num',current_setting('server_version_num'),'dispatch_marker',current_setting('flower.dispatch_fixture',true))"
        receipt['database_identity'] = identity = json.loads(command(*psql, '-c', sql).stdout)
        assert identity['tables'] == 0 and identity['system'] != LIVE_SYSTEM_ID
        assert (identity['database'], identity['user']) == (profile['database'], profile['user'])
        assert int(identity['server_version_num']) // 10000 == 16
        if profile_name == 'dispatch':
            assert identity['dispatch_marker'] == 'disposable_cutoff_v1'
        elif profile_name == 'payos':
            # Seed only the exact fixture sentinel after proving the database empty.
            sql = "CREATE TABLE payos_test_sentinel(marker text NOT NULL); INSERT INTO payos_test_sentinel VALUES('" + marker + "');"
            command(*psql, input=sql.encode())
            receipt['payos_sentinel_prepared'] = True
        args = ['run', '--rm', '--pull=never', '--name', name + '-tests',
                '--label', 'ai-flower.refund-prerequisite=' + ownership, '--network', 'container:' + name,
                '--read-only', '--cap-drop=ALL', '--security-opt=no-new-privileges', '--memory', '1g', '--cpus', '2',
                '--pids-limit', '120', '--tmpfs', '/tmp:rw,nosuid,nodev,size=128m,mode=1777',
                '--mount', f'type=bind,source={root / "backend"},target=/source,readonly', '--workdir', '/source',
                '--mount', f'type=bind,source={out},target=/evidence']
        if profile_name == 'operations':
            hosts = out / 'operations-hosts'
            hosts.write_text('127.0.0.1 localhost operations-upgrade-test-db\n::1 localhost\n', encoding='ascii')
            # An owned read-only /etc/hosts mount affects only this isolated
            # tools container. Failure is a setup failure, never a relaxed guard.
            args += ['--mount', f'type=bind,source={hosts},target=/etc/hosts,readonly']
            receipt['operations_local_hosts_sha256'] = sha256(hosts.read_bytes()).hexdigest()
        for key in env:
            args += ['--env', key]
        args += ['--entrypoint', 'python', TOOLS_IMAGE, '-B', '-m', 'pytest', *profile['tests'], '-q',
                 '-p', 'no:cacheprovider', '--junitxml=/evidence/junit.xml']
        with (out / 'pytest.log').open('xb') as log:
            result = sp.run(['docker', *args], env={**os.environ, **env}, stdout=log, stderr=sp.STDOUT, timeout=480)
        receipt.update(test_exit=result.returncode, status='PASS_SELECTED_POSTGRES_TESTS' if result.returncode == 0 else 'FAIL_TESTS')
    except Exception as error:
        receipt.update(status='FAIL_SETUP_OR_EXECUTION', error=type(error).__name__)
    finally:
        for resource in (name + '-tests', name):
            item = sp.run(['docker', 'inspect', resource], capture_output=True, timeout=10)
            if item.returncode == 0:
                assert json.loads(item.stdout)[0]['Config']['Labels']['ai-flower.refund-prerequisite'] == ownership
                removed = sp.run(['docker', 'rm', '-f', resource], capture_output=True, timeout=20)
                assert removed.returncode == 0, 'Owned container cleanup failed'
        for item in out.iterdir():
            if item.is_file():
                data = item.read_bytes()
                redacted = clean(data)
                if data != redacted:
                    item.write_bytes(redacted)
        receipt['source_after'] = source_hashes(root)
        receipt['source_unchanged_during_run'] = before == receipt['source_after']
        receipt['finished'] = datetime.now(timezone.utc).isoformat()
        receipt['files'] = {p.name: sha256(p.read_bytes()).hexdigest() for p in out.iterdir() if p.is_file()}
        (out / 'receipt.json').write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
        print(json.dumps(dict(path=str(out / 'receipt.json'), status=receipt['status'], source_stable=receipt['source_unchanged_during_run'])))
    return 0 if receipt['status'] == 'PASS_SELECTED_POSTGRES_TESTS' and receipt['source_unchanged_during_run'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
