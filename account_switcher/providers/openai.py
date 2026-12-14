"""Thin adapter. All Codex behavior remains in the proven bundled engine."""
import json
from pathlib import Path
import subprocess
from ..common import SafetyError, name_checked


class OpenAI:
    def __init__(self, resources):
        self.script = Path(resources) / 'codex-account-switch'

    def run(self, *args):
        result = subprocess.run(['/bin/zsh', str(self.script), *args], capture_output=True, text=True)
        if result.returncode:
            # The legacy engine supplies its own actionable errors; no auth dump.
            raise SafetyError((result.stderr or result.stdout).strip() or 'Codex operation failed.')
        return result.stdout.strip()

    def status(self):
        data = json.loads(self.run('list', '--json'))
        return dict(provider='openai', title='OpenAI · Codex', active=data.get('active', ''),
                    profiles=data.get('profiles', []), ready=True,
                    message='Local projects and chat history are preserved by the existing Codex engine.',
                    blockers=[], pending=False)

    def action(self, command, name=None):
        if command in ('save', 'add', 'switch', 'repair-projects'):
            name_checked(name)
            args = [command, name]
            if command == 'switch':
                args.append('--launch')
            return dict(message=self.run(*args))
        if command == 'doctor':
            return dict(message=self.run('doctor'))
        raise SafetyError('Unknown OpenAI action.')
