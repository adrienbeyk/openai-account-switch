"""Stable JSON transport for AppKit; failures stay scoped to one provider."""
import argparse
import json
import signal
from pathlib import Path
import sys
from . import VERSION
from .common import SafetyError
from .providers.openai import OpenAI
from .providers.anthropic import Anthropic


def _stop(*_):
    # Cancel from the menu: unwind so sign-in helpers are stopped and staging is removed.
    raise SystemExit(130)


def main():
    signal.signal(signal.SIGTERM, _stop)
    parser = argparse.ArgumentParser(description='AI Subscription Manager: OpenAI and Anthropic accounts on one Mac')
    parser.add_argument('provider', choices=['openai', 'anthropic', 'version'])
    parser.add_argument('command', nargs='?', default='status', choices=['status', 'save', 'add', 'switch', 'sync-history', 'repair-projects', 'doctor', 'backup', 'verify-backup', 'undo', 'preflight', 'preflight-undo', 'preflight-login', 'usage', 'remove', 'login', 'side', 'close-side'])
    parser.add_argument('value', nargs='?')
    args = parser.parse_args()
    try:
        if args.provider == 'version':
            result = {'version': VERSION}
        elif args.provider == 'openai':
            resources = Path(__file__).resolve().parent.parent
            if (resources / 'bin').is_dir():
                resources = resources / 'bin'
            handler = OpenAI(resources)
            if args.command == 'status':
                result = handler.status()
            elif args.command == 'usage':
                result = handler.refresh_usage(force=bool(args.value), only=None if args.value in (None, 'all') else args.value)
            elif args.command == 'remove':
                result = handler.remove(args.value)
            elif args.command == 'login':
                result = handler.login()
            elif args.command == 'save' and not args.value:
                result = handler.save_live()
            elif args.command == 'side' and args.value:
                result = handler.open_side(args.value)
            elif args.command == 'close-side' and args.value:
                result = handler.close_side(args.value)
            else:
                result = handler.action(args.command, args.value)
        else:
            handler = Anthropic()
            if args.command in ('status', 'doctor'):
                result = handler.status()
            elif args.command in ('preflight', 'preflight-undo', 'preflight-login'):
                result = handler.preflight(args.value, recovery=args.command == 'preflight-undo', adding=args.command == 'preflight-login')
            elif args.command == 'add':
                result = handler.begin_login()
            elif args.command == 'sync-history':
                result = handler.sync_history()
            elif args.command == 'backup' and args.value:
                result = handler.make_backup(args.value)
            elif args.command == 'verify-backup':
                result = handler.verify_backup()
            elif args.command in ('save', 'switch') and args.value:
                result = getattr(handler, args.command)(args.value)
            elif args.command == 'undo':
                result = handler.undo()
            elif args.command == 'usage':
                result = handler.refresh_usage(force=bool(args.value), only=None if args.value in (None, 'all') else args.value)
            elif args.command == 'remove' and args.value:
                result = handler.remove(args.value)
            elif args.command == 'login' and args.value:
                result = handler.usage_login(args.value)
            elif args.command == 'side' and args.value:
                result = handler.open_side(args.value)
            elif args.command == 'close-side' and args.value:
                result = handler.close_side(args.value)
            else:
                raise SafetyError('Use Add Claude Account in the menu to sign in. Accounts are saved automatically.')
        print(json.dumps(result))
    except (SafetyError, OSError, ValueError) as error:
        # File contents, credentials, subprocess environments and tracebacks are never returned.
        message = str(error) if isinstance(error, SafetyError) else 'Local operation failed. Check file access and available space; original data is retained.'
        print(json.dumps({'error': message}))
        sys.exit(1)
