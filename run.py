#!/usr/bin/env python3
"""Portable entry point for targeted care, disk reports and local cleanup review."""
import sys


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8')
    args = sys.argv[1:] if argv is None else argv
    if not args or args[:1] == ['care']:
        from scripts.care_report import main as care_report
        return care_report(args[1:])
    if args[:1] == ['quick']:
        from scripts.quick_report import main as quick_report
        return quick_report(args[1:])
    if args[:1] == ['cleanup']:
        from scripts.cleanup_executor import main as cleanup
        return cleanup(args[1:])
    if args[:1] == ['daily']:
        from scripts.care_session import main as daily
        return daily(args[1:])
    if args[:1] == ['history']:
        import argparse
        import json
        from scripts.care_state import history_page
        parser = argparse.ArgumentParser(description='分页读取当前用户的本地操作回执。')
        parser.add_argument('--offset',type=int,default=0)
        parser.add_argument('--limit',type=int,default=50)
        page = parser.parse_args(args[1:])
        try:
            print(json.dumps(history_page(page.offset,page.limit), ensure_ascii=False))
            return 0
        except (ValueError, OSError) as exc:
            print(json.dumps({'error': str(exc)}, ensure_ascii=False), file=sys.stderr)
            return 1
    if args[:1] == ['pip-care']:
        from scripts.pip_care import main as pip_care
        return pip_care(args[1:])
    if args[:1] == ['organize']:
        from scripts.file_organizer import main as organize
        return organize(args[1:])
    from scripts.generate_report import main as disk_report
    return disk_report(args)


if __name__ == '__main__':
    raise SystemExit(main())
