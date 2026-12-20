#!/usr/bin/env python3
"""Caught Red-Handed: The Guilty Cat.

Pure-stdlib cartoon renderer: a tiny scanline rasterizer (ellipses,
polygons, thick polylines, a hand-defined stroke font) drawn at 2x and
box-downsampled for anti-aliasing, then encoded as PNG with zlib+struct.
No PIL, no network, deterministic.
"""
import math
import os
import struct
import sys
import zlib

W = H = 1024
SS = 2  # supersampling factor


def C(hexstr):
    h = hexstr.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def mix(a, b, t):
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


# ---------------------------------------------------------------- canvas
class Canvas:
    def __init__(self, w, h, ss=SS):
        self.w, self.h, self.ss = w, h, ss
        self.W, self.H = w * ss, h * ss
        self.px = bytearray(self.W * self.H * 3)

    def span(self, y, x0, x1, color):
        if y < 0 or y >= self.H:
            return
        x0 = max(0, x0)
        x1 = min(self.W - 1, x1)
        if x1 < x0:
            return
        n = x1 - x0 + 1
        off = (y * self.W + x0) * 3
        self.px[off:off + n * 3] = bytes(color) * n

    def rect(self, x, y, w, h, color):
        s = self.ss
        for yy in range(int(y * s), int((y + h) * s)):
            self.span(yy, int(x * s), int((x + w) * s) - 1, color)

    def vgrad(self, x, y, w, h, top, bottom):
        s = self.ss
        rows = int(h * s)
        for i in range(rows):
            self.span(int(y * s) + i, int(x * s), int((x + w) * s) - 1,
                      mix(top, bottom, i / max(1, rows - 1)))

    def ellipse(self, cx, cy, rx, ry, color):
        s = self.ss
        cx, cy, rx, ry = cx * s, cy * s, rx * s, ry * s
        y0, y1 = int(cy - ry), int(cy + ry)
        for yy in range(y0, y1 + 1):
            t = (yy - cy) / ry
            if abs(t) > 1:
                continue
            dx = rx * math.sqrt(1 - t * t)
            self.span(yy, int(cx - dx), int(cx + dx), color)

    def circle(self, cx, cy, r, color):
        self.ellipse(cx, cy, r, r, color)

    def polygon(self, pts, color):
        s = self.ss
        pts = [(x * s, y * s) for x, y in pts]
        ys = [p[1] for p in pts]
        y0, y1 = int(min(ys)), int(max(ys))
        n = len(pts)
        for yy in range(y0, y1 + 1):
            xs = []
            for i in range(n):
                x1, yy1 = pts[i]
                x2, yy2 = pts[(i + 1) % n]
                if (yy1 <= yy < yy2) or (yy2 <= yy < yy1):
                    xs.append(x1 + (yy - yy1) / (yy2 - yy1) * (x2 - x1))
            xs.sort()
            for i in range(0, len(xs) - 1, 2):
                self.span(yy, int(xs[i]), int(xs[i + 1]), color)

    def rot_ellipse(self, cx, cy, rx, ry, deg, color, steps=56):
        a = math.radians(deg)
        ca, sa = math.cos(a), math.sin(a)
        pts = []
        for i in range(steps):
            t = 2 * math.pi * i / steps
            ex, ey = rx * math.cos(t), ry * math.sin(t)
            pts.append((cx + ex * ca - ey * sa, cy + ex * sa + ey * ca))
        self.polygon(pts, color)

    def line(self, p1, p2, width, color):
        (x1, y1), (x2, y2) = p1, p2
        dx, dy = x2 - x1, y2 - y1
        L = math.hypot(dx, dy) or 1.0
        nx, ny = -dy / L * width / 2, dx / L * width / 2
        self.polygon([(x1 + nx, y1 + ny), (x2 + nx, y2 + ny),
                      (x2 - nx, y2 - ny), (x1 - nx, y1 - ny)], color)
        self.circle(x1, y1, width / 2, color)
        self.circle(x2, y2, width / 2, color)

    def polyline(self, pts, width, color):
        for i in range(len(pts) - 1):
            self.line(pts[i], pts[i + 1], width, color)

    def arc(self, cx, cy, rx, ry, a0, a1, width, color, steps=40):
        pts = []
        for i in range(steps + 1):
            t = math.radians(a0 + (a1 - a0) * i / steps)
            pts.append((cx + rx * math.cos(t), cy + ry * math.sin(t)))
        self.polyline(pts, width, color)

    def rounded_rect(self, x, y, w, h, r, color):
        self.rect(x + r, y, w - 2 * r, h, color)
        self.rect(x, y + r, w, h - 2 * r, color)
        for cx, cy in ((x + r, y + r), (x + w - r, y + r),
                       (x + r, y + h - r), (x + w - r, y + h - r)):
            self.circle(cx, cy, r, color)

    def outline_ellipse(self, cx, cy, rx, ry, width, color):
        self.arc(cx, cy, rx, ry, 0, 360, width, color, steps=72)

    def downsample(self):
        s, Wd, Hd = self.ss, self.w, self.h
        out = bytearray(Wd * Hd * 3)
        src = self.px
        stride = self.W * 3
        for y in range(Hd):
            for x in range(Wd):
                r = g = b = 0
                base = (y * s) * stride + x * s * 3
                for dy in range(s):
                    off = base + dy * stride
                    for dx in range(s):
                        o = off + dx * 3
                        r += src[o]; g += src[o + 1]; b += src[o + 2]
                n = s * s
                o = (y * Wd + x) * 3
                out[o] = r // n; out[o + 1] = g // n; out[o + 2] = b // n
        return bytes(out)


def write_png(path, w, h, rgb):
    raw = bytearray()
    stride = w * 3
    for y in range(h):
        raw.append(0)
        raw += rgb[y * stride:(y + 1) * stride]

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
           + chunk(b"IEND", b""))
    with open(path, "wb") as f:
        f.write(png)
    return len(png)


# ---------------------------------------------------------------- font
# Stroke glyphs on a 10 x 14 grid (y down). Each glyph: list of polylines.
def _o():
    pts = []
    for i in range(25):
        t = 2 * math.pi * i / 24
        pts.append((5 + 4.6 * math.cos(t), 7 + 7 * math.sin(t)))
    return [pts]


FONT = {
    "A": [[(0, 14), (5, 0), (10, 14)], [(2.2, 9.5), (7.8, 9.5)]],
    "B": [[(1, 0), (1, 14)], [(1, 0), (6, 0), (9, 3.5), (6, 7), (1, 7)],
          [(6, 7), (9.5, 10.5), (6, 14), (1, 14)]],
    "C": [[(9.5, 3), (5, 0), (1, 3.5), (1, 10.5), (5, 14), (9.5, 11)]],
    "D": [[(1, 0), (1, 14)], [(1, 0), (5.5, 0), (9.5, 7), (5.5, 14), (1, 14)]],
    "E": [[(9, 0), (1, 0), (1, 14), (9, 14)], [(1, 7), (7.5, 7)]],
    "F": [[(9, 0), (1, 0), (1, 14)], [(1, 7), (7.5, 7)]],
    "G": [[(9.5, 3), (5, 0), (1, 3.5), (1, 10.5), (5, 14), (9.5, 11),
           (9.5, 8), (6, 8)]],
    "H": [[(1, 0), (1, 14)], [(9, 0), (9, 14)], [(1, 7), (9, 7)]],
    "I": [[(5, 0), (5, 14)], [(2, 0), (8, 0)], [(2, 14), (8, 14)]],
    "J": [[(9, 0), (9, 11), (6, 14), (2, 14), (0.5, 11)]],
    "K": [[(1, 0), (1, 14)], [(9, 0), (1.5, 7)], [(3.5, 5.5), (9, 14)]],
    "L": [[(1, 0), (1, 14), (9, 14)]],
    "M": [[(0.5, 14), (0.5, 0), (5, 8), (9.5, 0), (9.5, 14)]],
    "N": [[(1, 14), (1, 0), (9, 14), (9, 0)]],
    "O": _o(),
    "P": [[(1, 14), (1, 0), (6.5, 0), (9.5, 3.5), (6.5, 7), (1, 7)]],
    "Q": _o() + [[(6, 10), (10, 14.5)]],
    "R": [[(1, 14), (1, 0), (6.5, 0), (9.5, 3.5), (6.5, 7), (1, 7)],
          [(5.5, 7), (9.5, 14)]],
    "S": [[(9, 3), (5, 0), (1.5, 3), (2, 6.5), (8, 8), (8.5, 11),
           (5, 14), (1, 11)]],
    "T": [[(0, 0), (10, 0)], [(5, 0), (5, 14)]],
    "U": [[(1, 0), (1, 10.5), (5, 14), (9, 10.5), (9, 0)]],
    "V": [[(0, 0), (5, 14), (10, 0)]],
    "W": [[(0, 0), (2.2, 14), (5, 5), (7.8, 14), (10, 0)]],
    "X": [[(0.5, 0), (9.5, 14)], [(9.5, 0), (0.5, 14)]],
    "Y": [[(0, 0), (5, 7), (10, 0)], [(5, 7), (5, 14)]],
    "Z": [[(0.5, 0), (9.5, 0), (0.5, 14), (9.5, 14)]],
    ".": [[(5, 13.4), (5, 14)]],
    ",": [[(5.5, 11.5), (4.5, 14.5)]],
    "!": [[(5, 0), (5, 9.5)], [(5, 13.4), (5, 14)]],
    "?": [[(2, 3), (5, 0), (8.5, 3), (5, 7.5), (5, 9.5)],
          [(5, 13.4), (5, 14)]],
    "'": [[(5.5, 0), (4.5, 3.5)]],
    "-": [[(2, 7), (8, 7)]],
}


def text_width(text, size):
    return len(text) * size * 0.82


def draw_text(cv, text, cx, cy, size, color, weight=None):
    """Centered bold stroke text. size = cap height in px."""
    weight = weight or size * 0.21
    adv = size * 0.82
    x = cx - adv * len(text) / 2
    sx, sy = size / 14 * 1.05, size / 14
    for ch in text.upper():
        if ch != " " and ch in FONT:
            for stroke in FONT[ch]:
                pts = [(x + gx * sx, cy - size / 2 + gy * sy)
                       for gx, gy in stroke]
                if ch in ".!?" and len(pts) == 2 and pts[0][1] > cy + size * 0.3:
                    cv.circle(pts[0][0], pts[0][1], weight * 0.62, color)
                else:
                    cv.polyline(pts, weight, color)
        x += adv


# ---------------------------------------------------------------- palette
INK = C("3a2417")
CREAM = C("fff3dd")
ORANGE = C("f59a3c")
ORANGE_D = C("d97a24")
ORANGE_XD = C("b85c14")
BELLY = C("ffe3b8")
PINK = C("f49bb4")
COFFEE = C("4a2410")
COFFEE_L = C("7a3f1c")
TEAL = C("17808a")
TEAL_D = C("0e5c66")


def paw_print(cv, cx, cy, scale, angle, color):
    a = math.radians(angle)
    ca, sa = math.cos(a), math.sin(a)

    def rot(dx, dy):
        return (cx + (dx * ca - dy * sa) * scale,
                cy + (dx * sa + dy * ca) * scale)

    p = rot(0, 6)
    cv.rot_ellipse(p[0], p[1], 13 * scale, 10 * scale, angle, color)
    for dx, dy in ((-15, -6), (-5, -11), (5, -11), (15, -6)):
        p = rot(dx, dy)
        cv.rot_ellipse(p[0], p[1], 5.5 * scale, 7.5 * scale, angle, color)


def draw_scene(cv, variant):
    cfg = VARIANTS[variant]
    # ---- room: warm wall + wooden table
    cv.vgrad(0, 0, W, 640, C("f7dfba"), C("eec493"))
    # wall clock: 7:05, morning coffee o'clock
    cv.circle(884, 148, 92, C("8a5a33"))
    cv.circle(884, 148, 78, C("fdf6e3"))
    for ang in range(0, 360, 30):
        a = math.radians(ang)
        cv.line((884 + 62 * math.cos(a), 148 + 62 * math.sin(a)),
                (884 + 72 * math.cos(a), 148 + 72 * math.sin(a)), 6, INK)
    cv.line((884, 148), (884, 96), 10, INK)          # minute hand ~1
    cv.line((884, 148), (846, 178), 13, INK)         # hour hand ~7
    cv.circle(884, 148, 10, C("c0392b"))
    # picture frame on wall (tiny fish = motive!)
    cv.rounded_rect(72, 64, 196, 150, 14, C("8a5a33"))
    cv.rounded_rect(86, 78, 168, 122, 10, C("fdf6e3"))
    cv.ellipse(160, 140, 52, 30, C("f2a65a"))           # fish body
    cv.polygon([(204, 140), (238, 114), (238, 166)], C("f2a65a"))
    cv.circle(132, 132, 6, INK)
    cv.arc(118, 146, 12, 9, -60, 80, 5, INK)
    # hanging plant top-left corner hint
    # table
    cv.vgrad(0, 640, W, H - 640, C("b97e46"), C("8a5527"))
    cv.rect(0, 634, W, 10, C("d69e5f"))
    for i, yy in enumerate((724, 812, 900)):
        cv.line((0, yy), (W, yy + 6), 5, C("9a6530"))
    for gx, gy, gl in ((120, 770, 180), (700, 760, 220), (260, 862, 260),
                       (820, 868, 150)):
        cv.arc(gx, gy, gl / 2, 12, 8, 172, 4, C("a06a34"))

    cat_x = cfg["cat_x"]          # head centre x
    head_y = 428
    # ---- soft shadows on table
    cv.ellipse(cat_x + 10, 872, 330, 52, C("7c4a20"))
    cv.ellipse(812, 812, 215, 38, C("7c4a20"))

    # (tail tucked behind body, out of frame)

    # ---- body
    cv.ellipse(cat_x, 716, 292, 238, ORANGE)
    cv.ellipse(cat_x - 6, 762, 178, 168, BELLY)
    # body stripes
    for sx, sy, ln in ((-262, 640, 66), (-272, 716, 58), (258, 648, 62)):
        cv.line((cat_x + sx, sy), (cat_x + sx + (ln if sx < 0 else -ln),
                                    sy + 26), 24, ORANGE_D)

    # ---- ears, flattened back in guilt (drawn before head)
    # left ear: tip far left, drooping
    cv.polygon([(cat_x - 150, 268), (cat_x - 348, 322), (cat_x - 322, 428),
                (cat_x - 196, 420)], ORANGE)
    cv.polygon([(cat_x - 178, 300), (cat_x - 316, 336), (cat_x - 300, 410),
                (cat_x - 206, 404)], PINK)
    # right ear
    cv.polygon([(cat_x + 150, 268), (cat_x + 348, 322), (cat_x + 322, 428),
                (cat_x + 196, 420)], ORANGE)
    cv.polygon([(cat_x + 178, 300), (cat_x + 316, 336), (cat_x + 300, 410),
                (cat_x + 206, 404)], PINK)

    # ---- head
    cv.ellipse(cat_x, head_y, 308, 262, ORANGE)
    # cheek fluff
    cv.polygon([(cat_x - 296, 470), (cat_x - 356, 548), (cat_x - 272, 560)],
               ORANGE)
    cv.polygon([(cat_x + 296, 470), (cat_x + 356, 548), (cat_x + 272, 560)],
               ORANGE)
    # ear edge definition (flattened ears must read against the head)
    cv.polyline([(cat_x - 348, 322), (cat_x - 322, 428)], 11, ORANGE_XD)
    cv.polyline([(cat_x + 348, 322), (cat_x + 322, 428)], 11, ORANGE_XD)
    # forehead stripes
    for dx, ln in ((-92, 74), (0, 92), (92, 74)):
        cv.line((cat_x + dx, 196), (cat_x + dx * 1.12, 196 + ln), 27,
                ORANGE_D)
    # muzzle
    cv.ellipse(cat_x, 556, 168, 104, BELLY)
    cv.ellipse(cat_x - 88, 540, 92, 72, BELLY)
    cv.ellipse(cat_x + 88, 540, 92, 72, BELLY)

    # ---- eyes: huge, tiny pupils darting toward the mug (guilt!)
    look = cfg["look"]  # pupil x offset
    for ex in (cat_x - 128, cat_x + 128):
        cv.ellipse(ex, 424, 82, 96, C("ffffff"))
        cv.outline_ellipse(ex, 424, 82, 96, 9, INK)
        cv.circle(ex + look, 436, 17, INK)               # tiny pupil
        cv.circle(ex + look + 6, 428, 6, C("ffffff"))
        # upper lid line, half-mast guilty
        cv.arc(ex, 424, 84, 98, 195, 345, 13, ORANGE_XD)
    # worried brows, slanting up to the middle
    cv.line((cat_x - 212, 316), (cat_x - 78, 276), 20, ORANGE_XD)
    cv.line((cat_x + 212, 316), (cat_x + 78, 276), 20, ORANGE_XD)

    # nose + small flat guilty mouth, slightly off-centre
    cv.polygon([(cat_x - 30, 522), (cat_x + 30, 522), (cat_x, 552)], PINK)
    cv.outline_ellipse(cat_x, 534, 31, 17, 5, C("d9708f"))
    cv.line((cat_x, 552), (cat_x, 568), 8, INK)
    cv.polyline([(cat_x - 52, 584), (cat_x - 34, 570), (cat_x - 16, 584),
                 (cat_x + 2, 570), (cat_x + 20, 584), (cat_x + 38, 570),
                 (cat_x + 54, 582)], 9, INK)
    # coffee droplet on chin — evidence!
    cv.circle(cat_x + 58, 628, 13, COFFEE)
    cv.polygon([(cat_x + 47, 622), (cat_x + 69, 622), (cat_x + 58, 596)],
               COFFEE)
    cv.circle(cat_x + 53, 624, 4, COFFEE_L)
    # blush
    cv.ellipse(cat_x - 216, 540, 44, 24, C("f6b183"))
    cv.ellipse(cat_x + 216, 540, 44, 24, C("f6b183"))
    # whiskers
    for sgn in (-1, 1):
        for dy, tilt in ((-26, -34), (2, -4), (30, 28)):
            cv.line((cat_x + sgn * 130, 548 + dy),
                    (cat_x + sgn * 330, 548 + dy + tilt), 6, C("a9713f"))

    if cfg.get("sweat"):
        # sweat drop flying off
        sx, sy = cat_x + 330, 300
        cv.circle(sx, sy + 26, 26, C("7ec8e3"))
        cv.polygon([(sx - 24, sy + 18), (sx + 24, sy + 18), (sx, sy - 42)],
                   C("7ec8e3"))
        cv.circle(sx - 8, sy + 20, 7, C("d8f2fb"))
    if cfg.get("halo"):
        # tilted, cracked halo of innocence
        cv.arc(cat_x + 16, 150, 128, 34, 8, 352, 17, C("f6c945"))
        cv.arc(cat_x + 16, 150, 128, 34, 8, 200, 17, C("ffd968"))
        cv.polyline([(cat_x + 104, 132), (cat_x + 90, 146),
                     (cat_x + 106, 158)], 6, C("b98a1e"))

    # ---- front leg NOT on mug: planted on table, toes spread
    cv.polyline([(cat_x - 168, 742), (cat_x - 196, 846)], 104, ORANGE)
    cv.ellipse(cat_x - 198, 862, 86, 46, ORANGE)
    for dx in (-44, 0, 44):
        cv.line((cat_x - 198 + dx, 838), (cat_x - 198 + dx, 884), 8,
                ORANGE_XD)

    # ---- coffee spill (before mug so mug sits in it)
    for ex, ey, erx, ery in ((828, 826, 168, 62), (716, 812, 84, 44),
                             (934, 812, 82, 46), (770, 856, 110, 42),
                             (896, 856, 104, 40), (664, 846, 46, 28)):
        cv.ellipse(ex, ey, erx, ery, COFFEE)
    cv.ellipse(834, 820, 150, 50, COFFEE_L)
    cv.ellipse(802, 808, 86, 27, C("96603a"))
    # splash droplets
    for dx, dy, r in ((662, 764, 13), (980, 748, 11), (1008, 852, 9),
                      (694, 888, 10), (910, 902, 8), (952, 700, 9),
                      (986, 668, 7)):
        cv.circle(dx, dy, r, COFFEE)
    # paw-print trail in / out of the spill: the getaway that wasn't
    paw_print(cv, 730, 848, 1.25, -24, C("2e1608"))
    paw_print(cv, 626, 876, 1.15, -38, COFFEE)
    paw_print(cv, 534, 892, 1.05, -30, COFFEE)

    # ---- tipped mug, lying on its side, mouth to the right
    mx, my = cfg["mug"]  # centre of mug body
    # handle (behind body, sticking up)
    cv.arc(mx - 6, my - 108, 74, 58, 180, 360, 30, TEAL_D)
    cv.arc(mx - 6, my - 108, 74, 58, 180, 360, 18, TEAL)
    # body: horizontal cylinder
    cv.polygon([(mx - 128, my - 104), (mx + 96, my - 88), (mx + 96, my + 88),
                (mx - 128, my + 104)], TEAL)
    cv.ellipse(mx - 128, my, 42, 104, TEAL_D)            # base
    cv.ellipse(mx - 140, my, 30, 84, C("0a4a52"))
    # stripe + highlight
    cv.polygon([(mx - 60, my - 100), (mx - 6, my - 96), (mx - 6, my + 96),
                (mx - 60, my + 100)], C("f6c945"))
    cv.polygon([(mx + 34, my - 92), (mx + 58, my - 90), (mx + 58, my + 90),
                (mx + 34, my + 92)], C("3fa7b3"))
    # mouth rim + coffee still inside
    cv.ellipse(mx + 96, my, 46, 88, C("eaf6f7"))
    cv.ellipse(mx + 100, my + 6, 36, 74, COFFEE)
    cv.ellipse(mx + 104, my - 22, 20, 34, COFFEE_L)
    # coffee dribbling from mouth to spill
    cv.polyline([(mx + 124, my + 58), (mx + 118, my + 112)], 17, COFFEE)
    cv.circle(mx + 117, my + 122, 11, COFFEE)

    # ---- the smoking gun: paw STILL resting on the mug
    if cfg["paw_on_mug"]:
        cv.polyline([(cat_x + 196, 724), (mx - 118, my - 66),
                     (mx - 34, my - 96)], 96, ORANGE)
        cv.ellipse(mx - 18, my - 102, 78, 44, ORANGE)
        for dx in (-42, 0, 42):
            cv.line((mx - 18 + dx, my - 128), (mx - 18 + dx, my - 86), 8,
                    ORANGE_XD)
        # coffee on the paw
        cv.ellipse(mx + 30, my - 72, 20, 11, COFFEE)
    else:
        # paw raised in "wasn't me" surrender
        cv.polyline([(cat_x + 220, 700), (cat_x + 330, 560)], 92, ORANGE)
        cv.ellipse(cat_x + 344, 532, 62, 70, ORANGE)
        for dx, dy in ((-38, -58), (0, -72), (38, -58)):
            cv.circle(cat_x + 344 + dx, 532 + dy, 19, ORANGE)
        cv.ellipse(cat_x + 344, 540, 26, 30, PINK)

    # ---- caption banner
    cv.rounded_rect(-30, 918, W + 60, 140, 42, INK)
    cap = min(cfg["cap_size"], 920 / (len(cfg["caption"]) * 0.82))
    draw_text(cv, cfg["caption"], W / 2, 972, cap, CREAM)


VARIANTS = {
    # A: paw on mug + sweat, deadpan denial
    "a": dict(cat_x=372, mug=(790, 694), look=38, sweat=True, halo=False,
              paw_on_mug=True, caption="IT FELL. I SAW NOTHING.",
              cap_size=56),
    # B: cracked halo, paw still on mug, gravity defence
    "b": dict(cat_x=372, mug=(790, 694), look=38, sweat=False, halo=True,
              paw_on_mug=True, caption="I WAS FRAMED. BY GRAVITY.",
              cap_size=56),
    # C: paws-up surrender, mug blamed
    "c": dict(cat_x=352, mug=(806, 700), look=-40, sweat=True, halo=False,
              paw_on_mug=False, caption="THE MUG STARTED IT.",
              cap_size=62),
    # D: halo + sweat + paw on mug, gravity defence (combined gag)
    "d": dict(cat_x=372, mug=(790, 694), look=38, sweat=True, halo=True,
              paw_on_mug=True, caption="I WAS FRAMED. BY GRAVITY.",
              cap_size=58),
}
DEFAULT = "d"


def main(argv):
    variant = os.environ.get("VARIANT", DEFAULT)
    out = os.environ.get("OUTPUT", "/output/entry.png")
    for a in argv[1:]:
        if a.startswith("--variant="):
            variant = a.split("=", 1)[1]
        elif a.startswith("--output="):
            out = a.split("=", 1)[1]
        elif not a.startswith("-"):
            out = a
    cv = Canvas(W, H)
    draw_scene(cv, variant)
    rgb = cv.downsample()
    d = os.path.dirname(os.path.abspath(out))
    os.makedirs(d, exist_ok=True)
    n = write_png(out, W, H, rgb)
    print(f"wrote {out} variant={variant} {W}x{H} {n} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
