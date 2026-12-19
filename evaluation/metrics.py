"""Geometry, appearance and unscaled crop alignment at source resolution."""
import math

from PIL import ImageChops, ImageStat


def align(scene, crop):
    """Find a translation without scaling. Reject poor full-region matches."""
    gray, sample = scene.convert("L"), crop.convert("L")
    w, h = sample.size
    dx, dy = scene.width - w, scene.height - h
    if min(dx, dy) < 0:
        raise ValueError("Reference exceeds the scene. Check pair direction.")
    # Score translations at a grid of interior pixels, then verify the whole crop.
    points = [((2*i+1)*w//12, (2*j+1)*h//12) for i in range(6) for j in range(6)]
    probes = [(x, y, sample.getpixel((x, y))) for x, y in points]
    pixels = gray.load()
    def error(offset):
        u, v = offset
        return sum(abs(pixels[u+x, v+y]-value) for x, y, value in probes)
    left, top = min(((x, y) for y in range(dy+1) for x in range(dx+1)), key=error)
    box = [left, top, left+w, top+h]
    mae = ImageStat.Stat(ImageChops.difference(gray.crop(box), sample)).mean[0]
    if mae > 6:
        raise ValueError(f"Could not verify an unscaled crop (mean gray error {mae:.2f})")
    return box, mae


def metrics(box, target, size):
    x, y, r, b = box
    X, Y, R, B = target
    for left, top, right, bottom in (box, target):
        if not (0 <= left < right <= size[0] and 0 <= top < bottom <= size[1]):
            raise ValueError("Invalid image rectangle")
    a = (r-x)*(b-y)
    t = (R-X)*(B-Y)
    overlap = max(0, min(r, R)-max(x, X))*max(0, min(b, B)-max(y, Y))
    return {"xyxy": box, "iou": overlap/(a+t-overlap), "target_coverage": overlap/t,
            "prediction_inside_target": overlap/a, "area_ratio": a/t,
            "width_ratio": (r-x)/(R-X), "height_ratio": (b-y)/(B-Y),
            "edge_offsets_px": [x-X, y-Y, r-R, b-B],
            "center_distance_diagonal": math.hypot(x+r-X-R,y+b-Y-B)/(2*math.hypot(*size))}


def raster_box(box, size):
    x, y, width, height = box
    w, h = size
    return [math.floor(x*w+1e-9), math.floor(y*h+1e-9),
            math.ceil((x+width)*w-1e-9), math.ceil((y+height)*h-1e-9)]


def visual_stats(image):
    """Native pixel scale, normalized RGB histogram and two directional gradients."""
    channels = image.convert("RGB").split()
    bins = [ch.point(lambda v: (v*6//256)*weight) for ch, weight in zip(channels, (36, 6, 1))]
    color = ImageChops.add(ImageChops.add(bins[0], bins[1]), bins[2]).histogram()
    gray = image.convert("L")
    w, h = gray.size
    gradients = []
    for dx, dy in ((1, 0), (0, 1)):
        if w <= dx or h <= dy:
            gradients.append(None)
            continue
        diff = ImageChops.difference(gray.crop((dx, dy, w, h)), gray.crop((0, 0, w-dx, h-dy)))
        hist = diff.histogram()
        cuts = (0, 1, 2, 4, 8, 16, 32, 64, 256)
        gradients.append([sum(hist[a:b]) for a, b in zip(cuts, cuts[1:])])
    stats = ImageStat.Stat(gray)
    return color, gradients, stats.mean[0], stats.stddev[0]


def histogram_overlap(first, second):
    left, right = sum(first), sum(second)
    return sum(min(a/left, b/right) for a, b in zip(first, second))


def appearance(image, reference_stats):
    color, gradients, mean, contrast = visual_stats(image)
    ref_color, ref_gradients, ref_mean, ref_contrast = reference_stats
    overlaps = [histogram_overlap(a, b) for a, b in zip(gradients, ref_gradients) if a and b]
    return {"color_overlap": histogram_overlap(color, ref_color),
            "gradient_overlap": sum(overlaps)/len(overlaps) if overlaps else None,
            "brightness_delta": mean - ref_mean, "contrast_delta": contrast - ref_contrast}
