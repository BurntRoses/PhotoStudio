#!/usr/bin/env python3
"""Export public Studio parameter schema from the single Python definition.

Use --check in CI; never edit packages/contracts/parameters.json manually.
"""
from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'apps' / 'engine'))
from photorecipelab.parameters import get_parameter_schema, get_edit_schema  # noqa: E402

TARGET = ROOT / 'packages' / 'contracts' / 'parameters.json'


def export_text():
    return json.dumps({'schema_version':'1.1','methods':get_parameter_schema(),'edit':get_edit_schema()}, ensure_ascii=False, indent=2) + '\n'


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--check', action='store_true')
    args=parser.parse_args()
    expected=export_text()
    if args.check:
        if not TARGET.is_file() or TARGET.read_text(encoding='utf8') != expected:
            raise SystemExit('参数契约未同步，请执行 python scripts/export_contracts.py')
        print('Parameter contract matches backend definition')
    else:
        TARGET.parent.mkdir(parents=True,exist_ok=True)
        TARGET.write_text(expected, encoding='utf8')
        print('Updated',TARGET.relative_to(ROOT))


if __name__=='__main__':
    main()
