"""Original art direction and geometry for the miniature studio."""

import itertools
from math import cos, pi, radians, sin
from random import Random

from .geometry import Mesh

INK = "2a3450"
IVORY = "f7edcf"
CORAL = "f6784e"
LAMP = "ffe39c"
TEAL = "288899"
BRASS = "eeac50"

THEMES = ("sci-fi", "rural", "mountain", "city", "festival")
VIEWS = {"front": 0, "three-quarter": 38, "side": 90, "back": 180, "reverse": 180, "left": -90}
POSES = {
    "stand": (9, 9),
    "wave": (143, 14),
    "present": (68, 32),
    "reach": (55, 55),
    "walk": (20, 18),
}
EXPRESSIONS = ("smile", "neutral", "surprise", "focus")
MODELS = ("character", "station", "kettle")


def character(seed, outfit, expression, pose, left=None, right=None, mouth=None, forearms=None):
    m = Mesh()
    rnd = Random(seed)
    skin = rnd.choice(["f3b48b", "bb704b", "ffcc9a", "d99465"])
    hair = rnd.choice(["593336", "2b2534", "884133", "272b3e"])
    scarf = rnd.choice([CORAL, BRASS, "f9bc5b", "ee6953"])
    cloth = outfit.lstrip("#")
    # Raised collar, lined field jacket and a canvas apron.
    m.tube((0, 0.50, 0), (0, 1.16, 0), 0.30, IVORY, 0.245, 16)
    m.tube((0, 0.49, 0), (0, 0.90, 0), 0.32, cloth, 0.289, 16)
    m.box((0, 0.948, 0.258), (0.366, 0.319, 0.099), cloth)
    m.box((0, 0.76, 0.31), (0.278, 0.15, 0.023), cloth)
    m.box((0, 0.845, 0.313), (0.29, 0.023, 0.026), scarf)
    m.box((0.075, 0.78, 0.329), (0.076, 0.049, 0.009), IVORY)
    m.sphere((0, 1.146, 0), (0.324, 0.105, 0.313), scarf, 14)
    m.box((-0.24, 1.03, 0.187), (0.097, 0.24, 0.06), scarf, -0.4)
    m.box((0, 0.971, -0.272), (0.45, 0.505, 0.23), hair)
    m.box((0, 1.101, -0.390), (0.461, 0.19, 0.045), cloth)
    m.box((0, 0.98, -0.406), (0.106, 0.096, 0.024), BRASS)
    for side in (-1, 1):
        x = side * 0.145
        m.box((x, 1.07, 0.26), (0.047, 0.167, 0.11), cloth)
        m.sphere((x, 1.026, 0.313), (0.024, 0.019, 0.024), BRASS, 6)
        z = 0.104 * side if pose == "walk" else 0
        m.tube((x, 0.614, 0), (x, 0.19, z), 0.126, INK, 0.107)
        m.sphere((x, 0.134, z + 0.053), (0.133, 0.124, 0.193), hair)
        m.sphere((x, 0.068, z + 0.048), (0.14, 0.066, 0.20), scarf)
        m.box((x, 0.22, z + 0.112), (0.154, 0.03, 0.053), IVORY)
        # Arm swing and elbow flexion. Positive angle lifts the arm from the side.
        custom = left if side == 1 else right
        a = radians(custom if custom is not None else POSES[pose][0 if side == 1 else 1])
        reach = 0.94 if pose == "reach" else (0.68 if pose == "present" else 0.23)
        # Keep the forearm outside the head even when a hand is fully raised.
        bend = a + (0.12 if a > 1.4 else -0.03)
        a = min(a, radians(117))
        bend = (
            min(bend, radians(157))
            if forearms is None
            else radians(forearms[0 if side == 1 else 1])
        )
        shoulder = (0.305 * side, 1.05, 0)
        elbow = (side * (0.305 + 0.273 * sin(a)), 1.05 - 0.273 * cos(a), 0.063)
        length = 0.268 * (1 - reach**2) ** 0.5
        wrist = (
            elbow[0] + side * length * sin(bend),
            elbow[1] - length * cos(bend),
            elbow[2] + 0.268 * reach,
        )
        hand = (wrist[0] + side * 0.045 * sin(bend), wrist[1] - 0.062 * cos(bend), wrist[2] + 0.024)
        m.tube(shoulder, elbow, 0.116, IVORY, 0.10)
        m.sphere(shoulder, (0.114, 0.114, 0.114), IVORY, 8)
        m.sphere(elbow, (0.103, 0.106, 0.104), IVORY, 8)
        m.tube(elbow, wrist, 0.101, cloth, 0.079)
        m.tube(wrist, hand, 0.092, scarf, 0.089)
        m.sphere(hand, (0.094, 0.113, 0.104), skin, 8)
        m.sphere((hand[0] - 0.07 * side, hand[1], hand[2] + 0.042), (0.052, 0.076, 0.054), skin, 6)
        part = "left" if side == 1 else "right"
        m.mark(part + "Shoulder", shoulder)
        m.mark(part + "Wrist", wrist)
        m.mark(part + "Hand", hand)
        m.mark(part + "Elbow", elbow)
    # Face, layered bangs, cap and field light.
    m.sphere((0, 1.565, 0.018), (0.477, 0.438, 0.452), skin, 24)
    m.sphere((0, 1.60, -0.107), (0.506, 0.481, 0.405), hair, 18)
    for side in (-1, 1):
        x = side * 0.179
        m.sphere((side * 0.465, 1.522, 0.033), (0.084, 0.103, 0.084), skin, 8)
        m.sphere((side * 0.395, 1.74, 0.208), (0.097, 0.177, 0.115), hair, 8)
        pupil = 0.083 if expression == "surprise" else (0.042 if expression == "focus" else 0.066)
        m.sphere((x, 1.565, 0.429), (0.039, pupil, 0.024), INK, 10)
        m.sphere((x - 0.009, 1.585, 0.452), (0.013, 0.013, 0.008), IVORY, 8)
        m.sphere((x * 1.405, 1.478, 0.386), (0.06, 0.027, 0.022), "ec8869", 8)
        m.box(
            (x, 1.686 if expression != "surprise" else 1.728, 0.413),
            (0.103, 0.021, 0.023),
            hair,
            0.24 * side if expression == "focus" else -0.09 * side,
        )
    m.sphere((0, 1.51, 0.461), (0.045, 0.034, 0.033), skin, 8)
    opening = mouth if mouth is not None else (0.68 if expression == "surprise" else 0)
    if opening > 0.12:
        m.sphere((0, 1.42, 0.449), (0.046 + 0.022 * opening, 0.071 * opening, 0.015), hair, 10)
    else:
        delta = 0.029 if expression == "smile" else 0
        for i in (-1, 1):
            m.tube((0, 1.41, 0.443), (0.063 * i, 1.41 + delta, 0.438), 0.009, hair, n=6)
    for i in range(-2, 3):
        m.sphere(
            (i * 0.126, 1.839 + 0.017 * i, 0.378 - i * i * 0.021), (0.103, 0.109, 0.062), hair, 8
        )
    m.sphere((0, 1.92, -0.02), (0.526, 0.285, 0.504), cloth, 18)
    m.sphere((0, 1.871, 0.149), (0.562, 0.053, 0.533), cloth, 20)
    m.tube((0, 1.94, 0.465), (0, 1.94, 0.514), 0.102, BRASS, n=14)
    m.tube((0, 1.94, 0.513), (0, 1.94, 0.527), 0.074, LAMP, n=14)
    m.sphere((0, 2.192, -0.023), (0.063, 0.04, 0.063), scarf, 8)
    m.mark("badge", (0, 1.94, 0.528))
    return m.build()


def kettle(paint):
    """Fictional enamel pour-over vessel; dimensions are design geometry only."""
    m = Mesh()
    p = paint.lstrip("#")
    profile = [
        (0.015, 0.429, INK),
        (0.075, 0.491, BRASS),
        (0.111, 0.502, p),
        (0.709, 0.418, p),
        (0.851, 0.352, BRASS),
        (0.881, 0.349, INK),
        (0.915, 0.385, p),
        (0.984, 0.124, BRASS),
        (1.032, 0.056, INK),
        (1.111, 0.089, INK),
    ]
    for (a, r, c), (b, t, _) in itertools.pairwise(profile):
        m.tube((0, a, 0), (0, b, 0), r, c, t, 32)
    for i in range(3):
        m.tube((0, 0.18 + i * 0.052, 0), (0, 0.193 + i * 0.052, 0), 0.496 - 0.007 * i, IVORY, n=32)
    for i in range(6):
        m.box(
            (0, 0.315 + i * 0.067, 0.475 - 0.009 * i),
            (0.103 if not i % 2 else 0.055, 0.012, 0.024),
            BRASS,
        )
    tube = [
        (0.403, 0.237, 0.113),
        (0.573, 0.272, 0.087),
        (0.656, 0.368, 0.068),
        (0.721, 0.589, 0.053),
        (0.76, 0.76, 0.044),
        (0.824, 0.87, 0.044),
        (0.916, 0.925, 0.045),
        (1.02, 0.944, 0.051),
    ]
    for (x, y, r), (u, v, t) in itertools.pairwise(tube):
        m.tube((x, y, 0), (u, v, 0), r, BRASS, t, 16)
        m.sphere((x, y, 0), (r, r, r), BRASS, 10)
    m.tube((1.02, 0.944, 0), (1.026, 0.945, 0), 0.038, INK)
    handle = [(-0.352, 0.78), (-0.661, 0.76), (-0.771, 0.61), (-0.692, 0.298), (-0.437, 0.211)]
    for (x, y), (u, v) in itertools.pairwise(handle):
        m.tube((x, y, 0), (u, v, 0), 0.062, INK)
        m.sphere((u, v, 0), (0.063, 0.063, 0.063), INK, 8)
    m.mark("spout", (1.02, 0.944, 0))
    m.mark("handle", (-0.771, 0.61, 0))
    return m.build()


def station(seed, theme, season):
    m = Mesh()
    rnd = Random(seed)
    foliage, grass = {
        "spring": (["569770", "4a9783", "8cc389"], "97c578"),
        "summer": (["245568", "19716c", "279879"], "69ae78"),
        "autumn": (["dc6937", "f2a23f", "cf5338"], "dfab57"),
        "winter": (["92bcc1", "467586", "e1f0ed"], "cbdfe1"),
    }[season]
    # Modular floating island with a cutaway river, arched walkway and landing.
    m.box((0, -0.63, 0), (7.94, 0.77, 5.94), "6e5860")
    m.box((0, -0.35, 0), (8.12, 0.175, 6.12), "a67c68")
    m.box((0, -0.14, -0.708), (8, 0.28, 4.584), grass)
    m.box((0, -0.14, 2.81), (8, 0.28, 0.38), grass)
    m.box((0, -0.16, 2.10), (8.04, 0.094, 1.04), "379db9")
    for _ in range(27):
        m.box(
            (rnd.uniform(-3.6, 3.6), -0.106, rnd.uniform(1.66, 2.52)),
            (rnd.uniform(0.08, 0.51), 0.015, 0.017),
            "9ce2d7",
        )
    for i in range(11):
        m.box(
            (0.28, 0.098 + 0.103 * sin(i * pi / 10), 1.36 + i * 0.131),
            (0.91, 0.072, 0.12),
            "ca8655",
        )
    for x in (-0.216, 0.776):
        for z in (1.46, 2.015, 2.64):
            m.tube((x, -0.18, z), (x, 0.46, z), 0.044, INK)
            m.sphere((x, 0.49, z), (0.062, 0.063, 0.061), LAMP, 6)
        m.box((x, 0.35, 2.06), (0.051, 0.037, 1.25), BRASS)
    m.mark("bridge", (0.28, 0.20, 2.01))
    m.mark("river", (2.7, -0.11, 2.10))
    for i in range(12):
        x = (-1 if i < 6 else 1) * rnd.uniform(2.46, 3.68)
        z = -2.61 + (i % 6) * 0.718
        h = rnd.uniform(0.72, 1.78)
        m.tube((x, 0, z), (x, 0.49, z), 0.069, "834f41", n=6)
        if theme == "festival":
            m.sphere((x, 0.62, z), (0.314, 0.46, 0.314), "ee6a48", 8)
            m.tube((x, 1.07, z), (x, 1.33, z), 0.042, BRASS)
        else:
            for j in range(3):
                m.tube(
                    (x, h * 0.227 + j * h * 0.184, z),
                    (x, h * (0.69 + 0.184 * j), z),
                    h * (0.278 - 0.045 * j),
                    foliage[j],
                    0,
                    7,
                )
    for i in range(16):
        x = rnd.choice([-1, 1]) * rnd.uniform(1.12, 3.67)
        z = rnd.uniform(1.05, 1.42)
        m.sphere((x, 0.058, z), (0.135, 0.138, 0.124), rnd.choice([IVORY, grass, BRASS]), 6)
    if theme in ("sci-fi", "city"):
        # The docking aperture, wing, equipment bank and dish stay in world space.
        m.box((0, 0.14, -0.417), (4.25, 0.27, 2.895), INK)
        for x in (-1.62, 1.62):
            m.box((x, 0.995, -0.46), (0.321, 1.71, 2.26), CORAL)
            m.box((x, 1.11, -0.45), (0.401, 0.081, 2.286), IVORY)
        m.box((0, 1.15, -0.42), (3.28, 1.54, 2.14), IVORY)
        m.box((0, 1.369, -0.437), (3.56, 0.464, 2.245), "19496a")
        for i in range(11):
            x = -1.502 + i * 0.302
            m.box((x, 1.37, -0.436), (0.043, 0.471, 2.264), TEAL)
            if i % 3 == 0:
                m.box((x + 0.103, 1.35, -0.431), (0.108, 0.17, 2.258), LAMP)
        for side in (-1, 1):
            x = 1.795 * side
            m.box((x, 0.73, -0.46), (0.08, 0.497, 1.693), INK)
            for j in range(4):
                m.box((x + side * 0.059, 0.571 + j * 0.105, -0.46), (0.073, 0.032, 1.48), BRASS)
            for j in range(5):
                m.box((x, 1.392, j * 0.394 - 1.263), (0.081, 0.207, 0.229), LAMP if j % 2 else TEAL)
        for j in range(2):
            x = 0.801 if j else -0.801
            m.box((x, 0.687, -1.521), (1.311, 0.801, 0.434), TEAL)
            m.box((x, 0.687, -1.761), (1.239, 0.721, 0.089), INK)
            m.tube((x, 0.693, -1.719), (x, 0.693, -1.843), 0.289, BRASS, n=16)
            m.tube((x, 0.693, -1.84), (x, 0.693, -1.885), 0.231, INK, n=16)
            for k in range(3):
                m.box((x, 0.693, -1.901), (0.413, 0.034, 0.037), TEAL, k * pi / 3)
        m.mark("fan", (0.801, 0.693, -1.901))
        m.box((0, 1.991, -0.392), (3.84, 0.225, 2.69), INK)
        m.box((0, 2.107, -0.392), (3.67, 0.131, 2.49), IVORY)
        m.box((0.282, 0.826, 0.744), (0.942, 1.204, 0.318), CORAL)
        m.box((0.282, 0.787, 0.914), (0.695, 1.129, 0.058), INK)
        m.box((0.282, 1.132, 0.958), (0.53, 0.076, 0.032), LAMP)
        for i in range(4):
            m.box((-0.928, 0.57 + 0.105 * i, 0.713), (0.688, 0.048, 0.138), TEAL)
        for i in range(3):
            m.tube(
                (-1.201, 2.11 + i * 0.154, -0.514),
                (-1.201, 2.241 + i * 0.154, -0.514),
                0.381,
                [CORAL, INK, BRASS][i],
                n=16,
            )
        m.tube((-1.201, 2.48, -0.514), (-1.201, 3.356, -0.514), 0.062, INK)
        m.sphere((-1.201, 3.39, -0.514), (0.116, 0.116, 0.116), LAMP, 8)
        m.tube((0.64, 2.08, -0.5), (0.64, 2.683, -0.5), 0.079, INK)
        m.tube((0.64, 2.661, -0.5), (0.873, 2.961, -0.31), 0.103, TEAL, 0.761, 18)
        m.tube((0.873, 2.961, -0.31), (0.896, 2.993, -0.284), 0.686, IVORY, n=18)
        m.tube((0.64, 2.661, -0.5), (1.068, 3.214, -0.132), 0.046, BRASS)
        m.mark("beacon", (-1.201, 3.39, -0.514))
        m.mark("door", (0.282, 0.787, 0.944))
        if theme == "city":
            for i in range(7):
                x = -2.19 + i * 0.73
                h = rnd.randint(4, 10)
                m.box((x, h * 0.166, -2.39), (0.64, h * 0.332, 0.773), INK if i % 2 else TEAL)
                for j in range(h):
                    m.box(
                        (x, j * 0.332 + 0.11, -2.39), (0.651, 0.115, 0.79), LAMP if j % 3 else IVORY
                    )
    else:
        m.box((0, 0.772, -0.53), (3.29, 1.536, 2.416), IVORY)
        for i in range(12):
            m.box((-1.534 + i * 0.28, 0.77, -0.53), (0.045, 1.511, 2.45), "bd8354")
        for x in (-1.023, 0.979):
            m.box((x, 0.886, -0.535), (0.791, 0.696, 2.476), TEAL)
            m.box((x, 0.88, -0.53), (0.617, 0.543, 2.5), LAMP)
            m.box((x, 0.88, -0.53), (0.061, 0.549, 2.52), TEAL)
        m.box((0.151, 0.661, 0.73), (0.632, 1.26, 0.121), TEAL)
        m.sphere((0.322, 0.621, 0.811), (0.054, 0.057, 0.057), BRASS, 6)
        for i in (-1, 1):
            m.box((i * 0.918, 1.852, -0.511), (2.097, 0.176, 2.957), CORAL, -i * 0.41)
            for j in range(14):
                m.box(
                    (i * 0.94, 1.94, -1.879 + j * 0.212), (2.067, 0.082, 0.065), "cb553c", -i * 0.41
                )
        for side in (-1, 1):
            for j in (-1, 0, 1):
                z = -0.54 + j * 0.632
                m.box((side * 1.651, 0.96, z), (0.088, 0.594, 0.456), TEAL)
                m.box((side * 1.7, 0.96, z), (0.045, 0.474, 0.372), LAMP)
                m.box((side * 1.736, 0.96, z), (0.045, 0.474, 0.04), TEAL)
        m.box((-0.972, 2.186, -1.212), (0.321, 1.213, 0.374), INK)
        m.box((-0.972, 2.791, -1.212), (0.457, 0.096, 0.487), BRASS)
        m.mark("door", (0.151, 0.661, 0.73))
        m.mark("chimney", (-0.972, 2.791, -1.212))
        for j in range(5):
            m.box((0, 0.01, -2.211 - j * 0.15), (4.039, 0.124, 0.09), foliage[j % 3])
        if theme == "mountain":
            for x, h in [(-2.16, 2.7), (-0.9, 3.79), (0.941, 3.196), (1.91, 2.693)]:
                m.tube((x, -0.1, -2.15), (x, h, -2.15), 1.21, "526c86", 0, 6)
                m.tube((x, h * 0.75, -2.15), (x, h + 0.035, -2.15), 0.327, IVORY, 0, 6)
    return m.build()
