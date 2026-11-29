"""UST Course Vibe Match -- trailer generator.

Everything is generated here: narration (macOS TTS), music + SFX (numpy synthesis),
1080p animated frames (Pillow), burned-in subtitles and an .srt file.
Usage: python make_trailer.py OUT_DIR [--preview t1,t2,...]
"""
import hashlib, json, math, os, random, re, subprocess, sys, wave
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT = os.path.abspath(sys.argv[1])
PREVIEW = None
if len(sys.argv) > 3 and sys.argv[2] == "--preview":
    PREVIEW = [float(x) for x in sys.argv[3].split(",")]
os.makedirs(OUT, exist_ok=True)
W, H, FPS, SR = 1920, 1080, 30, 44100
VOICE, RATE = "Samantha", 186
rng = random.Random(7)

# ---------------------------------------------------------------- palette / fonts
BG = (10, 14, 30); INK = (238, 242, 255); DIM = (135, 146, 185); FAINT = (60, 70, 110)
AMBER = (255, 184, 76); TEAL = (64, 222, 214); PINK = (255, 106, 158); RED = (255, 86, 96)
GREEN = (112, 232, 152); VIOLET = (150, 130, 255)
CARD = (22, 29, 56); CARD2 = (30, 39, 74)
AV = "/System/Library/Fonts/Avenir Next.ttc"
HEI = "/System/Library/Fonts/STHeiti Medium.ttc"
DIN = "/System/Library/Fonts/Supplemental/DIN Alternate Bold.ttf"
AVI = {"bold": 0, "demi": 2, "med": 5, "reg": 7, "heavy": 8, "ital": 4}
_fc = {}


def F(kind, size):
    k = (kind, size)
    if k not in _fc:
        if kind == "din":
            _fc[k] = ImageFont.truetype(DIN, size)
        elif kind == "cjk":
            _fc[k] = ImageFont.truetype(HEI, size, index=0)
        else:
            _fc[k] = ImageFont.truetype(AV, size, index=AVI[kind])
    return _fc[k]


def clamp(x, a=0.0, b=1.0):
    return max(a, min(b, x))


def ease(x):
    x = clamp(x); return 1 - (1 - x) ** 3


def easeio(x):
    x = clamp(x); return x * x * (3 - 2 * x)


def back(x):
    x = clamp(x); c = 1.9
    return 1 + (c + 1) * (x - 1) ** 3 + c * (x - 1) ** 2


def P(t, s, d):
    return clamp((t - s) / d) if d > 0 else float(t >= s)


def mix(a, b, k):
    k = clamp(k); return tuple(int(a[i] + (b[i] - a[i]) * k) for i in range(3))


# ---------------------------------------------------------------- sprites
_LUT = {}


def put(c, spr, xy, a=1.0, s=1.0, anchor="mm"):
    """Alpha-composite sprite onto canvas c with opacity a and scale s."""
    if a <= 0.004 or s <= 0.02:
        return
    if abs(s - 1) > 0.004:
        spr = spr.resize((max(1, int(spr.width * s)), max(1, int(spr.height * s))), Image.BILINEAR)
    if a < 0.996:
        q = int(a * 100)
        lut = _LUT.setdefault(q, [int(v * q / 100) for v in range(256)])
        spr = spr.copy(); spr.putalpha(spr.getchannel("A").point(lut))
    x, y = xy
    if anchor[0] == "m": x -= spr.width / 2
    elif anchor[0] == "r": x -= spr.width
    if anchor[1] == "m": y -= spr.height / 2
    elif anchor[1] == "b": y -= spr.height
    x, y = int(round(x)), int(round(y))
    l, t_ = max(0, -x), max(0, -y)
    r, b = min(spr.width, W - x), min(spr.height, H - y)
    if r <= l or b <= t_:
        return
    if (l, t_, r, b) != (0, 0, spr.width, spr.height):
        spr = spr.crop((l, t_, r, b))
    c.alpha_composite(spr, (x + l, y + t_))


def tsp(s, f, fill=INK, pad=6):
    b = f.getbbox(s)
    im = Image.new("RGBA", (max(1, b[2] - b[0] + 2 * pad), max(1, b[3] - b[1] + 2 * pad)), (0, 0, 0, 0))
    ImageDraw.Draw(im).text((pad - b[0], pad - b[1]), s, font=f, fill=fill + (255,))
    return im


_TC = {}


def T(s, kind, size, fill=INK):
    k = (s, kind, size, fill)
    if k not in _TC:
        _TC[k] = tsp(s, F(kind, size), fill)
    return _TC[k]


def tokens(s):
    return re.findall(r"[　-〿一-鿿＀-￯]|[^\s　-〿一-鿿＀-￯]+|\s+", s)


def wrap(s, f, maxw):
    lines, cur = [], ""
    for tk in tokens(s):
        if tk.isspace():
            if cur: cur += " "
            continue
        trial = cur + tk
        if f.getlength(trial) > maxw and cur.strip():
            lines.append(cur.rstrip()); cur = tk
        else:
            cur = trial
    if cur.strip(): lines.append(cur.rstrip())
    return lines


def card(w, h, fill=CARD, radius=24, outline=None, ow=3, shadow=True, draw=None):
    m = 44 if shadow else 4
    im = Image.new("RGBA", (w + 2 * m, h + 2 * m), (0, 0, 0, 0))
    if shadow:
        ImageDraw.Draw(im).rounded_rectangle((m, m + 14, m + w, m + h + 14), radius, fill=(0, 0, 0, 160))
        im = im.filter(ImageFilter.GaussianBlur(18))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((m, m, m + w, m + h), radius, fill=fill + (255,),
                        outline=(outline + (255,)) if outline else None, width=ow)
    if draw: draw(d, m, m, im)
    return im


def glow(spr, radius=18, strength=1.6):
    m = radius * 3
    g = Image.new("RGBA", (spr.width + 2 * m, spr.height + 2 * m), (0, 0, 0, 0)); g.paste(spr, (m, m))
    g = g.filter(ImageFilter.GaussianBlur(radius))
    a = g.getchannel("A").point(lambda v: min(255, int(v * strength)))
    g.putalpha(a)
    return g


def pill(s, kind, size, fg, bg, padx=22, pady=10, outline=None):
    f = F(kind, size); b = f.getbbox(s)
    w, h = b[2] - b[0] + 2 * padx, b[3] - b[1] + 2 * pady
    def dr(d, x, y, im):
        d.text((x + padx - b[0], y + pady - b[1]), s, font=f, fill=fg + (255,))
    return card(w, h, fill=bg, radius=h // 2, outline=outline, shadow=False, draw=dr)


def grad_text(s, f, c1, c2):
    m = tsp(s, f, (255, 255, 255))
    g = np.zeros((m.height, m.width, 4), np.uint8)
    k = np.linspace(0, 1, m.width)[None, :, None]
    g[..., :3] = (np.array(c1) * (1 - k) + np.array(c2) * k).astype(np.uint8)
    g[..., 3] = np.array(m.getchannel("A"))
    return Image.fromarray(g, "RGBA")


# ---------------------------------------------------------------- background
def make_bg():
    y = np.linspace(0, 1, H)[:, None]; x = np.linspace(0, 1, W)[None, :]
    top, bot = np.array([7, 10, 24]), np.array([18, 20, 50])
    img = top * (1 - y[..., None]) + bot * y[..., None]
    img = np.broadcast_to(img, (H, W, 3)).copy()
    for cx, cy, col, r, s in [(0.15, 0.9, AMBER, 0.55, 0.10), (0.9, 0.1, VIOLET, 0.6, 0.10), (0.6, 0.6, TEAL, 0.5, 0.04)]:
        d = np.sqrt(((x - cx) * 1.78) ** 2 + (y - cy) ** 2)
        img += np.exp(-(d / r) ** 2)[..., None] * np.array(col) * s
    d = np.sqrt(((x - 0.5) * 1.3) ** 2 + (y - 0.5) ** 2)
    img *= (1 - 0.55 * np.clip(d - 0.25, 0, 1) ** 1.4)[..., None]
    img = np.clip(img, 0, 255).astype(np.uint8)
    return Image.fromarray(img, "RGB").convert("RGBA")


BASE = make_bg()
STARS = [(rng.uniform(0, W), rng.uniform(0, H), rng.uniform(0.6, 2.2), rng.uniform(0, 6.28), rng.uniform(4, 14))
         for _ in range(140)]


def stars(c, t, a=1.0):
    d = ImageDraw.Draw(c)
    for x, y, r, ph, sp in STARS:
        tw = 0.45 + 0.55 * math.sin(t * 1.3 + ph)
        col = mix(BG, (200, 210, 255), 0.55 * tw * a)
        xx = (x + t * sp) % W
        d.ellipse((xx - r, y - r, xx + r, y + r), fill=col + (255,))


# ---------------------------------------------------------------- script
# Each scene: list of (spoken text, subtitle text). Timing comes from the TTS audio.
SCRIPT = [
    ("night", [
        ("It's two A M.", "It's 2 a.m."),
        ("Add drop closes tomorrow.", "Add/drop closes tomorrow."),
        ("And you still can't decide... which course is actually right for you?",
         "And you still can't decide: which course is actually right for you?"),
    ]),
    ("noise", [
        ("The answers are out there, buried in three thousand student reviews.",
         "The answers are out there, buried in 3,000 student reviews."),
        ("Long, messy, in two languages... and they don't agree.",
         "Long, messy, in two languages, and they don't agree."),
        ("One says: webwork only.", "One says: “Webwork only.”"),
        ("Another says: really time consuming.", "Another says: “Really time consuming.”"),
        ("Same course. Who do you believe?", "Same course. Who do you believe?"),
    ]),
    ("reveal", [
        ("What if an A I could read every single review for you, and still show its work?",
         "What if an AI could read every single review for you, and still show its work?"),
        ("Meet U S T Course Vibe Match.", "Meet UST Course Vibe Match."),
    ]),
    ("pipeline", [
        ("A large language model read all three thousand and seventy reviews, across one hundred and fifty courses,",
         "A large language model read all 3,070 reviews across 150 courses,"),
        ("and turned each one into thirteen dimensions:", "and turned each one into 13 dimensions:"),
        ("workload, memorization, grading, group work, and more.",
         "workload, memorization, grading, group work, and more."),
    ]),
    ("evidence", [
        ("But we don't just trust it. Our rule: no quote, no label.",
         "But we don't just trust it. Our rule: no quote, no label."),
        ("Every rating must point to a student's exact words.",
         "Every rating must point to a student's exact words."),
        ("And if a review never mentions something, the answer is unknown, not low.",
         "And if a review never mentions something, the answer is “unknown”, not “low”."),
    ]),
    ("trial", [
        ("Then, we put the A I on trial.", "Then we put the AI on trial."),
        ("Keyword rules cross examined its answers.", "Keyword rules cross-examined its answers."),
        ("Teammates label a sample by hand.", "Teammates label a sample by hand."),
        ("And the classic models from our course tried to copy it.",
         "And the classic models from our course tried to copy it."),
        ("The best one scored a macro F 1 of only about point four.",
         "The best one scored a macro-F1 of only about 0.4."),
        ("Reading reviews is harder than it looks.", "Reading reviews is harder than it looks."),
    ]),
    ("result", [
        ("The result: four hundred and fifteen course and instructor profiles.",
         "The result: 415 course and instructor profiles."),
        ("Each one shows a score, how many reviews support it, and a warning when students disagree.",
         "Each one shows a score, how many reviews support it, and a warning when students disagree."),
        ("Like Calculus One. The workload? Manageable. Teaching and grading? Students are split.",
         "Like Calculus I. The workload? Manageable. Teaching and grading? Students are split."),
    ]),
    ("outro", [
        ("So tonight, you don't need forty seven tabs.", "So tonight, you don't need 47 tabs."),
        ("Open Vibe Match. Set how much workload you can handle.",
         "Open Vibe Match. Set how much workload you can handle."),
        ("Say what you want: no midterm, no final, a project.",
         "Say what you want: no midterm, no final, a project."),
        ("Get a ranked shortlist, with every match explained.",
         "Get a ranked shortlist, with every match explained."),
        ("And a heads up, when a course expects background knowledge.",
         "And a heads-up when a course expects background knowledge."),
        ("U S T Course Vibe Match. Know the vibe, before you enroll.",
         "UST Course Vibe Match. Know the vibe before you enroll."),
    ]),
]
PRE = {"night": 1.4, "reveal": 0.4, "outro": 0.5}
POST = {"noise": 0.6, "reveal": 1.4, "outro": 5.6, "result": 0.8}
GAP = 0.28


def read_wav(p):
    with wave.open(p) as w:
        a = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
        if w.getnchannels() == 2: a = a.reshape(-1, 2).mean(1)
    # trim leading/trailing silence
    nz = np.where(np.abs(a) > 0.01)[0]
    return a[max(0, nz[0] - 200): nz[-1] + 2000] if len(nz) else a


tts_dir = os.path.join(OUT, "tts"); os.makedirs(tts_dir, exist_ok=True)
scenes, t0 = [], 0.0
for si, (name, chunks) in enumerate(SCRIPT):
    t, cues, audio = PRE.get(name, 0.5), [], []
    for ci, (spoken, sub) in enumerate(chunks):
        key = hashlib.sha1(f"{VOICE}|{RATE}|{spoken}".encode()).hexdigest()[:16]
        p = os.path.join(tts_dir, f"{key}.wav")
        if not os.path.exists(p):
            subprocess.run(["say", "-v", VOICE, "-r", str(RATE), "-o", p, "--data-format=LEI16@44100", spoken], check=True)
        a = read_wav(p)
        cues.append((t, t + len(a) / SR, sub)); audio.append((t, a))
        t += len(a) / SR + GAP
    dur = t - GAP + POST.get(name, 0.7)
    scenes.append(dict(name=name, start=t0, dur=dur, cues=cues, audio=audio))
    t0 += dur
TOTAL = t0
print(f"total duration {TOTAL:.1f}s", [(s["name"], round(s["start"],1), [round(c[0],1) for c in s["cues"]]) for s in scenes], flush=True)

# ---------------------------------------------------------------- shared assets
SNIPPETS = [
    "Quite easy but a bit too much:)", "几个老师讲的都还行，不过我喜欢自学", "Very light 7 HW only",
    "weekly hw, but easy ko with ai", "英文口音ok，上堂會一齊做exmaple", "7 Webwork in total unlimited attempts",
    "中規中矩，有少少功課，一個星期一份，用大概兩個鐘頭完成", "每周周日都会有2h左右的作业，但可以用ai协助check",
    "I get overall 79% and get B+", "中规中矩的给分，平均就拿B，前1/4大概就是A-",
    "basic python野,對我一啲coding經驗都冇嘅人嚟講都好易上手", "影片講解得可清楚，也有字幕很方便",
    "It is a bit difficult to get the A range", "Really light compared to other computer courses",
    "只要认真学不偷懒可以拿A range", "Normal workload. 4 problem sets", "Absolute grading. Its fair enough.",
    "low workload if u hv programming background", "基本上每個禮拜一份hw，無限次機會",
    "Light workload But heavy memorization is needed.", "How he teaches kinda hard to understand because the accent",
    "No homework. Just 4 short non-cumulative quizzes.", "Pretty good. If lock in can probably get B range no problem.",
    "grading is fair", "Lab generally we get good grading.", "唔算太大 會有lab但係唔算難",
]


def review_card(text, w=400, fsize=27, fill=CARD, outline=None, tag=None, tagcol=DIM, stars_n=None):
    f = F("cjk", fsize); lines = wrap(text, f, w - 48)
    lh = int(fsize * 1.38); h = 70 + lh * len(lines) + 22
    sn = stars_n if stars_n is not None else rng.randint(2, 5)
    def dr(d, x, y, im):
        d.ellipse((x + 22, y + 20, x + 50, y + 48), fill=FAINT + (255,))
        d.text((x + 62, y + 22), tag or "student review", font=F("demi", 20), fill=tagcol + (255,))
        for k in range(5):
            cx = x + w - 34 - k * 22
            d.text((cx, y + 20), "★", font=F("cjk", 20), fill=(AMBER if (4 - k) < sn else FAINT) + (255,))
        for i, ln in enumerate(lines):
            d.text((x + 24, y + 66 + i * lh), ln, font=f, fill=INK + (255,))
    return card(w, h, fill=fill, outline=outline, draw=dr)


CARDS = []
for i, s in enumerate(SNIPPETS):
    spr = review_card(s, w=rng.choice([360, 400, 440]))
    spr = spr.rotate(rng.uniform(-7, 7), resample=Image.BICUBIC, expand=True)
    CARDS.append(spr)
# scatter positions on a jittered grid
POS = []
cols, rows = 6, 4
cells = [(c_, r_) for r_ in range(rows) for c_ in range(cols)]
rng.shuffle(cells)
for i in range(len(CARDS)):
    c_, r_ = cells[i % len(cells)]
    POS.append((180 + c_ * 312 + rng.uniform(-40, 40), 290 + r_ * 185 + rng.uniform(-30, 30)))

CODES = ["COMP1021", "MATH1013", "SOSC1662", "PHYS1112", "ACCT1010", "MATH1003", "LANG1002", "HUMA1000",
         "ECON1210", "LIFS1901", "CHEM1010", "ISOM2010", "COMP2011", "ELEC1100", "MGMT2110", "SOSC1960"]

DIMS = ["Topic", "Memorization", "Analytical demand", "Background needed", "Workload", "Reading", "Writing",
        "Group work", "Participation", "Teaching clarity", "Assessment difficulty", "Grading leniency",
        "Lecture recording"]
DCOL = [TEAL, PINK, AMBER, VIOLET, GREEN]


def chip(label, col, w=300, h=54, hot=False):
    def dr(d, x, y, im):
        d.ellipse((x + 18, y + h / 2 - 8, x + 34, y + h / 2 + 8), fill=col + (255,))
        d.text((x + 48, y + h / 2), label, font=F("demi", 25), fill=INK + (255,), anchor="lm")
    return card(w, h, fill=CARD2 if not hot else mix(CARD2, col, 0.35), radius=h // 2,
                outline=col if hot else None, shadow=True, draw=dr)


CHIPS = [chip(d, DCOL[i % 5]) for i, d in enumerate(DIMS)]
CHIPS_HOT = [chip(d, DCOL[i % 5], hot=True) for i, d in enumerate(DIMS)]
LOGO_TOP = T("UST COURSE", "demi", 54, DIM)
LOGO = grad_text("Vibe Match", F("heavy", 190), TEAL, PINK)
LOGO_GLOW = glow(LOGO, 26, 1.2)
TAGLINE = T("Know the vibe before you enroll.", "med", 44, INK)


def draw_logo(c, cx, cy, a, t, s=1.0):
    put(c, LOGO_GLOW, (cx, cy + 20 * s), a * (0.45 + 0.15 * math.sin(t * 2.2)), s)
    put(c, LOGO_TOP, (cx, cy - 120 * s), a, s)
    put(c, LOGO, (cx, cy + 20 * s), a, s)


# ---------------------------------------------------------------- scenes
def sc_night(c, t, sc):
    cu = sc["cues"]
    stars(c, t, 1)
    for i, code in enumerate(CODES):
        y = 120 + (i * 61) % 820
        x = (i * 397 + t * (18 + i % 5 * 6)) % (W + 400) - 200
        put(c, T(code, "din", 44, FAINT), (x, y), (0.12 if 120 < y < 470 and 380 < x < 1540 else 0.3) * ease(t / 1.5))
    # clock
    a = ease(P(t, 0.3, 0.8))
    clock = "02:00" if int(t * 2) % 2 == 0 else "02 00"
    put(c, glow(T("02:00", "din", 230, AMBER), 30, 1.0) if "g" not in _TC else _TC["g"], (W / 2, 250), a * 0.5)
    _TC.setdefault("g", glow(T("02:00", "din", 230, AMBER), 30, 1.0))
    put(c, T(clock, "din", 230, AMBER), (W / 2, 250), a)
    put(c, T("AM", "demi", 40, AMBER), (W / 2 + 330, 300), a)
    # deadline pill
    a2 = ease(P(t, cu[1][0], 0.5))
    left = max(0, 22 * 3600 - (t - cu[1][0]) * 1)
    hh, mm, ss = int(left // 3600), int(left % 3600 // 60), int(left % 60)
    put(c, pill(f"ADD/DROP CLOSES IN  {hh:02d}:{mm:02d}:{ss:02d}", "demi", 30, INK, mix(BG, RED, 0.55), outline=RED),
        (W / 2, 425), a2, 0.9 + 0.1 * back(P(t, cu[1][0], 0.5)))
    # browser window with exploding tabs
    a3 = ease(P(t, cu[1][0] + 0.4, 0.6))
    if a3 > 0:
        bx, by, bw, bh = 260, 500, 1400, 260
        lay = Image.new("RGBA", (bw + 4, bh + 4), (0, 0, 0, 0)); d = ImageDraw.Draw(lay)
        d.rounded_rectangle((0, 0, bw, bh), 18, fill=(18, 24, 48, 255), outline=FAINT + (255,), width=2)
        n = int(1 + 46 * easeio(P(t, cu[1][0] + 0.6, cu[2][1] - cu[1][0] - 1.0)))
        tw = (bw - 40) / n
        for k in range(n):
            x0 = 20 + k * tw
            d.rounded_rectangle((x0, 16, x0 + tw - 4, 62), 8, fill=(CARD2 if k != n - 1 else mix(CARD2, TEAL, .4)) + (255,))
            if tw > 110:
                d.text((x0 + 12, 39), CODES[k % len(CODES)] + " review", font=F("med", 18), fill=DIM + (255,), anchor="lm")
        for k in range(4):
            d.rounded_rectangle((40, 100 + k * 36, 40 + [900, 1200, 700, 1000][k], 118 + k * 36), 9, fill=FAINT + (255,))
        d.text((bw - 30, bh - 30), f"{n} tabs open", font=F("demi", 26), fill=(AMBER if n > 30 else DIM) + (255,), anchor="rb")
        put(c, lay, (bx, by), a3, anchor="lt")
    # typed question
    q = "Which course is actually right for me?"
    s0, s1 = cu[2][0] + 1.3, cu[2][1] - 0.2
    k = int(len(q) * P(t, s0, s1 - s0))
    if k > 0:
        f = F("bold", 70); fw = f.getlength(q)
        put(c, T(q[:k], "bold", 70), (W / 2 - fw / 2, 860), 1, anchor="lm")
        if int(t * 2.5) % 2 == 0 or k < len(q):
            x = W / 2 - fw / 2 + f.getlength(q[:k]) + 12
            ImageDraw.Draw(c).rectangle((x, 822, x + 6, 900), fill=TEAL + (255,))


VS_A = review_card("Webwork only", w=560, fsize=46, outline=TEAL, tag="MATH1013 · workload", tagcol=TEAL, stars_n=5)
VS_B = review_card("suggest using AI to help you do the prob sets because its really time consuming", w=640, fsize=40,
                   outline=PINK, tag="MATH1013 · workload", tagcol=PINK, stars_n=2)
DARK = Image.new("RGBA", (W, H), BG + (200,))


def sc_noise(c, t, sc):
    cu = sc["cues"]; stars(c, t, 0.6)
    span = cu[1][1] - 0.2
    n = len(CARDS)
    for i in range(n):
        st = 0.1 + i * span / n
        p = P(t, st, 0.45)
        if p <= 0: continue
        x, y = POS[i]
        shake = 3 * math.sin(t * 9 + i) * P(t, cu[1][0], 0.3) * (1 - P(t, cu[2][0], 0.3))
        put(c, CARDS[i], (x + shake, y + 70 * (1 - ease(p))), ease(p), 0.92 + 0.08 * back(p))
    # counter
    cnt = int(3070 * easeio(P(t, 0.1, span)))
    if t > 0.1:
        put(c, T(f"{cnt:,}", "din", 110, AMBER), (90, 105), 1, anchor="lm")
        put(c, T("student reviews", "demi", 34, INK), (100 + F("din", 110).getlength(f"{cnt:,}") + 10, 118), 1, anchor="lm")
    # versus moment
    dk = ease(P(t, cu[2][0] - 0.2, 0.4))
    if dk > 0:
        put(c, DARK, (0, 0), dk, anchor="lt")
        pa, pb = P(t, cu[2][0], 0.5), P(t, cu[3][0], 0.5)
        put(c, VS_A, (W * 0.27, 520 + 40 * (1 - ease(pa))), ease(pa), 0.9 + 0.1 * back(pa))
        put(c, VS_B, (W * 0.71, 520 + 40 * (1 - ease(pb))), ease(pb), 0.9 + 0.1 * back(pb))
        pv = P(t, cu[3][0] + 0.3, 0.4)
        put(c, T("VS", "heavy", 110, AMBER), (W * 0.485, 520), ease(pv), 0.6 + 0.4 * back(pv))
        pq = P(t, cu[4][0], 0.5)
        put(c, T("Same course. Different story.", "bold", 56, INK), (W / 2, 820), ease(pq))
        put(c, T("?", "heavy", 150, PINK), (W / 2, 230 + 8 * math.sin(t * 4)), ease(P(t, cu[4][0] + 0.8, 0.4)))


BARS = [[(rng.randint(60, 230), rng.random()) for _ in range(6)] for _ in range(16)]


def sc_reveal(c, t, sc):
    cu = sc["cues"]; stars(c, t, 0.8)
    d = ImageDraw.Draw(c)
    s0, s1 = cu[0][0] + 0.2, cu[1][0] - 0.1
    scan = 180 + (W - 360) * easeio(P(t, s0, s1 - s0))
    fade = 1 - ease(P(t, cu[1][0] - 0.1, 0.45))
    if fade > 0:
        for r, row in enumerate(BARS):
            x = 200
            for ln, jit in row:
                y = 150 + r * 44
                k = 1.0 if x + ln < scan else 0.0
                col = mix(FAINT, TEAL if jit > 0.25 else PINK, k * 0.85)
                d.rounded_rectangle((x, y, x + ln, y + 16), 8, fill=mix(BG, col, fade) + (255,))
                x += ln + 34
        d.rectangle((scan - 2, 120, scan + 2, 860), fill=mix(BG, TEAL, fade) + (255,))
        put(c, _TC.setdefault("scanglow", glow(Image.new("RGBA", (40, 760), TEAL + (255,)), 24, 0.8)), (scan, 490), fade * 0.7)
        cnt = int(3070 * easeio(P(t, s0, s1 - s0)))
        put(c, T(f"{cnt:,} / 3,070 read", "din", 46, TEAL), (W - 200, 905), fade, anchor="rm")
    # flash + logo
    pf = P(t, cu[1][0] - 0.05, 0.6)
    if 0 < pf < 1:
        put(c, _TC.setdefault("flash", Image.new("RGBA", (W, H), (255, 255, 255, 255))), (0, 0), 0.5 * (1 - pf), anchor="lt")
    pl = P(t, cu[1][0], 0.8)
    if pl > 0:
        draw_logo(c, W / 2, 470, ease(pl), t, 0.85 + 0.15 * back(pl))
        put(c, TAGLINE, (W / 2, 720), ease(P(t, cu[1][0] + 0.9, 0.6)))


LLM_NODE = None


def sc_pipeline(c, t, sc):
    cu = sc["cues"]; stars(c, t, 0.6)
    d = ImageDraw.Draw(c)
    # stats
    p0 = P(t, cu[0][0] + 0.8, 2.5)
    stats = [(f"{int(3070 * easeio(p0)):,}", "reviews", AMBER, ease(P(t, cu[0][0], .5))),
             (f"{int(150 * easeio(P(t, cu[0][0] + 2.6, 1.5)))}", "courses", TEAL, ease(P(t, cu[0][0] + 2.4, .5))),
             (f"{int(13 * easeio(P(t, cu[1][0] + .4, 1.0)))}", "dimensions", PINK, ease(P(t, cu[1][0], .5)))]
    for i, (num, lab, col, a) in enumerate(stats):
        cx = 480 + i * 480
        put(c, T(num, "din", 96, col), (cx - 10, 140), a, anchor="rm")
        put(c, T(lab, "demi", 36, INK), (cx + 10, 150), a, anchor="lm")
    # left: stack of reviews
    a_in = ease(P(t, 0.0, 0.6))
    for k in range(5):
        put(c, CARDS[k], (310 + k * 10, 470 + k * 28), a_in * (0.5 + 0.1 * k), 0.85)
    # LLM node
    nx, ny = 900, 540
    pulse = 0.5 + 0.5 * math.sin(t * 3)
    for r_, al in [(190, 0.10), (160, 0.18), (135, 0.32)]:
        rr = r_ + 8 * pulse
        d.ellipse((nx - rr, ny - rr, nx + rr, ny + rr), outline=mix(BG, TEAL, al * a_in * 2) + (255,), width=3)
    d.ellipse((nx - 118, ny - 118, nx + 118, ny + 118), fill=mix(BG, CARD2, a_in) + (255,), outline=mix(BG, TEAL, a_in) + (255,), width=4)
    put(c, T("LLM", "heavy", 72, TEAL), (nx, ny - 12), a_in)
    put(c, T("reads every review", "med", 22, DIM), (nx, ny + 46), a_in)
    # flowing particles
    for k in range(26):
        ph = (t * 0.55 + k / 26) % 1
        if ph < 0.5:
            u = ph / 0.5; x = 520 + (nx - 140 - 520) * u; y = 560 + math.sin(u * math.pi + k) * 60 * (1 - u)
            col = AMBER
        else:
            u = (ph - 0.5) / 0.5
            if t < cu[1][0]: continue
            tgt = 290 + (k % 7) * 66
            x = nx + 140 + (1260 - nx - 140) * u; y = ny + (tgt - ny) * easeio(u); col = DCOL[k % 5]
        d.ellipse((x - 5, y - 5, x + 5, y + 5), fill=mix(BG, col, a_in) + (255,))
    # chips
    hot = {"Workload": cu[2][0] + 0.0, "Memorization": cu[2][0] + 0.75, "Grading leniency": cu[2][0] + 1.75,
           "Group work": cu[2][0] + 2.5}
    for i, name in enumerate(DIMS):
        st = cu[1][0] + 0.3 + i * 0.16
        p = P(t, st, 0.4)
        col_, row_ = i // 7, i % 7
        x, y = 1430 + col_ * 330, 290 + row_ * 66 + (33 if col_ else 0)
        h0 = hot.get(name)
        is_hot = h0 is not None and t >= h0
        bump = 1 + 0.12 * math.sin(math.pi * P(t, h0, 0.35)) if h0 else 1
        put(c, (CHIPS_HOT if is_hot else CHIPS)[i], (x, y), ease(p), (0.8 + 0.2 * back(p)) * bump)


def quote_card(text, hl, w=820, fsize=44):
    f = F("med", fsize); lines = wrap(text, f, w - 70); lh = int(fsize * 1.45)
    h = 80 + lh * len(lines) + 30
    boxes = []
    def dr(d, x, y, im):
        d.text((x + 34, y + 26), "student review · MATH1013", font=F("demi", 22), fill=DIM + (255,))
        for i, ln in enumerate(lines):
            yy = y + 74 + i * lh
            if hl in text:
                # highlight box for the quoted span in this line
                for word in hl.split():
                    pass
            d.text((x + 34, yy), ln, font=f, fill=INK + (255,))
            j = ln.find(hl.split()[0]) if hl.split()[0] in ln else -1
            if j >= 0:
                seg = hl if hl in ln else ln[j:]
                x0 = x + 34 + f.getlength(ln[:j]); x1 = x0 + f.getlength(seg)
                boxes.append((x0 - 6, yy - 4, x1 + 6, yy + fsize + 12))
    full = card(w, h, draw=dr)
    bgc = card(w, h, draw=lambda d, x, y, im: d.text((x + 34, y + 26), "student review \u00b7 MATH1013", font=F("demi", 22), fill=DIM + (255,)))
    txt = Image.new("RGBA", full.size, (0, 0, 0, 0))
    for i, ln in enumerate(lines):
        ImageDraw.Draw(txt).text((44 + 34, 44 + 74 + i * lh), ln, font=f, fill=INK + (255,))
    return (bgc, txt), boxes


QA, QA_BOX = quote_card("The questions that require you to calculate are very tedious and messy.", "very tedious and messy.")
QB, _ = quote_card("Clear lecture notes and good accent!", "zzz")


def result_chip(dim, val, col, w=470):
    def dr(d, x, y, im):
        d.text((x + 30, y + 24), dim, font=F("demi", 26), fill=DIM + (255,))
        d.text((x + 30, y + 62), val, font=F("heavy", 52), fill=col + (255,))
    return card(w, 140, fill=CARD2, outline=col, draw=dr)


RA = result_chip("Analytical demand", "HIGH", PINK)
RB = result_chip("Workload", "unknown", TEAL)
OK = T("VERIFIED: quote found word-for-word in the review", "demi", 24, GREEN)
NOTLOW = T("not “low”", "bold", 34, RED)


def arrow(d, x0, y0, x1, y1, p, col):
    if p <= 0: return
    xe = x0 + (x1 - x0) * p; ye = y0 + (y1 - y0) * p
    d.line((x0, y0, xe, ye), fill=col + (255,), width=6)
    if p > 0.95:
        d.polygon([(x1, y1), (x1 - 24, y1 - 15), (x1 - 24, y1 + 15)], fill=col + (255,))


def sc_evidence(c, t, sc):
    cu = sc["cues"]; stars(c, t, 0.5); d = ImageDraw.Draw(c)
    ph = P(t, cu[0][0] + 1.4, 0.6)
    put(c, T("No quote, no label.", "heavy", 92, INK), (W / 2, 140 - 20 * (1 - ease(ph))), ease(ph))
    # row 1
    p1 = P(t, cu[0][0] + 0.2, 0.6)
    qx, qy = 120, 270
    lay = QA[0].copy()
    hp = ease(P(t, cu[1][0] + 0.3, 0.9))
    if hp > 0:
        ld = ImageDraw.Draw(lay, "RGBA")
        for (x0, y0, x1, y1) in QA_BOX:
            ld.rounded_rectangle((x0, y0, x0 + (x1 - x0) * hp, y1), 8, fill=mix(CARD, AMBER, 0.55) + (255,))
    lay.alpha_composite(QA[1])
    put(c, lay, (qx - 44, qy - 44), ease(p1), anchor="lt")
    pa = ease(P(t, cu[1][0] + 1.1, 0.5))
    arrow(d, 960, qy + 100, 1180, qy + 100, pa, AMBER)
    pr = P(t, cu[1][0] + 1.5, 0.5)
    put(c, RA, (1450, qy + 100), ease(pr), 0.85 + 0.15 * back(pr))
    put(c, OK, (1450, qy + 220), ease(P(t, cu[1][0] + 2.2, 0.5)))
    # row 2
    p2 = P(t, cu[2][0], 0.6); y2 = 670
    lay2 = QB[0].copy(); lay2.alpha_composite(QB[1])
    put(c, lay2, (qx - 44, y2 - 44), ease(p2), anchor="lt")
    arrow(d, 960, y2 + 70, 1180, y2 + 70, ease(P(t, cu[2][0] + 1.4, 0.5)), TEAL)
    pb = P(t, cu[2][0] + 1.8, 0.5)
    put(c, RB, (1450, y2 + 70), ease(pb), 0.85 + 0.15 * back(pb))
    pn = P(t, cu[2][1] - 0.9, 0.4)
    put(c, NOTLOW, (1450, y2 + 175), ease(pn))
    put(c, T("(this review never mentions workload)", "ital", 24, DIM), (520, y2 + 150), ease(P(t, cu[2][0] + 0.8, 0.5)))


def panel(title, w=540, h=560):
    def dr(d, x, y, im):
        d.text((x + w / 2, y + 50), title, font=F("bold", 36), fill=INK + (255,), anchor="mm")
        d.line((x + 40, y + 92, x + w - 40, y + 92), fill=FAINT + (255,), width=2)
    return card(w, h, fill=CARD, draw=dr)


PANELS = [panel("Keyword rules"), panel("Human spot check"), panel("Classic ML models")]
PANEL3_HOT = card(540, 560, fill=CARD, outline=PINK, ow=4, draw=lambda d, x, y, im: (
    d.text((x + 270, y + 50), "Classic ML models", font=F("bold", 36), fill=INK + (255,), anchor="mm"),
    d.line((x + 40, y + 92, x + 500, y + 92), fill=FAINT + (255,), width=2)))
MODELS = [("Majority", 0.196), ("KNN", 0.259), ("MLP", 0.344), ("Perceptron", 0.392)]


def sc_trial(c, t, sc):
    cu = sc["cues"]; stars(c, t, 0.5); d = ImageDraw.Draw(c)
    ph = P(t, cu[0][0], 0.6)
    put(c, T("Putting the AI on trial", "heavy", 80, INK), (W / 2, 120 - 20 * (1 - ease(ph))), ease(ph))
    xs = [380, 960, 1540]; py = 560
    for i in range(3):
        st = cu[i + 1][0] - 0.1
        p = P(t, st, 0.6)
        spr = PANELS[i] if not (i == 2 and t > cu[4][0]) else PANEL3_HOT
        put(c, spr, (xs[i], py + 60 * (1 - ease(p))), ease(p))
        a = ease(P(t, st + 0.4, 0.5))
        if a <= 0: continue
        x = xs[i]
        if i == 0:
            put(c, T("70–94%", "din", 130, TEAL), (x, py - 70), a)
            put(c, T("agreement with the LLM", "demi", 28, INK), (x, py + 40), a)
            put(c, T("on 4 factual dimensions", "med", 26, DIM), (x, py + 80), a)
            put(c, pill("3 LLM errors caught & fixed", "demi", 24, GREEN, mix(CARD, GREEN, .15), outline=GREEN),
                (x, py + 170), ease(P(t, st + 1.2, 0.5)))
        elif i == 1:
            put(c, T("80", "din", 150, AMBER), (x, py - 70), a)
            put(c, T("reviews, labeled blind", "demi", 28, INK), (x, py + 40), a)
            put(c, T("by 2 teammates", "med", 26, DIM), (x, py + 80), a)
            put(c, pill("agreement: Cohen's κ", "demi", 24, AMBER, mix(CARD, AMBER, .15), outline=AMBER),
                (x, py + 170), ease(P(t, st + 1.0, 0.5)))
        else:
            for j, (m, v) in enumerate(MODELS):
                y = py - 150 + j * 78
                pb = easeio(P(t, st + 0.5 + j * 0.25, 0.9))
                best = j == 3 and t > cu[4][0]
                col = PINK if best else (FAINT if j == 0 else VIOLET)
                d.text((x - 230, y), m, font=F("demi", 26), fill=mix(BG, INK, a) + (255,), anchor="lm")
                bw = 260 * v / 0.45 * pb
                d.rounded_rectangle((x - 75, y - 16, x - 75 + max(bw, 4), y + 16), 8, fill=mix(BG, col, a) + (255,))
                if pb > 0.2:
                    d.text((x - 65 + bw, y), f"{v * pb:.2f}", font=F("din", 30), fill=mix(BG, INK, a) + (255,), anchor="lm")
            # ceiling line at 1.0 hint
            put(c, T("macro-F1 (1.0 = perfect)", "med", 22, DIM), (x, py + 175), a)
            put(c, T("BoW features · avg. over dimensions", "med", 20, FAINT), (x, py + 210), a)
    pz = P(t, cu[5][0], 0.5)
    put(c, T("Reading reviews is hard — that's why we needed an LLM.", "bold", 40, PINK), (W / 2, 905), ease(pz))


PROFILE = [("Workload", 0.302, "medium", 121, False), ("Analytical demand", 0.702, "medium", 18, False),
           ("Memorization", 0.494, "medium", 7, False), ("Teaching clarity", 0.521, "mixed", 82, True),
           ("Assessment difficulty", 0.474, "medium", 51, True), ("Grading leniency", 0.288, "mixed", 74, True)]
PCARD = card(1000, 760, fill=CARD, draw=lambda d, x, y, im: (
    d.text((x + 44, y + 36), "MATH1013 · Calculus I", font=F("heavy", 50), fill=INK + (255,)),
    d.text((x + 46, y + 106), "profile built from 155 reviews · 2023–2026", font=F("med", 26), fill=DIM + (255,)),
    d.line((x + 44, y + 160, x + 956, y + 160), fill=FAINT + (255,), width=2)))
DISPUTED = pill("! DISPUTED", "bold", 20, RED, mix(CARD, RED, .2), padx=14, pady=7, outline=RED)


def sc_result(c, t, sc):
    cu = sc["cues"]; stars(c, t, 0.5); d = ImageDraw.Draw(c)
    p0 = P(t, cu[0][0] + 0.8, 1.6)
    a0 = ease(P(t, cu[0][0], 0.5))
    put(c, T(f"{int(415 * easeio(p0))}", "din", 260, AMBER), (390, 430), a0)
    put(c, T("course + instructor", "demi", 40, INK), (390, 590), a0)
    put(c, T("profiles", "demi", 40, INK), (390, 640), a0)
    put(c, T("score · evidence count · disputes", "med", 28, DIM), (390, 720), ease(P(t, cu[1][0], 0.5)))
    pc = P(t, cu[0][0] + 1.6, 0.7)
    cx, cy = 1290, 480
    put(c, PCARD, (cx + 80 * (1 - ease(pc)), cy), ease(pc))
    if pc <= 0: return
    a = ease(pc)
    x0 = cx - 500 + 44; y0 = cy - 380 + 205
    for i, (name, sc_, lvl, n, disp) in enumerate(PROFILE):
        y = y0 + i * 88
        pb = easeio(P(t, cu[1][0] + 0.2 + i * 0.18, 0.9))
        foc = 1.0
        if t > cu[2][0] + 0.5:
            focus_set = {"Workload"} if t < cu[2][0] + 2.6 else {"Teaching clarity", "Grading leniency", "Assessment difficulty"}
            foc = 1.0 if name in focus_set else 0.35
        aa = a * foc
        d.text((x0, y), name, font=F("demi", 28), fill=mix(BG, INK, aa) + (255,), anchor="lm")
        bx = x0 + 330; bw = 340
        d.rounded_rectangle((bx, y - 10, bx + bw, y + 10), 10, fill=mix(BG, FAINT, aa) + (255,))
        col = RED if disp else TEAL
        d.rounded_rectangle((bx, y - 10, bx + max(20, bw * sc_ * pb), y + 10), 10, fill=mix(BG, col, aa) + (255,))
        if pb > 0.3:
            d.text((bx + bw + 20, y), lvl, font=F("bold", 26), fill=mix(BG, col, aa) + (255,), anchor="lm")
            d.text((bx + bw + 150, y), f"n={int(n * pb)}", font=F("din", 26), fill=mix(BG, DIM, aa) + (255,), anchor="lm")
        if disp:
            pd = P(t, cu[1][1] - 1.6 + i * 0.12, 0.4)
            pulse = 1 + 0.06 * math.sin(t * 7) if t > cu[2][0] + 2.6 else 1
            put(c, DISPUTED, (x0 + 160, y + 34), ease(pd) * foc, (0.7 + 0.3 * back(pd)) * pulse)


# ---- real app footage (captured by capture_app.py from the release HTML)
HERE = os.path.dirname(os.path.abspath(__file__))
APP_HTML = os.path.join(HERE, "..", "release", "v2", "UST-Course-Vibe-Match-v2.html")
APP_DIR = os.path.join(OUT, "app_states")
if not os.path.exists(os.path.join(APP_DIR, "states.json")):
    subprocess.run([sys.executable, os.path.join(HERE, "capture_app.py"), APP_HTML, APP_DIR], check=True)
APP = json.load(open(os.path.join(APP_DIR, "states.json")))
APP_IMG = [Image.open(os.path.join(APP_DIR, st["png"])).convert("RGB") for st in APP["states"]]
RECT = APP["states"][-1]["rects"]
WX, WY, WW, WH_ = 210, 122, 1500, 800          # browser viewport on screen


def ctr(name, dy=0.0):
    x, y, w, h = RECT[name]; return (x + w / 2, y + h / 2 + dy)


def outro_plan(cu):
    """Clicks (time, target point in page coords) and camera keyframes (time, cam_x, cam_y, cam_w)."""
    d2 = cu[2][1] - cu[2][0]
    clicks = [(cu[1][0] + 1.7, ctr("workload")),
              (cu[2][0] + 0.42 * d2, ctr("midterm")),
              (cu[2][0] + 0.64 * d2, ctr("final")),
              (cu[2][0] + 0.88 * d2, ctr("project")),
              (cu[4][0] + 1.3, ctr("flag"))]
    fx, fy, fw, fh = RECT["flagcard"]
    cams = [(cu[1][0] - 0.2, 0, 0, 1500), (cu[1][0] + 0.5, 0, 0, 1500), (cu[1][0] + 1.3, 0, 150, 1000),
            (cu[2][0] - 0.1, 0, 150, 1000), (cu[2][0] + 0.7, 0, 1000, 1000),
            (cu[3][0], 0, 1000, 1000), (cu[3][0] + 0.9, 420, 110, 1080), (cu[4][0] - 0.1, 450, 125, 1040),
            (cu[4][0] + 0.8, 440, fy - 120, 1060), (cu[5][0], 470, fy - 100, 1000)]
    return clicks, cams


def keyed(keys, t):
    if t <= keys[0][0]: return keys[0][1:]
    for (t0, *a), (t1, *b) in zip(keys, keys[1:]):
        if t < t1:
            k = easeio((t - t0) / (t1 - t0)) if t1 > t0 else 1
            return tuple(a[i] + (b[i] - a[i]) * k for i in range(len(a)))
    return keys[-1][1:]


def app_view(i, cx, cy, cw):
    ch = cw * WH_ / WW
    return APP_IMG[i].transform((WW, WH_), Image.EXTENT, (cx, cy, cx + cw, cy + ch), Image.BILINEAR)


def browser_frame():
    m = 50; bar = 46
    im = Image.new("RGBA", (WW + 2 * m, WH_ + bar + 2 * m), (0, 0, 0, 0))
    ImageDraw.Draw(im).rounded_rectangle((m, m + 18, m + WW, m + bar + WH_ + 18), 16, fill=(0, 0, 0, 170))
    im = im.filter(ImageFilter.GaussianBlur(22)); d = ImageDraw.Draw(im)
    d.rounded_rectangle((m, m, m + WW, m + bar + WH_), 16, fill=(232, 236, 244, 255))
    for k, col in enumerate([(255, 95, 87), (254, 188, 46), (40, 200, 64)]):
        d.ellipse((m + 20 + k * 24, m + 16, m + 34 + k * 24, m + 30), fill=col + (255,))
    d.rounded_rectangle((m + 420, m + 9, m + WW - 420, m + 37), 14, fill=(255, 255, 255, 255))
    d.text((m + WW / 2, m + 23), "UST-Course-Vibe-Match.html  ·  offline", font=F("med", 18), fill=(90, 100, 125, 255), anchor="mm")
    return im, m, bar


BROWSER, BM, BBAR = browser_frame()
CURSOR = Image.new("RGBA", (40, 50), (0, 0, 0, 0))
ImageDraw.Draw(CURSOR).polygon([(4, 2), (4, 38), (13, 29), (20, 45), (27, 42), (20, 27), (33, 27)], fill=(20, 20, 30, 255),
                               outline=(255, 255, 255, 255), width=3)
CREDITS = [
    ("How this trailer was made", "bold", 34, INK),
    ("Script, storyboard & animation code: written with Claude (Anthropic), reviewed by our group", "med", 24, DIM),
    ("Narration: macOS text-to-speech  ·  Music & sound effects: synthesized in code", "med", 24, DIM),
    ("App footage: real captures of our prototype  ·  Review quotes: verbatim, anonymized ust.space reviews (2023–2026)", "med", 24, DIM),
    ("All numbers come from our project results", "med", 24, DIM),
    ("COMP 1945 Group Project", "demi", 30, TEAL),
]


def sc_outro(c, t, sc):
    cu = sc["cues"]; stars(c, t, 1); d = ImageDraw.Draw(c)
    end_main = cu[5][1] + 1.2
    fade_main = 1 - ease(P(t, end_main, 0.8))
    a = ease(P(t, 0, 0.5)) * fade_main
    # 2 a.m. tabs collapsing into one window
    pc = easeio(P(t, cu[0][1] - 0.3, 0.8))
    put(c, T("02:00", "din", 90, AMBER), (W / 2, 110), a * (1 - pc))
    if pc < 1:
        n = 47; bw = 1400; tw = (bw - 40) / n
        for k in range(n):
            x0 = 260 + 20 + k * tw
            xc = x0 + (W / 2 - tw / 2 - x0) * pc
            col = mix(BG, CARD2 if k != 23 else TEAL, a * (1 - pc))
            d.rounded_rectangle((xc, 330, xc + tw - 4, 380), 8, fill=col + (255,))
        put(c, T("47 tabs", "demi", 34, AMBER), (W / 2, 440), a * (1 - pc))
    # the app itself
    clicks, cams = outro_plan(cu)
    wa = ease(P(t, cu[1][0] - 0.3, 0.6)) * (1 - ease(P(t, cu[5][0] - 0.2, 0.5)))
    if wa > 0:
        cx, cy, cw = keyed(cams, t)
        n_done = sum(1 for tc, _ in clicks if t >= tc)
        view = app_view(n_done, cx, cy, cw)
        if n_done and t - clicks[n_done - 1][0] < 0.15:
            view = Image.blend(app_view(n_done - 1, cx, cy, cw), view, (t - clicks[n_done - 1][0]) / 0.15)
        win = BROWSER.copy()
        win.paste(view, (BM, BM + BBAR))
        s_ = 0.92 + 0.08 * ease(P(t, cu[1][0] - 0.3, 0.6))
        put(c, win, (WX + WW / 2, WY - BBAR / 2 + WH_ / 2 + 4), wa, s_)
        if s_ > 0.999:
            sc_ = WW / cw

            def scr(px, py): return WX + (px - cx) * sc_, WY + (py - cy) * sc_
            # highlight the Bingo card, then the background flag
            hl = []
            if cu[3][0] + 0.9 < t < cu[4][0]: hl.append(("card0", TEAL, P(t, cu[3][0] + 0.9, 0.4)))
            if t > clicks[4][0]: hl.append(("flagcard", AMBER, P(t, clicks[4][0], 0.4)))
            for name, col, pp in hl:
                x, y, w_, h_ = RECT[name]
                if name == "flagcard": h_ = APP["states"][-1]["rects"]["flagcard"][3]
                x0, y0 = scr(x - 6, y - 6); x1, y1 = scr(x + w_ + 6, y + h_ + 6)
                pulse = 0.6 + 0.4 * math.sin(t * 5)
                d.rounded_rectangle((x0, y0, x1, y1), 14, outline=mix(BG, col, ease(pp) * pulse * wa) + (255,), width=5)
            # cursor
            keys = [(cu[1][0] + 0.2, 900.0, 700.0)]
            for tc, (px, py) in clicks:
                keys += [(tc - 0.35, px, py), (tc, px, py)]
            keys.append((clicks[3][0] + 0.9, 1200.0, 500.0))
            keys.append((clicks[4][0] - 0.9, 1200.0, RECT["flagcard"][1] + 60))
            keys.sort(key=lambda k: k[0])
            px, py = keyed(keys, t)
            sx, sy = scr(px, py)
            for tc, (qx, qy) in clicks:
                rp = P(t, tc, 0.4)
                if 0 < rp < 1:
                    rx, ry = scr(qx, qy); r = 10 + 34 * ease(rp)
                    d.ellipse((rx - r, ry - r, rx + r, ry + r), outline=mix(BG, TEAL, 1 - rp) + (255,), width=4)
            if WY - 10 < sy < WY + WH_ and wa > 0.5:
                put(c, CURSOR, (sx - 4, sy - 2), wa, anchor="lt")
    # logo
    pl = P(t, cu[5][0], 0.8)
    if pl > 0:
        draw_logo(c, W / 2, 430, ease(pl) * fade_main, t, 0.85 + 0.15 * back(pl))
        put(c, TAGLINE, (W / 2, 680), ease(P(t, cu[5][0] + 1.6, 0.6)) * fade_main)
        put(c, T("COMP 1945 · Group Project", "demi", 30, DIM), (W / 2, 760), ease(P(t, cu[5][0] + 2.0, 0.6)) * fade_main)
    pcr = P(t, end_main + 0.6, 0.8)
    for i, (s, k, sz, col) in enumerate(CREDITS):
        put(c, T(s, k, sz, col), (W / 2, 330 + i * 64 + (36 if i == 5 else 0)), ease(pcr - i * 0.15) * (1 - P(t, sc["dur"] - 0.8, 0.8)))


RENDER = dict(night=sc_night, noise=sc_noise, reveal=sc_reveal, pipeline=sc_pipeline, evidence=sc_evidence,
              trial=sc_trial, result=sc_result, outro=sc_outro)


# ---------------------------------------------------------------- subtitles
def sub_sprite(s):
    k = ("SUB", s)
    if k not in _TC:
        f = F("demi", 38); lines = wrap(s, f, 1720)
        lh = 52; w = int(max(f.getlength(l) for l in lines)) + 60; h = lh * len(lines) + 24
        im = Image.new("RGBA", (w, h), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
        d.rounded_rectangle((0, 0, w, h), 18, fill=(4, 6, 14, 170))
        for i, l in enumerate(lines):
            d.text((w / 2, 12 + lh * i + lh / 2), l, font=f, fill=(255, 255, 255, 255), anchor="mm")
        _TC[k] = im
    return _TC[k]


def frame(gt):
    for sc in scenes:
        if sc["start"] <= gt < sc["start"] + sc["dur"] or sc is scenes[-1]:
            break
    t = gt - sc["start"]
    c = BASE.copy()
    RENDER[sc["name"]](c, t, sc)
    # scene fade in/out through background
    edge = min(P(t, 0, 0.35), 1 - P(t, sc["dur"] - 0.3, 0.3)) if sc is not scenes[0] else 1 - P(t, sc["dur"] - 0.3, 0.3)
    if sc is scenes[-1]: edge = P(t, 0, 0.35)
    if sc is scenes[0]: edge = min(edge, P(t, 0, 0.8))
    if edge < 1:
        c = Image.blend(BASE, c, clamp(edge))
    # subtitles
    for i, (s, e, txt) in enumerate(sc["cues"]):
        nxt = sc["cues"][i + 1][0] if i + 1 < len(sc["cues"]) else e + 0.4
        if s - 0.05 <= t <= min(nxt - 0.02, e + 0.4):
            a = min(P(t, s - 0.05, 0.12), 1 - P(t, min(nxt - 0.02, e + 0.4) - 0.12, 0.12))
            put(c, sub_sprite(txt), (W / 2, 1018), a, anchor="mb")
    return c.convert("RGB")


if PREVIEW:
    for gt in PREVIEW:
        frame(gt).save(os.path.join(OUT, f"preview_{gt:05.1f}.png"))
    sys.exit(0)

# ---------------------------------------------------------------- audio
N = int(TOTAL * SR) + SR
narr = np.zeros(N, np.float32)
for sc in scenes:
    for st, a in sc["audio"]:
        i = int((sc["start"] + st) * SR); narr[i:i + len(a)] += a
narr *= 0.92 / max(1e-6, np.abs(narr).max())


def smooth(x, n):
    c = np.cumsum(np.concatenate([np.zeros(n // 2 + 1), x, np.zeros(n)]))
    return ((c[n:n + len(x)] - c[:len(x)]) / n).astype(np.float32)


def hz(m): return 440 * 2 ** ((m - 69) / 12)


tt_all = np.arange(N) / SR
mus = np.zeros(N, np.float32)
bpm = 84; beat = 60 / bpm; bar = 4 * beat
CH = [[53, 57, 60, 64], [52, 55, 59, 62], [50, 53, 57, 60], [48, 52, 55, 59]]  # Fmaj7 Em7 Dm7 Cmaj7
t_logo = scenes[2]["start"] + scenes[2]["cues"][1][0]
t_drop_end = scenes[-1]["start"] + scenes[-1]["cues"][5][1] + 1.5
nb = int(TOTAL / bar) + 2
for b in range(nb):
    ch = CH[(b // 2) % 4] if b % 2 == 0 or True else CH[0]
    ch = CH[(b // 2) % 4]
    s = int(b * bar * SR); e = min(N, s + int((bar + 1.2) * SR))
    if s >= N: break
    tt = np.arange(e - s) / SR
    env = np.minimum(1, tt / 0.9) * np.clip((bar + 1.2 - tt) / 1.2, 0, 1)
    sig = np.zeros_like(tt)
    for m in ch:
        f0 = hz(m)
        sig += np.sin(2 * np.pi * f0 * tt) + 0.35 * np.sin(2 * np.pi * f0 * 1.004 * tt + 1) + 0.12 * np.sin(4 * np.pi * f0 * tt)
    mus[s:e] += 0.030 * env * sig
    # bass
    root = hz(ch[0] - 12)
    for off, ln in [(0, 1.4), (2.5 * beat, 1.0)]:
        bs = s + int(off * SR); be = min(N, bs + int(ln * SR))
        if bs >= N: continue
        bt = np.arange(be - bs) / SR
        mus[bs:be] += 0.11 * np.exp(-bt * 2.5) * np.minimum(1, bt / 0.01) * np.sin(2 * np.pi * root * bt)
    # keys arpeggio (eighths)
    pat = [0, 2, 1, 3, 2, 1, 3, 0]
    for k in range(8):
        if (b * 8 + k) % 5 == 4: continue
        ks = s + int(k * beat / 2 * SR); ke = min(N, ks + int(0.9 * SR))
        if ks >= N: continue
        kt = np.arange(ke - ks) / SR; f0 = hz(ch[pat[k]] + 12)
        tone = np.sin(2 * np.pi * f0 * kt) + 0.25 * np.sin(4 * np.pi * f0 * kt) * np.exp(-kt * 8)
        mus[ks:ke] += 0.035 * np.exp(-kt * 4.5) * tone
# drums after the logo reveal
noise = np.random.default_rng(1).standard_normal(N).astype(np.float32)
hp = np.concatenate([[0], np.diff(noise)])
for k in range(int(TOTAL / beat) + 1):
    bt0 = k * beat
    if bt0 < t_logo - 0.05 or bt0 > t_drop_end: continue
    s = int(bt0 * SR)
    if k % 4 in (0, 2):
        L = int(0.35 * SR); kt = np.arange(min(L, N - s)) / SR
        fr = 45 + 90 * np.exp(-kt * 30)
        mus[s:s + len(kt)] += 0.32 * np.exp(-kt * 9) * np.sin(2 * np.pi * np.cumsum(fr) / SR)
    if k % 4 in (1, 3):
        L = int(0.2 * SR); kt = np.arange(min(L, N - s)) / SR
        mus[s:s + len(kt)] += 0.06 * np.exp(-kt * 22) * noise[s:s + len(kt)]
    hs = int((bt0 + beat / 2) * SR); L = int(0.05 * SR)
    if hs + L < N:
        mus[hs:hs + L] += 0.04 * np.exp(-np.arange(L) / SR * 70) * hp[hs:hs + L]
# vinyl crackle
cr = np.random.default_rng(2)
for _ in range(int(TOTAL * 9)):
    i = cr.integers(0, N - 50); mus[i:i + 3] += cr.uniform(-0.03, 0.03)
# intro quieter, build after logo
lvl = np.where(tt_all < t_logo, 0.55, 1.0).astype(np.float32)
lvl = smooth(lvl, SR)
mus *= lvl
# sidechain duck under narration
envn = smooth(np.abs(narr), int(0.25 * SR))
duck = 1 - 0.5 * np.clip(envn * 12, 0, 1)
mus *= duck
fo = np.clip((TOTAL - tt_all) / 3.0, 0, 1); mus *= fo

# SFX
sfx = np.zeros(N, np.float32)


def add(t_, sig, g=1.0):
    i = int(t_ * SR)
    if 0 <= i < N: sfx[i:i + len(sig)] += g * sig[:N - i]


def whoosh(d=0.6):
    L = int(d * SR); n = np.random.default_rng(int(d * 1000)).standard_normal(L)
    n = np.convolve(n, np.ones(18) / 18, mode="same")
    env = np.sin(np.pi * np.linspace(0, 1, L)) ** 2
    return (n * env * 0.5).astype(np.float32)


def pop(f0=900):
    L = int(0.09 * SR); kt = np.arange(L) / SR
    return (np.sin(2 * np.pi * (f0 + 3000 * kt) * kt) * np.exp(-kt * 45) * 0.5).astype(np.float32)


def tick():
    L = int(0.012 * SR); return (np.random.default_rng(5).standard_normal(L) * np.exp(-np.arange(L) / SR * 400) * 0.25).astype(np.float32)


def impact():
    L = int(1.6 * SR); kt = np.arange(L) / SR
    boom = np.sin(2 * np.pi * np.cumsum(35 + 80 * np.exp(-kt * 8)) / SR) * np.exp(-kt * 2.5)
    n = np.random.default_rng(9).standard_normal(L) * np.exp(-kt * 6) * 0.25
    return ((boom + n) * 0.7).astype(np.float32)


def riser(d=2.2):
    L = int(d * SR); kt = np.arange(L) / SR
    n = np.random.default_rng(3).standard_normal(L); n = np.concatenate([[0], np.diff(n)])
    tone = np.sin(2 * np.pi * np.cumsum(200 + 800 * (kt / d) ** 2) / SR)
    return ((n * 0.15 + tone * 0.12) * (kt / d) ** 2).astype(np.float32)


for i, sc in enumerate(scenes):
    if i: add(sc["start"] - 0.25, whoosh(), 0.35)
S = {sc["name"]: sc for sc in scenes}
# night: typing ticks
sc = S["night"]; cu = sc["cues"]; q = "Which course is actually right for me?"
s0, s1 = cu[2][0] + 1.3, cu[2][1] - 0.2
for k in range(len(q)):
    if q[k] != " ": add(sc["start"] + s0 + (s1 - s0) * k / len(q), tick(), 0.9)
add(sc["start"] + cu[1][0], pop(500), 0.5)
# noise: card pops
sc = S["noise"]; cu = sc["cues"]; span = cu[1][1] - 0.2
for i in range(len(CARDS)): add(sc["start"] + 0.1 + i * span / len(CARDS), pop(700 + 25 * (i % 8)), 0.18)
add(sc["start"] + cu[2][0], whoosh(0.4), 0.4); add(sc["start"] + cu[3][0], whoosh(0.4), 0.4)
add(sc["start"] + cu[3][0] + 0.3, impact()[: int(0.6 * SR)], 0.35)
# reveal
sc = S["reveal"]; cu = sc["cues"]
add(sc["start"] + cu[1][0] - 2.2, riser(), 0.6); add(sc["start"] + cu[1][0], impact(), 0.8)
# pipeline chips
sc = S["pipeline"]; cu = sc["cues"]
for i in range(len(DIMS)): add(sc["start"] + cu[1][0] + 0.3 + i * 0.16, pop(800 + 40 * i), 0.22)
# evidence
sc = S["evidence"]; cu = sc["cues"]
add(sc["start"] + cu[1][0] + 1.5, pop(1200), 0.4); add(sc["start"] + cu[2][0] + 1.8, pop(1000), 0.4)
# trial panels
sc = S["trial"]; cu = sc["cues"]
for i in range(3): add(sc["start"] + cu[i + 1][0] - 0.1, whoosh(0.35), 0.3)
add(sc["start"] + cu[0][0], impact()[: int(0.8 * SR)], 0.4)
# result
sc = S["result"]; cu = sc["cues"]
for i in range(3): add(sc["start"] + cu[1][1] - 1.6 + (3 + i) * 0.12, pop(600), 0.3)
# outro
sc = S["outro"]; cu = sc["cues"]
add(sc["start"] + cu[1][0] - 0.3, whoosh(0.7), 0.5)
for tc, _ in outro_plan(cu)[0]: add(sc["start"] + tc, pop(1400), 0.35); add(sc["start"] + tc, tick(), 1.2)
add(sc["start"] + cu[5][0] - 1.6, riser(1.6), 0.5)
add(sc["start"] + cu[5][0], impact(), 0.7)

mixd = narr + 0.9 * mus + 0.8 * sfx
mixd = mixd / max(1.0, np.abs(mixd).max() / 0.95)
wav_path = os.path.join(OUT, "mix.wav")
with wave.open(wav_path, "w") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
    w.writeframes((np.clip(mixd[: int(TOTAL * SR)], -1, 1) * 32767).astype(np.int16).tobytes())

# SRT
def ts(x):
    h, r = divmod(x, 3600); m, s = divmod(r, 60)
    return f"{int(h):02d}:{int(m):02d}:{int(s):02d},{int((s % 1) * 1000):03d}"


with open(os.path.join(OUT, "trailer.srt"), "w") as f:
    k = 1
    for sc in scenes:
        for s, e, txt in sc["cues"]:
            f.write(f"{k}\n{ts(sc['start'] + s)} --> {ts(sc['start'] + e + 0.3)}\n{txt}\n\n"); k += 1

# ---------------------------------------------------------------- video
mp4 = os.path.join(OUT, "UST_Course_Vibe_Match_trailer.mp4")
ff = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
                       "-r", str(FPS), "-i", "-", "-i", wav_path, "-c:v", "libx264", "-preset", "medium", "-crf", "18",
                       "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", mp4],
                      stdin=subprocess.PIPE)
nf = int(TOTAL * FPS)
for n in range(nf):
    ff.stdin.write(frame(n / FPS).tobytes())
    if n % 150 == 0: print(f"frame {n}/{nf}", flush=True)
ff.stdin.close(); ff.wait()
print("done", mp4)
