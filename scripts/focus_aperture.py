"""Finite-aperture focus controls with per-ray opaque-layer visibility.

Original deterministic synthetic scenes. Inverse depth and aperture radius
are dimensionless image-space quantities, not a calibrated camera model.
This omits diffraction, lens aberrations, transparency and sensor response.
"""
from __future__ import annotations

import cv2
import numpy as np
from photorecipelab.scene_core import srgb_to_linear, linear_to_srgb


def aperture_samples(count=128):
    """Equal-area disk quadrature with antipodal pairs and zero mean shift."""
    if type(count) is not int or count < 2 or count % 2:
        raise ValueError('Aperture sample count must be a positive even integer')
    i = np.arange(count//2, dtype=np.float64)
    radius = np.sqrt((i+.5)/(count//2))
    angle = i*np.pi*(3-np.sqrt(5))
    points = np.column_stack((radius*np.cos(angle), radius*np.sin(angle)))
    return np.vstack((points, -points))


def render_aperture(planes, depths, focus, radius, samples):
    """Composite linear-light premultiplied BGRA planes, then average rays.

    The first plane is the opaque background. Its reflected extension is a
    boundary convention; scene objects outside the image are transparent.
    Every plane uses the SAME aperture coordinate within an individual ray.
    """
    h, w = planes[0].shape[:2]
    total = np.zeros((h, w, 3), np.float64)
    for ax, ay in samples:
        ray = None
        for index, (plane, depth) in enumerate(zip(planes, depths)):
            shift = (depth-focus)*radius
            transform = np.float32([[1, 0, ax*shift], [0, 1, ay*shift]])
            shifted = cv2.warpAffine(plane, transform, (w, h), flags=cv2.INTER_LINEAR,
                borderMode=cv2.BORDER_REFLECT_101 if index == 0 else cv2.BORDER_CONSTANT)
            ray = shifted[..., :3] if ray is None else shifted[..., :3]+ray*(1-shifted[..., 3:])
        total += ray
    return (total/len(samples)).astype(np.float32)


def _display(radiance):
    return np.uint8(np.clip(linear_to_srgb(radiance)+.5, 0, 255))


def aperture_cases(seed=20261107, rays=128):
    """54 controls: two backgrounds, three widths/radii and noise/gain cases.

    Pinhole composition supplies an all-focus image and visible plane labels.
    Defocused inputs share aperture rays across all three depth planes, so
    visibility and background texture remain correlated during averaging.
    """
    h, w = 180, 264
    samples = aperture_samples(rays)
    yy, xx = np.mgrid[:h, :w]
    for kind in ('texture', 'flat'):
        for width in (2, 5, 11):
            rng = np.random.default_rng(seed)
            if kind == 'texture':
                background = cv2.GaussianBlur(rng.uniform(15, 240, (h, w, 3)).astype(np.float32), (0, 0), .8)
            else:
                background = np.repeat((180+20*xx/w+10*yy/h)[..., None], 3, axis=2).astype(np.float32)
            middle_mask = np.zeros((h, w), np.float32)
            front_mask = np.zeros_like(middle_mask)
            cv2.line(middle_mask, (25, 160), (220, 10), 1, width)
            cv2.ellipse(front_mask, (135, 80), (width*2, 43), -15, 0, 360, 1, -1)
            middle = np.full_like(background, (30, 80, 220))
            front = np.full_like(background, (60, 150, 50))
            front += cv2.GaussianBlur(rng.normal(0, 18, front.shape).astype(np.float32), (0, 0), .6)
            planes = [np.dstack((srgb_to_linear(background), np.ones((h, w), np.float32))),
                      np.dstack((srgb_to_linear(middle)*middle_mask[..., None], middle_mask)),
                      np.dstack((srgb_to_linear(front)*front_mask[..., None], front_mask))]
            truth = _display(render_aperture(planes, (-1, 0, 1), 0, 0, np.zeros((1, 2))))
            labels = np.where(front_mask > 0, 2, np.where(middle_mask > 0, 1, 0)).astype(np.uint8)
            for radius in (1.5, 3., 5.):
                clean = [_display(render_aperture(planes, (-1, 0, 1), focus, radius, samples)) for focus in (-1, 0, 1)]
                for noise, gain in ((0, 0), (3, 0), (0, .05)):
                    images = []
                    rng = np.random.default_rng(seed+1)
                    for index, frame in enumerate(clean):
                        image = frame.astype(np.float32)*(1+gain*(index-1))
                        if noise:
                            image += rng.normal(0, noise, image.shape)
                        images.append(np.uint8(np.clip(image+.5, 0, 255)))
                    yield f'aperture-{kind}-w{width}-r{radius:g}-n{noise}-g{gain:g}', truth, images, labels


def boundary_mask(labels, radius=5):
    """Native-pixel band around known visible depth transitions, not texture."""
    edge = np.zeros(labels.shape, np.uint8)
    edge[1:] |= labels[1:] != labels[:-1]
    edge[:-1] |= labels[:-1] != labels[1:]
    edge[:, 1:] |= labels[:, 1:] != labels[:, :-1]
    edge[:, :-1] |= labels[:, :-1] != labels[:, 1:]
    return cv2.dilate(edge, np.ones((2*radius+1, 2*radius+1), np.uint8))*255
