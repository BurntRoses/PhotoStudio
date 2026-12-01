#!/usr/bin/env python3
"""Reference reconstruction benchmark using licensed real photos, not real LR/HR pairs."""
import argparse
import json
from pathlib import Path
import resource
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'apps/engine'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--backend', choices=['cpu', 'mps', 'cuda'], default='cpu')
    parser.add_argument('--self-ensemble', action='store_true', help='Compare optional author-style x8 inference')
    parser.add_argument('--extended', action='store_true', help='Include licensed shelf and Prague detail')
    args = parser.parse_args()
    import cv2
    import numpy as np
    from PIL import Image, ImageDraw
    import torch
    from photorecipelab.editing import read_working, linear_to_srgb
    from photorecipelab.sample_packs import entry, folder
    from photorecipelab.resolution import build_edsr, tiled_inference, verified_model
    from photorecipelab.model_manager import sha256
    torch.set_num_threads(4)
    cv2.setNumThreads(4)
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    samples = [('lily-focus', 'lily-0001.jpg'), ('empa-museum', 'DSC_0422.NEF')]
    if args.extended:
        samples += [('devcam-shelf', 'shelf-0000.jpg'), ('prague-pan', 'prague-0001.png')]
    for pack_id, filename in samples:
        pack = entry(pack_id)
        source_path = folder(pack) / filename
        expected_sha = next(f['sha256'] for f in pack['files'] if f['name'] == filename)
        if sha256(source_path) != expected_sha:
            raise RuntimeError('Sample digest does not match licensed manifest: ' + filename)
        source, meta = read_working(source_path, 0)
        source = np.clip(linear_to_srgb(source), 0, 1)
        # Native center crop, dimensions divisible by 4, no reference upsampling.
        h, w = source.shape[:2]
        ch, cw = min(768, h // 4 * 4), min(1024, w // 4 * 4)
        y, x = (h-ch)//2, (w-cw)//2
        reference = source[y:y+ch, x:x+cw]
        Image.fromarray(np.uint8(reference*255+.5)).save(out / f'{pack_id}-reference.png')
        for scale in [2, 4]:
            # Pillow bicubic uses antialiasing for reduction, unlike plain cv2 INTER_CUBIC.
            low = np.stack([np.asarray(Image.fromarray(reference[..., c]).resize((cw//scale, ch//scale), Image.Resampling.BICUBIC)) for c in range(3)], axis=2)
            low = np.clip(low, 0, 1)
            path, item = verified_model(scale)
            model = build_edsr(scale)
            model.load_state_dict(torch.load(path, map_location='cpu', weights_only=True))
            model.eval().requires_grad_(False).to(args.backend)
            with torch.inference_mode():
                model(torch.zeros((1, 3, 32, 32), device=args.backend)).cpu()
            started = time.perf_counter()
            result = tiled_inference(low, model, scale, 192, args.backend)
            seconds = time.perf_counter() - started
            lanczos = cv2.resize(low, (cw, ch), interpolation=cv2.INTER_LANCZOS4)
            estimates = {'bicubic': cv2.resize(low, (cw, ch), interpolation=cv2.INTER_CUBIC),
                         'lanczos': lanczos, 'edsr': np.clip(result, 0, 1),
                         'default_mix': np.clip(result * .9 + lanczos * .1, 0, 1)}
            ensemble_seconds = None
            if args.self_ensemble:
                started = time.perf_counter()
                ensemble = tiled_inference(low, model, scale, 192, args.backend, 'x8')
                ensemble_seconds = time.perf_counter() - started
                estimates['x8_default_mix'] = np.clip(ensemble * .9 + lanczos * .1, 0, 1)
            del model
            border = 4 * scale
            expected = reference[border:-border, border:-border]
            luma = np.array([.299, .587, .114], np.float32)
            scores = {}
            for name, image in estimates.items():
                current = image[border:-border, border:-border]
                error = current - expected
                scores[name] = {'psnr_rgb_db': float(-10*np.log10(np.mean(error**2))),
                                'psnr_y_db': float(-10*np.log10(np.mean((error@luma)**2)))}
                Image.fromarray(np.uint8(np.clip(image*255+.5, 0, 255))).save(out / f'{pack_id}-x{scale}-{name}.png')
            sweep = []
            for strength in [.7, .8, .85, .9, 1.]:
                mixed = np.clip(result*strength + lanczos*(1-strength), 0, 1)[border:-border, border:-border]
                sweep.append({'strength':strength, 'psnr_rgb_db':float(-10*np.log10(np.mean((mixed-expected)**2)))})
            compare = Image.new('RGB', ((len(estimates)+1)*320, 350), '#202020')
            draw = ImageDraw.Draw(compare)
            # Same native 160px crop at 2x display scale for all columns.
            for i, (label, image) in enumerate([('Reference', reference), *estimates.items()]):
                cy, cx = (ch//2, cw//2) if pack_id != 'lily-focus' else (145, 320)
                crop = image[max(0,cy-80):cy+80, max(0,cx-80):cx+80]
                thumb = Image.fromarray(np.uint8(np.clip(crop*255+.5, 0, 255))).resize((320,320), Image.Resampling.NEAREST)
                compare.paste(thumb, (i*320, 30))
                draw.text((i*320+8, 8), label, fill='white')
            compare.save(out / f'{pack_id}-x{scale}-comparison.png')
            row = {'pack': pack_id, 'file': filename, 'source_sha256': next(f['sha256'] for f in pack['files'] if f['name']==filename),
                   'license': pack['license'], 'reference_crop_xywh': [x,y,cw,ch], 'source_decoder': meta,
                   'degradation': 'float RGB Pillow antialiased bicubic reduction; clipped 0..1', 'scale': scale,
                   'border_excluded': border, 'backend': args.backend, 'seconds': seconds, 'x8_seconds': ensemble_seconds, 'model_sha256': item['sha256'],
                   'scores': scores, 'strength_sweep': sweep}
            rows.append(row)
            print(pack_id, scale, seconds, scores, flush=True)
        if sha256(source_path) != expected_sha:
            raise RuntimeError('Original sample changed during benchmark: ' + filename)
    # A controlled sharp step exposes ringing independently of photo detail.
    steps = []
    for scale in [2,4]:
        path, _ = verified_model(scale)
        model = build_edsr(scale)
        model.load_state_dict(torch.load(path, map_location='cpu', weights_only=True))
        model.eval().requires_grad_(False).to(args.backend)
        low = np.full((96,144,3), .2, np.float32);low[:,72:] = .8
        lanczos = cv2.resize(low, (144*scale,96*scale), interpolation=cv2.INTER_LANCZOS4)
        for ensemble_mode in (['single', 'x8'] if args.self_ensemble else ['single']):
            candidate = tiled_inference(low, model, scale, 128, args.backend, ensemble_mode)
            scores = []
            for strength in [1.,.9,.8,0.]:
                image = (candidate*strength + lanczos*(1-strength))[16:-16,60*scale:84*scale]
                overshoot = np.maximum(np.maximum(.2-image,image-.8),0)
                scores.append({'strength':strength,'overshoot_max':float(overshoot.max()),
                               'overshoot_rms':float(np.sqrt(np.mean(overshoot**2)))})
            steps.append({'scale':scale,'ensemble':ensemble_mode,'levels':[.2,.8],'input_size':[144,96],
                          'measured_roi':'16:-16 rows, 60*scale:84*scale columns','scores':scores})
        del model
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024**2 if sys.platform=='darwin' else 1024)
    report = {'meaning': 'Controlled reductions of real photos; not real camera LR/HR pairs or proof of recovered ground-truth detail on arbitrary inputs',
              'torch': torch.__version__, 'backend': args.backend, 'peak_process_rss_mib': rss, 'rows': rows,
              'controlled_step_ringing':steps}
    (out / 'benchmark.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
