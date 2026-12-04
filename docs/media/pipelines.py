"""Draws the README's two pipeline pictures: how a search runs, and how a wiki is built.

    python docs/media/pipelines.py [--light] [--stills DIR]

Writes pipeline-search.gif and pipeline-wiki.gif beside this file in the app's own colours, lights out as the
README shows them (--light draws the light theme instead). Needs only Pillow. --stills also saves one PNG per
step, for looking at a change without playing it.
The numbers in the captions are litwik's defaults (search.py, vectors.py, updates.py); change them here when
they change there. The layout is fitted to Segoe UI, so draw the files on Windows: elsewhere the script falls
back to DejaVu, which is wider. Each film opens on its finished picture, which is what a page shows when it
does not play animations.
"""
import random
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H, S, MS = 840, 440, 2, 80                    # size, drawing scale (drawn large, then reduced), milliseconds a frame
HOLD = 4000                                      # the finished picture stays this long before the loop starts again
LIGHT = dict(bg="#f5f4f1", surface="#ffffff", surface2="#f0eee9", border="#e2dfd8", strong="#cfcbc2", text="#1c1917",
             text2="#57534e", text3="#8a847d", accent="#c2410c", teal="#0e7490", violet="#7c3aed", ok="#1d7a4a",
             bad="#b3261e", mark="#ffe28a")
DARK = dict(bg="#131313", surface="#1b1b1b", surface2="#242424", border="#303030", strong="#4a4a4a", text="#f1f1ee",
            text2="#bdbdb7", text3="#8c8c86", accent="#ffc400", teal="#4cc3d9", violet="#b79bff", ok="#6fd08c",
            bad="#ff8d85", mark="#5e4b0c")
FONTS = {"ui": ["segoeui.ttf", "DejaVuSans.ttf"], "sb": ["seguisb.ttf", "DejaVuSans-Bold.ttf"],
         "mono": ["consola.ttf", "DejaVuSansMono.ttf"]}
_fonts = {}


def font(kind, size):
    if (kind, size) not in _fonts:
        for name in FONTS[kind]:
            try:
                _fonts[kind, size] = ImageFont.truetype(name, round(size * S))
                break
            except OSError:
                continue
        else:
            raise SystemExit(f"no font of {FONTS[kind]} is installed")
    return _fonts[kind, size]


def clamp(x, a=0.0, b=1.0):
    return max(a, min(b, x))


def ease(t, t0, t1):
    x = clamp((t - t0) / (t1 - t0))
    return x * x * (3 - 2 * x)


def lerp(a, b, x):
    return a + (b - a) * x


class Canvas:
    def __init__(self, theme):
        self.th = {k: tuple(int(v[i:i + 2], 16) for i in (1, 3, 5)) for k, v in theme.items()}
        self.im = Image.new("RGB", (W * S, H * S), self.th["bg"])
        self.d = ImageDraw.Draw(self.im)

    def c(self, name, a=1.0, over="bg"):
        """A theme colour, or `a` of it over another: there is no transparency in the picture, only mixing."""
        fg = self.th[name] if isinstance(name, str) else name
        bg = self.th[over] if isinstance(over, str) else over
        a = clamp(a)
        return tuple(round(bg[i] + (fg[i] - bg[i]) * a) for i in range(3))

    def box(self, x, y, w, h, r=8, fill=None, line=None, lw=1.0):
        if w <= 0 or h <= 0:
            return
        self.d.rounded_rectangle([x * S, y * S, (x + w) * S, (y + h) * S], radius=min(r, w / 2, h / 2) * S, fill=fill,
                                 outline=line, width=max(1, round(lw * S)))

    def dot(self, x, y, r, fill=None, line=None, lw=1.0):
        if r > 0:
            self.d.ellipse([(x - r) * S, (y - r) * S, (x + r) * S, (y + r) * S], fill=fill, outline=line,
                           width=max(1, round(lw * S)))

    def line(self, pts, col, w=1.5):
        self.d.line([(x * S, y * S) for x, y in pts], fill=col, width=max(1, round(w * S)), joint="curve")

    def arrow(self, pts, col, w=1.5, head=4.5):
        self.line(pts, col, w)
        (x0, y0), (x1, y1) = pts[-2], pts[-1]
        n = max(1e-6, ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5)
        ux, uy = (x1 - x0) / n, (y1 - y0) / n
        tip = (x1 + ux * head * 0.6, y1 + uy * head * 0.6)
        a = (x1 - ux * head - uy * head * 0.75, y1 - uy * head + ux * head * 0.75)
        b = (x1 - ux * head + uy * head * 0.75, y1 - uy * head - ux * head * 0.75)
        self.d.polygon([(x * S, y * S) for x, y in (tip, a, b)], fill=col)

    def text(self, x, y, s, size=13, col=None, kind="ui", anchor="la"):
        self.d.text((x * S, y * S), s, font=font(kind, size), fill=col or self.c("text"), anchor=anchor)

    def width(self, s, size, kind="ui"):
        return font(kind, size).getlength(s) / S

    def tick(self, x, y, r, col, w=1.6):
        self.line([(x - r * 0.55, y + r * 0.05), (x - r * 0.12, y + r * 0.48), (x + r * 0.6, y - r * 0.45)], col, w)

    def cross(self, x, y, r, col, w=1.6):
        self.line([(x - r * 0.45, y - r * 0.45), (x + r * 0.45, y + r * 0.45)], col, w)
        self.line([(x + r * 0.45, y - r * 0.45), (x - r * 0.45, y + r * 0.45)], col, w)

    def paper(self, x, y, w=12, h=15, line=None, fill=None, lines=0, lcol=None):
        """A small sheet with its top-left at x, y; `lines` rows of text drawn on it."""
        self.box(x, y, w, h, r=max(1.5, w * 0.14), fill=fill or self.c("surface"), line=line or self.c("strong"), lw=1.1)
        for i in range(lines):
            ly = y + h * 0.24 + i * (h * 0.62 / max(1, lines - 1 or 1))
            self.line([(x + w * 0.22, ly), (x + w * (0.78 if i % 3 != 2 else 0.6), ly)], lcol or self.c("text3"),
                      max(0.8, h * 0.035))

    def done(self):
        return self.im.resize((W, H), Image.LANCZOS)


def chrome(cv, title, steps, t, times):
    """The title, the step dots, and the caption of the step that `t` falls in. Returns that step's number."""
    step = max(i for i, t0 in enumerate(times[:-1]) if t >= t0)
    cv.text(20, 15, title, 16, cv.c("text"), "sb")
    for i in range(len(steps)):
        x = W - 22 - (len(steps) - 1 - i) * 13
        cv.dot(x, 26, 3.4 if i == step else 2.6, cv.c("accent") if i == step else cv.c("strong") if i < step else None,
               None if i <= step else cv.c("strong"), 1.0)
    a = ease(t, times[step], times[step] + 0.35)
    main, sub = steps[step]
    cv.text(20, 395, main, 14.5, cv.c("text", a))
    if sub:
        cv.text(20, 417, sub, 11.5, cv.c("text2", a))
    return step


# ------------------------------------------------------------------------------------------------- the search

S_T = [0.0, 2.6, 7.2, 13.8, 18.0, 22.4, 27.6, 30.2]  # when each step starts: about three words of caption a second
S_STEPS = [
    ("A question comes in.", ""),
    ("Word match: finds passages that contain the question's words.",
     "Keeps the best 300 passages. SQLite FTS5 (BM25)"),
    ("Meaning similarity: a model turns each text into numbers. Similar meanings give similar numbers.",
     "The numbers are an embedding: 1,024 per text (Qwen3-Embedding-0.6B). Keeps the best 300 passages"),
    ("The 30 papers that match best are searched again: more of their passages turn up.", ""),
    ("The hits merge into 50 candidates. The wiki's pages, searched the same two ways, add 25.",
     "reciprocal rank fusion"),
    ("A second model, the reranker, reads the question with each candidate and scores it.",
     "bge-reranker-v2-m3. The final order is four parts its ranking, one part the merged order"),
    ("The best 8 come back word for word, labelled by paper and paragraph.", ""),
]
QUESTION = ["What does running do", "to sound in the cortex?"]
TERMS = ("running", "sound", "cortex")             # search.fts_terms(): the question without its stop words
# One passage held up in each search step: (text, is one of TERMS). The second shares no word with the question.
WORD_EX = [("…", 0), ("running", 1), (" lowered ", 0), ("sound", 1), (" responses in ", 0), ("cortex", 1), ("…", 0)]
MEAN_EX = [("…locomotion suppressed tone-evoked firing…", 0)]
_rng = random.Random(3)
QBITS = [_rng.random() < 0.5 for _ in range(26)]                  # a few of the question's 1,024 numbers, as on or off
PBITS = [b != (i in (2, 9, 14, 20, 24)) for i, b in enumerate(QBITS)]                        # the example passage's
UBITS = [b != (i in (0, 1, 4, 6, 7, 10, 12, 15, 17, 18, 21, 23, 25)) for i, b in enumerate(QBITS)]   # an unrelated one's
STRIPS = [("the question", QBITS, "teal", ""), ("this passage", PBITS, "teal", "close"),
          ("an unrelated one", UBITS, "text3", "far")]
ROWS = 13
REL = [2, 5, 6, 10]                                # the rows that stand for the 30 papers
RELEVANCE = [0.71, 0.93, 0.38, 0.88, 0.55, 0.97, 0.22, 0.64, 0.80, 0.15]
WIKI_CAND = (3, 7)
IDS = ["okafor-2019-running-gain#p31", "lind-2022-motor-signals#fig3", "tanaka-2023-arousal-state#p19",
       "wiki:locomotion#top", "okafor-2019-running-gain#p12", "marchetti-2017-gait-tone#p8", "",
       "wiki:arousal#gain", "tanaka-2023-arousal-state#a1", ""]


def search_data():
    rng = random.Random(7)
    lens = [rng.randint(13, 25) for _ in range(ROWS)]
    words, meaning, inside = set(), set(), {}
    for r in range(ROWS):
        n = (5, 5) if r in REL else (rng.choice((0, 1, 1)), rng.choice((0, 1, 1)))
        words |= {(r, c) for c in rng.sample(range(lens[r]), n[0])}
        meaning |= {(r, c) for c in rng.sample(range(lens[r]), n[1])}
    for r in REL:                                  # a few passages hit by both, and the second search's finds
        both = rng.sample(sorted(c for rr, c in words if rr == r), 2)
        meaning |= {(r, c) for c in both}
        free = [c for c in range(lens[r]) if (r, c) not in words and (r, c) not in meaning]
        for c in rng.sample(free, 4):
            inside[r, c] = rng.choice(("accent", "teal"))
    lit = sorted(words | meaning | set(inside))
    out = [d for d in lit if d[0] not in REL]
    pick = rng.sample([d for d in lit if d[0] in REL], 7) + rng.sample(out, 1)
    rng.shuffle(pick)
    return lens, words, meaning, inside, pick


def callout(cv, ax, ay, a, col, label, parts, strips=()):
    """One passage held up beside its dot at ax, ay: what the search saw in it. `strips` are rows of on/off bars,
    each (label, bits, colour, note), drawn one above the other at one size so that the eye can compare them."""
    if a <= 0:
        return
    c = cv.c
    lw = max((cv.width(s[0], 10.5) for s in strips), default=0) + 9
    sw = lw + 26 * 4.6 + 8 + max((cv.width(s[3], 10.5, "sb") for s in strips), default=0) if strips else 0
    w = max(sum(cv.width(s, 12) for s, _ in parts), cv.width(label, 10.5, "sb"), sw) + 22
    h = 41 + 21.2 * len(strips)                    # the box ends between two rows of passages
    x = clamp(ax - 40, 230, 538 - w)
    y = ay + 12 if ay < 240 else ay - 12 - h
    cv.dot(ax, ay, 7.5, line=c(col, a, "surface"), lw=1.5)
    cv.line([(ax, ay + 8 if y > ay else ay - 8), (ax, y if y > ay else y + h)], c(col, a, "surface"), 1.3)
    cv.box(x, y, w, h, r=7, fill=c("surface2", a, "surface"), line=c(col, a, "surface"), lw=1.2)
    cv.text(x + 11, y + 5, label, 10.5, c(col, a, "surface2"), "sb")
    for pas in (0, 1):                             # the marks first, so that none covers its neighbour's letters
        tx = x + 11
        for s, hit in parts:
            pw = cv.width(s, 12)
            if hit and not pas:
                cv.box(tx - 2, y + 20, pw + 4, 16, r=3.5, fill=c(col, 0.28 * a, "surface2"))
            if pas:
                cv.text(tx, y + 28, s, 12, c("text", a, "surface2"), anchor="lm")
            tx += pw
    for k, (name, bits, bcol, note) in enumerate(strips):
        sy = y + 47 + k * 18
        cv.text(x + 11, sy + 5, name, 10.5, c("text2", a, "surface2"), anchor="lm")
        for i, on in enumerate(bits):
            cv.box(x + 11 + lw + i * 4.6, sy, 3.3, 10, r=1.0, fill=c(bcol, (0.95 if on else 0.2) * a, "surface2"))
        cv.text(x + 11 + lw + 26 * 4.6 + 8, sy + 5, note, 10.5, c(bcol, a, "surface2"), "sb", "lm")


def draw_search(theme, t):
    cv = Canvas(theme)
    c = cv.c
    step = chrome(cv, "How a search runs", S_STEPS, t, S_T)
    lens, words, meaning, inside, pick = SEARCH
    # the question
    cv.box(16, 56, 190, 100, fill=c("surface"), line=c("text3") if step == 0 else c("border"))
    cv.text(28, 65, "Question", 11.5, c("text3", 1, "surface"))
    shown = int(clamp(t / 1.5) * sum(len(q) for q in QUESTION))
    for i, q in enumerate(QUESTION):
        part = q[:max(0, shown)]
        last = 0 < shown <= len(q) or (shown > len(q) and i == len(QUESTION) - 1)   # the line the caret is on
        shown -= len(q)
        cv.text(28, 86 + i * 19, part, 13.5, c("text", 1, "surface"))
        if last and t < 1.8 and int(t * 4) % 2 == 0:
            cv.line([(28 + cv.width(part, 13.5) + 1.5, 87 + i * 19), (28 + cv.width(part, 13.5) + 1.5, 102 + i * 19)],
                    c("accent"), 1.2)
    # the two forms of the question
    a = ease(t, S_T[1], S_T[1] + 0.4)
    if a > 0:
        cv.box(16, 170, 190, 44, fill=c("surface", a), line=c("accent", a if step == 1 else 0.45 * a))
        cv.text(28, 177, "word match", 11.5, c("accent", a, "surface"), "sb")
        x = 28
        for w in TERMS:
            ww = cv.width(w, 10.5, "mono") + 10
            cv.box(x, 193, ww, 15, r=4, fill=c("accent", 0.12 * a, "surface"))
            cv.text(x + 5, 200.5, w, 10.5, c("text2", a, "surface"), "mono", "lm")
            x += ww + 5
        cv.arrow([(207, 192), (217, 192)], c("accent", a), 1.4, 4)
    a = ease(t, S_T[2], S_T[2] + 0.4)
    if a > 0:
        cv.box(16, 226, 190, 50, fill=c("surface", a), line=c("teal", a if step == 2 else 0.45 * a))
        cv.text(28, 233, "meaning similarity", 11.5, c("teal", a, "surface"), "sb")
        cv.text(194, 234, "embedding", 10.5, c("text3", a, "surface"), anchor="ra")
        for i in range(26):
            on = QBITS[i] and t > S_T[2] + 0.25 + i * 0.02
            cv.box(28 + i * 6.4, 255, 4.6, 10, r=1.2, fill=c("teal", (0.95 if on else 0.2) * a, "surface"))
        cv.arrow([(207, 251), (217, 251)], c("teal", a), 1.4, 4)
    # the wiki's own pages
    wk = ease(t, S_T[4] + 0.2, S_T[4] + 0.7)
    cv.box(16, 300, 190, 80, fill=c("surface"), line=c("violet", lerp(0, 1 if step == 4 else 0.5, wk), "border"))
    cv.text(28, 309, "The wiki's pages", 11.5, c("violet", wk, c("text3", 1, "surface")), "sb" if wk > 0.5 else "ui")
    for i in range(4):
        hit = i in (0, 2)
        cv.box(28, 333 + i * 10.5, (150, 118, 140, 96)[i], 5, r=2.5,
               fill=c("violet", 0.75 * wk if hit else 0, c("strong", 0.6, "surface")))
    # every passage
    cv.box(222, 56, 324, 324, fill=c("surface"), line=c("border") if step not in (1, 2, 3) else c("strong"))
    cv.text(236, 65, "Every passage", 11.5, c("text3", 1, "surface"))
    cv.text(532, 66, "one row, one paper", 10.5, c("text3", 1, "surface"), anchor="ra")
    pa = ease(t, S_T[3] + 0.2, S_T[3] + 0.8)
    band = c("text", 0.11 * pa, "surface")
    kx = 238                                       # the key: each entry comes with the step that brings it
    for name, label, t0 in (("accent", "word", S_T[1] + 0.6), ("teal", "meaning", S_T[2] + 0.7),
                            ("ring", "both", S_T[2] + 0.7), ("band", "best-matching papers", S_T[3] + 0.2)):
        ka = ease(t, t0, t0 + 0.4)
        if name == "band":
            cv.box(kx - 1.5, 363.5, 11, 9, r=2.5, fill=c("text", 0.2 * ka, "surface"))
        elif name == "ring":
            cv.dot(kx + 4, 368, 5.0, line=c("teal", ka, "surface"), lw=1.4)
            cv.dot(kx + 4, 368, 3.2, fill=c("accent", ka, "surface"))
        else:
            cv.dot(kx + 4, 368, 3.5, fill=c(name, ka, "surface"))
        cv.text(kx + 14, 368, label, 10, c("text2", ka, "surface"), anchor="lm")
        kx += 14 + cv.width(label, 10) + 13

    def at(r, col):
        return 242 + col * 11.6, 98 + r * 21.2

    sweeps = [("accent", words, S_T[1] + 0.6, S_T[1] + 1.9), ("teal", meaning, S_T[2] + 0.7, S_T[2] + 2.0)]
    for r in REL:
        cv.box(234, 98 + r * 21.2 - 8.5, 300, 17, r=6, fill=band)
    fly = {}
    for i, d in enumerate(pick):                   # which list row each chosen passage flies to
        fly[d] = [j for j in range(10) if j not in WIKI_CAND][i]
    for r in range(ROWS):
        for col in range(lens[r]):
            x, y = at(r, col)
            over = band if r in REL else c("surface")
            state = []
            for name, hits, t0, t1 in sweeps:
                tx = lerp(t0, t1, (x - 236) / 300)
                if (r, col) in hits and t >= tx:
                    state.append((name, t - tx))
            if (r, col) in inside:
                ti = S_T[3] + 1.2 + (hash((r, col)) % 9) * 0.1
                if t >= ti:
                    state.append((inside[r, col], t - ti))
            dim = 1 - 0.55 * pa if r not in REL else 1
            if not state:
                cv.dot(x, y, 3.1, fill=c(c("text3"), 0.35 * pa if r in REL else 0, c("strong", 0.75 * dim, over)))
                continue
            pop = max(0.0, 1 - min(age for _, age in state) / 0.25)
            if len(state) > 1:
                cv.dot(x, y, 5.2 + pop * 1.6, line=c(state[1][0], 1, over), lw=1.5)
            cv.dot(x, y, 3.5 + pop * 1.6, fill=c(state[0][0], 1, over))
    for name, _, t0, t1 in sweeps:
        if t0 <= t <= t1:
            x = lerp(236, 536, (t - t0) / (t1 - t0))
            cv.line([(x, 88), (x, 356)], c(name, 0.55, "surface"), 1.6)
    # one passage of each search, held up while its step lasts
    shows = [("accent", words, REL[1:3], "has the question's words", WORD_EX, ()),
             ("teal", meaning - words, REL[:3], "none of the question's words", MEAN_EX, STRIPS)]
    for k, (name, hits, rows, label, parts, bits) in enumerate(shows):   # `rows`: where the box has room below
        r, col = min((d for d in hits if d[0] in rows), key=lambda d: (d[1], d[0]))
        x, y = at(r, col)
        tx = lerp(sweeps[k][2], sweeps[k][3], (x - 236) / 300)
        callout(cv, x, y, min(ease(t, tx, tx + 0.2), 1 - ease(t, S_T[k + 2] - 0.3, S_T[k + 2] - 0.05)), name, label,
                parts, bits)
    # candidates, reranked, results
    cv.arrow([(548, 218), (559, 218)], c("text3", ease(t, S_T[4], S_T[4] + 0.4)), 1.6, 4.5)
    cv.box(566, 56, 258, 324, fill=c("surface"), line=c("strong") if step >= 4 else c("border"))
    head = "Results" if step == 6 else "Scored by the reranker" if step == 5 else "Candidates"
    cv.text(580, 65, head, 11.5, c("text3", 1, "surface"))
    if step >= 4:
        cv.text(810, 66, "the best 8" if step == 6 else "50 + 25", 10.5,
                c("text2", ease(t, S_T[4] + 0.6, S_T[4] + 1.0), "surface"), anchor="ra")
    order = sorted(range(10), key=lambda i: -RELEVANCE[i])
    sort = ease(t, S_T[5] + 2.0, S_T[5] + 2.9)
    ids = ease(t, S_T[6] + 0.2, S_T[6] + 0.9)
    reading = int((t - (S_T[5] + 0.3)) / 0.15) if S_T[5] + 0.3 <= t < S_T[5] + 1.8 else -1
    wiki_src = {WIKI_CAND[0]: (103, 335.5), WIKI_CAND[1]: (98, 356.5)}
    src = {j: at(*d) for d, j in fly.items()} | wiki_src
    for i in range(10):
        colr = "violet" if i in WIKI_CAND else "text2"
        t0 = S_T[4] + 0.1 + i * 0.09 + (0.5 if i in WIKI_CAND else 0)
        arrive = ease(t, t0, t0 + 0.8)
        if arrive <= 0:
            continue
        y = lerp(98 + i * 27.4, 98 + order.index(i) * 27.4, sort)
        if arrive < 1:                             # on its way from the passages
            sx, sy = src[i]
            cv.dot(lerp(sx, 584, arrive), lerp(sy, y + 5, arrive) - 26 * arrive * (1 - arrive), 3.6,
                   fill=c(colr if i in WIKI_CAND else "text", 1, "surface"))
            continue
        show = ease(t, t0 + 0.8, t0 + 1.0)
        out = ids * 0.78 if order.index(i) >= 8 else 0
        al = show * (1 - out)
        if i == reading:
            cv.box(573, y - 6, 244, 22, r=6, fill=c("text", 0.07, "surface"), line=c("text2", 0.9, "surface"), lw=1.2)
        cv.box(580, y + 1, 8, 8, r=2.5, fill=c(colr, al, "surface"))
        if ids < 1:
            cv.box(596, y + 2, 118, 6, r=3, fill=c("strong", 0.8 * al * (1 - ids), "surface"))
        if ids > 0 and IDS[i]:
            cv.text(596, y + 5, IDS[i], 10, c("violet" if i in WIKI_CAND else "text", ids, "surface"), "mono", "lm")
        scored = ease(t, S_T[5] + 0.3 + i * 0.15, S_T[5] + 0.3 + i * 0.15 + 0.3)
        if scored > 0:
            mx, mw = lerp(742, 768, ids), lerp(70, 44, ids)      # the bars make room for the IDs
            cv.box(mx, y + 2, mw, 6, r=3, fill=c("strong", 0.5 * al, "surface"))
            cv.box(mx, y + 2, mw * RELEVANCE[i] * scored, 6, r=3, fill=c("text2", al, "surface"))
    return cv.done()


# --------------------------------------------------------------------------------------------------- the wiki

K_T = [0.0, 3.0, 6.0, 9.8, 12.8, 16.0, 19.4, 22.6, 26.4, 29.2]
K_STEPS = [
    ("You name a topic. An agent drafts scope rules, searches and tags.", ""),
    ("Six sources are searched. OpenAlex supplies each paper's record.", ""),
    ("A decision model reads each abstract: in scope, or parked. Duplicates merge; tags are set.", ""),
    ("Open full text is fetched where it exists: PubMed Central, or an open PDF.", ""),
    ("Paragraphs and figure legends are indexed. The library is searchable from here on.", ""),
    ("On a scheduled run, agents take a batch. One checks each paper's scope in its full text.", ""),
    ("A writer states the paper's claims, each tied to the sentence it rests on.", ""),
    ("A blind reviewer judges each claim; code checks every quote. Flagged ones are repaired and rechecked.", ""),
    ("The paper gets its source page. Verified findings join the topic pages.", ""),
]
NODE_W, NODE_H, GAP = 148, 140, 15
LANE1, LANE2 = 66, 238
N1 = ["Name a topic", "Find new papers", "Screen them", "Fetch full text", "Make them searchable"]
N2 = ["Read in full", "Write the claims", "Check them", "Source page", "Topic pages"]
PARKED = [1, 4, 7, 9, 12, 14]
DUP = (11, 10)                                     # the first is a second record of the other
NO_TEXT = [10, 13]
TAGS = ["violet", "teal", "accent", "ok"]


def nx(i):
    return 20 + i * (NODE_W + GAP)


def node(cv, lane, i, title, state):
    """state: 0 not reached, 1 at work, 2 done."""
    c = cv.c
    cv.box(nx(i), lane, NODE_W, NODE_H, fill=c("surface", 1 if state else 0.55),
           line=c("accent") if state == 1 else c("border"), lw=1.3 if state == 1 else 1)
    cv.text(nx(i) + 11, lane + 9, title, 12, c("text" if state else "text3", 1, "surface"), "sb")


def slot(i, k, cols=5, top=36, pitch=23):
    return nx(i) + 16 + (k % cols) * 24.5, LANE1 + top + (k // cols) * pitch


def claim(cv, x, y, a, pid="", verdict=None, va=1.0, fixed=0.0):
    c = cv.c
    cv.box(x, y, 128, 26, r=6, fill=c("surface2", a, "surface"), line=c("border", a, "surface"))
    cv.text(x + 6, y + 4, "“", 15, c("accent", a, c("surface2", a, "surface")), "sb")
    cv.box(x + 17, y + 10, 36, 6, r=3, fill=c("text3", 0.7 * a, "surface2"))
    cv.box(x + 57, y + 8, 27, 10, r=2.5, fill=c("mark", a, "surface2"))
    cv.box(x + 60, y + 11.5, lerp(13, 21, fixed), 3, r=1.5, fill=c("text2", 0.8 * a, "mark"))
    cv.text(x + 88, y + 13, pid, 10, c("text2", a, "surface2"), "mono", "lm")
    if verdict is not None:
        col = "ok" if verdict else "bad"
        cv.dot(x + 110, y + 13, 7.5 * va, fill=c(col, 0.16, "surface2"), line=c(col, va, "surface2"), lw=1.2)
        (cv.tick if verdict else cv.cross)(x + 110, y + 13, 7 * va, c(col, va, "surface2"))


def draw_wiki(theme, t):
    cv = Canvas(theme)
    c = cv.c
    step = chrome(cv, "From a topic to a wiki", K_STEPS, t, K_T)
    lib, wik = step < 5, step >= 5
    cv.text(20, 47, "The library", 11.5, c("text" if lib else "text3"), "sb")
    cv.text(20 + cv.width("The library", 11.5, "sb") + 8, 47,
            "when you press Build: an agent's draft, then code and a decision model", 11.5, c("text3"))
    cv.text(20, 220, "The wiki", 11.5, c("text" if wik else "text3"), "sb")
    cv.text(20 + cv.width("The wiki", 11.5, "sb") + 8, 220, "on a run you schedule, weekly by default: agents read a batch",
            11.5, c("text3"))
    for i, name in enumerate(N1):
        node(cv, LANE1, i, name, 1 if step == i else 2 if step > i else 0)
        if i:
            cv.arrow([(nx(i) - GAP + 3, LANE1 + 70), (nx(i) - 5, LANE1 + 70)], c("strong" if step >= i else "border"), 1.4, 4)
    for i, name in enumerate(N2):
        s = step - 5
        node(cv, LANE2, i, name, 1 if s == i or (s == 3 and i == 4) else 2 if s > i else 0)
        if i:
            cv.arrow([(nx(i) - GAP + 3, LANE2 + 70), (nx(i) - 5, LANE2 + 70)],
                     c("strong" if s >= i or (s == 3 and i == 4) else "border"), 1.4, 4)
    # 1 the topic and the draft
    x, y = nx(0), LANE1
    typed = "Movement and hearing"
    cv.box(x + 10, y + 32, 128, 24, r=6, fill=c("surface2", 1, "surface"))
    part = typed[:int(clamp(t / 1.1) * len(typed))]
    cv.text(x + 16, y + 44, part, 11, c("text", 1, "surface2"), anchor="lm")
    if t < 1.3 and int(t * 4) % 2 == 0:
        cv.line([(x + 17.5 + cv.width(part, 11), y + 37), (x + 17.5 + cv.width(part, 11), y + 51)], c("accent"), 1.2)
    for i, w in enumerate(("scope rules", "searches", "tags")):
        a = ease(t, 1.3 + i * 0.3, 1.6 + i * 0.3)
        cv.box(x + 10, y + 66 + i * 22, cv.width(w, 11) + 30, 17, r=8.5, fill=c("accent", 0.1 * a, "surface"))
        cv.tick(x + 21, y + 74.5 + i * 22, 6 * a, c("accent", a, "surface"), 1.4)
        cv.text(x + 31, y + 74.5 + i * 22, w, 11, c("text2", a, "surface"), anchor="lm")
    # 2 the sources
    x = nx(1)
    for i, w in enumerate(("OpenAlex", "PubMed", "Europe PMC", "Crossref", "arXiv", "bioRxiv")):
        a = ease(t, K_T[1] + 0.1 + i * 0.1, K_T[1] + 0.4 + i * 0.1)
        if a > 0:
            cv.text(x + 12 + (i % 2) * 68, LANE1 + 32 + (i // 2) * 14.5, w, 10.5,
                    c("text" if i == 0 else "text2", a, "surface"), "sb" if i == 0 else "ui")
    # the papers of the library lane
    judged = {k: K_T[2] + 0.75 + n * 0.08 for n, k in enumerate(random.Random(5).sample(range(15), 15))}
    kept = [k for k in range(15) if k not in PARKED and k != DUP[0]]
    for k in range(15):
        born = K_T[1] + 0.9 + k * 0.06
        if t < born:
            continue
        fx, fy = slot(1, k, top=76, pitch=20.5)
        sx, sy = slot(2, k)
        go = ease(t, K_T[2] + 0.05 + k * 0.02, K_T[2] + 0.6 + k * 0.02)
        px, py, sc, line, fill, a, nlines = lerp(fx, sx, go), lerp(fy, sy, go), ease(t, born, born + 0.2), "strong", \
            "surface", 1.0, 0
        v = ease(t, judged[k], judged[k] + 0.25)
        if k in PARKED:
            tx, ty = nx(2) + 58 + PARKED.index(k) * 13.5, LANE1 + 116
            px, py, sc = lerp(px, tx, v), lerp(py, ty, v), lerp(sc, 0.72, v)
            line, a, fill = c("text3", v, c("strong", 1, "surface")), 1 - 0.3 * v, c("surface2", v, "surface")
        else:
            line = c("ok", v, c("strong", 1, "surface"))
            fill = c("ok", 0.12 * v, "surface")
            if k == DUP[0]:
                m = ease(t, K_T[2] + 2.0, K_T[2] + 2.45)
                dx, dy = slot(2, DUP[1])
                px, py, a = lerp(px, dx, m), lerp(py, dy, m), 1 - m
            else:
                n = kept.index(k)
                gx, gy = nx(3) + 22 + (n % 4) * 27, LANE1 + 40 + (n // 4) * 30
                g = ease(t, K_T[3] + 0.05 + n * 0.03, K_T[3] + 0.6 + n * 0.03)
                if g > 0:                          # what it leaves behind: the still picture shows where papers passed
                    cv.paper(sx, sy, line=c("ok", 0.4 * g, "surface"), fill=c("ok", 0.05 * g, "surface"))
                px, py = lerp(px, gx, g), lerp(py, gy, g)
                got = ease(t, K_T[3] + 0.85 + n * 0.1, K_T[3] + 1.1 + n * 0.1)
                if k in NO_TEXT:
                    a = 1 - 0.5 * got
                else:
                    nlines = 4 if got > 0.5 else 0
                    full = [q for q in kept if q not in NO_TEXT]
                    r = full.index(k)
                    hx, hy = nx(4) + 14, LANE1 + 36 + r * 16.5 - 4.5
                    h = ease(t, K_T[4] + 0.05 + r * 0.04, K_T[4] + 0.6 + r * 0.04)
                    if h > 0:
                        cv.paper(gx, gy, line=c("ok", 0.4 * h, "surface"), fill=c("ok", 0.05 * h, "surface"), lines=4,
                                 lcol=c("text3", 0.4 * h, "surface"))
                    px, py = lerp(px, hx, h), lerp(py, hy, h)
                    sc = lerp(sc, 0.0, ease(t, K_T[4] + 0.7 + r * 0.12, K_T[4] + 0.95 + r * 0.12))
        if a <= 0.02 or sc <= 0.02:
            continue
        w, hgt = 12 * sc, 15 * sc
        col = line if isinstance(line, tuple) else c(line, a, "surface")
        cv.paper(px + 6 - w / 2, py + 7.5 - hgt / 2, w, hgt, line=c(col, a, "surface"),
                 fill=fill if isinstance(fill, tuple) else c(fill), lines=nlines, lcol=c("text3", a, "surface"))
        if k in kept and sc > 0.9:
            tg = ease(t, K_T[2] + 2.5 + kept.index(k) * 0.04, K_T[2] + 2.75 + kept.index(k) * 0.04)
            cv.dot(px + 11.5, py + 1, 2.6 * tg, fill=c(TAGS[k % 4], a, "surface"))
    pk = ease(t, K_T[2] + 0.9, K_T[2] + 1.3)
    if pk > 0:
        cv.text(nx(2) + 12, LANE1 + 123.5, "parked", 10.5, c("text3", pk, "surface"), anchor="lm")
    nt = ease(t, K_T[3] + 1.5, K_T[3] + 1.9)
    if nt > 0:
        cv.text(nx(3) + 12, LANE1 + 118, "2 by abstract only", 10.5, c("text3", nt, "surface"), anchor="lm")
    rng = random.Random(11)
    for r in range(6):                             # the passages, as in the search's picture
        n = rng.randint(7, 10)
        for i in range(n):
            a = ease(t, K_T[4] + 0.8 + r * 0.12 + i * 0.03, K_T[4] + 0.95 + r * 0.12 + i * 0.03)
            cv.dot(nx(4) + 20 + i * 11.6, LANE1 + 39 + r * 16.5, 3.1 * a, fill=c("text3", 0.9, "surface"))
    # the batch goes down to the wiki lane
    path = [(nx(4) + 74, LANE1 + NODE_H), (nx(4) + 74, 212), (9, 212), (9, LANE2 + 70), (15, LANE2 + 70)]
    cv.arrow(path, c("accent" if step == 5 else "strong" if step > 5 else "border"), 1.4, 4)
    x, y = nx(0), LANE2
    go = ease(t, K_T[5] + 0.1, K_T[5] + 1.0)
    if t >= K_T[5] + 0.1:
        if go < 1:
            total = [(path[i + 1][0] - path[i][0]) ** 2 + (path[i + 1][1] - path[i][1]) ** 2 for i in range(4)]
            total = [d ** 0.5 for d in total]
            d = go * sum(total)
            for i in range(4):
                if d <= total[i] or i == 3:
                    f = clamp(d / total[i])
                    cv.paper(lerp(path[i][0], path[i + 1][0], f) - 6, lerp(path[i][1], path[i + 1][1], f) - 7.5,
                             line=c("accent"), lines=4)
                    break
                d -= total[i]
        else:
            g = ease(t, K_T[5] + 1.0, K_T[5] + 1.35)
            w, h = lerp(12, 58, g), lerp(15, 86, g)
            px, py = lerp(x - 5, x + 60 - w / 2, g), lerp(y + 62.5, y + 34, g)
            cv.paper(px, py, w, h, line=c("strong", 1, "surface"), lines=9 if g > 0.6 else 4,
                     lcol=c("text3", 0.8, "surface"))
            r0, r1 = K_T[5] + 1.4, K_T[5] + 2.3
            if r0 <= t <= r1:
                ry = lerp(py + 14, py + h - 16, (t - r0) / (r1 - r0))
                cv.box(px + 5, ry, w - 10, 11, r=3, fill=c("accent", 0.22, "surface"))
            for i in range(2):
                cv.paper(x + 116, y + 40 + i * 24, line=c("strong", 0.7 * g, "surface"), lines=4,
                         lcol=c("text3", 0.5 * g, "surface"))
    # the claims, written and checked
    for i in range(3):
        a = ease(t, K_T[6] + 0.3 + i * 0.45, K_T[6] + 0.7 + i * 0.45)
        if a > 0:
            claim(cv, lerp(nx(0) + 80, nx(1) + 10, a), LANE2 + 36 + i * 32, a, ("#p12", "#fig2", "#p31")[i])
        mv = ease(t, K_T[7] + 0.1 + i * 0.1, K_T[7] + 0.7 + i * 0.1)
        if mv > 0:
            tv = K_T[7] + 0.9 + i * 0.35
            verdict, va, fixed = None, 1.0, 0.0
            if t >= tv:
                verdict, va = (i != 2), ease(t, tv, tv + 0.2)
                if i == 2:
                    fixed = ease(t, tv + 0.55, tv + 0.95)
                    if t >= tv + 1.05:
                        verdict, va = True, ease(t, tv + 1.05, tv + 1.25)
            shake = 2.2 * (1 - abs(2 * clamp((t - tv - 0.5) / 0.5) - 1)) * (-1) ** int(t * 14) if i == 2 and tv + 0.5 < t < tv + 1.0 else 0
            claim(cv, lerp(nx(1) + 10, nx(2) + 10, mv) + shake, LANE2 + 36 + i * 32, mv, "", verdict, va, fixed)
    # the source page and the topic pages
    x, y = nx(3), LANE2
    a = ease(t, K_T[8] + 0.1, K_T[8] + 0.5)
    if a > 0:
        cv.box(x + 34, y + 32, 80, 98, r=5, fill=c("surface", 1), line=c("strong", a, "surface"), lw=1.1)
        cv.box(x + 43, y + 42, 44, 6, r=3, fill=c("text2", a, "surface"))
        for i in range(3):
            la = ease(t, K_T[8] + 0.4 + i * 0.2, K_T[8] + 0.9 + i * 0.2)
            lx = lerp(nx(2) + 30, x + 43, la)
            ly = lerp(LANE2 + 49 + i * 32, y + 62 + i * 20, la)
            if la > 0:
                cv.tick(lx + 4, ly + 3, 6, c("ok", la, "surface"), 1.4)
                cv.box(lx + 12, ly, (48, 40, 52)[i], 6, r=3, fill=c("text3", 0.75 * la, "surface"))
                cv.box(lx + 12, ly + 9, (30, 44, 24)[i], 4, r=2, fill=c("mark", la, "surface"))
    x = nx(4)
    ta = ease(t, K_T[8] + 0.9, K_T[8] + 1.3) if step == 8 else 0
    if ta > 0:
        cv.box(x + 44, y + 30, 84, 94, r=5, fill=c("surface"), line=c("strong", 0.55 * ta, "surface"))
        cv.box(x + 28, y + 38, 84, 94, r=5, fill=c("surface"), line=c("strong", ta, "surface"), lw=1.1)
        cv.box(x + 37, y + 47, 40, 6, r=3, fill=c("text2", ta, "surface"))
        for i in range(4):
            cv.box(x + 37, y + 62 + i * 12, (66, 58, 62, 50)[i], 5, r=2.5, fill=c("strong", 0.7 * ta, "surface"))
    f = ease(t, K_T[8] + 1.4, K_T[8] + 2.0)
    if f > 0:
        fx, fy = lerp(nx(3) + 55, x + 37, f), lerp(y + 82, y + 112, f)
        cv.box(fx - 3, fy - 3.5, 72, 12, r=4, fill=c("ok", 0.16 * f, "surface"))
        cv.tick(fx + 3, fy + 2.5, 5.5, c("ok", f, "surface"), 1.3)
        cv.box(fx + 10, fy, 54, 5, r=2.5, fill=c("ok", 0.8 * f, "surface"))
    return cv.done()


# ------------------------------------------------------------------------------------------------------ files

def save(frames, path):
    """One palette for the whole film, taken from frames along it, so no colour flickers between frames."""
    picks = frames[::max(1, len(frames) // 14)] + [frames[-1]]
    sheet = Image.new("RGB", (W, H * len(picks)))
    for i, f in enumerate(picks):
        sheet.paste(f, (0, i * H))
    pal = sheet.quantize(colors=255, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    q = [f.quantize(palette=pal, dither=Image.Dither.NONE) for f in frames]
    q = [q[-1]] * (HOLD // MS) + q                 # the finished picture first; Pillow writes repeats as one long frame
    q[0].save(path, save_all=True, append_images=q[1:], duration=MS, loop=0)
    return path.stat().st_size


SEARCH = search_data()
FILMS = {"pipeline-search": (draw_search, S_T), "pipeline-wiki": (draw_wiki, K_T)}


def main(argv):
    here = Path(__file__).resolve().parent
    stills = Path(argv[argv.index("--stills") + 1]) if "--stills" in argv else None
    theme = LIGHT if "--light" in argv else DARK
    for name, (draw, times) in FILMS.items():
        frames = [draw(theme, i * MS / 1000) for i in range(int(times[-1] * 1000 / MS) + 1)]
        size = save(frames, here / f"{name}.gif")
        print(f"{name}.gif  {len(frames)} frames  {size / 1024:.0f} KB")
        if stills:
            stills.mkdir(parents=True, exist_ok=True)
            for n, t1 in enumerate(times[1:], 1):
                frames[min(len(frames) - 1, int((t1 - 0.08) * 1000 / MS))].save(stills / f"{name}-{n}.png")


if __name__ == "__main__":
    main(sys.argv[1:])
