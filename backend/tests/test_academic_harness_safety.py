from pathlib import Path
import runpy
from subprocess import CompletedProcess

import pytest


@pytest.fixture
def harness(monkeypatch):
    directory = Path(__file__).with_name('integration')
    monkeypatch.syspath_prepend(str(directory))
    return runpy.run_path(str(directory / 'run_academic_public.py'))


@pytest.mark.parametrize('key', ['RESEND_API_KEY', 'JWT_SECRET', 'FUTURE_TOKEN', 'FUTURE_CREDENTIAL'])
def test_startup_diagnostics_never_echo_secret_fields(harness, key):
    sentinel = 'synthetic-private-canary-not-a-real-credential'
    value = harness['startup_failure_summary']((f'RuntimeError: startup failed {key}={sentinel}').encode())
    assert value == {'error_classes': ['RuntimeError'], 'schema_not_ready': False}
    assert sentinel not in str(value) and key not in str(value)


def test_schema_diagnostic_only_exposes_a_fixed_boolean(harness):
    value = harness['startup_failure_summary'](b'RuntimeError: Database schema is not ready; missing table crm_private_detail')
    assert value == {'error_classes': ['RuntimeError'], 'schema_not_ready': True}
    assert 'crm_private_detail' not in str(value)


def test_successful_listing_proves_resource_absent(harness):
    def run(*args, **kwargs):
        assert args[:2] == ('network', 'ls')
        return CompletedProcess(args, 0, stdout=b'')
    assert harness['owns_test_resource'](run, 'network', 'academic-rc-0123456789-edge', '0123456789') is False


def test_successful_listing_finds_exact_owned_container(harness):
    name = 'academic-rc-0123456789-api'
    def run(*args, **kwargs):
        assert args[:2] == ('ps', '-a')
        return CompletedProcess(args, 0, stdout=(name + '\n').encode())
    assert harness['owns_test_resource'](run, 'container', name, '0123456789') is True


def test_daemon_error_cannot_masquerade_as_absence(harness):
    def run(*args, **kwargs):
        return CompletedProcess(args, 1, stdout=b'')
    with pytest.raises(RuntimeError, match='Cannot verify'):
        harness['owns_test_resource'](run, 'container', 'academic-rc-0123456789-api', '0123456789')


def test_unexpected_label_namespace_blocks_cleanup(harness):
    def run(*args, **kwargs):
        return CompletedProcess(args, 0, stdout=b'unrelated-container\n')
    with pytest.raises(RuntimeError, match='Unexpected labelled'):
        harness['owns_test_resource'](run, 'container', 'academic-rc-0123456789-api', '0123456789')


def test_out_of_scope_name_is_rejected_before_docker(harness):
    def run(*args, **kwargs):
        raise AssertionError('Out-of-scope Docker call')
    with pytest.raises(ValueError, match='outside'):
        harness['owns_test_resource'](run, 'container', 'unrelated-container', '0123456789')


def test_final_readback_includes_leftover_one_shot_jobs(harness):
    def run(*args, **kwargs):
        return CompletedProcess(args, 0, stdout=b'academic-rc-0123456789-bootstrap\n')
    assert harness['owned_test_resource_names'](run, 'container', '0123456789') == {'academic-rc-0123456789-bootstrap'}
