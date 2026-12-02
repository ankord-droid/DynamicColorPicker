"""Shared numerical routines for the Luma map and the lighting sphere."""
import numpy as np
from dcp_core import luma_lab2rgb, rgb2oklab, oklab2rgb, _lin, _gam


def chroma_limit(L, H, metric):
    """Maximum chroma along a hue ray at fixed lightness, scalar or array."""
    L, H = np.broadcast_arrays(np.clip(np.asarray(L, float), 0, 100),
                               np.asarray(H, float))
    angle = np.deg2rad(H)
    a, b = np.cos(angle), np.sin(angle)
    if metric == "rec601":
        y = L / 100
        # The Y'CbCr inverse is affine in chroma. Intersect the ray
        # with all six faces of the RGB cube, without channel clipping.
        d = np.stack([1.402 * b / 200,
                      (-0.344136 * a - 0.714136 * b) / 200,
                      1.772 * a / 200], -1)
        with np.errstate(divide="ignore", invalid="ignore"):
            limits = np.where(d > 1e-14, (1-y[..., None])/d,
                              np.where(d < -1e-14, -y[..., None]/d, np.inf))
        return np.maximum(0, np.min(limits, axis=-1))
    lo, hi = np.zeros_like(L), np.full_like(L, 200.)
    for _ in range(19):
        mid = (lo + hi) / 2
        rgb = luma_lab2rgb(np.stack([L, mid*a, mid*b], -1), metric)
        ok = np.all((rgb >= -1e-8) & (rgb <= 1+1e-8), axis=-1)
        lo, hi = np.where(ok, mid, lo), np.where(ok, hi, mid)
    return np.where((L <= 1e-8) | (L >= 100-1e-8), 0., lo)


def luma_color(L, C, H, metric, relative=False):
    L, C, H = np.broadcast_arrays(np.clip(np.asarray(L, float), 0, 100),
                                  np.maximum(0, np.asarray(C, float)),
                                  np.asarray(H, float))
    limit = chroma_limit(L, H, metric)
    C = np.clip(C, 0, 1)*limit if relative else np.minimum(C, limit)
    angle = np.deg2rad(H)
    rgb = luma_lab2rgb(np.stack([L, C*np.cos(angle), C*np.sin(angle)], -1), metric)
    return np.clip(rgb, 0, 1), C


def fit_oklab(lab):
    """Reduce only chroma if a perceptual mixture exits sRGB."""
    lab = np.asarray(lab, float).copy()
    lab[..., 0] = np.clip(lab[..., 0], 0, 1)
    rgb = oklab2rgb(lab)
    bad = np.any((rgb < -1e-7) | (rgb > 1+1e-7), axis=-1)
    if not np.any(bad):
        return np.clip(rgb, 0, 1)
    target = lab[bad].copy()
    lo, hi = np.zeros(len(target)), np.ones(len(target))
    for _ in range(16):
        mid = (lo + hi)/2
        v = target.copy()
        v[:, 1:] *= mid[:, None]
        c = oklab2rgb(v)
        ok = np.all((c >= -1e-7) & (c <= 1+1e-7), axis=-1)
        lo, hi = np.where(ok, mid, lo), np.where(ok, hi, mid)
    target[:, 1:] *= lo[:, None]
    rgb[bad] = oklab2rgb(target)
    return np.clip(rgb, 0, 1)


def orb_color(x, y, base, light, shadow, reflection, direction=(-.4, -.5),
              contrast=1., saturation=1., ambient=.15, mode="oklab"):
    """Artistic three-anchor shading, not a physical BRDF.
    Coordinates are screen-normalized; right/down are positive.
    The same function is used for painting and sampling.
    """
    x, y = np.broadcast_arrays(np.asarray(x, float), np.asarray(y, float))
    radius = np.maximum(1., np.hypot(x, y))
    x, y = x/radius, y/radius
    z = np.sqrt(np.maximum(0, 1-x*x-y*y))
    lx, ly = direction
    length = max(1., float(np.hypot(lx, ly)))
    lx, ly = lx/length, ly/length
    lz = np.sqrt(max(0, 1-lx*lx-ly*ly))
    d = x*lx + y*ly + z*lz
    lit = np.clip(d*max(0, contrast), 0, 1)
    dark = np.clip(-d*max(0, contrast), 0, 1)
    ref = np.clip(ambient, 0, 1) * (1-lit) * (0.25+0.75*(1-z)) * (0.5+0.5*dark)
    weights = np.stack([(1-lit-dark)*(1-ref), lit*(1-ref),
                        dark*(1-ref), ref], -1)
    colors = np.clip(np.asarray([base, light, shadow, reflection], float), 0, 1)
    if mode == "linear":
        rgb = np.clip(_gam(weights @ _lin(colors)), 0, 1)
        if abs(saturation-1) < 1e-9:
            return rgb
        lab = rgb2oklab(rgb)
    else:
        lab = weights @ rgb2oklab(colors)
    lab[..., 1:] *= max(0, saturation)
    return fit_oklab(lab)
