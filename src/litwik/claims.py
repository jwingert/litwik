"""Claims: each paper's findings, with verbatim span anchors, checked twice before use (a wiki's CLAUDE.md, section 9).

A claim is one finding, method fact or interpretation of one paper. It is written to stand on its own and carries:
- the exact sentence(s) it rests on (`span`), stored as the passage's own characters;
- the passage they come from (`pid`): `<citekey>#p12` for a body paragraph (the citation anchor, never the search
  window `#p12.1`), `#a1` for the abstract, `#fig2` and `#figS4` for legends, `#s3` for supplement text;
- the passages that establish its study-wide context, when that is not in the span (`context_pids`: species,
  preparation, recording method, the area studied, what state labels such as "A" or "Q" mean, the task);
- where it rests on a figure, the panel in the paper's own style (`figure`: "Fig. 2c").

Two checks decide whether a claim may reach the wiki or an answer:
1. Span (deterministic, here). The span occurs in that passage, after quotes, dashes, spaces and letter case are
   normalized, and starts and ends on whole words. Each figure named exists for the paper, each context passage
   exists, the claim's id is unique, and the controlled fields hold allowed values.
   When the parser has put a passage's text into another one since (the end of a legend that had gone on into the next
   section: passages.was), the span is found there, and the claim is given that passage.
2. Support (a second model pass: the extract-claims workflow). A blind reader judges whether the span supports the
   claim as written. Its verdict counts only when it names the claim it judged (the claim's first words), is
   'supported' and lists no problems.
Only claims that pass both are used: the `verified_claims` view. The rest stay in the table with the reason, so a
rerun can repair them.

Lean ingest (the lean-ingest workflow, adopted 2026-11-22): one writer reads the paper and writes its general
findings (`<citekey>.findings.jsonl`: results at the level of a Results heading, each with its scope, what was done
about the other state variables, and the ids of its evidence), its claims (evidence items carry `gid` and `role`:
main, supporting or control) and its source page; a blind reviewer judges the claims, each general finding against
its evidence, and the page; a repair fixes what was flagged, and a recheck judges what the repair changed. `check`
also checks the general findings' structure, `import` stores them (`general_findings`; the `verified_findings`
view), and `publish` installs the page in the wiki.

Usage, from inside the wiki (each command takes --help):
  litwik claims prepare <citekey> ...    write each paper's passages for the extractors and the workflow's args
  litwik claims check <file> ...         check extractor output: spans, figures, fields, general findings (exit 1 on failures)
  litwik claims import [<citekey> ...]   load extractor output and support verdicts into the knowledge base
  litwik claims recheck [<citekey> ...]  re-run the span check on stored claims (build does this after re-indexing)
  litwik claims stale [<citekey> ...]    verified claims the span check of today would not pass; changes nothing
  litwik claims override <citekey> ...   apply overrides.jsonl to stored claims; import nothing
  litwik claims show <citekey>           a paper's verified claims, for writing its page (--all, --json)
  litwik claims report [<citekey> ...]   counts per paper and every flagged claim with its reason (--md <file>)
  litwik claims publish <citekey> ...    install lean papers' pages as wiki source pages (--force for reviewed pages)
  litwik claims flagged [<citekey> ...]  write each source page's "Flagged by the reviewer" section (publish does too)

`import` refuses a paper whose files are unusable, whose verdicts are missing, or whose knowledge-base version is
not the one `prepare` gave the extractors, and skips a paper whose files and overrides are unchanged since its last
import (--force overrides all three). A human's or an audit's decision on one claim's support goes in
<kb dir>/claims/overrides.jsonl (load_overrides); import applies it while it still names that claim. The controlled
values and the domain guidance are the wiki's claims file (`[files] claims` in wiki.toml, default
config/claims.json). Working files live under <kb dir>/claims: input/ (the papers as the extractors read them, and
what was prepared), out/ (claims and verdicts), archive/ (earlier runs).
"""

from __future__ import annotations

import argparse
import functools
import hashlib
import json
import re
import shutil
import sys
import textwrap
import time
import unicodedata
from pathlib import Path

from . import owntext
from .common import ASSETS, KB_DIR, SOURCES, WIKI, connect
from .parse import OVERLAP

WORK = KB_DIR / "claims"
CONFIG = WIKI.files.get("claims") or WIKI.root / "config" / "claims.json"
VERDICTS = ("supported", "partly", "unsupported")

# Columns added to the claims table on 2026-11-21 (build.py's SCHEMA has them for new databases). gid and role were
# added on 2026-11-22 for the two-level (lean) ingest: the general finding an evidence item supports, and its role.
COLUMNS = {"kind": "TEXT", "cid": "TEXT", "context_pids": "TEXT", "span_note": "TEXT", "support_verdict": "TEXT",
           "support_problems": "TEXT", "support_note": "TEXT", "verifier": "TEXT", "version": "TEXT",
           "gid": "TEXT", "role": "TEXT"}
VIEW = ("CREATE VIEW IF NOT EXISTS verified_claims AS SELECT * FROM claims "
        "WHERE verified_span = 1 AND verified_support = 1")
ROLES = ("main", "supporting", "control")
# A passage belongs to the Methods when the first part of its section path is a methods heading.
METHODS_RX = re.compile(r"(?i)^(star\W*methods|(online |supplementary |supplemental )?methods?( and materials)?|"
                        r"materials? and methods|experimental (procedures|model and subject details)|method details|"
                        r"quantification and statistical analysis|resource availability)$")
# General findings (lean ingest, 2026-11-22): a paper's results at the level of a Results heading or an abstract
# sentence, each resting on evidence items in the claims table. One is verified when its structure checks and one of
# its evidence items is verified (verified_evidence), and the reviewer judged the statement supported, as written, by
# that evidence (verified_support).
FINDINGS_TABLE = ("CREATE TABLE IF NOT EXISTS general_findings (id INTEGER PRIMARY KEY, citekey TEXT, gid TEXT, "
                  "statement TEXT, species TEXT, area TEXT, layer TEXT, cell_type TEXT, state_variable TEXT, "
                  "direction TEXT, figure TEXT, other_states TEXT, other_states_pids TEXT, evidence TEXT, "
                  "interpretations TEXT, check_note TEXT, verified_evidence INTEGER, support_verdict TEXT, "
                  "support_problems TEXT, support_note TEXT, verified_support INTEGER, model TEXT, verifier TEXT, "
                  "version TEXT, created TEXT)")
FINDINGS_VIEW = ("CREATE VIEW IF NOT EXISTS verified_findings AS SELECT * FROM general_findings "
                 "WHERE verified_evidence = 1 AND verified_support = 1")

DEFAULTS = {
    "kinds": ["finding", "method", "interpretation"],
    "directions": ["increase", "decrease", "no change", "mixed"],
    "state_variables": [],  # a wiki lists its own; empty accepts any value
    "span_words": [5, 150],
    # Back matter carries no findings. Matched against the last part of a passage's section path.
    "skip_sections": [r"(?i)^(acknowledge?ments?|author contributions?|competing (financial )?interests?|"
                      r"conflicts? of interest|declarations? of interests?|funding( information)?|"
                      r"((data|code|software|materials?)( and (data|code|software|materials?))?) availability|"
                      r"lead contact|additional information|supplement(al|ary) information|reporting summary|"
                      r"ethics declarations?)$"],
    "guidance": "",
}

_TRANS = str.maketrans({**{c: "'" for c in "‘’‚‛′´`"},
                        **{c: '"' for c in "“”„‟″«»"},
                        **{c: "-" for c in "‐‑‒–—―−﹘﹣－"},
                        **{c: None for c in "­​‌‍⁠﻿"}})
CHUNK = re.compile(r"^(.+#[a-z]+\d+)\.(\d+)$")  # a search window of a long paragraph: <citekey>#p12.2
# Figure labels as authors write them, most specific first. The IDs match figures.LABEL_RULES.
FIG_RULES = [
    (re.compile(r"\bfig(?:ure)?s?\.?\s*(\d+)\s*-+\s*figure\s+supplement\s+(\d+)", re.I), "fig{0}-supp{1}"),
    (re.compile(r"\bextended\s+data\s+fig(?:ure)?s?\.?\s*(\d+)", re.I), "edfig{0}"),
    (re.compile(r"\bextended\s+data\s+tables?\s*(\d+)", re.I), "edtable{0}"),
    (re.compile(r"\b(?:supplementary|supplemental|suppl\.?)\s+fig(?:ure)?s?\.?\s*s?(\d+)", re.I), "figS{0}"),
    (re.compile(r"\bfig(?:ure)?s?\.?\s*s(\d+)", re.I), "figS{0}"),
    (re.compile(r"\bfig(?:ure)?s?\.?\s*(\d+)s\b", re.I), "figS{0}"),  # 'Figure 1S'
    (re.compile(r"\b(?:(?:supplementary|supplemental|suppl\.?)\s+tables?\s*s?|tables?\s*s)(\d+)", re.I), "tableS{0}"),
    (re.compile(r"\btables?\s*(\d+)", re.I), "table{0}"),
    (re.compile(r"\bfig(?:ure)?s?\.?\s*(\d+)", re.I), "fig{0}"),
]
PANEL_WORDS = {"and", "or", "inset", "insets", "left", "right", "top", "bottom", "middle", "upper", "lower", "panel",
               "panels", "i", "ii", "iii", "iv", "v", "vi", "vii", "viii"}


def settings() -> dict:
    cfg = {k: (list(v) if isinstance(v, list) else v) for k, v in DEFAULTS.items()}
    if CONFIG.exists():
        cfg |= {k: v for k, v in json.loads(CONFIG.read_text(encoding="utf-8")).items() if not k.startswith("_")}
    return cfg


def migrate(conn) -> None:
    """Give an older claims table the columns this module writes, and create the verified_claims view."""
    conn.execute("CREATE TABLE IF NOT EXISTS claims (id INTEGER PRIMARY KEY, citekey TEXT, claim TEXT, span TEXT, "
                 "pid TEXT, figure TEXT, species TEXT, area TEXT, layer TEXT, cell_type TEXT, state_variable TEXT, "
                 "direction TEXT, verified_span INTEGER, verified_support INTEGER, model TEXT, created TEXT)")
    conn.execute("CREATE TABLE IF NOT EXISTS claim_relations (claim_a INTEGER, claim_b INTEGER, relation TEXT, "
                 "score REAL, evidence TEXT, source TEXT, created TEXT)")
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'papers'").fetchone():
        from .build import migrate_papers  # papers.version, which each claim records
        migrate_papers(conn)
    have = {r[1] for r in conn.execute("PRAGMA table_info(claims)")}
    for col, typ in COLUMNS.items():
        if col not in have:
            conn.execute(f"ALTER TABLE claims ADD COLUMN {col} {typ}")
    conn.execute("CREATE INDEX IF NOT EXISTS claims_citekey ON claims(citekey)")
    conn.execute(VIEW)
    conn.execute(FINDINGS_TABLE)
    conn.execute("CREATE INDEX IF NOT EXISTS general_findings_citekey ON general_findings(citekey)")
    conn.execute(FINDINGS_VIEW)
    conn.commit()


# ---------------------------------------------------------------------------------------------------- the span check

@functools.lru_cache(maxsize=8192)
def _norm_map(text: str) -> tuple[str, tuple[int, ...]]:
    """The text as the span check compares it (NFKC, straight quotes, ASCII hyphens, no soft hyphens, single spaces),
    and for each of its characters the index of the character in text it came from. Characters are normalized one at
    a time, the same way for spans and passages, so a match maps back to the passage's own characters."""
    out: list[str] = []
    where: list[int] = []
    space = True  # no leading space
    for i, ch in enumerate(text):
        for p in unicodedata.normalize("NFKC", ch).translate(_TRANS):
            if p.isspace():
                if not space:
                    out.append(" ")
                    where.append(i)
                    space = True
            else:
                out.append(p)
                where.append(i)
                space = False
    if out and out[-1] == " ":
        out.pop()
        where.pop()
    return "".join(out), tuple(where)


def normalize(text: str) -> str:
    return _norm_map(text or "")[0]


def _squeeze(text: str) -> tuple[str, list[int]]:
    """text without spaces, lower-cased letter by letter, and each kept character's position in text."""
    chars, where = [], []
    for i, ch in enumerate(text):
        if ch == " ":
            continue
        low = ch.lower()
        chars.append(low if len(low) == 1 else ch)
        where.append(i)
    return "".join(chars), where


def _on_edges(t: str, a: int, b: int) -> bool:
    """True when t[a:b] starts and ends at word boundaries of t, not inside a word."""
    inside = lambda x, y: x.isalnum() and y.isalnum()  # noqa: E731
    return not ((a > 0 and inside(t[a - 1], t[a])) or (b < len(t) and inside(t[b - 1], t[b])))


def locate(span: str, text: str) -> tuple[str, int, int, bool] | None:
    """Where a span occurs in a passage's normalized text: (match, start, end, on word edges), else None.

    'exact' compares normalized text; 'loose' also ignores spaces and letter case, which JATS text can split or join
    around inline markup and which a copy can lose at a line break. An occurrence on word edges is preferred."""
    s = normalize(span)
    if not s:
        return None
    t, _ = _norm_map(text)
    first = None
    i = t.find(s)
    while i >= 0:
        if _on_edges(t, i, i + len(s)):
            return "exact", i, i + len(s), True
        first = first or ("exact", i, i + len(s), False)
        i = t.find(s, i + 1)
    if first:
        return first
    sq, _ = _squeeze(s)
    tq, where = _squeeze(t)
    if not sq:
        return None
    k = tq.find(sq)
    while k >= 0:
        a, b = where[k], where[k + len(sq) - 1] + 1
        if _on_edges(t, a, b):
            return "loose", a, b, True
        first = first or ("loose", a, b, False)
        k = tq.find(sq, k + 1)
    return first


def find_span(span: str, text: str) -> tuple[str, str] | None:
    """('exact' | 'loose', the passage's own characters for the span) when the span occurs in text, else None."""
    hit = locate(span, text)
    if hit is None:
        return None
    match, a, b, _ = hit
    _, where = _norm_map(text)
    return match, text[where[a]:where[b - 1] + 1]


def anchor_of(pid: str) -> str:
    pid = (pid or "").strip()
    m = CHUNK.match(pid)
    return m.group(1) if m else pid


def paragraphs(conn, citekey: str) -> dict[str, dict]:
    """A paper's passages as whole paragraphs, keyed by citation anchor, in document order.

    The knowledge base splits long paragraphs into overlapping search windows (#p12.1, #p12.2: parse.py); a span
    may cross a window edge, so the check runs on the paragraph the windows came from."""
    out: dict[str, dict] = {}
    moved = "was" if "was" in {r[1] for r in conn.execute("PRAGMA table_info(passages)")} else "NULL AS was"
    for r in conn.execute(f"SELECT pid, kind, section, label, text, ord, {moved} FROM passages WHERE citekey = ? ORDER BY ord",
                          (citekey,)):
        m = CHUNK.match(r["pid"])
        a = m.group(1) if m else r["pid"]
        entry = out.setdefault(a, {"pid": a, "kind": r["kind"], "section": r["section"] or "", "label": r["label"] or "",
                                   "ord": r["ord"], "was": r["was"] or "", "parts": []})
        entry["parts"].append((int(m.group(2)) if m else 0, r["text"] or ""))
    for entry in out.values():  # ("was": the passage this text stood in until the parser changed, '' when none)
        parts = [t for _, t in sorted(entry.pop("parts"))]
        words = parts[0].split()
        for part in parts[1:]:
            w = part.split()
            if len(words) >= OVERLAP and words[-OVERLAP:] == w[:OVERLAP]:
                words += w[OVERLAP:]
            else:  # windows from another parser: keep every word, so no span is lost
                words += w
        entry["text"] = " ".join(words)
    return out


def passages_digest(paras: dict[str, dict]) -> str:
    """A fingerprint of a paper's text as the extractors read it."""
    h = hashlib.sha1()
    for a, p in paras.items():
        h.update(f"{a}\t{p['text']}\n".encode("utf-8"))
    return h.hexdigest()[:16]


def figure_ids(field: str, figs: dict[str, str] | None = None) -> tuple[list[str], list[str]]:
    """Figure IDs named in a claim's figure field ('Fig. 2c; Extended Data Fig. 3a' -> ['fig2', 'edfig3']) and the
    leftover words that are not panel letters or connectives, so that an unrecognized label fails the check. A field
    that is exactly one of the paper's figure IDs or labels (figs) names that figure."""
    field = normalize(field)
    if figs:
        for fid, label in figs.items():
            if field.lower() in (fid.lower(), normalize(label).lower()):
                return [fid], []
    # Cell Press style repeats the figure number: 'Figures 1A-1C' -> '1A-C', 'Figures 2A and 2D' -> '2A,D'
    while True:
        new = re.sub(r"(\d+)([A-Za-z])\s*(-|,|and|&)\s*\1([A-Za-z])\b", lambda m: f"{m[1]}{m[2]}"
                     f"{'-' if m[3] == '-' else ','}{m[4]}", field)
        if new == field:
            break
        field = new
    taken = [False] * len(field)
    found: list[tuple[int, str]] = []
    for pattern, fmt in FIG_RULES:
        for m in pattern.finditer(field):
            if any(taken[m.start():m.end()]):
                continue
            taken[m.start():m.end()] = [True] * (m.end() - m.start())
            found.append((m.start(), fmt.format(*m.groups())))
    rest = "".join(" " if taken[i] else ch for i, ch in enumerate(field))
    odd = [w for w in re.findall(r"[A-Za-z]+|\d+", rest)
           if w.isdigit() or (len(w) > 1 and w.lower() not in PANEL_WORDS)]
    return [fid for _, fid in sorted(found)], odd


SUPP_FIGURE = re.compile(r"^(?:supplementa(?:ry|l)|suppl?\.?)\s+(fig(?:ure)?\.?|table)\s*S?(\d+)[a-z]?\s*[:.|(]", re.I)


def figure_set(conn, citekey: str, own: bool = False) -> dict[str, str]:
    """The paper's figure and table IDs ('fig2', 'edfig3', 'figS4', 'fig1-supp1', 'table1') and their labels. A
    supplement's paragraph that opens with a figure's or table's label ('Supplementary Fig. 14: Tuning ...') is that
    figure, though it is no passage of its own. With `own`, without those of reviews and replies (owntext.py), which a
    new claim does not rest on."""
    which = "kind IN ('figure', 'table')" if own else owntext.figures()
    out = {r["pid"].split("#", 1)[1]: r["label"] or "" for r in conn.execute(
        f"SELECT pid, label FROM passages WHERE citekey = ? AND {which} ORDER BY ord", (citekey,))}
    for r in conn.execute("SELECT substr(text, 1, 60) AS head FROM passages WHERE citekey = ? AND kind = 'supplement' ORDER BY ord", (citekey,)):
        m = SUPP_FIGURE.match(r["head"])
        if m:
            table = m.group(1).lower() == "table"
            out.setdefault(f"{'tableS' if table else 'figS'}{m.group(2)}", f"Supplementary {'Table' if table else 'Fig.'} {m.group(2)}")
    return out


def _values(field) -> list[str]:
    if isinstance(field, list):
        return [str(v).strip() for v in field if str(v).strip()]
    return [v.strip() for v in re.split(r"[;,]", str(field or "")) if v.strip()]


def _text(field) -> str:
    if isinstance(field, list):
        return "; ".join(_values(field))
    if isinstance(field, dict):
        return json.dumps(field, ensure_ascii=False)
    return str(field if field is not None else "").strip()


def check_claim(claim: dict, citekey: str, paras: dict, figs: dict, cfg: dict) -> dict:
    """The span check for one extracted claim: {'problems': [...] (empty when it passes), 'match': 'exact' | 'loose'
    | '', 'span': the passage's own characters (or the claim's span when not found), 'pid': the paragraph anchor,
    'context_pids': anchors, 'numbers': those of the claim that its sources do not give}."""
    problems, extra = [], []
    for key in ("id", "kind", "claim", "span", "pid"):
        if not _text(claim.get(key)):
            problems.append(f"missing {key}")
    kind = _text(claim.get("kind"))
    if kind and kind not in cfg["kinds"]:
        problems.append(f"kind '{kind}' is not one of: {', '.join(cfg['kinds'])}")
    direction = _text(claim.get("direction"))
    if direction and direction not in cfg["directions"]:
        problems.append(f"direction '{direction}' is not one of: {', '.join(cfg['directions'])} (or empty)")
    allowed = cfg.get("state_variables") or []
    bad = [v for v in _values(claim.get("state_variable")) if allowed and v not in allowed]
    if bad:
        problems.append(f"state_variable {', '.join(bad)} not in: {', '.join(allowed)} (or empty)")

    span = _text(claim.get("span"))
    pid = _text(claim.get("pid"))
    anchor = anchor_of(pid)
    moved = [a for a, p in paras.items() if p.get("was") == anchor]  # where text that stood in this passage stands now
    readings = owntext.without_markup(span)  # (a quotation may have taken a formula's LaTeX source along, as passages had it)
    if len(readings) > 1:
        span = next((x for x in readings for a in (anchor, *moved) if a in paras and locate(x, paras[a]["text"])), span)
    match, stored = "", span
    if moved and span and not (anchor in paras and locate(span, paras[anchor]["text"])):
        anchor = next((a for a in moved if locate(span, paras[a]["text"])), anchor)
    lo, hi = cfg["span_words"]
    n = len(normalize(span).split())
    if span and n < lo:
        problems.append(f"span has {n} words; quote at least {lo} (a whole sentence)")
    if n > hi:
        problems.append(f"span has {n} words; quote at most {hi}")
    if "..." in span or "…" in span:
        problems.append("span has an ellipsis; quote one unbroken stretch")
    if pid and not pid.startswith(f"{citekey}#"):
        problems.append(f"pid {pid} is not a passage of {citekey}")
    elif pid and anchor not in paras:
        problems.append(f"no passage {pid} in {citekey}")
    elif pid and span:
        hit = locate(span, paras[anchor]["text"])
        if hit and not hit[3]:
            problems.append("span starts or ends inside a word; quote whole words")
        elif hit:
            match = hit[0]
            stored = find_span(span, paras[anchor]["text"])[1]
        else:
            elsewhere = [a for a, p in paras.items() if a != anchor and locate(span, p["text"])]
            problems.append(f"span not found in {anchor}" + (f"; it is in {', '.join(elsewhere[:3])}" if elsewhere
                                                              else "; copy it exactly, as one unbroken stretch"))
    context = []
    for c in _values(claim.get("context_pids")):
        a = anchor_of(c)
        if not a.startswith(f"{citekey}#") or a not in paras:
            problems.append(f"context pid {c} is not a passage of {citekey}")
        elif a not in context:
            context.append(a)
    field = _text(claim.get("figure"))
    if field:
        ids, odd = figure_ids(field, figs)
        if not ids or odd:
            problems.append(f"figure '{field}' not read: write each as 'Fig. 2c', 'Extended Data Fig. 3a', "
                            "'Fig. S4' or 'Figure 1-figure supplement 2', separated by ';'")
        missing = [i for i in ids if i not in figs]
        if missing:
            problems.append(f"no {', '.join(missing)} in this paper (it has: {', '.join(figs) or 'no figures'})")
    # Every number in the claim must be in its span, in the legend of a figure panel it cites, or (study-wide numbers
    # such as a stimulus level) in its context passages: added 2026-11-22, when most of a cheaper extractor's errors
    # were numbers taken from a sentence it did not quote.
    if match and _text(claim.get("claim")):
        legends = [paras[f"{citekey}#{i}"]["text"] for i in (figure_ids(field, figs)[0] if field else [])
                   if f"{citekey}#{i}" in paras]
        beside = [paras[a]["text"] for a in context] + [p["text"] for p in paras.values() if p.get("was") in context]
        extra = numbers_not_in(_text(claim.get("claim")), " ".join([stored, *beside, *legends]))
        if extra:
            problems.append(f"numbers not in the span, the cited figure's legend or the context passages: "
                            f"{', '.join(extra)} (quote the sentence that gives them, cite the panel whose legend "
                            "gives them, or make them their own claim)")
    return {"problems": problems, "match": match, "span": stored, "pid": anchor, "context_pids": context, "numbers": extra}


_FIGREF = re.compile(r"\b(?:extended data |supplementary )?(?:fig(?:ure)?s?|tables?)\.?\s*s?\d+[a-z]?", re.I)
# A number: thousands in groups of three, decimals. "24,26" is two numbers, "4,247" is one.
_DIGITS = r"(?:\d{1,3}(?:,\d{3})+(?!\d)|\d+)(?:\.\d+)?"
_ASKED = re.compile(rf"(?<![\w./]){_DIGITS}(?!\.?\d)|(?<![\w.])\.\d+")  # never cut short: 0.32 of "0.32π", or nothing
_GIVEN = re.compile(rf"(?<![^\W_]){_DIGITS}(?!\d)|(?<!\d)\.\d+")  # any number that does not follow a letter: "5.47.10-4" gives 5.47, 10, 4
# What a claim may have glued to a number it gives ("900ms"). With other letters it is part of a name ("2P", "5xFAD"),
# and a single letter after a small number is a figure's panel ("Fig. 3e vs 3a").
_UNIT = re.compile(r"(?:[munpkμ]?m|[munpμ]s|secs?|mins?|hrs?|[kmg]?hz|[mkunμ]g|[munμ]l|[mkunμ]v|[mkunμ]w|[munpμ]a|[munμ]?mol|cm|db|cd|deg|"
                   r"fold|x|[shglvw])\d?(?!\w)", re.I)
_EXPONENT = re.compile(r"(?<=\d)e(?=[-+] ?\d|\d)", re.I)
_TEN_TO = re.compile(r"(?<![\w.])1(?:\.0+)?e(?=[-+] ?\d|\d)", re.I)
_SMALL = ("two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen "
          "nineteen").split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
_COUNTED = {w: str(i) for i, w in enumerate(_SMALL, 2)} | {w: str(10 * i) for i, w in enumerate(_TENS, 2)} | {
    f"{t}{sep}{u}": str(10 * i + j) for i, t in enumerate(_TENS, 2) for j, u in enumerate(["one", *_SMALL[:8]], 1) for sep in "- "}
_COUNT = re.compile(r"\b(" + "|".join(sorted(_COUNTED, key=len, reverse=True)) + r")\b", re.I)
_ONE = re.compile(r"\bone[ -](?:milli)?(?:second|minute|hour|day|week|month|year|octave)", re.I)


def _number(text: str) -> str:
    """A number as it is compared: 0.80 is 0.8, .05 is 0.05, 4,247 is 4247."""
    whole, _, part = text.replace(",", "").partition(".")
    part = part.rstrip("0")
    return (whole.lstrip("0") or "0") + (f".{part}" if part else "")


def _numbers_asked(claim: str) -> list[str]:
    """The numbers a claim gives, as it writes them (figure and table labels, and numbers that are part of a name, aside)."""
    text = _FIGREF.sub(" ", normalize(claim))
    text = _EXPONENT.sub(" ", _TEN_TO.sub("10", text))  # 8.9e-5 asks for 8.9 and 5; 1e-5 for 10 and 5
    text = re.sub(r"(?<=\d)/\d[\d,]*(?:\.\d+)?", " ", text)  # of a fraction, and of layers 2/3, what stands first
    out = []
    for m in _ASKED.finditer(text):
        tail, n = text[m.end():m.end() + 8], m.group()
        if not tail or not (tail[0].isalnum() or tail[0] == "_"):
            out.append(n)
        elif (unit := _UNIT.match(tail)) and (len(unit.group()) > 1 or "." in n or len(n) > 1):
            out.append(n)
    return out


def numbers_not_in(claim: str, source: str) -> list[str]:
    """The numbers a claim gives that its source text does not, as the claim writes them.

    The source is read in full: a unit may be glued to a number (900ms), a number may be half of a fraction (174/329) or
    of a pair (24,26), and a count may be a word (five mice). Until 2026-11-24 these were not read, and numbers that stood
    in the span were reported as missing from it. "One" is 1 only with a unit (one second): it is seldom a count."""
    text = _FIGREF.sub(" ", normalize(source))
    if "·" in text:  # a decimal point in some journals (0·05), a times sign in others (5·10)
        text += " " + re.sub(r"(?<=\d)·(?=\d)", ".", text)
    text = re.sub(r"(?<=\d)x(?=\d)", " x ", _EXPONENT.sub(" 10 ", text), flags=re.I)
    have = {_number(n) for n in _GIVEN.findall(text)} | {_COUNTED[w.lower()] for w in _COUNT.findall(text)}
    if _ONE.search(text):
        have.add("1")
    return sorted({n for n in _numbers_asked(claim) if _number(n) not in have})


def id_problems(ids: list[str]) -> dict[str, str]:
    """Ids that cannot identify one claim: empty, or used more than once in a file."""
    seen: dict[str, int] = {}
    for i in ids:
        seen[i] = seen.get(i, 0) + 1
    return {i: ("missing id" if not i else "duplicate id") for i, n in seen.items() if not i or n > 1}


def check_findings(findings: list[dict], claims: list[dict], citekey: str, paras: dict, figs: dict,
                   cfg: dict) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """The structure check of a lean paper's general findings, and of the links from its claims to them.

    Returns (problems by gid, problems by claim id). A general finding needs a unique gid (G1, G2, ...), a statement,
    at least one evidence item that exists, is a finding and names this gid, interpretation ids that are
    interpretation claims, valid controlled fields, and passages and figures that exist. Each finding claim needs the
    gid of a general finding and a role (main, supporting or control)."""
    by_id = {_text(c.get("id")): c for c in claims}
    gids = [_text(f.get("gid")) for f in findings]
    dup = id_problems(gids)
    allowed = cfg.get("state_variables") or []
    gp: dict[str, list[str]] = {}
    for f in findings:
        gid = _text(f.get("gid"))
        p = []
        if gid in dup:
            p.append("missing gid" if not gid else "duplicate gid")
        elif not re.fullmatch(r"G\d+", gid):
            p.append(f"gid '{gid}' is not G1, G2, ...")
        if not _text(f.get("statement")):
            p.append("missing statement")
        direction = _text(f.get("direction"))
        if direction and direction not in cfg["directions"]:
            p.append(f"direction '{direction}' is not one of: {', '.join(cfg['directions'])} (or empty)")
        bad = [v for v in _values(f.get("state_variable")) if allowed and v not in allowed]
        if bad:
            p.append(f"state_variable {', '.join(bad)} not in: {', '.join(allowed)} (or empty)")
        evidence = _values(f.get("evidence"))
        if not evidence:
            p.append("no evidence items")
        for e in evidence:
            c = by_id.get(e)
            if c is None:
                p.append(f"evidence {e} is not a claim id")
            elif _text(c.get("kind")) != "finding":
                p.append(f"evidence {e} is a {_text(c.get('kind')) or 'claim without a kind'}, not a finding")
            elif _text(c.get("gid")) != gid:
                p.append(f"evidence {e} names {_text(c.get('gid')) or 'no general finding'}")
        for i in _values(f.get("interpretations")):
            c = by_id.get(i)
            if c is None or _text(c.get("kind")) != "interpretation":
                p.append(f"interpretation {i} is not an interpretation claim")
        for c in _values(f.get("other_states_pids")):
            a = anchor_of(c)
            if not a.startswith(f"{citekey}#") or a not in paras:
                p.append(f"other_states pid {c} is not a passage of {citekey}")
        field = _text(f.get("figure"))
        if field:
            ids, odd = figure_ids(field, figs)
            if not ids or odd or any(i not in figs for i in ids):
                p.append(f"figure '{field}' is not a list of this paper's figures ('Fig. 2c; Fig. 3a')")
        gp[gid] = p
    known = set(gids) - set(dup)
    cp: dict[str, list[str]] = {}
    for c in claims:
        cid, kind, gid, role = (_text(c.get(k)) for k in ("id", "kind", "gid", "role"))
        p = []
        if kind == "finding":
            if gid not in known:
                p.append(f"gid '{gid}' names no general finding" if gid else "a finding without a gid")
            if role not in ROLES:
                p.append(f"role '{role}' is not one of: {', '.join(ROLES)}")
        elif gid and gid not in known:
            p.append(f"gid '{gid}' names no general finding")
        if p:
            cp[cid] = p
    return gp, cp


def load_jsonl(path: Path) -> tuple[list[dict], list[str]]:
    objs, errors = [], []
    if not path.exists():
        return objs, [f"{path.name} does not exist"]
    for n, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            errors.append(f"line {n}: not JSON ({exc.msg})")
            continue
        if isinstance(obj, dict):
            objs.append(obj)
        else:
            errors.append(f"line {n}: not a JSON object")
    return objs, errors


def _lead(text: str, n: int = 5) -> list[str]:
    return re.findall(r"[a-z0-9]+", normalize(text).lower())[:n]


def _problem_list(value) -> list[str]:
    return [str(p) for p in value] if isinstance(value, list) else ([str(value)] if value else [])


def load_overrides(key: str) -> tuple[dict[str, dict], str]:
    """A paper's overrides from <kb dir>/claims/overrides.jsonl, by claim id (a later line wins), and a fingerprint.

    An override is a human's or an audit's decision on one claim's support: {"citekey", "cid", "claim_start",
    "verdict", "problems", "note", "by"}. It applies at import only while claim_start still names the claim, so a
    re-extraction that renumbers claims cannot misapply it. It never changes the span check."""
    path = WORK / "overrides.jsonl"
    rows = [d for d in load_jsonl(path)[0] if _text(d.get("citekey")) == key] if path.exists() else []
    digest = hashlib.sha1(json.dumps(rows, sort_keys=True).encode("utf-8")).hexdigest()[:16] if rows else ""
    return {_text(d.get("cid")): d for d in rows}, digest


def override_for(o: dict, claim: str) -> tuple[str, list[str], str] | None:
    """What an override says of a claim: (verdict, its problems, note); None when it names another claim now."""
    a, b = _lead(_text(o.get("claim_start"))), _lead(claim)
    verdict, problems = _text(o.get("verdict")).lower(), _problem_list(o.get("problems"))
    if not (a and len(a) >= min(3, len(b)) and a == b[:len(a)] and verdict in VERDICTS):
        return None
    return "partly" if verdict == "supported" and problems else verdict, problems, f"override ({_text(o.get('by')) or 'unnamed'}): {_text(o.get('note'))}"


def verdict_for(claim: dict, v: dict | None, legacy_ok: bool) -> tuple[str, list[str], str]:
    """The support verdict that counts for a claim: (verdict or '', its problems, note).

    A verdict counts when its claim_start names the claim (its first words), or, for verdict lines without
    claim_start, when the verdicts file passed the file-level checks (legacy_ok). 'supported' with problems listed
    counts as 'partly'."""
    if v is None:
        return "", [], "no verdict"
    start = _text(v.get("claim_start"))
    if start:
        a, b = _lead(start), _lead(_text(claim.get("claim")))
        if len(a) < min(3, len(b)) or a != b[:len(a)]:
            return "", [], f"verdict does not match this claim (it names '{start[:60]}')"
    elif not legacy_ok:
        return "", [], "verdict has no claim_start and its file is older than the claims file"
    verdict = _text(v.get("verdict")).lower()
    problems = _problem_list(v.get("problems"))
    note = _text(v.get("note"))
    if verdict not in VERDICTS:
        return "", problems, f"verdict '{verdict}' is not one of: {', '.join(VERDICTS)}"
    if verdict == "supported" and problems:
        return "partly", problems, f"marked supported but lists problems: {', '.join(problems)}. {note}".strip()
    return verdict, problems, note


def finding_verdict(finding: dict, v: dict | None) -> tuple[str, list[str], str]:
    """The reviewer's verdict on a general finding. It counts only when its statement_start names the statement."""
    if v is None:
        return "", [], "no verdict"
    start = _text(v.get("statement_start"))
    if not start:
        return "", [], "verdict has no statement_start"
    return verdict_for({"claim": _text(finding.get("statement"))}, {**v, "claim_start": start}, False)


def merged_verdicts(base: list[dict], later: list[dict], key: str) -> tuple[dict[str, dict], dict[str, str]]:
    """Verdict rows by their id field (id or gid), a later file's row replacing the earlier file's (a recheck after
    a repair). An id repeated within one file names no single row: it gets no verdict and is returned as a problem."""
    out: dict[str, dict] = {}
    bad: dict[str, str] = {}
    for rows in (base, later):
        dup = id_problems([_text(r.get(key)) for r in rows])
        for r in rows:
            i = _text(r.get(key))
            if i in dup:
                out.pop(i, None)
                bad[i] = "several verdicts for this id"
            else:
                out[i] = r
                bad.pop(i, None)
    return out, bad


# ------------------------------------------------------------------------------------------------------- commands

def paper_of(path: Path) -> str:
    """The citekey a claims or verdicts file belongs to: <citekey>.claims.jsonl, <citekey>.verdicts.jsonl."""
    return path.name.split(".", 1)[0]


def _sha(path: Path) -> str:
    return hashlib.sha1(path.read_bytes()).hexdigest()[:16] if path.exists() else ""


def cmd_prepare(conn, citekeys: list[str], cfg: dict, keep_out: bool = False) -> int:
    """Write each paper's passages as the extractors read them (also split: Methods alone, and the rest), archive
    earlier output (unless keep_out: a test run writing elsewhere), and write the workflow args."""
    known = {r[0] for r in conn.execute("SELECT citekey FROM papers")}
    ahead = {r[0] for r in conn.execute("SELECT citekey FROM ahead")} if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'ahead'").fetchone() else set()
    keys = citekeys or sorted(known - ahead)  # a paper indexed ahead of the wiki has no page to extract for yet
    missing = [k for k in keys if k not in known]
    if missing:
        print(f"not in the knowledge base (build them first: litwik build <citekey>): {', '.join(missing)}")
        return 1
    skip = [re.compile(x) for x in cfg["skip_sections"]]
    (WORK / "input").mkdir(parents=True, exist_ok=True)
    (WORK / "out").mkdir(parents=True, exist_ok=True)
    (WORK / "scratch").mkdir(parents=True, exist_ok=True)  # agents' helper scripts, one name prefix per paper
    stamp = time.strftime("%Y%m%d-%H%M%S")
    papers = []
    for key in keys:
        for old in [] if keep_out else sorted((WORK / "out").glob(f"{key}.*")):  # keep earlier runs, never overwrite
            dest = WORK / "archive" / stamp
            dest.mkdir(parents=True, exist_ok=True)
            shutil.move(str(old), dest / old.name)
        p = conn.execute("SELECT * FROM papers WHERE citekey = ?", (key,)).fetchone()
        version = p["version"] or "published"
        paras = paragraphs(conn, key)
        figs = figure_set(conn, key, own=True)
        lines = [f"# {key}: {p['cite']}, {p['journal']} ({p['year']})", f"Title: {p['title']}",
                 f"Version read: {version}",
                 f"From the wiki's source page (context only, never a span): species {p['species'] or '?'}; "
                 f"areas {p['areas'] or '?'}; methods {p['methods'] or '?'}; state variables {p['state_variables'] or '?'}",
                 "Figures and tables a claim may name in 'figure': "
                 + ("; ".join(f"{fid} = {label or fid}" for fid, label in figs.items()) or "none"),
                 "", "Each passage starts with a line '=== <pid> | <kind> | <section>'. Quote spans only from the text "
                 "under that line, and give that pid.", ""]
        kept, skipped, words, marked = 0, [], 0, 0
        # The same text split in two (2026-11-22): the Methods body alone, and everything else, so a pipeline can give
        # the Methods to one agent and the rest to another.
        m_lines = lines + ["This file holds only the paper's Methods passages.", ""]
        nm_lines = lines + ["This file leaves out the paper's Methods passages; the method facts come separately.", ""]
        m_words = 0
        for a in paras.values():
            if a["kind"] in owntext.MARKED:  # reviews, replies and forms, and back matter: no claim is taken from them
                marked += 1
                continue
            last = a["section"].split(" > ")[-1].strip()
            if a["kind"] == "body" and any(rx.search(last) for rx in skip):
                skipped.append(a["pid"].split("#", 1)[1])
                continue
            head = f"=== {a['pid']} | {a['kind']} | {a['section'] or '(no section heading)'}"
            block = [head + (f" | {a['label']}" if a["label"] else ""),
                     *textwrap.wrap(a["text"], 110, break_long_words=False, break_on_hyphens=False), ""]
            lines += block
            if a["kind"] == "body" and METHODS_RX.search(a["section"].split(" > ")[0].strip()):
                m_lines += block
                m_words += len(a["text"].split())
            else:
                nm_lines += block
            kept += 1
            words += len(a["text"].split())
        path = WORK / "input" / f"{key}.txt"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        (WORK / "input" / f"{key}.methods.txt").write_text("\n".join(m_lines) + "\n", encoding="utf-8")
        (WORK / "input" / f"{key}.nomethods.txt").write_text("\n".join(nm_lines) + "\n", encoding="utf-8")
        (WORK / "input" / f"{key}.prepared.json").write_text(json.dumps(
            {"citekey": key, "version": version, "digest": passages_digest(paras), "prepared": stamp}), encoding="utf-8")
        out = WORK / "out"
        papers.append({"citekey": key, "version": version, "input": str(path),
                       "claims": str(out / f"{key}.claims.jsonl"), "verdicts": str(out / f"{key}.verdicts.jsonl"),
                       # the lean ingest's files (lean-ingest workflow): general findings, the page, the reviews
                       "findings": str(out / f"{key}.findings.jsonl"), "gverdicts": str(out / f"{key}.gverdicts.jsonl"),
                       "page": str(out / f"{key}.page.md"), "review": str(out / f"{key}.page-review.json"),
                       "repair": str(out / f"{key}.repair.json"),
                       "recheckVerdicts": str(out / f"{key}.recheck-verdicts.jsonl"),
                       "recheckGverdicts": str(out / f"{key}.recheck-gverdicts.jsonl"),
                       "recheckPage": str(out / f"{key}.recheck-page.json"),
                       "draft": str(SOURCES / f"{key}.md"), "assets": str(ASSETS / key), "words": words,
                       "inputMethods": str(WORK / "input" / f"{key}.methods.txt"),
                       "inputNoMethods": str(WORK / "input" / f"{key}.nomethods.txt"), "methodsWords": m_words})
        print(f"  {key}: {kept} passages ({words:,} words){f'; skipped back matter {skipped}' if skipped else ''}"
              f"{f'; {marked} not searched, not given to the extractors' if marked else ''}")
    # every path in full, in this system's own form; the agents run `claims check` and `figures --list` through litwik's
    # own tool (litwik flows run lean-ingest), so no command line goes into the args
    args = {"configFile": str(CONFIG), "papers": papers, "index": str(WIKI.root / "index.md"), "claimsRoot": str(WORK),
            "date": time.strftime("%Y-%m-%d")}
    (WORK / "args.json").write_text(json.dumps(args, indent=1), encoding="utf-8")
    print(f"wrote {len(papers)} input files under {WORK / 'input'}; workflow args in {WORK / 'args.json'}")
    if not CONFIG.exists():
        print(f"note: no claims file at {CONFIG}; using built-in defaults (no state-variable list, no guidance)")
    return 0


def cmd_check(conn, files: list[str], cfg: dict) -> int:
    """Report every claim that fails the span check, with what to fix. Exit 1 when any fails."""
    failed = total = 0
    for f in files:
        path = Path(f)
        key = paper_of(path)
        paras, figs = paragraphs(conn, key), figure_set(conn, key)
        if not paras:
            print(f"{path.name}: no passages for {key} in the knowledge base")
            failed += 1
            continue
        claims, errors = load_jsonl(path)
        for e in errors:
            print(f"{path.name}: {e}")
        ids = id_problems([_text(c.get("id")) for c in claims])
        bad = 0
        for c in claims:
            cid = _text(c.get("id"))
            problems = check_claim(c, key, paras, figs, cfg)["problems"]
            if cid in ids and ids[cid] not in problems:
                problems.append(ids[cid])
            if problems:
                bad += 1
                print(f"  {cid or '?'}: " + " | ".join(problems))
        total += len(claims)
        failed += bad + len(errors)
        print(f"{path.name}: {len(claims)} claims, {bad} failing{', ' + str(len(errors)) + ' bad lines' if errors else ''}")
        fpath = path.with_name(f"{key}.findings.jsonl")  # a lean paper's general findings, beside its claims
        if fpath.exists():
            findings, ferrors = load_jsonl(fpath)
            for e in ferrors:
                print(f"{fpath.name}: {e}")
            gp, cp = check_findings(findings, claims, key, paras, figs, cfg)
            fbad = 0
            for label, p in [*gp.items(), *cp.items()]:
                if p:
                    fbad += 1
                    print(f"  {label or '?'}: " + " | ".join(p))
            failed += fbad + len(ferrors) + (0 if findings else 1)
            print(f"{fpath.name}: {len(findings)} general findings, {fbad} with problems"
                  + ("" if findings else "; the file holds no general findings"))
        elif any(_text(c.get("gid")) for c in claims):
            failed += 1
            print(f"{path.name}: its claims name general findings, but {fpath.name} does not exist")
    print(f"check: {total} claims, {failed} problems" + ("" if failed else ": all pass"))
    return 1 if failed else 0


def import_paper(conn, key: str, claims_path: Path, verdicts_path: Path, model: str, verifier: str, cfg: dict,
                 force: bool = False) -> dict:
    """Replace a paper's claims with those in claims_path, checked here and judged in verdicts_path.

    A lean paper (lean-ingest workflow) also has, beside the claims file, <citekey>.findings.jsonl (its general
    findings) and <citekey>.gverdicts.jsonl (the reviewer's verdicts on them). After a repair,
    <citekey>.recheck-verdicts.jsonl and <citekey>.recheck-gverdicts.jsonl hold the verdicts on what the repair
    changed; they replace the reviewer's verdicts for those ids. Returns stats; stats['refused'] holds the reason
    when nothing was changed."""
    stats = {"claims": 0, "span_ok": 0, "supported": 0, "partly": 0, "unsupported": 0, "no_verdict": 0, "verified": 0,
             "overridden": 0, "stale_overrides": 0, "refused": "", "notes": [], "findings": 0, "findings_verified": 0,
             "unlinked": 0}
    paras, figs = paragraphs(conn, key), figure_set(conn, key)
    row = conn.execute("SELECT version FROM papers WHERE citekey = ?", (key,)).fetchone()
    version = (row["version"] if row else None) or "published"
    claims, errors = load_jsonl(claims_path)
    verdict_rows, verrors = load_jsonl(verdicts_path)
    side = {name: claims_path.with_name(f"{key}.{name}.jsonl")
            for name in ("findings", "gverdicts", "recheck-verdicts", "recheck-gverdicts")}
    loaded = {name: (load_jsonl(p) if p.exists() else ([], [])) for name, p in side.items()}
    prepared_path = WORK / "input" / f"{key}.prepared.json"
    prepared = json.loads(prepared_path.read_text(encoding="utf-8")) if prepared_path.exists() else {}
    imported_path = claims_path.with_name(f"{key}.imported.json")
    last = json.loads(imported_path.read_text(encoding="utf-8")) if imported_path.exists() else {}
    overrides, odigest = load_overrides(key)
    shas = {"claims": _sha(claims_path), "verdicts": _sha(verdicts_path), "overrides": odigest,
            **{name: _sha(p) for name, p in side.items()}}
    refusals = []
    if errors or not claims:
        refusals.append(f"claims file unusable ({'; '.join(errors[:3]) or 'no claims'})")
    if verrors:
        refusals.append(f"verdicts file unusable ({'; '.join(verrors[:3])})")
    for name, (_, errs) in loaded.items():
        if errs:
            refusals.append(f"{name} file unusable ({'; '.join(errs[:3])})")
    if not prepared:
        refusals.append("no record of what the extractors read (run litwik claims prepare, then the workflow)")
    elif prepared.get("version") != version:
        refusals.append(f"the extractors read the {prepared.get('version')} version; the knowledge base now holds the "
                        f"{version} version (run prepare and the workflow again)")
    if not refusals and all(last.get(k, "") == v for k, v in shas.items()):
        refusals.append("unchanged since its last import")
    if refusals and not force:
        stats["refused"] = "; ".join(refusals)
        return stats
    if prepared and prepared.get("digest") != passages_digest(paras):
        stats["notes"].append("the paper was re-indexed since prepare; spans were checked against its current text")
    legacy_ok = verdicts_path.exists() and claims_path.exists() and \
        verdicts_path.stat().st_mtime >= claims_path.stat().st_mtime
    claim_ids = id_problems([_text(c.get("id")) for c in claims])
    verdicts, verdict_ids = merged_verdicts(verdict_rows, loaded["recheck-verdicts"][0], "id")
    now = time.strftime("%Y-%m-%d %H:%M")
    rows = []
    for c in claims:
        cid = _text(c.get("id"))
        res = check_claim(c, key, paras, figs, cfg)
        problems = res["problems"]
        if cid in claim_ids and claim_ids[cid] not in problems:
            problems.append(claim_ids[cid])
        if cid in claim_ids or cid in verdict_ids:  # an id that names no single claim carries no verdict
            verdict, vproblems, note = "", [], ("several verdicts for this id" if cid in verdict_ids
                                                else f"{claim_ids[cid]}: no verdict can be matched")
        else:
            verdict, vproblems, note = verdict_for(c, verdicts.get(cid), legacy_ok)
            o = overrides.get(cid)
            if o is not None:
                said = override_for(o, _text(c.get("claim")))
                if said is not None:
                    verdict, vproblems, note = said
                    stats["overridden"] += 1
                else:
                    stats["stale_overrides"] += 1
        span_ok = not problems
        supported = verdict == "supported"
        stats["claims"] += 1
        stats["span_ok"] += span_ok
        stats[verdict or "no_verdict"] += 1
        stats["verified"] += span_ok and supported
        rows.append({
            "citekey": key, "cid": cid, "kind": _text(c.get("kind")), "claim": _text(c.get("claim")),
            "span": res["span"], "pid": res["pid"], "context_pids": "; ".join(res["context_pids"]),
            "figure": _text(c.get("figure")), "species": "; ".join(_values(c.get("species"))),
            "area": _text(c.get("area")), "layer": _text(c.get("layer")), "cell_type": _text(c.get("cell_type")),
            "state_variable": "; ".join(_values(c.get("state_variable"))), "direction": _text(c.get("direction")),
            "verified_span": int(span_ok), "verified_support": int(supported),
            "span_note": "; ".join(problems) or ("loose match" if res["match"] == "loose" else ""),
            "support_verdict": verdict or "none", "support_problems": json.dumps(vproblems),
            "support_note": note, "model": model, "verifier": verifier, "version": version, "created": now,
            "gid": _text(c.get("gid")), "role": _text(c.get("role"))})
    frows = []
    findings = loaded["findings"][0]
    if findings:  # a lean paper: its general findings, each verified on its evidence and on the reviewer's verdict
        gp, cp = check_findings(findings, claims, key, paras, figs, cfg)
        stats["unlinked"] = len(cp)
        gverdicts, gbad = merged_verdicts(loaded["gverdicts"][0], loaded["recheck-gverdicts"][0], "gid")
        ok_ids = {r["cid"] for r in rows if r["verified_span"] and r["verified_support"]}
        for f in findings:
            gid = _text(f.get("gid"))
            structure = gp.get(gid, [])
            evidence = _values(f.get("evidence"))
            verdict, vproblems, note = ("", [], gbad[gid]) if gid in gbad else finding_verdict(f, gverdicts.get(gid))
            ev_ok = not structure and any(e in ok_ids for e in evidence)
            stats["findings"] += 1
            stats["findings_verified"] += ev_ok and verdict == "supported"
            frows.append({
                "citekey": key, "gid": gid, "statement": _text(f.get("statement")),
                "species": "; ".join(_values(f.get("species"))), "area": _text(f.get("area")),
                "layer": _text(f.get("layer")), "cell_type": _text(f.get("cell_type")),
                "state_variable": "; ".join(_values(f.get("state_variable"))), "direction": _text(f.get("direction")),
                "figure": _text(f.get("figure")), "other_states": _text(f.get("other_states")),
                "other_states_pids": "; ".join(anchor_of(x) for x in _values(f.get("other_states_pids"))),
                "evidence": "; ".join(evidence), "interpretations": "; ".join(_values(f.get("interpretations"))),
                "check_note": "; ".join(structure), "verified_evidence": int(ev_ok),
                "support_verdict": verdict or "none", "support_problems": json.dumps(vproblems), "support_note": note,
                "verified_support": int(verdict == "supported"), "model": model, "verifier": verifier,
                "version": version, "created": now})
    elif loaded["gverdicts"][0]:
        stats["notes"].append("general-finding verdicts but no findings file")
    before = conn.execute("SELECT count(*), sum(verified_span = 1 AND verified_support = 1) FROM claims "
                          "WHERE citekey = ?", (key,)).fetchone()
    stats["replaced"] = (before[0], before[1] or 0)
    stats["unmatched_verdicts"] = len(set(verdicts) - {_text(c.get("id")) for c in claims})
    from .build import drop_claims
    with conn:
        drop_claims(conn, key)
        conn.execute("DELETE FROM general_findings WHERE citekey = ?", (key,))
        if rows:
            cols = list(rows[0])
            conn.executemany(f"INSERT INTO claims ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                             [list(r.values()) for r in rows])
        if frows:
            cols = list(frows[0])
            conn.executemany(f"INSERT INTO general_findings ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                             [list(r.values()) for r in frows])
    imported_path.write_text(json.dumps(shas | {"at": now, "version": version}), encoding="utf-8")
    if refusals:
        stats["notes"].append(f"forced past: {'; '.join(refusals)}")
    return stats


def cmd_import(conn, citekeys: list[str], model: str, verifier: str, cfg: dict, out_dir: Path, force: bool) -> int:
    files = sorted(out_dir.glob("*.claims.jsonl"))
    keys = citekeys or [paper_of(f) for f in files]
    known = {r[0] for r in conn.execute("SELECT citekey FROM papers")}
    code = 0
    for key in keys:
        path = out_dir / f"{key}.claims.jsonl"
        if key not in known or not path.exists():
            print(f"  {key}: skipped ({'not in the knowledge base' if key not in known else 'no claims file'})")
            code = 1 if citekeys else code
            continue
        s = import_paper(conn, key, path, out_dir / f"{key}.verdicts.jsonl", model, verifier, cfg, force)
        if s["refused"]:
            unchanged = s["refused"] == "unchanged since its last import"
            print(f"  {key}: {'skipped' if unchanged else 'NOT imported'}: {s['refused']}")
            code = code if unchanged else 1
            continue
        extra = list(s["notes"])
        if s["unmatched_verdicts"]:
            extra.append(f"{s['unmatched_verdicts']} verdicts for unknown ids")
        if s["overridden"]:
            extra.append(f"{s['overridden']} verdicts overridden")
        if s["stale_overrides"]:
            extra.append(f"{s['stale_overrides']} overrides no longer match their claim and were ignored")
        if s["unlinked"]:
            extra.append(f"{s['unlinked']} claims not linked to a general finding as they should be")
        print(f"  {key}: {s['claims']} claims; span ok {s['span_ok']}; support {s['supported']} supported, "
              f"{s['partly']} partly, {s['unsupported']} unsupported, {s['no_verdict']} no verdict; "
              f"verified {s['verified']} (replaced {s['replaced'][0]} claims, {s['replaced'][1]} verified)"
              + (f"; general findings {s['findings']}, verified {s['findings_verified']}" if s["findings"] else "")
              + (f" ({'; '.join(extra)})" if extra else ""))
    return code


def checked_now(conn, key: str, cfg: dict, paras: dict) -> list[tuple]:
    """Each of a paper's stored claims with its span check against the paper's passages now: (row, check_claim's result)."""
    rows, figs = conn.execute("SELECT * FROM claims WHERE citekey = ?", (key,)).fetchall(), figure_set(conn, key)
    row = conn.execute("SELECT version FROM papers WHERE citekey = ?", (key,)).fetchone()
    version = (row["version"] if row else None) or "published"
    ids = id_problems([r["cid"] or "" for r in rows])
    out = []
    for r in rows:
        claim = {"id": r["cid"], "kind": r["kind"], "claim": r["claim"], "span": r["span"], "pid": r["pid"],
                 "figure": r["figure"], "state_variable": r["state_variable"], "direction": r["direction"],
                 "context_pids": r["context_pids"]}
        res = check_claim(claim, key, paras, figs, cfg)
        if (r["cid"] or "") in ids and ids[r["cid"] or ""] not in res["problems"]:
            res["problems"].append(ids[r["cid"] or ""])
        if (r["version"] or "published") != version:
            res["problems"].append(f"extracted from the {r['version']} version; the paper is now the {version} version")
        out.append((r, res))
    return out


def stale_claims(conn, key: str, cfg: dict) -> list[dict]:
    """A paper's verified claims that the span check of today would not pass, accepted under an earlier rule (a `recheck`
    or an import would flag them): row, problems, numbers (those its sources do not give) and at (the passages of the
    paper's own text that hold all of these numbers). Changes nothing."""
    if not conn.execute("SELECT 1 FROM claims WHERE citekey = ? AND verified_span = 1 AND verified_support = 1", (key,)).fetchone():
        return []
    paras = paragraphs(conn, key)
    return [{"row": r, "problems": res["problems"], "numbers": res["numbers"],
             "at": [a for a, p in paras.items() if p["kind"] not in owntext.MARKED
                    and not numbers_not_in("; ".join(res["numbers"]), p["text"])] if res["numbers"] else []}
            for r, res in checked_now(conn, key, cfg, paras) if res["problems"] and r["verified_span"] == 1 and r["verified_support"] == 1]


def cmd_stale(conn, citekeys: list[str], cfg: dict) -> int:
    n = papers = 0
    for key in citekeys or [r[0] for r in conn.execute("SELECT DISTINCT citekey FROM claims ORDER BY citekey")]:
        found = stale_claims(conn, key, cfg)
        if found:
            print(f"  {key}: " + "; ".join(f"{x['row']['cid']} (" + (f"numbers {', '.join(x['numbers'])}" if x["numbers"] else x["problems"][0]) + ")" for x in found))
            n, papers = n + len(found), papers + 1
    print(f"{n} verified claims in {papers} papers would not pass the span check of today" if n
          else "every verified claim passes the span check of today")
    return 0


def recheck(conn, key: str, cfg: dict | None = None) -> tuple[int, int]:
    """Re-run the span check on a paper's stored claims against its passages now; returns (claims, failing).
    The support verdict stands: it judged the span text, which a passing span check shows is unchanged."""
    rows = checked_now(conn, key, cfg or settings(), paragraphs(conn, key))
    if not rows:
        return 0, 0
    failing = 0
    with conn:
        for r, res in rows:
            problems = res["problems"]
            failing += bool(problems)
            note = "; ".join(problems) or ("loose match" if res["match"] == "loose" else "")
            conn.execute("UPDATE claims SET verified_span = ?, span_note = ?, span = ?, pid = ? WHERE id = ?",
                         (int(not problems), note, res["span"] if not problems else r["span"],
                          res["pid"] if not problems else r["pid"], r["id"]))
        # a general finding stands on its evidence: it stays verified only while one of its evidence items is
        ok_ids = {r[0] for r in conn.execute("SELECT cid FROM claims WHERE citekey = ? AND verified_span = 1 AND "
                                             "verified_support = 1", (key,))}
        for g in conn.execute("SELECT id, evidence, check_note FROM general_findings WHERE citekey = ?",
                              (key,)).fetchall():
            ok = not g["check_note"] and any(e in ok_ids for e in _values(g["evidence"]))
            conn.execute("UPDATE general_findings SET verified_evidence = ? WHERE id = ?", (int(ok), g["id"]))
    return len(rows), failing


def cmd_override(conn, citekeys: list[str], out_dir: Path) -> int:
    """Apply overrides.jsonl to the claims a paper has stored, and the statements its findings file has changed since its
    import. Nothing else is checked or changed, as an import would: a claim accepted under an earlier rule of the span
    check keeps what it has. The paper then counts as imported with these overrides and findings."""
    code = 0
    for key in citekeys:
        overrides, digest = load_overrides(key)
        stored = {r["cid"]: r for r in conn.execute("SELECT id, cid, claim, verified_support FROM claims WHERE citekey = ?", (key,))}
        if not overrides or not stored:
            print(f"  {key}: {'no overrides' if stored else 'no claims'}")
            code = 1
            continue
        applied, stale, changed = [], [], 0
        with conn:
            for cid, o in overrides.items():
                said = override_for(o, stored[cid]["claim"]) if cid in stored else None
                if said is None:
                    stale.append(cid)
                    continue
                verdict, problems, note = said
                conn.execute("UPDATE claims SET support_verdict = ?, support_problems = ?, support_note = ?, verified_support = ? WHERE id = ?",
                             (verdict, json.dumps(problems), note, int(verdict == "supported"), stored[cid]["id"]))
                applied.append(cid)
            fpath = out_dir / f"{key}.findings.jsonl"
            for f in load_jsonl(fpath)[0] if fpath.exists() else []:
                now = conn.execute("SELECT id, statement FROM general_findings WHERE citekey = ? AND gid = ?", (key, _text(f.get("gid")))).fetchone()
                if now is not None and _text(f.get("statement")) and now["statement"] != _text(f.get("statement")):
                    conn.execute("UPDATE general_findings SET statement = ? WHERE id = ?", (_text(f.get("statement")), now["id"]))
                    changed += 1
            # a general finding stands on its evidence (as in recheck)
            ok_ids = {r[0] for r in conn.execute("SELECT cid FROM claims WHERE citekey = ? AND verified_span = 1 AND verified_support = 1", (key,))}
            for g in conn.execute("SELECT id, evidence, check_note FROM general_findings WHERE citekey = ?", (key,)).fetchall():
                conn.execute("UPDATE general_findings SET verified_evidence = ? WHERE id = ?",
                             (int(not g["check_note"] and any(e in ok_ids for e in _values(g["evidence"]))), g["id"]))
        imported = out_dir / f"{key}.imported.json"
        if imported.exists():
            last = json.loads(imported.read_text(encoding="utf-8"))
            imported.write_text(json.dumps(last | {"overrides": digest, "findings": _sha(fpath)}), encoding="utf-8")
        print(f"  {key}: {len(applied)} verdicts overridden ({', '.join(applied) or 'none'}); {changed} statements of general findings changed"
              + (f"; {len(stale)} overrides no longer match their claim and were ignored ({', '.join(stale)})" if stale else ""))
        code = 1 if stale else code
    return code


def cmd_recheck(conn, citekeys: list[str], cfg: dict) -> int:
    keys = citekeys or [r[0] for r in conn.execute("SELECT DISTINCT citekey FROM claims ORDER BY citekey")]
    for key in keys:
        n, failing = recheck(conn, key, cfg)
        print(f"  {key}: {n} claims, {failing} now fail the span check")
    return 0


def claims_of(conn, key: str, everything: bool) -> list[dict]:
    where = "" if everything else " AND verified_span = 1 AND verified_support = 1"
    return [dict(r) for r in conn.execute(f"SELECT * FROM claims WHERE citekey = ?{where} ORDER BY id", (key,))]


def findings_of(conn, key: str, everything: bool) -> list[dict]:
    where = "" if everything else " AND verified_evidence = 1 AND verified_support = 1"
    return [dict(r) for r in conn.execute(f"SELECT * FROM general_findings WHERE citekey = ?{where} ORDER BY id",
                                          (key,))]


def _scope(r: dict) -> str:
    return ", ".join(x for x in (r["species"], r["area"], r["layer"], r["cell_type"], r["state_variable"],
                                 r["direction"]) if x)


def _print_claim(r: dict, indent: str = "") -> None:
    why = ([f"span: {r['span_note']}"] if not r["verified_span"] else []) + \
        ([f"support {r['support_verdict']}: {r['support_note']}"] if not r["verified_support"] else [])
    flag = f"  [FLAGGED: {'; '.join(why)}]" if why else ""
    role = f"({r['role']}) " if r.get("role") else ""
    ctx = _scope(r)
    print(f"{indent}- [{r['cid']}] {role}{r['claim']}" + (f" ({r['figure']})" if r["figure"] else "")
          + f" <{r['pid']}>" + (f" {{{ctx}}}" if ctx else "") + flag)
    print(f"{indent}  > {r['span']}")


def cmd_show(conn, key: str, everything: bool, as_json: bool) -> int:
    rows = claims_of(conn, key, everything)
    total = conn.execute("SELECT count(*) FROM claims WHERE citekey = ?", (key,)).fetchone()[0]
    if as_json:
        print(json.dumps(rows, ensure_ascii=False, indent=1))
        return 0
    gfs = findings_of(conn, key, everything)
    n_gf = conn.execute("SELECT count(*) FROM general_findings WHERE citekey = ?", (key,)).fetchone()[0]
    label = "claims" if everything else "verified claims"
    print(f"# {key}: {len(rows)} {label} (of {total})"
          + (f"; {len(gfs)} {'general findings' if everything else 'verified general findings'} (of {n_gf})"
             if n_gf else ""))
    shown: set[str] = set()
    if gfs:  # a lean paper: each general finding with its evidence under it
        by_cid = {r["cid"]: r for r in rows}
        print("\n## General findings")
        for g in gfs:
            why = ([f"structure: {g['check_note']}"] if g["check_note"] else []) + \
                (["no verified evidence item"] if not g["verified_evidence"] and not g["check_note"] else []) + \
                ([f"support {g['support_verdict']}: {g['support_note']}"] if not g["verified_support"] else [])
            flag = f"  [FLAGGED: {'; '.join(why)}]" if why else ""
            ctx = _scope(g)
            print(f"- [{g['gid']}] {g['statement']}" + (f" ({g['figure']})" if g["figure"] else "")
                  + (f" {{{ctx}}}" if ctx else "") + flag)
            if g["other_states"]:
                print(f"  other states: {g['other_states']}")
            for cid in _values(g["evidence"]):
                if cid in by_cid:
                    _print_claim(by_cid[cid], "  ")
                    shown.add(cid)
    for kind in ("finding", "method", "interpretation", ""):
        group = [r for r in rows if r["cid"] not in shown and ((r["kind"] or "") == kind or (
            kind == "" and r["kind"] not in ("finding", "method", "interpretation")))]
        if not group:
            continue
        head = kind.capitalize() + "s" if kind else "Other"
        print(f"\n## {'Other findings' if kind == 'finding' and gfs else head}")
        for r in group:
            _print_claim(r)
    return 0


def cmd_report(conn, citekeys: list[str], md: str | None) -> int:
    keys = citekeys or [r[0] for r in conn.execute("SELECT DISTINCT citekey FROM claims ORDER BY citekey")]
    out = ["| Paper | Claims | Findings | Methods | Interpretations | Span ok | Supported | Partly | Unsupported | "
           "No verdict | Verified |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    flagged = []
    tot = [0] * 10
    for key in keys:
        rows = conn.execute("SELECT * FROM claims WHERE citekey = ? ORDER BY id", (key,)).fetchall()
        k = [len(rows), sum(r["kind"] == "finding" for r in rows), sum(r["kind"] == "method" for r in rows),
             sum(r["kind"] == "interpretation" for r in rows), sum(r["verified_span"] == 1 for r in rows),
             sum(r["support_verdict"] == "supported" for r in rows), sum(r["support_verdict"] == "partly" for r in rows),
             sum(r["support_verdict"] == "unsupported" for r in rows),
             sum(r["support_verdict"] in (None, "", "none") for r in rows),
             sum(r["verified_span"] == 1 and r["verified_support"] == 1 for r in rows)]
        tot = [a + b for a, b in zip(tot, k)]
        out.append(f"| {key} | " + " | ".join(map(str, k)) + " |")
        for r in rows:
            if not (r["verified_span"] and r["verified_support"]):
                why = "; ".join(x for x in (f"span: {r['span_note']}" if not r["verified_span"] else "",
                                            f"support {r['support_verdict']}: {r['support_note']}"
                                            if not r["verified_support"] else "") if x)
                flagged.append(f"- {key} [{r['cid']}] {r['claim'][:160]}{'...' if len(r['claim']) > 160 else ''}\n  - {why}")
    out.append("| **All** | " + " | ".join(f"**{x}**" for x in tot) + " |")
    text = "\n".join(out) + (f"\n\n## Flagged claims ({len(flagged)})\n\n" + "\n".join(flagged) if flagged else "\n\nNo flagged claims.")
    gtable, gflagged = [], []
    for key in keys:  # lean papers: their general findings
        g = conn.execute("SELECT * FROM general_findings WHERE citekey = ? ORDER BY id", (key,)).fetchall()
        if not g:
            continue
        gtable.append(f"| {key} | {len(g)} | {sum(not r['check_note'] for r in g)} | "
                      f"{sum(r['verified_evidence'] == 1 for r in g)} | "
                      f"{sum(r['support_verdict'] == 'supported' for r in g)} | "
                      f"{sum(r['verified_evidence'] == 1 and r['verified_support'] == 1 for r in g)} |")
        for r in g:
            if not (r["verified_evidence"] and r["verified_support"]):
                why = "; ".join(x for x in (f"structure: {r['check_note']}" if r["check_note"] else "",
                                            "no verified evidence item" if not r["verified_evidence"]
                                            and not r["check_note"] else "",
                                            f"support {r['support_verdict']}: {r['support_note']}"
                                            if not r["verified_support"] else "") if x)
                gflagged.append(f"- {key} [{r['gid']}] {r['statement'][:160]}"
                                f"{'...' if len(r['statement']) > 160 else ''}\n  - {why}")
    if gtable:
        text += ("\n\n## General findings\n\n| Paper | General findings | Structure ok | Evidence verified | Supported "
                 "| Verified |\n|---|---|---|---|---|---|\n" + "\n".join(gtable)
                 + (f"\n\n### Flagged general findings ({len(gflagged)})\n\n" + "\n".join(gflagged) if gflagged
                    else "\n\nNo flagged general findings."))
    print(text)
    if md:
        Path(md).write_text(f"# Claims report ({time.strftime('%Y-%m-%d %H:%M')})\n\n{text}\n", encoding="utf-8")
        print(f"\nwrote {md}")
    return 0


FIGURES_RANK = {"none": 0, "pdf-only": 1, "images": 2}
_FM = re.compile(r"(---[ \t]*\r?\n)(.*?)(\r?\n---[ \t]*\r?\n)", re.S)


def _fm_field(text: str, name: str) -> str | None:
    m = _FM.match(text)
    f = re.search(rf"^{name}:[ \t]*([^\r\n]*?)[ \t]*$", m.group(2), re.M) if m else None
    return f.group(1).strip().strip("'\"") if f else None


def _set_fm_field(text: str, name: str, value: str) -> str:
    m = _FM.match(text)
    if not m:
        return text
    fm = m.group(2)
    if re.search(rf"^{name}:", fm, re.M):
        fm = re.sub(rf"^{name}:[^\r\n]*", f"{name}: {value}", fm, count=1, flags=re.M)
    else:
        fm += ("\r\n" if "\r\n" in fm else "\n") + f"{name}: {value}"
    return text[:m.start(2)] + fm + text[m.end(2):]


FLAGGED_HEADING = "## Flagged by the reviewer"


def _one(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _problems(problems, verdict) -> str:
    try:
        ps = json.loads(problems or "[]")
    except (TypeError, ValueError):
        ps = [problems]
    ps = [str(p).replace("-", " ") for p in (ps if isinstance(ps, list) else [ps]) if p]
    return ", ".join(ps) or (f"judged {verdict}" if verdict and verdict != "none" else "no verdict")


def flagged_body(conn, key: str) -> tuple[str, int]:
    """The 'Flagged by the reviewer' section of a paper's source page (CLAUDE.md section 9, adopted 2026-11-22): its
    general findings and claims that did not pass verification, each with the reason. ('', 0) when there are none."""
    g = [r for r in conn.execute("SELECT * FROM general_findings WHERE citekey = ? ORDER BY id", (key,))
         if not (r["verified_evidence"] and r["verified_support"])]
    c = [r for r in conn.execute("SELECT * FROM claims WHERE citekey = ? ORDER BY id", (key,))
         if not (r["verified_span"] and r["verified_support"])]
    if not g and not c:
        return "", 0
    lines = ["These items from this paper did not pass verification; the reason follows each, then the reviewer's note. "
             "They stay off topic pages, evidence tables and search answers (CLAUDE.md section 9).", ""]
    if g:
        lines.append("**General findings**")
        for r in g:
            why = "; ".join(x for x in (
                f"structure: {_one(r['check_note'])}" if r["check_note"] else "",
                "no verified evidence item" if not r["verified_evidence"] and not r["check_note"] else "",
                _problems(r["support_problems"], r["support_verdict"]) if not r["verified_support"] else "") if x)
            note = _one(r["support_note"]) if not r["verified_support"] else ""
            lines.append(f"- **{r['gid']}** ({why}): {_one(r['statement'])}" + (f" *Reviewer:* {note}" if note else ""))
        lines.append("")
    if c:
        lines.append("**Claims**")
        for r in c:
            where = "; ".join(x for x in ((r["pid"] or "").split("#")[-1], _one(r["figure"])) if x)
            why = "; ".join(x for x in (
                "quote not found in the paper" if not r["verified_span"] else "",
                _problems(r["support_problems"], r["support_verdict"]) if not r["verified_support"] else "") if x)
            note = " ".join(x for x in (_one(r["span_note"]) if not r["verified_span"] else "",
                                        _one(r["support_note"]) if not r["verified_support"] else "") if x)
            lines.append(f"- **{r['cid']}** ({why}{'; ' + where if where else ''}): {_one(r['claim'])}"
                         + (f" *Reviewer:* {note}" if note else ""))
    return "\n".join(lines).rstrip(), len(g) + len(c)


def write_flagged(conn, citekeys: list[str]) -> dict[str, int]:
    """Write, refresh or remove the flagged section on each paper's source page; returns {citekey: items listed} for the
    pages changed. The section is a generated region, which wiki search skips, so flagged items never reach answers."""
    from .topics import END, START, put_region
    changed: dict[str, int] = {}
    for key in citekeys:
        path = SOURCES / f"{key}.md"
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        body, n = flagged_body(conn, key)
        if n:
            new = put_region(text, "flagged", body, FLAGGED_HEADING, ("Figures", "Connections", "Follow-up reading"))
        else:  # nothing flagged (any more): drop the heading and the region
            new = re.sub(rf"\n*{re.escape(FLAGGED_HEADING)}\n{re.escape(START.format('flagged'))}.*?{re.escape(END)}\n*",
                         "\n\n", text, flags=re.S)
        if new != text:
            path.write_text(new, encoding="utf-8")
            changed[key] = n
    return changed


def cmd_flagged(conn, citekeys: list[str]) -> int:
    keys = citekeys or [r[0] for r in conn.execute("SELECT DISTINCT citekey FROM claims ORDER BY citekey")]
    changed = write_flagged(conn, keys)
    listed = sum(1 for k in keys if flagged_body(conn, k)[1])
    print(f"{listed} of {len(keys)} papers have flagged items; {len(changed)} source pages changed "
          f"({sum(1 for n in changed.values() if not n)} sections removed)")
    return 0


def page_problems(key: str, out_dir: Path, force: bool = False) -> list[str]:
    """Why a lean paper's page (<out>/<citekey>.page.md) may not become its source page, as far as this shows before its
    import: the page is missing, does not name its paper, or would replace a human-reviewed one."""
    page, dest, why = out_dir / f"{key}.page.md", SOURCES / f"{key}.md", []
    if not page.exists():
        why.append(f"no {page.name}")
    else:
        m = re.match(r"---[ \t]*\r?\n(.*?)\r?\n---[ \t]*\r?\n", page.read_text(encoding="utf-8-sig"), re.S)
        if not m:
            why.append("the page has no frontmatter")
        elif not re.search(rf"^citekey:\s*{re.escape(key)}\s*$", m.group(1), re.M):
            why.append("its frontmatter does not name this citekey")
    if dest.exists() and not force and re.search(r"^human_reviewed:\s*true\s*$", dest.read_text(encoding="utf-8-sig"), re.M):
        why.append("its current source page is human-reviewed (--force replaces it)")
    return why


def cmd_publish(citekeys: list[str], out_dir: Path, force: bool) -> int:
    """Install each lean paper's page (<out>/<citekey>.page.md) as its wiki source page.

    Refuses a page without frontmatter naming this citekey, a paper not imported since its page was written (its
    claims and general findings must be in the knowledge base), and an existing source page a human has reviewed
    (human_reviewed: true) unless --force. The page it replaces is kept under <kb dir>/claims/archive/pages/."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    code = 0
    published: list[str] = []
    for key in citekeys:
        page, dest, imported = out_dir / f"{key}.page.md", SOURCES / f"{key}.md", out_dir / f"{key}.imported.json"
        why = page_problems(key, out_dir, force)
        if page.exists() and (not imported.exists() or imported.stat().st_mtime < page.stat().st_mtime):
            why.append("not imported since the page was written (litwik claims import first)")
        if why:
            print(f"  {key}: NOT published: {'; '.join(why)}")
            code = 1
            continue
        kept = ""
        old = dest.read_text(encoding="utf-8-sig") if dest.exists() else ""
        if dest.exists():
            archive = WORK / "archive" / "pages" / stamp
            archive.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dest, archive / dest.name)
            kept = f"; the previous page is in {archive}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        new = page.read_text(encoding="utf-8-sig")
        old_fig, new_fig = _fm_field(old, "figures"), _fm_field(new, "figures")
        # never downgrade figures: a PDF or figure images filed after this draft was written (litwik pdfs file) stay
        # recorded. Only for the same version: a page moving from a preprint to the version of record starts afresh.
        if (FIGURES_RANK.get(old_fig or "", -1) > FIGURES_RANK.get(new_fig or "", -1)
                and _fm_field(old, "raw") == _fm_field(new, "raw")):
            dest.write_text(_set_fm_field(new, "figures", old_fig), encoding="utf-8")
            kept += f"; kept figures: {old_fig} (the draft said {new_fig or 'nothing'})"
        else:
            shutil.copyfile(page, dest)
        published.append(key)
        print(f"  {key}: published to {dest}{kept}")
    if published:  # the flagged section is not in the workflow's page; write it from the knowledge base
        conn = connect()
        n = sum(write_flagged(conn, published).values())
        print(f"  flagged items listed on the published pages: {n}")
    from .topics import reindex
    reindex(published)  # the pages, for wiki search (when the app's wikiindex module is installed)
    from . import paperindex
    paperindex.refresh(published)  # the papers' findings and tags (the tags serve the search's filters and boosts)
    return code


def main() -> int:
    parser = argparse.ArgumentParser(prog="litwik claims", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare", help="write each paper's passages for the extractors, and the workflow args")
    p.add_argument("citekeys", nargs="*", help="default: every paper in the knowledge base")
    p.add_argument("--keep-out", action="store_true", help="leave earlier output in out/ (a test run that writes elsewhere)")
    p = sub.add_parser("check", help="check extractor output files (<citekey>.claims.jsonl)")
    p.add_argument("files", nargs="+")
    p = sub.add_parser("import", help="load claims and verdicts from <kb dir>/claims/out into the knowledge base")
    p.add_argument("citekeys", nargs="*", help="default: every paper with a claims file (unchanged ones are skipped)")
    p.add_argument("--model", default="claude", help="the extractors' model, recorded with each claim")
    p.add_argument("--verifier", default="claude", help="the support readers' model")
    p.add_argument("--dir", default=str(WORK / "out"))
    p.add_argument("--force", action="store_true", help="import even unusable, unprepared, mismatched or unchanged files")
    p = sub.add_parser("override", help="apply overrides.jsonl, and statements changed in <citekey>.findings.jsonl, to stored claims; import nothing")
    p.add_argument("citekeys", nargs="+")
    p.add_argument("--dir", default=str(WORK / "out"))
    p = sub.add_parser("recheck", help="re-run the span check on stored claims")
    p.add_argument("citekeys", nargs="*")
    p = sub.add_parser("stale", help="verified claims the span check of today would not pass (nothing is changed)")
    p.add_argument("citekeys", nargs="*")
    p = sub.add_parser("show", help="a paper's claims (verified only, unless --all)")
    p.add_argument("citekey")
    p.add_argument("--all", action="store_true")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("report", help="claim counts per paper and the flagged claims")
    p.add_argument("citekeys", nargs="*")
    p.add_argument("--md", help="also write the report to this Markdown file")
    p = sub.add_parser("flagged", help="write each source page's 'Flagged by the reviewer' section from the knowledge base")
    p.add_argument("citekeys", nargs="*", help="default: every paper with claims")
    p = sub.add_parser("publish", help="install lean papers' pages (<out>/<citekey>.page.md) as wiki source pages")
    p.add_argument("citekeys", nargs="+")
    p.add_argument("--dir", default=str(WORK / "out"))
    p.add_argument("--force", action="store_true", help="replace a human-reviewed source page too")
    args = parser.parse_args()
    if args.cmd == "publish":  # file work only: no knowledge-base connection needed
        return cmd_publish(args.citekeys, Path(args.dir), args.force)
    if hasattr(sys.stdout, "reconfigure"):  # not when a test captures the output
        sys.stdout.reconfigure(encoding="utf-8")
    cfg = settings()
    conn = connect()
    migrate(conn)
    if args.cmd == "prepare":
        return cmd_prepare(conn, args.citekeys, cfg, args.keep_out)
    if args.cmd == "check":
        return cmd_check(conn, args.files, cfg)
    if args.cmd == "import":
        return cmd_import(conn, args.citekeys, args.model, args.verifier, cfg, Path(args.dir), args.force)
    if args.cmd == "override":
        return cmd_override(conn, args.citekeys, Path(args.dir))
    if args.cmd == "recheck":
        return cmd_recheck(conn, args.citekeys, cfg)
    if args.cmd == "stale":
        return cmd_stale(conn, args.citekeys, cfg)
    if args.cmd == "show":
        return cmd_show(conn, args.citekey, args.all, args.json)
    if args.cmd == "flagged":
        return cmd_flagged(conn, args.citekeys)
    return cmd_report(conn, args.citekeys, args.md)


if __name__ == "__main__":
    sys.exit(main())
