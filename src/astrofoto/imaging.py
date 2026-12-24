"""Image helpers. Floating arrays use RGB channel order and values in [0, 1]."""

import cv2 as cv
import numpy as np
import tifffile as tif
from PIL import Image, ImageCms

ICC = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
F = np.float32


def blur(a, s):
    return cv.GaussianBlur(a, (0, 0), s)


def lum(a):
    return cv.transform(a, np.array([[0.2126, 0.7152, 0.0722]], F))


def unit(a):
    return np.clip(a, 0, 1)


def smooth(a):
    b = unit(a)
    return b * b * (3 - 2 * b)


def linear(a):
    return np.where(a <= 0.04045, a / 12.92, ((a + 0.055) / 1.055) ** 2.4)


def srgb(a):
    a = np.maximum(a, 0)
    return np.where(a <= 0.0031308, 12.92 * a, 1.055 * a ** (1 / 2.4) - 0.055)


def crop(tiff, center, side):
    a = tif.memmap(tiff, mode="r")
    x, y = map(round, center[:2])
    h = side // 2
    if min(x, y, a.shape[1] - x, a.shape[0] - y) < h:
        raise ValueError(f"{tiff.name}: crop exceeds source dimensions")
    return a[y - h : y + h, x - h : x + h].astype(F) / 65535


def coords(n):
    return np.meshgrid(np.arange(n, dtype=F), np.arange(n, dtype=F))


def remap(a, x, y, method=cv.INTER_LANCZOS4):
    return cv.remap(
        a,
        x.astype(F, copy=False),
        y.astype(F, copy=False),
        method,
        borderMode=cv.BORDER_REFLECT_101,
    )


def pil_image(a):
    return Image.fromarray(np.rint(unit(a) * 255).astype(np.uint8))


def write16(path, a):
    tif.imwrite(
        path,
        np.rint(unit(a) * 65535).astype(np.uint16),
        photometric="rgb",
        iccprofile=ICC,
        metadata=None,
        software="astrofoto",
    )
    with tif.TiffFile(path) as t:
        p = t.pages[0]
        if p.dtype != np.uint16 or p.shape != a.shape or 34675 not in p.tags:
            raise ValueError(f"16-bit TIFF validation failed: {path}")
