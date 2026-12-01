#!/usr/bin/env python3
"""SR noise-conditioning benchmark; controlled degradations, not optical LR/HR."""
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
    parser.add_argument('--backend', choices=['cpu', 'mps', 'cuda'], default='mps')
    args = parser.parse_args()
    import cv2
    import numpy as np
    from PIL import Image, ImageDraw
    import torch
    from photorecipelab.editing import read_working, linear_to_srgb
    from photorecipelab.model_manager import sha256
    from photorecipelab.resolution import build_edsr, tiled_inference, verified_model
    from photorecipelab.resolution_input import condition_input
    from photorecipelab.sample_packs import entry, folder
    torch.set_num_threads(4)
    cv2.setNumThreads(4)
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for scale in [2, 4]:
        weight, model_info = verified_model(scale)
        model = build_edsr(scale).eval().requires_grad_(False).to(args.backend)
        model.load_state_dict(torch.load(weight, map_location='cpu', weights_only=True))
        with torch.inference_mode(): model(torch.zeros((1, 3, 32, 32), device=args.backend)).cpu()
        for pack_id, filename in [('lily-focus', 'lily-0001.jpg'), ('empa-museum', 'DSC_0422.NEF'),
                                  ('prague-pan', 'prague-0001.png'), ('devcam-shelf', 'shelf-0000.jpg')]:
            pack = entry(pack_id)
            path = folder(pack) / filename
            before = sha256(path)
            assert before == next(f['sha256'] for f in pack['files'] if f['name'] == filename)
            photo, decoder = read_working(path, 0)
            photo = np.clip(linear_to_srgb(photo), 0, 1)
            h, w = photo.shape[:2]
            x, y = (w - 384)//2, (h - 256)//2
            reference = photo[y:y+256, x:x+384]
            low = np.stack([np.asarray(Image.fromarray(reference[..., c]).resize((384//scale, 256//scale),
                            Image.Resampling.BICUBIC)) for c in range(3)], axis=2)
            low = np.clip(low, 0, 1)
            border = 4 * scale
            expected = reference[border:-border, border:-border]
            def score(image):
                error = np.clip(image, 0, 1)[border:-border, border:-border] - expected
                return float(-10 * np.log10(np.mean(error.astype(np.float64)**2)))
            for kind, sigma in [('clean', 0), ('iid2', 2), ('iid5', 5), ('iid10', 10), ('correlated5', 5), ('jpeg60', 3)]:
                if kind == 'jpeg60':
                    ok, encoded = cv2.imencode('.jpg', np.uint8(low[..., ::-1] * 255 + .5), [cv2.IMWRITE_JPEG_QUALITY, 60])
                    assert ok
                    image = cv2.imdecode(encoded, cv2.IMREAD_COLOR)[..., ::-1].astype(np.float32) / 255
                else:
                    noise = np.random.default_rng(71).normal(0, 1, low.shape).astype(np.float32)
                    if kind == 'correlated5':
                        noise = cv2.GaussianBlur(noise, (5, 5), .7)
                        noise /= np.std(noise)
                    image = np.clip(low + noise * (sigma / 255), 0, 1)
                # Clean control deliberately applies 5DN too: expose detail loss
                # from enabling a noise filter on an already clean photograph.
                amount = 5 if kind == 'clean' else sigma
                conditioned, conditioning = condition_input(image, amount)
                started = time.perf_counter()
                nlm = cv2.fastNlMeansDenoising(np.uint16(image * 65535 + .5), [amount * 2 * 257],
                                              None, 7, 21, cv2.NORM_L1).astype(np.float32) / 65535
                nlm_seconds = time.perf_counter() - started
                scores, images = {}, {}
                for label, pixels in [('unconditioned', image), ('bilateral', conditioned), ('nlm16_l1', nlm)]:
                    started = time.perf_counter()
                    candidate = tiled_inference(pixels, model, scale, 192, args.backend)
                    interpolation = cv2.resize(pixels, (384, 256), interpolation=cv2.INTER_LANCZOS4)
                    result = candidate * .9 + interpolation * .1
                    scores[label] = {'psnr_rgb_db': score(result), 'inference_seconds': time.perf_counter() - started,
                                     'interpolation_psnr_db': score(interpolation)}
                    images[label] = result
                row = {'pack': pack_id, 'file': filename, 'license': pack['license'], 'source_sha256': before,
                       'decoder': decoder, 'reference_crop_xywh': [x, y, 384, 256], 'scale': scale,
                       'degradation': kind, 'added_noise_sigma_dn': sigma if kind != 'jpeg60' else None,
                       'conditioning': conditioning, 'reference_nlm': {'dtype': 'uint16', 'norm': 'L1', 'h_dn': amount * 2,
                           'template': 7, 'search': 21, 'seconds': nlm_seconds},
                       'seed': 71, 'border_excluded': border, 'model_sha256': model_info['sha256'], 'scores': scores}
                rows.append(row)
                print(pack_id, scale, kind, {k: round(v['psnr_rgb_db'], 4) for k, v in scores.items()}, flush=True)
                if kind in {'clean', 'iid5', 'jpeg60'}:
                    panel = Image.new('RGB', (4 * 384, 282), '#202020')
                    draw = ImageDraw.Draw(panel)
                    for i, (label, pixels) in enumerate([('Reference', reference), *images.items()]):
                        panel.paste(Image.fromarray(np.uint8(np.clip(pixels * 255 + .5, 0, 255))), (i * 384, 26))
                        draw.text((i * 384 + 8, 8), label, fill='white')
                    panel.save(out / f'{pack_id}-x{scale}-{kind}.png')
            assert sha256(path) == before
        del model
        if args.backend == 'mps': torch.mps.empty_cache()
    report = {'meaning': 'Controlled bicubic reduction plus explicit noise/JPEG; not real camera optical LR/HR or a commercial ranking',
              'backend': args.backend, 'torch': torch.__version__, 'opencv': cv2.__version__,
              'peak_process_rss_mib': resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024**2 if sys.platform == 'darwin' else 1024),
              'rows': rows}
    (out / 'benchmark.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf8')


if __name__ == '__main__': main()
