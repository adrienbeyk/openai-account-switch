"""Plan, limits and reset times, answered by each provider's own tool.

Golden rule (learned from Scarlet, written fresh here): never read a token to
call a private API. Codex answers through `codex app-server`; Claude through
Claude Code's `get_usage` control request. Both send no model turn.

One login, one holder: a probe only ever runs with a login that nothing else
is using at that moment. Refreshed Codex logins are written back atomically.
"""
import base64
import json
import os
from pathlib import Path
import select
import shutil
import subprocess
import tempfile
import time
from .common import atomic, private_dir, read_json, write_json, SafetyError, locked

CACHE_TTL_ACTIVE = 300   # the account in use changes fast: recheck on open after 5 min
CACHE_TTL_OTHER = 3600   # saved accounts only change if used elsewhere
PROBE_TIMEOUT = 25


def now():
    return int(time.time())


def window(label, used, resets_at=None, minutes=None):
    try:
        used = max(0.0, min(100.0, float(used)))
    except (TypeError, ValueError):
        return None
    item = {'label': label, 'used': round(used, 1)}
    if isinstance(resets_at, (int, float)) and resets_at > 0:
        item['resets_at'] = int(resets_at / 1000 if resets_at > 1e12 else resets_at)
    elif isinstance(resets_at, str) and resets_at:
        try:
            from datetime import datetime
            item['resets_at'] = int(datetime.fromisoformat(resets_at.replace('Z', '+00:00')).timestamp())
        except ValueError:
            pass
    if minutes:
        item['minutes'] = int(minutes)
    return item


def window_label(minutes, fallback):
    if not minutes:
        return fallback
    if minutes <= 360:
        return '%dh' % max(1, round(minutes / 60))
    if 6 * 1440 <= minutes <= 8 * 1440:
        return 'Week'
    if minutes >= 1440:
        return '%dd' % round(minutes / 1440)
    return '%dh' % round(minutes / 60)


STALE_AFTER = 3 * 3600


def settle(windows, observed=None, at=None):
    """A window whose reset time has passed is known to be empty again.

    Without a reset time, a window older than its own length has also renewed.
    """
    at = at or now()
    out = []
    for w in windows or []:
        w = dict(w)
        expired = w.get('resets_at') and w['resets_at'] <= at
        if not w.get('resets_at') and observed and w.get('minutes') and observed + w['minutes'] * 60 <= at:
            expired = True
        if expired:
            w['used'] = 0.0
            w['renewed'] = True
            w.pop('resets_at', None)
        out.append(w)
    return out


def stale(observed, at=None):
    return not observed or (at or now()) - observed > STALE_AFTER


def plan_label(value):
    if not isinstance(value, str) or not value.strip():
        return ''
    known = {'free': 'Free', 'plus': 'Plus', 'pro': 'Pro', 'max': 'Max', 'team': 'Team',
             'enterprise': 'Enterprise', 'edu': 'Edu', 'go': 'Go', 'business': 'Business'}
    v = value.strip()
    return known.get(v.lower(), v.replace('_', ' ').title())


# ---------- cache -------------------------------------------------------------

class Cache:
    def __init__(self, path):
        self.path = Path(path)

    def load(self):
        try:
            data = read_json(self.path)
        except SafetyError:
            return {}
        return data if data.get('schema') == 1 else {}

    def get(self, provider, key):
        return self.load().get(provider, {}).get(key)

    def put(self, provider, key, entry):
        with locked(self.path.parent, wait=10, what='limits cache'):
            data = self.load() or {'schema': 1}
            data.setdefault(provider, {})[key] = entry
            write_json(self.path, data)

    def update(self, provider, key, change):
        """Read, change and save one entry under the cache lock, so updates are never lost."""
        with locked(self.path.parent, wait=10, what='limits cache'):
            data = self.load() or {'schema': 1}
            entry = data.setdefault(provider, {}).get(key) or {}
            change(entry)
            data[provider][key] = entry
            write_json(self.path, data)
            return entry

    def drop(self, provider, key):
        with locked(self.path.parent, wait=10, what='limits cache'):
            data = self.load()
            if key in data.get(provider, {}):
                del data[provider][key]
                write_json(self.path, data)


# ---------- line-oriented JSON child ------------------------------------------

def _converse(argv, env, cwd, first, on_message):
    """Write `first` lines, feed every JSON reply to on_message until it returns True.

    Reads the pipe directly and handles every complete line already received, so
    replies that arrive together are never left waiting in a buffer.
    """
    proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            env=env, cwd=cwd, bufsize=0)

    def send(obj):
        proc.stdin.write((json.dumps(obj) + '\n').encode())
        proc.stdin.flush()

    fd = proc.stdout.fileno()
    pending = b''
    try:
        for obj in first:
            send(obj)
        deadline = time.monotonic() + PROBE_TIMEOUT
        closed = False
        while time.monotonic() < deadline:
            while b'\n' in pending:
                line, pending = pending.split(b'\n', 1)
                try:
                    message = json.loads(line)
                except ValueError:
                    continue
                if isinstance(message, dict) and on_message(message, send):
                    return True
            if closed:
                break
            ready, _, _ = select.select([fd], [], [], 0.5)
            if not ready:
                if proc.poll() is not None:
                    closed = True
                continue
            chunk = os.read(fd, 65536)
            if not chunk:
                closed = True
                pending += b'\n'
            pending += chunk
        return False
    finally:
        try:
            proc.stdin.close()
        except OSError:
            pass
        proc.terminate()
        try:
            proc.wait(5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        proc.stdout.close()


def clean_env(drop):
    keep = ('HOME', 'USER', 'LOGNAME', 'PATH', 'SHELL', 'TMPDIR', 'LANG', 'LC_ALL', 'TERM')
    env = {k: v for k, v in os.environ.items() if k in keep}
    for k in drop:
        env.pop(k, None)
    env.setdefault('PATH', '/usr/bin:/bin:/usr/sbin:/sbin')
    return env


# ---------- Codex -------------------------------------------------------------

CODEX_CLI = (
    'Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex',
    'Contents/Resources/codex',
)


def codex_cli():
    for folder in ('/Applications', os.path.expanduser('~/Applications')):
        for app in ('ChatGPT.app', 'Codex.app'):
            for c in CODEX_CLI:
                path = os.path.join(folder, app, c)
                if os.access(path, os.X_OK):
                    return path
    raise SafetyError('The Codex app was not found.')


def parse_codex(limits, account):
    root = limits or {}
    snap = root.get('rateLimits') or (root.get('rateLimitsByLimitId') or {}).get('codex') or {}
    windows = []
    for key, fallback in (('primary', '5h'), ('secondary', 'Week')):
        w = snap.get(key)
        if isinstance(w, dict) and w.get('usedPercent') is not None:
            mins = w.get('windowDurationMins')
            item = window(window_label(mins, fallback), w['usedPercent'], w.get('resetsAt'), mins)
            if item:
                windows.append(item)
    windows.sort(key=lambda w: w.get('minutes') or 0)
    acct = (account or {}).get('account') or {}
    credits = snap.get('credits') or {}
    return {'plan': plan_label(snap.get('planType') or acct.get('planType')),
            'email': acct.get('email') if isinstance(acct.get('email'), str) else '',
            'windows': windows, 'unlimited': credits.get('unlimited') is True,
            'limited': bool(snap.get('rateLimitReachedType'))}


def jwt_expiry(token):
    """Expiry time of a JWT, read from its public claims. The token itself is not used."""
    try:
        seg = token.split('.')[1]
        seg += '=' * (-len(seg) % 4)
        return int(json.loads(base64.urlsafe_b64decode(seg)).get('exp') or 0)
    except (ValueError, IndexError, AttributeError, TypeError):
        return 0


def probe_codex(auth_file, read_only=False, workdir=None):
    """Ask app-server with this login. Returns (reading, refreshed_auth_bytes|None).

    read_only is for the login Codex itself is using: the copy has no refresh
    token, so the probe can read with the current access token but can never
    renew (rotate) the running app's login. Nothing is written back.
    """
    auth_file = Path(auth_file)
    before = auth_file.read_bytes()
    payload = before
    if read_only:
        try:
            data = json.loads(before)
            tokens = data['tokens']
        except (ValueError, KeyError, TypeError):
            return None, None
        if jwt_expiry(tokens.get('access_token') or '') < now() + 300:
            return None, None  # Needs a renewal: that is the running app's job.
        tokens['refresh_token'] = ''
        payload = json.dumps(data).encode()
    home = Path(tempfile.mkdtemp(prefix='.codex-probe-', dir=str(workdir or auth_file.parent.parent)))
    try:
        os.chmod(home, 0o700)
        atomic(home / 'auth.json', payload)
        env = clean_env(('OPENAI_API_KEY', 'CODEX_API_KEY'))
        env['CODEX_HOME'] = str(home)
        replies = {}

        def on_message(m, send):
            if m.get('id') == 1:
                send({'method': 'initialized'})
                send({'id': 2, 'method': 'account/rateLimits/read', 'params': {}})
                send({'id': 3, 'method': 'account/read', 'params': {}})
            elif m.get('id') in (2, 3):
                replies[m['id']] = m.get('result') if 'error' not in m else None
            return 2 in replies and 3 in replies

        _converse([codex_cli(), 'app-server', '-c', 'analytics.enabled=false'], env, str(home),
                  [{'id': 1, 'method': 'initialize', 'params': {
                      'clientInfo': {'name': 'account-switcher', 'version': '2.1'},
                      'capabilities': {'experimentalApi': True}}}], on_message)
        after = (home / 'auth.json').read_bytes() if (home / 'auth.json').exists() else payload
        refreshed = after if after != payload and not read_only else None
        if not replies.get(2):
            return None, refreshed
        return parse_codex(replies.get(2), replies.get(3)), refreshed
    finally:
        shutil.rmtree(home, ignore_errors=True)


def codex_rollout_reading(sessions, since=0):
    """Newest rate-limit snapshot Codex itself logged, if newer than `since`."""
    files = []
    for root, _, names in os.walk(sessions):
        for n in names:
            if n.endswith('.jsonl'):
                p = os.path.join(root, n)
                try:
                    files.append((os.path.getmtime(p), p))
                except OSError:
                    pass
    files.sort(reverse=True)
    for mtime, p in files[:40]:
        if mtime < since:
            break
        try:
            with open(p, 'rb') as f:
                size = f.seek(0, 2)
                f.seek(max(0, size - 1_500_000))
                tail = f.read().decode('utf-8', 'ignore')
        except OSError:
            continue
        last = None
        for line in tail.splitlines():
            if '"rate_limits"' not in line or '"used_percent"' not in line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            pay = d.get('payload') or {}
            rl = pay.get('rate_limits') or (pay.get('info') or {}).get('rate_limits')
            if isinstance(rl, dict) and isinstance(rl.get('primary'), dict) and rl['primary'].get('used_percent') is not None:
                last = (d.get('timestamp'), rl)
        if last:
            from datetime import datetime
            try:
                at = int(datetime.fromisoformat(str(last[0]).replace('Z', '+00:00')).timestamp())
            except ValueError:
                at = int(mtime)
            if at < since:
                return None
            windows = []
            for key, fallback in (('primary', '5h'), ('secondary', 'Week')):
                w = last[1].get(key)
                if isinstance(w, dict) and w.get('used_percent') is not None:
                    mins = w.get('window_minutes')
                    item = window(window_label(mins, fallback), w['used_percent'], w.get('resets_at'), mins)
                    if item:
                        windows.append(item)
            windows.sort(key=lambda w: w.get('minutes') or 0)
            return {'windows': windows, 'plan': plan_label(last[1].get('plan_type')), 'at': at}
    return None


# ---------- Claude ------------------------------------------------------------

def claude_cli(home):
    candidates = [home / '.local/bin/claude', Path('/opt/homebrew/bin/claude'), Path('/usr/local/bin/claude')]
    runtime = home / 'Library/Application Support/Claude/claude-code'
    if runtime.is_dir():
        found = sorted(runtime.glob('*/*/claude.app/Contents/MacOS/claude'), key=lambda p: p.stat().st_mtime, reverse=True)
        candidates += found
    for c in candidates:
        if os.access(c, os.X_OK):
            return str(c)
    raise SafetyError('Claude Code was not found on this Mac.')


def parse_claude(payload):
    if not isinstance(payload, dict) or payload.get('rate_limits_available') is False:
        return None
    rl = payload.get('rate_limits') or {}
    windows = []
    for key, label, mins in (('five_hour', '5h', 300), ('seven_day', 'Week', 10080)):
        w = rl.get(key)
        if isinstance(w, dict):
            used = w.get('utilization', w.get('percent', w.get('used_percent')))
            if used is not None:
                item = window(label, used, w.get('resets_at') or w.get('resetsAt'), mins)
                if item:
                    windows.append(item)
    if not windows:
        return None
    return {'plan': plan_label(payload.get('subscription_type') or rl.get('subscription_type')), 'windows': windows}


def probe_claude(cli, config_dir):
    env = clean_env(('ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN', 'CLAUDE_CODE_OAUTH_TOKEN'))
    env['CLAUDE_CONFIG_DIR'] = str(config_dir)
    reply = {}

    def on_message(m, send):
        if m.get('type') == 'control_response' and (m.get('response') or {}).get('request_id') == 'usage':
            reply['r'] = m['response']
            return True
        return False

    _converse([cli, '--print', '--input-format', 'stream-json', '--output-format', 'stream-json', '--verbose',
               '--strict-mcp-config', '--no-session-persistence'], env, str(config_dir),
              [{'type': 'control_request', 'request_id': 'init', 'request': {'subtype': 'initialize'}},
               {'type': 'control_request', 'request_id': 'usage', 'request': {'subtype': 'get_usage'}}], on_message)
    r = reply.get('r') or {}
    return parse_claude(r.get('response')) if r.get('subtype') != 'error' else None


def claude_auth_status(cli, config_dir):
    env = clean_env(('ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN', 'CLAUDE_CODE_OAUTH_TOKEN'))
    env['CLAUDE_CONFIG_DIR'] = str(config_dir)
    try:
        out = subprocess.run([cli, 'auth', 'status'], capture_output=True, text=True, env=env, timeout=20, cwd=str(config_dir))
        data = json.loads(out.stdout or '{}')
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return {}
    return data if isinstance(data, dict) else {}


def desktop_history(data_dir):
    """Claude Desktop's own usage samples, mapped org -> account through its folders."""
    p = Path(data_dir) / 'plan-usage-history.json'
    try:
        samples = json.loads(p.read_text()).get('samples', [])
    except (OSError, ValueError, AttributeError):
        return {}
    org_to_account = {}
    root = Path(data_dir) / 'claude-code-sessions'
    if root.is_dir():
        for acct in root.iterdir():
            if acct.is_dir():
                for org in acct.iterdir():
                    if org.is_dir():
                        org_to_account[org.name] = acct.name
    latest = {}
    for s in samples if isinstance(samples, list) else []:
        if isinstance(s, dict) and s.get('org') in org_to_account and isinstance(s.get('u'), dict):
            latest[org_to_account[s['org']]] = s
    result = {}
    for account, s in latest.items():
        u = s['u']
        windows = [w for w in (window('5h', u['fh'], None, 300) if 'fh' in u else None,
                               window('Week', u['sd'], None, 10080) if 'sd' in u else None) if w]
        if windows:
            result[account] = {'windows': windows, 'at': int(s.get('t', 0) / 1000)}
    return result


def sweep(folder, prefixes, older_than=3600):
    """Remove this app's own temporary folders left by a crash or a forced quit.

    They hold copies of logins, so they are removed rather than kept; anything
    younger than an hour may belong to a sign-in still in progress.
    """
    try:
        items = list(Path(folder).iterdir())
    except OSError:
        return
    for p in items:
        try:
            if p.name.startswith(prefixes) and p.is_dir() and not p.is_symlink() \
                    and time.time() - p.stat().st_mtime > older_than:
                shutil.rmtree(p)
        except OSError:
            continue
