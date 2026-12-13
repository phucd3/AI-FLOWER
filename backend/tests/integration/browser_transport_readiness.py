"""Bounded GET-only readiness for synthetic loopback browser fixtures."""
from datetime import datetime, timezone
from hashlib import sha256
from html.parser import HTMLParser
from pathlib import Path
import json
import re
import subprocess
import sys
import time
from urllib.parse import urljoin, urlsplit


class EntryAssets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.assets = []
        self.entries = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "script" and a.get("type") == "module" and a.get("src"):
            self.entries.append(a['src'])
            self.assets.append((a["src"], "script"))
        if tag == "link" and a.get("rel") in {"stylesheet", "modulepreload"} and a.get("href"):
            self.assets.append((a["href"], "stylesheet" if a["rel"] == "stylesheet" else "script"))


def _network_signature():
    network = Path('/sys/class/net')
    if not network.is_dir():
        raise RuntimeError("Linux TEST network inventory unavailable")
    values = []
    for file in (Path('/proc/net/route'), Path('/proc/net/ipv6_route'), Path('/etc/resolv.conf')):
        values.append(file.read_bytes() if file.exists() else b'<absent>')
    for interface in sorted(network.iterdir()):
        values += [interface.name.encode(), (interface / 'operstate').read_bytes()]
    return sha256(b'\0'.join(values)).hexdigest()


def wait_network_quiet(*, signature=_network_signature, clock=time.monotonic, sleep=time.sleep,
                       quiet_seconds=2.0, timeout=12.0):
    if sys.platform != 'linux':
        return {'status': 'NOT_APPLICABLE_NON_LINUX_HOST'}
    start = since = clock()
    previous = None
    deadline = start + timeout
    while clock() < deadline:
        sleep(min(.25, max(0, deadline - clock())))
        if clock() >= deadline:
            break
        try:
            current = signature()
        except OSError:
            current = None  # An interface can disappear during the sample.
        sampled_at = clock()
        if sampled_at >= deadline:
            break
        if current is None or current != previous:
            previous, since = current, sampled_at
        if current is not None and sampled_at - since >= quiet_seconds:
            return {'status': 'QUIET', 'signature': current, 'quiet_seconds': quiet_seconds}
    raise RuntimeError("TEST host network did not become quiet before browser startup")


def wait_browser_transport(origin, port, *, timeout=20.0):
    target = urlsplit(origin)
    if origin not in {'https://pilot.flower.test', 'https://www.academic.test'} or not re.fullmatch(r'[1-9][0-9]{0,4}', str(port)) or not 1 <= int(port) <= 65535:
        raise ValueError("Only allowlisted synthetic loopback HTTPS fixtures are supported")
    started = datetime.now(timezone.utc).isoformat()
    deadline = time.monotonic() + timeout

    def fetch(path, expected):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError('TEST static readiness deadline reached')
        if not re.fullmatch(r'/[a-zA-Z0-9_./-]*', path) or any(part in {'.', '..'} for part in path.split('/')):
            raise ValueError("Unexpected TEST asset path")
        result = subprocess.run([
            'curl', '--disable', '--proto', '=https', '--noproxy', '*', '--insecure', '--silent', '--fail', '--max-time', str(min(2, remaining)),
            '--max-filesize', str(8 * 1024 * 1024), '--dump-header', '-',
            '--connect-to', f'{target.hostname}:443:127.0.0.1:{port}', origin + path,
        ], capture_output=True, timeout=min(3, remaining + .5))
        if result.returncode:
            raise RuntimeError('TEST static transport not ready')
        headers, body = result.stdout.split(b'\r\n\r\n', 1)
        if not re.match(rb'HTTP/[\d.]+ 200\b', headers):
            raise RuntimeError('TEST static response was not HTTP200')
        mime = next((line.split(b':', 1)[1].strip().decode().split(';')[0].lower()
                     for line in headers.split(b'\r\n') if line.lower().startswith(b'content-type:')), '')
        allowed = {'document': {'text/html'}, 'script': {'text/javascript', 'application/javascript'},
                   'stylesheet': {'text/css'}, 'health': {'text/plain'}}[expected]
        if mime not in allowed:
            raise RuntimeError('TEST static response has incorrect MIME')
        return body, {'path': path, 'mime': mime, 'bytes': len(body), 'sha256': sha256(body).hexdigest()}

    while time.monotonic() < deadline:
        try:
            _, health = fetch('/frontend-health', 'health')
            html, document = fetch('/login', 'document')
            parser = EntryAssets(); parser.feed(html.decode('utf-8'))
            if not parser.entries or any(urlsplit(urljoin(origin+'/login', entry)).netloc != target.netloc for entry in parser.entries):
                raise RuntimeError('TEST local entry module missing')
            queue = [(urljoin(origin + '/login', path), kind) for path, kind in parser.assets]
            reports, seen = [health, document], set()
            scripts = 0
            styles = 0
            while queue:
                url, kind = queue.pop(0)
                item = urlsplit(url)
                if item.netloc != target.netloc:
                    continue  # Do not contact fonts or providers.
                if item.scheme != target.scheme:
                    raise RuntimeError('TEST assets must retain HTTPS')
                if item.query or not item.path.startswith('/assets/'):
                    raise RuntimeError('TEST requires a built local asset graph')
                if item.path in seen:
                    continue
                seen.add(item.path)
                if len(seen) > 64:
                    raise RuntimeError('TEST static graph exceeded its bounded budget')
                body, report = fetch(item.path, kind); reports.append(report)
                if kind == 'stylesheet':
                    styles += 1
                if kind == 'script':
                    scripts += 1
                    for match in re.finditer(r'''\bfrom\s*["']([^"']+\.js)["']|\bimport\s*["']([^"']+\.js)["']''', body.decode('utf-8')):
                        queue.append((urljoin(url, match.group(1) or match.group(2)), 'script'))
            if not scripts or not styles:
                raise RuntimeError('TEST entry module or stylesheet missing')
            quiet = wait_network_quiet(timeout=min(12, max(0, deadline - time.monotonic())))
            receipt = {'status': 'READY', 'started': started, 'finished': datetime.now(timezone.utc).isoformat(),
                       'scope': 'SYNTHETIC_LOOPBACK_GET_ONLY_BEFORE_BROWSER_NOT_IMAGE_CERTIFICATION',
                       'origin': origin, 'assets': reports, 'network': quiet}
            print('TEST_BROWSER_TRANSPORT_READY ' + json.dumps(receipt), flush=True)
            return receipt
        except (RuntimeError, ValueError, subprocess.TimeoutExpired, UnicodeError):
            time.sleep(.25)
    raise RuntimeError('TEST index/assets/readiness did not pass before browser launch')
