#!/usr/bin/env python3
"""Install fixed EDSR weights or run the same workflow as POST /api/run."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'apps/engine'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('models')
    install = sub.add_parser('install')
    install.add_argument('--scale', type=int, choices=[2, 4], default=2)
    run = sub.add_parser('run')
    run.add_argument('input', type=Path)
    run.add_argument('--output', type=Path, required=True)
    run.add_argument('--scale', type=int, choices=[2, 4], default=2)
    run.add_argument('--max-edge', type=int, default=3200, help='Input edge; 0 preserves original dimensions')
    run.add_argument('--tile', type=int, choices=[128, 192, 256], default=192)
    run.add_argument('--backend', choices=['auto', 'cpu', 'mps', 'cuda'], default='auto')
    run.add_argument('--strength', type=float, default=.9)
    run.add_argument('--ensemble', choices=['single', 'x8'], default='single')
    run.add_argument('--stage', choices=['prepare', 'preview', 'render'], default='render')
    run.add_argument('--denoise', type=float, default=0., help='Optional float RGB bilateral colour-distance scale, 0–25 DN')
    run.add_argument('--denoise-method', choices=['bilateral', 'nlm16'], default='bilateral')
    run.add_argument('--input-encoding', choices=['srgb', 'linear'], default='srgb')
    args = parser.parse_args()
    from photorecipelab.resolution import model_status, install_model
    if args.command == 'models':
        print(json.dumps(model_status(), ensure_ascii=False, indent=2))
    elif args.command == 'install':
        print(json.dumps(install_model(args.scale), ensure_ascii=False, indent=2))
    else:
        if not args.input.is_file():
            parser.error('Input photo does not exist')
        if not 0 <= args.max_edge <= 12000:
            parser.error('--max-edge must be 0–12000')
        # An empty result directory avoids overwriting an input or another run.
        if args.output.exists() and (not args.output.is_dir() or any(args.output.iterdir())):
            parser.error('--output must be a new or empty directory')
        from photorecipelab.operations import run_workflow
        from photorecipelab.task_control import task_context
        with task_context(lambda message: print(message, flush=True) if message else None):
            result = run_workflow('super_resolution', [args.input.resolve()], args.output.resolve(), args.max_edge,
                parameters={'sr_scale': str(args.scale), 'sr_strength': args.strength, 'sr_tile': str(args.tile),
                            'sr_backend': args.backend, 'sr_input_encoding': args.input_encoding,
                            'sr_ensemble': args.ensemble, 'sr_stage': args.stage, 'sr_denoise': args.denoise,
                            'sr_denoise_method': args.denoise_method})
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
