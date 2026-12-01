#!/usr/bin/env python3
"""Install fixed Restormer weights or inspect a candidate through the engine."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'apps/engine'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('models')
    sub.add_parser('install')
    run = sub.add_parser('run')
    run.add_argument('input', type=Path)
    run.add_argument('--output', type=Path, required=True)
    run.add_argument('--max-edge', type=int, default=1600, help='0 preserves original dimensions')
    run.add_argument('--tile', type=int, choices=[256,384,512], default=512)
    run.add_argument('--backend', choices=['auto','cpu','mps','cuda'], default='auto')
    run.add_argument('--strength', type=float, default=.65)
    run.add_argument('--stage', choices=['preview','render'], default='preview')
    args = parser.parse_args()
    from photorecipelab.blind_restoration import model_status, install_model
    if args.command == 'models':
        print(json.dumps(model_status(), ensure_ascii=False, indent=2))
    elif args.command == 'install':
        print(json.dumps(install_model(), ensure_ascii=False, indent=2))
    else:
        if not args.input.is_file():parser.error('Input photo does not exist')
        if not 0 <= args.max_edge <= 12000:parser.error('--max-edge must be 0–12000')
        if args.output.exists() and (not args.output.is_dir() or any(args.output.iterdir())):
            parser.error('--output must be a new or empty directory')
        from photorecipelab.operations import run_workflow
        from photorecipelab.task_control import task_context
        with task_context(lambda message: print(message, flush=True) if message else None):
            result = run_workflow('deblur', [args.input.resolve()], args.output.resolve(), args.max_edge,
                parameters={'mode':'restormer', 'strength':args.strength, 'restoration_stage':args.stage,
                            'restoration_tile':str(args.tile), 'restoration_backend':args.backend})
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
