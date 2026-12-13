"""No host changes or remote requests: verify the TEST transport gate fails closed."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

spec = importlib.util.spec_from_file_location('browser_transport_readiness', Path(__file__).parent/'integration/browser_transport_readiness.py')
transport = importlib.util.module_from_spec(spec)
spec.loader.exec_module(transport)


class Clock:
    def __init__(self): self.now = 0
    def monotonic(self): return self.now
    def sleep(self, seconds): self.now += seconds


def test_quiet_gate_restarts_after_changes_and_times_out_when_not_stable(monkeypatch):
    monkeypatch.setattr(transport, 'sys', SimpleNamespace(platform='linux'))
    clock = Clock()
    signature = lambda: 'old' if clock.now < .5 else 'new'
    receipt = transport.wait_network_quiet(signature=signature, clock=clock.monotonic, sleep=clock.sleep,
                                          quiet_seconds=1, timeout=3)
    assert receipt['status'] == 'QUIET' and receipt['signature'] == 'new'
    assert clock.now >= 1.5
    clock = Clock()
    with pytest.raises(RuntimeError, match='did not become quiet'):
        transport.wait_network_quiet(signature=lambda: str(clock.now), clock=clock.monotonic,
                                     sleep=clock.sleep, quiet_seconds=1, timeout=2)


@pytest.mark.parametrize('origin,port', [('https://aiflower.id.vn','443'),
    ('https://ai-flower-frontend-academic-demo.up.railway.app','443'),
    ('http://pilot.flower.test','1234'), ('https://pilot.flower.test','oops'),
    ('https://pilot.flower.test','١٢٣٤'), ('https://pilot.flower.test','01234'),
    ('https://pilot.flower.test','65536')])
def test_real_or_ambiguous_targets_are_rejected_before_any_request(monkeypatch, origin, port):
    def forbidden(*args, **kwargs): raise AssertionError('must not request this target')
    monkeypatch.setattr(transport.subprocess, 'run', forbidden)
    with pytest.raises(ValueError): transport.wait_browser_transport(origin,port)


def fake_edge(monkeypatch, *, bad_mime=False, html=None):
    clock, calls = Clock(), []
    monkeypatch.setattr(transport, 'time', SimpleNamespace(monotonic=clock.monotonic,sleep=clock.sleep))
    monkeypatch.setattr(transport, 'wait_network_quiet', lambda **kwargs: {'status':'QUIET'})
    responses = {
        '/frontend-health': ('text/plain', 'ok'),
        '/login': ('text/html', '<script type="module" src="/assets/main.js"></script><link rel="stylesheet" href="/assets/main.css"><link rel="stylesheet" href="https://fonts.googleapis.com/font">'),
        '/assets/main.js': ('text/html' if bad_mime else 'text/javascript','import{store}from"./StoreContext-test.js";'),
        '/assets/main.css': ('text/css', 'body{color:black}'),
        '/assets/StoreContext-test.js': ('application/javascript', 'export const store={};'),
    }
    if html is not None: responses['/login']=('text/html',html)
    def run(args, **kwargs):
        assert args[:2]==['curl','--disable'] and '--connect-to' in args and 'pilot.flower.test:443:127.0.0.1:1234' in args
        assert args[args.index('--proto')+1]=='=https'
        assert '--request' not in args and '--data' not in args and '--location' not in args
        url=args[-1];assert url.startswith('https://pilot.flower.test/')
        path=url.removeprefix('https://pilot.flower.test');calls.append(path)
        mime, body=responses[path]
        return SimpleNamespace(returncode=0,stdout=f'HTTP/2 200\r\nContent-Type: {mime}; charset=utf-8\r\n\r\n{body}'.encode())
    monkeypatch.setattr(transport.subprocess,'run',run)
    return calls


def test_built_entry_and_eager_module_are_checked_without_external_or_provider_calls(monkeypatch):
    calls=fake_edge(monkeypatch)
    receipt=transport.wait_browser_transport('https://pilot.flower.test','1234')
    assert receipt['status']=='READY'
    assert set(calls)=={'/frontend-health','/login','/assets/main.js','/assets/main.css','/assets/StoreContext-test.js'}
    assert len(calls)==5 and len(receipt['assets'])==5


def test_html_returned_as_javascript_never_passes_the_readiness_gate(monkeypatch):
    calls=fake_edge(monkeypatch,bad_mime=True)
    with pytest.raises(RuntimeError,match='did not pass'):
        transport.wait_browser_transport('https://pilot.flower.test','1234',timeout=.5)
    assert '/assets/main.js' in calls
    assert '/assets/StoreContext-test.js' not in calls


@pytest.mark.parametrize('html',[
    '<link rel="modulepreload" href="/assets/main.js">',
    '<script type="module" src="http://pilot.flower.test/assets/main.js"></script>',
    '<script type="module" src="/assets/../api/private.js"></script>',
    '<script type="module" src="https://pilot.flower.test/assets/../../api/private.js"></script>',
])
def test_preloads_downgrades_and_dot_paths_cannot_create_a_ready_app(monkeypatch,html):
    calls=fake_edge(monkeypatch,html=html)
    with pytest.raises(RuntimeError,match='did not pass'):
        transport.wait_browser_transport('https://pilot.flower.test','1234',timeout=.5)
    assert set(calls)=={'/frontend-health','/login'}


def test_partial_network_samples_reset_quiet_and_oversleep_cannot_pass_deadline(monkeypatch):
    monkeypatch.setattr(transport,'sys',SimpleNamespace(platform='linux'))
    clock=Clock()
    def sample():
        if clock.now < .75: raise FileNotFoundError('interface changed')
        return 'stable'
    receipt=transport.wait_network_quiet(signature=sample,clock=clock.monotonic,sleep=clock.sleep,
                                        quiet_seconds=.5,timeout=2)
    assert receipt['status']=='QUIET' and clock.now>=1.25
    clock=Clock()
    def oversleep(seconds):clock.sleep(seconds+1)
    with pytest.raises(RuntimeError,match='did not become quiet'):
        transport.wait_network_quiet(signature=lambda:'stable',clock=clock.monotonic,sleep=oversleep,
                                     quiet_seconds=.05,timeout=.2)


def test_slow_inventory_read_cannot_report_ready_past_the_deadline(monkeypatch):
    monkeypatch.setattr(transport,'sys',SimpleNamespace(platform='linux'))
    clock=Clock()
    calls=0
    def sample():
        nonlocal calls
        calls+=1
        if calls>1:clock.sleep(2)
        return 'stable'
    with pytest.raises(RuntimeError,match='did not become quiet'):
        transport.wait_network_quiet(signature=sample,clock=clock.monotonic,sleep=clock.sleep,
                                     quiet_seconds=.1,timeout=1)
