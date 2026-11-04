#!/usr/bin/env python3
"""Portable entry point for disk reports and local browser cache review."""
import sys


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if args[:1] == ['quick']:
        from scripts.quick_report import main as quick_report
        return quick_report(args[1:])
    if args[:1] == ['cleanup']:
        from scripts.cleanup_executor import main as cleanup
        return cleanup(args[1:])
    from scripts.generate_report import main as disk_report
    return disk_report(args)


if __name__ == '__main__':
    raise SystemExit(main())
