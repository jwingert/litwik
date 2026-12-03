"""Decision-model questions about each candidate (CLAUDE.md sections 6 and 9).

A fast decision model answers atomic yes/no and pick-one questions about a candidate's title and abstract
(the wiki's facets file), each with a probability. Which model is the wiki's choice, its "decision seat"
([seats.decision] in wiki.toml): TypeSafe Jev (https://docs.typesafe.ai), the default; a decision model reached
through an agent's decisions route (provider "decisions": OpenRouter lists Jev and other makers' decision models,
and takes the same questions); or any model behind an OpenAI-compatible endpoint (OpenRouter, Ollama, a
llama-server), which is asked for JSON. The agent is one of ~/.litwik/agents.toml.
Answers are kept per model, so changing the seat asks the questions again and loses nothing.
Answers are stored per question and per exact wording (a hash), so adding or rewording a question
costs only that question; nothing already answered is asked again. Named sets in facets.json pick
the questions a run asks:

  screen  the single in-scope verdict, used to rank undecided candidates for LLM screening
  facets  atomic scope questions: sensory system, species, state and behavior variables, design
  scope   screen + facets (what `eval` uses)
  tags    the wiki's tag vocabulary (CLAUDE.md section 4): methods, cell types, layers,
          neuromodulators, areas, preparation

Usage:
  litwik facets dry --set screen --sample pool     what a run would send and cost; sends nothing
  litwik facets ask --set screen --sample pool     ask each paper only the questions it still lacks
  litwik facets ask --set all --sample included
  litwik facets eval [--qset FILE] [--set scope]   how well answers reproduce screening decisions
  litwik facets tags [--sample included]           subcategory tags -> discovery/facet-tags.jsonl
                                                               (source-page tags replace abstract tags once ingested)
  litwik facets shortlist --cut 0.2 [--apply]      undecided candidates at or above Jev's in-scope cut
                                                               (plus a 2% audit below it) -> pending for the LLM check
  litwik facets migrate                            one-time: move answers from the old per-set table
  litwik facets purge --model mock                 remove answers from the offline test backend

Samples: calib, labeled, included, pending, pool (every undecided candidate), all.
The API key comes from <kb dir>/typesafe_key.txt or TYPESAFE_API_KEY and is never printed. Only titles,
abstracts, journal names and publication types are sent. `--backend mock` answers locally with random
probabilities (model "mock") to test the pipeline without the API.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import numpy as np

from .common import DISCOVERY, SOURCES, WIKI, connect, migrate_candidates

QSET_PATH = WIKI.file("facets")
QSET_DIR = QSET_PATH.parent  # earlier versions of the question file sit beside it
KEY_FILE = WIKI.key_file("typesafe")
ENDPOINT = "https://api.typesafe.ai/v1/systemone"
SEAT = WIKI.seat("decision")  # which model answers: [seats.decision] in wiki.toml
PROVIDER = SEAT.get("provider") or "typesafe"  # typesafe, decisions (an agent's decisions route) or openai-compatible
# TypeSafe: pinned (not jev-latest) so answers stay comparable across runs. Another provider: the model the wiki names.
MODEL = (SEAT.get("model") or "jev-1.14.0") if PROVIDER == "typesafe" else (WIKI.seats.get("decision", {}).get("model") or "")
PRICE_PER_MTOK = 0.042  # Jev: USD per million input tokens, output free (docs.typesafe.ai/models, 2026-11-19)
OPENAI_SYSTEM = (
    "You screen scientific papers for a literature database. You are given one paper (title, abstract, journal, publication type) and a set "
    "of questions about it, each with its instructions and criteria. Answer every question from the title and abstract alone. Reply with one "
    'JSON object and nothing else: {"answers": {"<question name>": <answer>, ...}}. For a question of type "noul" the answer is a number from '
    '0 to 1: the probability that the "true" criterion holds rather than the "false" one. For a question of type "choice" the answer is an '
    "object that gives every option a probability, and the probabilities sum to 1.")
TOKEN_FACTOR = 1.05  # billed tokens per (characters / 4), measured on the v1 and v2 runs
USER_AGENT = "litwik-facets/0.2 (literature screening)"
ABSTRACT_CHARS = 6000
DDL = """
CREATE TABLE IF NOT EXISTS facet_qa (openalex TEXT, question TEXT, qhash TEXT, model TEXT, answer TEXT, at TEXT,
  PRIMARY KEY (openalex, question, qhash, model));
CREATE INDEX IF NOT EXISTS facet_qa_question ON facet_qa(question, qhash, model);
CREATE TABLE IF NOT EXISTS facet_requests (openalex TEXT, model TEXT, n_questions INTEGER, input_tokens INTEGER, at TEXT);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""
SAMPLES = {
    "calib": "openalex IN (SELECT openalex FROM calib)",
    "labeled": "decision IN ('include', 'exclude')",
    "included": "decision = 'include' AND duplicate_of IS NULL",  # one record per work (dedupe.py)
    "pending": "status = 'pending'",
    "pool": "decision IS NULL AND status IN ('harvested', 'parked', 'pending')",
    # every record the decision model took in itself (a preprint whose published version is kept among them): asked again
    # after the in-scope question is reworded (screen.py, `rejudge`)
    "model": "decision = 'include' AND screened_by LIKE 'model:%' AND coalesce(citekey, '') = ''",
    "all": "1 = 1",
}
# Screener theme each question should agree with (diagnostics in `eval` only).
TAG_OF = {
    "auditory_subcortical": "subcortical-auditory", "visual_system": "visual-active",
    "somatosensory_system": "somatosensory-active", "olfactory_system": "olfactory-active",
    "brainwide": "brainwide-movement", "locomotion": "movement-locomotion", "other_movement": "movement-locomotion",
    "self_generated_sound": "self-generated-sound", "arousal": "arousal-pupil",
    "sleep_or_anesthesia_vs_wake": "sleep-anesthesia", "task_engagement": "engagement",
    "selective_attention": "attention", "stimulus_expectation": "expectation-prediction",
    "reward_or_value": "reward-learning", "behavioral_learning": "reward-learning",
    "task_context_or_rules": "context-rules", "neuromodulation": "neuromodulation",
    "interneurons_or_pathway": "interneurons-circuits", "interneuron_types": "interneurons-circuits",
    "state_measurement_method": "methods-state-measurement",
}
DEFAULT_RULE = {  # the v1 rule, for question sets that carry none
    "auditory": ["auditory_cortex", "auditory_subcortical"],
    "core": ["locomotion", "other_movement", "self_generated_sound", "motor_prediction", "arousal",
             "sleep_or_anesthesia_vs_wake", "task_engagement", "reward_or_value", "behavioral_learning",
             "task_context_or_rules", "neuromodulation"],
    "removable": ["selective_attention", "stimulus_expectation"],
    "human_only": "humans_only",
    "other_systems": ["visual_system", "somatosensory_system", "olfactory_system", "gustatory_system"],
    "active": ["locomotion", "other_movement", "motor_prediction", "arousal", "self_generated_sound"],
    "brainwide": "brainwide",
    "method": "state_measurement_method",
}


def now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def load_qset(path: Path | str = QSET_PATH) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def qhash(q: dict) -> str:
    """Identity of one question's exact wording; a reworded question is a new question."""
    return hashlib.sha1(json.dumps(q, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:12]


def select(qset: dict, set_name: str | None) -> dict[str, dict]:
    if set_name in (None, "all"):
        return dict(qset["questions"])
    names = qset.get("sets", {}).get(set_name)
    if names is None:
        sys.exit(f"unknown set '{set_name}'; this question set has: {', '.join(qset.get('sets', {})) or 'none'}, all")
    return {n: qset["questions"][n] for n in names}


def api_key() -> str:
    key = os.environ.get("TYPESAFE_API_KEY", "")
    for path in (KEY_FILE, KEY_FILE.with_name(KEY_FILE.name + ".txt")):  # Notepad may add a second .txt
        if not key and path.exists():
            key = path.read_text(encoding="utf-8-sig").strip()
    if not key:
        sys.exit(f"no TypeSafe key: save it on one line in {KEY_FILE} (or set TYPESAFE_API_KEY)")
    return key


def cost(tokens: float) -> str:
    """What this many input tokens cost at the list price of the model in the decision seat, where one is known."""
    from . import spend

    usd = spend.decision_rate(WIKI).usd(tokens)
    return "no list price known" if usd is None else f"${usd:.2f}"


def decision_endpoint() -> tuple[dict, str]:
    """The agent in the decision seat, when it is an OpenAI-compatible one, and its key ("" for a local model)."""
    from . import agents as agent_mod

    name = SEAT.get("agent") or ""
    spec = agent_mod.agents().get(name)
    if PROVIDER == "decisions" and (spec is None or not spec.get("decisions_url")):
        sys.exit(f"the decision seat names the agent '{name}', which has no decisions route: set [seats.decision] agent in "
                 f"{WIKI.config_path} to openrouter, or give the agent a decisions_url in {agent_mod.config.home() / 'agents.toml'}")
    if spec is None or spec.get("kind") != "openai-compatible" or not spec.get("base_url"):
        sys.exit(f"the decision seat names the agent '{name}', which is not an OpenAI-compatible agent: set [seats.decision] agent in "
                 f"{WIKI.config_path} to one from {agent_mod.config.home() / 'agents.toml'} (or to openrouter, ollama, llama-server)")
    if not MODEL:
        sys.exit(f"the decision seat names no model: set [seats.decision] model in {WIKI.config_path}")
    key = agent_mod.api_key(spec)
    if spec.get("needs_key") and not key:
        sys.exit(f"no key for the agent '{name}': it is read from {spec.get('key_env') or 'its key file'}")
    return spec, key


def openai_answers(text: str, questions: dict) -> dict:
    """A model's reply as answers in the stored shape, each checked: a probability for a yes/no question, a
    probability for every option of a choice. A question with no usable answer is left out."""
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`").removeprefix("json").strip()
    start, end = text.find("{"), text.rfind("}")
    try:
        data = json.loads(text[start:end + 1]) if start >= 0 and end > start else {}
    except ValueError:
        data = {}
    given = data.get("answers", data) if isinstance(data, dict) else {}
    out = {}
    for name, q in questions.items():
        value = given.get(name) if isinstance(given, dict) else None
        if q["type"] == "noul":
            if isinstance(value, dict):
                value = value.get("true", value.get("noul", value.get("probability")))
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1:
                continue
            out[name] = {"type": "noul", "noul": float(value)}
        elif q["type"] == "choice" and isinstance(value, dict):
            probs = {k: float(value[k]) for k in q["criteria"] if isinstance(value.get(k), (int, float)) and not isinstance(value.get(k), bool) and value[k] >= 0}
            total = sum(probs.values())
            if total <= 0:
                continue
            probs = {k: probs.get(k, 0.0) / total for k in q["criteria"]}
            best = max(probs, key=probs.get)
            out[name] = {"type": "choice", "choice": best, "confidence": probs[best], "probabilities": probs}
    return out


def openai_response(r, questions: dict, spec: dict, key: str, attempts: int = 5) -> dict:
    """One chat request to an OpenAI-compatible endpoint, answered in the shape the stored answers have."""
    body = {"model": MODEL, "temperature": 0, "response_format": {"type": "json_object"}, "messages": [
        {"role": "system", "content": OPENAI_SYSTEM},
        {"role": "user", "content": json.dumps({"paper": state_of(r), "questions": questions}, ensure_ascii=False)}]}
    url = spec["base_url"].rstrip("/") + "/chat/completions"
    headers = {"Content-Type": "application/json", "User-Agent": USER_AGENT} | ({"Authorization": f"Bearer {key}"} if key else {})
    for i in range(attempts):
        req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST", headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            break
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:400]
            if e.code == 400 and "response_format" in body:  # an endpoint that does not take the JSON mode: ask without it
                body.pop("response_format")
                continue
            if e.code in (401, 403):
                raise refused(e.code, detail) from None
            if e.code in (429, 500, 502, 503, 504, 529) and i < attempts - 1:
                time.sleep(min(60, 2 ** i) + random.random())
                continue
            raise RuntimeError(f"HTTP {e.code}: {detail}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if i < attempts - 1:
                time.sleep(min(60, 2 ** i) + random.random())
                continue
            raise RuntimeError(f"connection failed: {e}") from None
    else:
        raise RuntimeError("no answer from the endpoint")
    reply = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    return {"model": MODEL, "answers": openai_answers(reply, questions),
            "usage": {"input_tokens": int((data.get("usage") or {}).get("prompt_tokens", 0)), "output_tokens": int((data.get("usage") or {}).get("completion_tokens", 0)),
                      **({"cost": (data.get("usage") or {})["cost"]} if isinstance((data.get("usage") or {}).get("cost"), (int, float)) else {})}}


def state_of(r) -> dict:
    return {"title": r["title"] or "", "abstract": (r["abstract"] or "(no abstract available)")[:ABSTRACT_CHARS],
            "journal": r["venue"] or "", "publication_type": r["type"] or ""}


def service() -> tuple[str, str]:
    """The key and the address for a request in the decision services' own shape (model, state, questions): TypeSafe's
    service, or the decisions route of the agent in the seat."""
    if PROVIDER == "decisions":
        spec, key = decision_endpoint()
        return key, spec["decisions_url"]
    return api_key(), ENDPOINT


class KeyRefused(RuntimeError):
    """The service refused the key (HTTP 401 or 403): every other request would be refused the same way, so a run stops
    at the first one instead of counting failures."""


def key_where() -> str:
    """Where the key this wiki sends to its decision service is read from, for a message (never the key itself)."""
    if PROVIDER == "typesafe":
        if os.environ.get("TYPESAFE_API_KEY"):
            return "TYPESAFE_API_KEY (set in the environment)"
        return str(next((f for f in (KEY_FILE, KEY_FILE.with_name(KEY_FILE.name + ".txt")) if f.exists()), KEY_FILE))
    return f"the key of the agent '{SEAT.get('agent') or ''}' (its key file, or the variable agents.toml names)"


def refused(code: int, detail: str) -> KeyRefused:
    service = "TypeSafe" if PROVIDER == "typesafe" else "the decision service"
    return KeyRefused(f"{service} refused the key (HTTP {code}): {key_where()}. Paste the key again in the app (under "
                      f"Agents) or replace that file, then run again. It said: {detail[:200]}")


def post(payload: dict, key: str, attempts: int = 7, url: str = ENDPOINT) -> dict:
    """One request to a decision service, retried with backoff on rate limits, overload and connection errors.
    TypeSafe's System One by default; an agent's decisions route (OpenRouter's takes the same envelope) by `url`."""
    body = json.dumps(payload).encode("utf-8")
    for i in range(attempts):
        req = urllib.request.Request(url, data=body, method="POST", headers={
            "Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=90) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504, 529) and i < attempts - 1:
                retry_after = e.headers.get("retry-after")
                time.sleep((float(retry_after) if retry_after and retry_after.replace(".", "").isdigit()
                            else min(60, 2 ** i)) + random.random())
                continue
            detail = e.read().decode("utf-8", "replace")[:400]
            if e.code in (401, 403):
                raise refused(e.code, detail) from None
            raise RuntimeError(f"HTTP {e.code}: {detail}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if i < attempts - 1:
                time.sleep(min(60, 2 ** i) + random.random())
                continue
            raise RuntimeError(f"connection failed: {e}") from None
    raise RuntimeError("unreachable")


def mock_response(r, questions: dict) -> dict:
    """Deterministic pseudo-answers with the API's response shape, for offline tests."""
    answers = {}
    for name, q in questions.items():
        rng = random.Random(hashlib.sha1(f"{r['openalex']}|{name}".encode()).hexdigest())
        if q["type"] == "noul":
            answers[name] = {"type": "noul", "noul": rng.betavariate(0.5, 0.5)}
        elif q["type"] == "choice":
            raw = {k: rng.random() ** 3 for k in q["criteria"]}
            tot = sum(raw.values())
            probs = {k: v / tot for k, v in raw.items()}
            best = max(probs, key=probs.get)
            answers[name] = {"type": "choice", "choice": best, "confidence": probs[best], "probabilities": probs}
        else:
            levels = len(q["criteria"])
            answers[name] = {"type": "score", "score": (levels - 1) / 2, "confidence": 0.5,
                             "probabilities": {str(i): 1 / levels for i in range(levels)}}
    return {"model": "mock", "answers": answers,
            "usage": {"input_tokens": est_tokens(r, questions), "output_tokens": 0}}


def est_tokens(r, questions: dict) -> int:
    return int(len(json.dumps({"state": state_of(r), "questions": questions})) / 4 * TOKEN_FACTOR)


def answered_names(conn, qs: dict, model: str) -> dict[str, set]:
    """For each paper, the questions it already has an answer for, in their current wording."""
    have: dict[str, set] = {}
    for name, q in qs.items():
        for (oa,) in conn.execute("SELECT openalex FROM facet_qa WHERE question = ? AND qhash = ? AND model = ?",
                                  (name, qhash(q), model)):
            have.setdefault(oa, set()).add(name)
    return have


def load_answers(conn, qs: dict, model: str, complete: bool = True) -> dict[str, dict]:
    """Answers per paper for these questions in their current wording (only papers with all of them, by default)."""
    out: dict[str, dict] = {}
    for name, q in qs.items():
        for oa, ans in conn.execute("SELECT openalex, answer FROM facet_qa WHERE question = ? AND qhash = ? AND model = ?",
                                    (name, qhash(q), model)):
            out.setdefault(oa, {})[name] = json.loads(ans)
    return {oa: a for oa, a in out.items() if not complete or len(a) == len(qs)}


def sample_rows(conn, sample: str, ids: set[str] | None = None):
    rows = conn.execute("SELECT openalex, title, abstract, venue, type, year, decision FROM candidates "
                        f"WHERE {SAMPLES[sample]} ORDER BY openalex").fetchall()
    return [r for r in rows if r["openalex"] in ids] if ids else rows


def read_ids(path: str) -> set[str]:
    """OpenAlex IDs from a file: one per line, or JSONL lines with an 'openalex' field."""
    ids = set()
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            ids.add(json.loads(line)["openalex"] if line.startswith("{") else line)
    return ids


def cmd_dry(conn, qset: dict, set_name: str | None, sample: str, ids: set[str] | None = None) -> None:
    qs = select(qset, set_name)
    have = answered_names(conn, qs, MODEL)
    rows = sample_rows(conn, sample, ids)
    todo = [(r, [n for n in qs if n not in have.get(r["openalex"], ())]) for r in rows]
    todo = [(r, m) for r, m in todo if m]
    tokens = sum(est_tokens(r, {n: qs[n] for n in m}) for r, m in todo)
    asked = Counter(n for _, m in todo for n in m)
    print(f"question set {qset.get('version', '?')}, set '{set_name or 'all'}' ({len(qs)} questions), sample '{sample}' "
          f"({len(rows)} papers)")
    print(f"  {len(todo)} papers still lack at least one answer; {sum(asked.values())} answers to fetch")
    print(f"  ~{tokens / 1e6:.1f}M input tokens, ~{cost(tokens)} (estimate; model {MODEL or '?'})")
    from . import spend

    meter = spend.Meter(WIKI.name, f"facets ask --set {set_name or 'all'}", MODEL, spend.decision_rate(WIKI), PROVIDER)
    if meter.unpriced:
        print(f"  none of these would be asked: {spend.unpriced_text(meter.rate)}")
    elif meter.room is not None:
        fit = meter.fits(est_tokens(r, {n: qs[n] for n in m}) for r, m in todo)
        print(f"  the month's limit for services billed by use is ${meter.limit:,.2f}, of which ${meter.before:,.2f} is spent: "
              f"{'all' if fit == len(todo) else fit} of these {len(todo)} papers fit")
    if todo:
        r, m = todo[0]
        print(f"  example request ({len(m)} questions): {json.dumps(state_of(r), ensure_ascii=False)[:300]} ...")


def cmd_ask(conn, qset: dict, set_name: str | None, sample: str, limit: int | None, workers: int, backend: str,
            ids: set[str] | None = None) -> None:
    """Ask each paper the questions it still lacks. What is billed is held to the month's limit (spend.py): the papers
    the limit has room for are asked, in order, and the rest are left, with what they would cost."""
    from . import spend

    model = "mock" if backend == "mock" else MODEL
    qs = select(qset, set_name)
    spec, key, url = {}, "", ENDPOINT
    if backend == "api" and PROVIDER == "openai-compatible":
        spec, key = decision_endpoint()
    elif backend == "api":
        key, url = service()
    have = answered_names(conn, qs, model)
    todo = [(r, [n for n in qs if n not in have.get(r["openalex"], ())]) for r in sample_rows(conn, sample, ids)]
    todo = [(r, m) for r, m in todo if m]
    if limit:
        todo = todo[:limit]
    meter = spend.Meter(WIKI.name, f"facets ask --set {set_name or 'all'}", model, spend.FREE if backend == "mock" else spend.decision_rate(WIKI),
                        "mock" if backend == "mock" else PROVIDER)
    sizes = [est_tokens(r, {n: qs[n] for n in m}) for r, m in todo]
    fit = meter.fits(sizes)
    left, left_tokens = len(todo) - fit, sum(sizes[fit:])
    todo, sizes = todo[:fit], sizes[:fit]
    print(f"ask: {len(todo)} papers ({sample}, set '{set_name or 'all'}', model {model}), "
          f"{sum(len(m) for _, m in todo)} answers to fetch", flush=True)
    if left:
        why = (spend.unpriced_text(meter.rate) if meter.unpriced else f"the month's limit for services billed by use "
               f"(${meter.limit:,.2f}, ${meter.before:,.2f} spent) has no room for them")
        print(f"ask: {left} more papers are left unasked: {why}", flush=True)
    if not todo:
        if left:
            spend.print_report(meter, meter.report(0, left, left_tokens, "papers"))
        return
    stop = threading.Event()  # set when the limit is reached: papers not yet sent are left unasked
    unsent = object()

    def work(item):
        r, missing = item
        if stop.is_set():
            return unsent
        sub = {n: qs[n] for n in missing}
        if backend == "mock":
            res = mock_response(r, sub)
        elif PROVIDER == "openai-compatible":
            res = openai_response(r, sub, spec, key)
        else:
            res = post({"model": model, "state": state_of(r), "questions": sub}, key, url=url)
        return r["openalex"], sub, res

    def said(tokens: float) -> str:
        if meter.rate.free:
            return "nothing is billed"
        usd = meter.cost(tokens)
        return "no list price known" if usd is None else f"${usd:.2f}"

    tokens, failures, saved, t0, warned = 0, [], 0, time.time(), False
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futures = {ex.submit(work, item): size for item, size in zip(todo, sizes)}
        for k, fut in enumerate(as_completed(futures), 1):
            res = None
            try:
                got = fut.result()
                if got is unsent:
                    left, left_tokens = left + 1, left_tokens + futures[fut]
                    continue
                oa, sub, res = got
                lost = set(sub) - set(res.get("answers", {}))
                if lost:
                    raise RuntimeError(f"answers missing for {sorted(lost)[:5]}")
            except KeyRefused as e:  # every paper would be refused the same way: stop now, nothing billed
                stop.set()
                for f in futures:
                    f.cancel()
                conn.commit()
                meter.close()
                sys.exit(f"ask: stopped: {e}")
            except Exception as e:  # noqa: BLE001 - one bad paper must not stop the run
                failures.append(str(e)[:200])
                if isinstance(res, dict):  # answered but unusable: billed all the same
                    usage = res.get("usage", {})
                    meter.add(int(usage.get("input_tokens", 0)), int(usage.get("output_tokens", 0)), usd=usage.get("cost"))
                if len(failures) >= 25 and len(failures) > k // 10:
                    stop.set()
                    for f in futures:
                        f.cancel()
                    conn.commit()
                    meter.close()
                    sys.exit(f"ask: stopped after {len(failures)} failures; last: {failures[-1]}")
                continue
            if res.get("model") not in (model, None) and not warned:
                print(f"  note: the API answered with model {res.get('model')}", flush=True)
                warned = True
            stamp = now()
            conn.executemany("INSERT OR REPLACE INTO facet_qa VALUES (?, ?, ?, ?, ?, ?)",
                             [(oa, n, qhash(q), model, json.dumps(res["answers"][n]), stamp) for n, q in sub.items()])
            usage = res.get("usage", {})
            used = int(usage.get("input_tokens", 0))
            conn.execute("INSERT INTO facet_requests VALUES (?, ?, ?, ?, ?)", (oa, model, len(sub), used, stamp))
            meter.add(used, int(usage.get("output_tokens", 0)), ref=oa, usd=usage.get("cost"))
            if meter.over() and not stop.is_set():
                stop.set()  # the estimate was too low: what is already sent is still saved, nothing more is sent
            tokens += used
            saved += 1
            if saved % 200 == 0:
                conn.commit()
                rate = saved / (time.time() - t0)
                print(f"  {saved}/{len(todo)} papers, {tokens / 1e6:.2f}M tokens ({said(tokens)}), "
                      f"{rate:.1f}/s, ~{(len(todo) - saved) / rate / 60:.0f} min left", flush=True)
    conn.commit()
    meter.close()
    print(f"ask: {saved} papers answered, {len(failures)} failed, {tokens / 1e6:.2f}M input tokens "
          f"({said(tokens)})" + (f"; first failure: {failures[0]}" if failures else ""))
    spend.print_report(meter, meter.report(saved, left, left_tokens, "papers"))


def cmd_migrate(conn) -> None:
    """Split answers stored per question set (facet_answers, 2026-11-19) into per-question rows."""
    if conn.execute("SELECT value FROM meta WHERE key = 'facets_migrated'").fetchone():
        print("migrate: already done")
        return
    if not conn.execute("SELECT name FROM sqlite_master WHERE name = 'facet_answers'").fetchone():
        print("migrate: no old table")
        return
    files = {}
    rows = conn.execute("SELECT openalex, qset, model, answers, input_tokens, at FROM facet_answers ORDER BY at").fetchall()
    moved, unknown = 0, Counter()
    for r in rows:
        if r["qset"] not in files:
            path = QSET_DIR / f"facets-{r['qset']}.json"
            files[r["qset"]] = load_qset(path)["questions"] if path.exists() else None
        defs = files[r["qset"]]
        if defs is None:
            unknown[r["qset"]] += 1
            continue
        ans = json.loads(r["answers"])
        conn.executemany("INSERT OR REPLACE INTO facet_qa VALUES (?, ?, ?, ?, ?, ?)",
                         [(r["openalex"], n, qhash(defs[n]), r["model"], json.dumps(a), r["at"])
                          for n, a in ans.items() if n in defs])
        conn.execute("INSERT INTO facet_requests VALUES (?, ?, ?, ?, ?)",
                     (r["openalex"], r["model"], len(ans), r["input_tokens"], r["at"]))
        moved += 1
    conn.execute("INSERT OR REPLACE INTO meta VALUES ('facets_migrated', ?)", (now(),))
    conn.commit()
    print(f"migrate: {moved} requests split into per-question answers"
          + (f"; no question file for {dict(unknown)}" if unknown else ""))


def flatten(ans: dict, qs: dict) -> dict[str, float]:
    """One number per yes/no question, one per pick-one option, one per score."""
    out = {}
    for name, q in qs.items():
        if name not in ans:
            continue
        a = ans[name]
        if q["type"] == "noul":
            out[name] = float(a["noul"])
        elif q["type"] == "choice":
            for opt in q["criteria"]:
                out[f"{name}={opt}"] = float(a["probabilities"].get(opt, 0.0))
        elif q["type"] == "score":
            out[name] = float(a["score"]) / max(1, len(q["criteria"]) - 1)
    return out


def any_of(f: dict, names) -> float:
    """The strongest single answer. (A noisy-OR over a dozen weak 0.1s would add up to a confident yes.)
    Names a question set does not have are skipped, so older sets still evaluate."""
    vals = [f[n] for n in ([names] if isinstance(names, str) else names) if n in f]
    return max(vals) if vals else 0.0


def rule_parts(f: dict, rule: dict) -> dict[str, float]:
    """Soft version of the scope rules: AND as a product, OR as the strongest single answer."""
    core, removable, active = any_of(f, rule["core"]), any_of(f, rule["removable"]), any_of(f, rule["active"])
    parts = {
        "auditory_in": any_of(f, rule["auditory"]) * (core + (1 - core) * removable * (1 - any_of(f, rule["human_only"]))),
        "other_in": any_of(f, rule["other_systems"]) * active,
        "brainwide_in": any_of(f, rule["brainwide"]) * active,
        "method_in": any_of(f, rule["method"]),
    }
    for name in rule.get("extra_routes", []):  # questions that put a paper in scope on their own
        if name in f:
            parts[f"{name}_in"] = f[name]
    parts["rule"] = 1.0 - math.prod(1.0 - v for v in parts.values())
    return parts


def logit(p: np.ndarray) -> np.ndarray:
    p = np.clip(p, 1e-4, 1 - 1e-4)
    return np.log(p / (1 - p))


def weighted_auc(s: np.ndarray, y: np.ndarray, w: np.ndarray) -> float:
    order = np.argsort(s, kind="stable")
    s, y, w = s[order], y[order], w[order]
    neg_below, auc, i = 0.0, 0.0, 0
    while i < len(s):  # ties count half
        j = i
        while j < len(s) and s[j] == s[i]:
            j += 1
        pos_w = float((w[i:j] * y[i:j]).sum())
        neg_w = float((w[i:j] * (1 - y[i:j])).sum())
        auc += pos_w * (neg_below + neg_w / 2)
        neg_below += neg_w
        i = j
    return auc / (float((w * y).sum()) * float((w * (1 - y)).sum()))


def share_for_recall(s: np.ndarray, y: np.ndarray, w: np.ndarray, target: float) -> float:
    """Share of the pool (by calibration weight) that must be screened, top-scored first, to reach target recall."""
    order = np.argsort(-s, kind="stable")
    share = np.cumsum(w[order]) / w.sum()
    recall = np.cumsum((w * y)[order]) / (w * y).sum()
    return float(share[min(int(np.searchsorted(recall, target - 1e-12)), len(share) - 1)])


def bands(s: np.ndarray, y: np.ndarray, w: np.ndarray, keep_recall: float = 0.98, inc_precision: float = 0.95):
    """Auto-exclude below t_lo (keeps keep_recall of in-scope papers), auto-include above t_hi (precision)."""
    order = np.argsort(-s, kind="stable")
    ss, yy, ww = s[order], y[order], w[order]
    recall = np.cumsum(ww * yy) / (ww * yy).sum()
    t_lo = ss[min(int(np.searchsorted(recall, keep_recall - 1e-12)), len(ss) - 1)]
    prec = np.cumsum(ww * yy) / np.cumsum(ww)
    ok = np.where(prec >= inc_precision)[0]
    t_hi = ss[ok[-1]] if len(ok) and ok[-1] >= 9 else np.inf  # need at least 10 papers above it
    tot = ww.sum()
    return {"t_lo": float(t_lo), "t_hi": float(t_hi),
            "auto_exclude_share": float(ww[ss < t_lo].sum() / tot),
            "auto_include_share": float(ww[ss >= t_hi].sum() / tot) if np.isfinite(t_hi) else 0.0,
            "review_share": float(ww[(ss >= t_lo) & (ss < t_hi)].sum() / tot),
            "auto_include_precision": float((ww * yy)[ss >= t_hi].sum() / max(ww[ss >= t_hi].sum(), 1e-9))
            if np.isfinite(t_hi) else None,
            "lost_recall": float(1 - (ww * yy)[ss >= t_lo].sum() / (ww * yy).sum())}


def cmd_eval(conn, qset: dict, set_name: str | None, model: str, folds_n: int = 5, boot: int = 1000) -> None:
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import roc_auc_score

    from .snowball import POOL, embeddings, epmc_key, fit_logreg, link_counts

    if set_name is None and "scope" in qset.get("sets", {}):
        set_name = "scope"
    qs = select(qset, set_name)
    rule = qset.get("rule", DEFAULT_RULE)
    answers = load_answers(conn, qs, model)
    rows = [r for r in conn.execute("SELECT openalex, pmid, title, abstract, decision, themes, species FROM candidates "
                                    "WHERE decision IN ('include', 'exclude') ORDER BY openalex")
            if r["openalex"] in answers]
    if len(rows) < 200:
        sys.exit(f"eval: only {len(rows)} labeled papers have all answers for set '{set_name or 'all'}' / {model}")
    y = np.array([r["decision"] == "include" for r in rows], dtype=float)
    feats = [flatten(answers[r["openalex"]], qs) for r in rows]
    names = sorted(feats[0])
    # the rule score combines the answers the scope rule names; a question set that asks none of them (a wiki whose
    # rule is one holistic question) has no rule score to test
    rule_used = any(q in names for key in ("auditory", "core", "removable", "other_systems", "active") for q in rule.get(key, []))
    x_jev = logit(np.array([[f[n] for n in names] for f in feats]))
    rule_score = None
    if rule_used:
        parts = [rule_parts(f, rule) for f in feats]
        part_names = sorted(parts[0])
        x_jev = np.hstack([x_jev, logit(np.array([[p[n] for n in part_names] for p in parts]))])
        rule_score = np.array([p["rule"] for p in parts])
    calib = {r[0]: (r[1], r[2]) for r in conn.execute("SELECT openalex, weight, stratum FROM calib")}
    w = np.array([calib.get(r["openalex"], (0.0, -1))[0] for r in rows])
    stratum = np.array([calib.get(r["openalex"], (0.0, -1))[1] for r in rows])
    cal = w > 0
    if cal.sum() < 100:
        sys.exit(f"eval: only {int(cal.sum())} calibration papers have answers")

    folds = np.arange(len(y)) % folds_n
    np.random.default_rng(0).shuffle(folds)

    def crossfit(x: np.ndarray, c: float = 0.3) -> np.ndarray:
        mu, sd = x.mean(0), x.std(0) + 1e-6
        xs = (x - mu) / sd
        out = np.zeros(len(y))
        for k in range(folds_n):
            m = LogisticRegression(C=c, class_weight="balanced", max_iter=5000)
            m.fit(xs[folds != k], y[folds != k])
            out[folds == k] = m.decision_function(xs[folds == k])
        return out

    # the production ranker: abstract embedding + links to included papers (litwik snowball rank)
    counts = link_counts(conn)
    links = np.array([counts.get(epmc_key(r) or "", 0) for r in rows], dtype="float32")
    xr = np.hstack([embeddings(conn, rows), np.log1p(links)[:, None]])
    xr = np.hstack([(xr - xr.mean(0)) / (xr.std(0) + 1e-6), np.ones((len(xr), 1))])
    ranker = np.zeros(len(y))
    for k in range(folds_n):
        ranker[folds == k] = xr[folds == k] @ fit_logreg(xr[folds != k], y[folds != k])

    models = {"ranker (embedding + citation links)": ranker}
    if rule_score is not None:
        models["rule score (no training)"] = rule_score
    if "holistic_in_scope" in names:
        models["single holistic question"] = np.array([f["holistic_in_scope"] for f in feats])
    models["classifier on Jev answers"] = crossfit(x_jev)
    models["classifier on Jev answers + ranker score"] = crossfit(np.hstack([x_jev, ranker[:, None]]))

    pool_n = conn.execute(f"SELECT count(*) FROM candidates WHERE {POOL}").fetchone()[0]
    whole = pool_n == 0  # every undecided candidate has since been screened: size the figures by the pool the samples came from
    if whole:
        pool_n = conn.execute("SELECT coalesce(sum(n), 0) FROM (SELECT max(stratum_size) AS n FROM calib GROUP BY prefix, stratum)").fetchone()[0]
    rng = np.random.default_rng(1)
    idx_by_stratum = {h: np.where(cal & (stratum == h))[0] for h in set(stratum[cal].tolist())}
    boots = [np.concatenate([rng.choice(ix, len(ix)) for ix in idx_by_stratum.values()]) for _ in range(boot)]
    table = []
    for label, s in models.items():
        sc, yc, wc = s[cal], y[cal], w[cal]
        need = {t: share_for_recall(sc, yc, wc, t) for t in (0.90, 0.95, 0.98)}
        b95 = np.array([share_for_recall(s[b], y[b], w[b], 0.95) for b in boots])
        table.append({"model": label, "auc_calibration": round(weighted_auc(sc, yc, wc), 3),
                      "auc_all_labeled": round(float(roc_auc_score(y, s)), 3),
                      **{f"share_for_{int(t * 100)}": round(v, 3) for t, v in need.items()},
                      "share_for_95_ci": [round(float(np.quantile(b95, 0.025)), 3), round(float(np.quantile(b95, 0.975)), 3)],
                      "papers_for_95": int(round(need[0.95] * pool_n))})
    best = min(table, key=lambda t: t["share_for_95"])
    best_bands = {f"keep_{int(k * 100)}": bands(models[best["model"]][cal], y[cal], w[cal], keep_recall=k)
                  for k in (0.95, 0.98)}

    diag = []
    for n in names:
        if "=" in n:
            continue
        p = np.array([f[n] for f in feats])
        row = {"question": n, "auc_vs_decision": round(float(roc_auc_score(y, p)), 3),
               "mean_p_include": round(float(p[y == 1].mean()), 3), "mean_p_exclude": round(float(p[y == 0].mean()), 3)}
        tag = None
        if n in TAG_OF:
            tag = np.array([TAG_OF[n] in (r["themes"] or "").split(";") for r in rows], dtype=float)
        elif n == "humans_only":
            tag = np.array([set(filter(None, (r["species"] or "").split(";"))) == {"human"} for r in rows], dtype=float)
        if tag is not None and 0 < tag.sum() < len(tag):
            row["auc_vs_screener_tag"] = round(float(roc_auc_score(tag, p)), 3)
        diag.append(row)

    spent = conn.execute("SELECT coalesce(sum(input_tokens), 0) FROM facet_requests WHERE model = ?", (model,)).fetchone()[0]
    version = qset.get("version", "unversioned")
    report = {"qset": version, "set": set_name or "all", "model": model, "labeled": len(rows), "includes": int(y.sum()),
              "calibration": int(cal.sum()), "calibration_includes": int(y[cal].sum()), "pool": pool_n,
              "spent_tokens": spent, "spent_usd": round(spent / 1e6 * PRICE_PER_MTOK, 2), "models": table,
              "best": best["model"], "bands": best_bands, "questions": diag, "at": now()}
    conn.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (f"facets_eval:{version}:{model}", json.dumps(report)))
    conn.commit()

    lines = [f"# Decision-model screening test ({report['at'][:10]})", "",
             f"Question set `{version}`, set `{set_name or 'all'}` ({len(qs)} questions), model `{model}`. "
             f"{len(rows)} screened candidates ({int(y.sum())} includes) have every answer. Jev spend with this model so far: "
             f"{spent / 1e6:.1f}M input tokens (${report['spent_usd']}). Scores are out-of-fold ({folds_n}-fold). "
             f"Pool figures use the {int(cal.sum())}-paper calibration sample ({int(y[cal].sum())} in scope), "
             + (f"weighted to the {pool_n} candidates it was drawn from, all of them decided since; "
                if whole else f"weighted to the {pool_n}-paper snowball pool; ")
             + f"the 95% CI comes from {boot} stratified bootstrap resamples. "
             "The labels are LLM screening decisions, not human-verified ground truth.", "",
             "| model | AUC (pool) | AUC (all labeled) | pool share for 90% recall | for 95% (95% CI) | for 98% | papers for 95% |",
             "|---|---|---|---|---|---|---|"]
    lines += [f"| {t['model']} | {t['auc_calibration']} | {t['auc_all_labeled']} | {t['share_for_90']:.1%} | "
              f"{t['share_for_95']:.1%} ({t['share_for_95_ci'][0]:.1%}-{t['share_for_95_ci'][1]:.1%}) | "
              f"{t['share_for_98']:.1%} | {t['papers_for_95']} |" for t in table]
    lines += ["", f"**Decision bands for the best model ({best['model']}).** Auto-exclude below a threshold that keeps "
              "95% or 98% of in-scope papers; auto-include above a threshold with 95% precision; the middle goes to LLM "
              "screening.", "", "| keeps | auto-exclude | auto-include (precision) | LLM screening |", "|---|---|---|---|"]
    for key, b in best_bands.items():
        lines.append(f"| {key[5:]}% | {b['auto_exclude_share']:.1%} | {b['auto_include_share']:.1%}"
                     + (f" ({b['auto_include_precision']:.1%})" if b["auto_include_precision"] is not None else "")
                     + f" | {b['review_share']:.1%} ({int(round(b['review_share'] * pool_n))} papers) |")
    lines += ["", "## Questions", "",
              "AUC of each answer against the final decision (all labeled), and against the matching screener tag where one exists.",
              "", "| question | AUC vs decision | AUC vs screener tag | mean p, includes | mean p, excludes |", "|---|---|---|---|---|"]
    lines += [f"| {d['question']} | {d['auc_vs_decision']} | {d.get('auc_vs_screener_tag', '')} | {d['mean_p_include']} | "
              f"{d['mean_p_exclude']} |" for d in sorted(diag, key=lambda d: -d["auc_vs_decision"])]
    DISCOVERY.mkdir(exist_ok=True)
    out = DISCOVERY / f"facets-eval-{version}{'-mock' if model == 'mock' else ''}.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "questions"}, indent=1))
    print(f"wrote {out}")


def source_page_tags(conn) -> dict[str, dict]:
    """Full-text labels: the tags on each ingested paper's source page (CLAUDE.md section 6, Ingest step 5)."""
    import yaml

    out = {}
    for oa, citekey in conn.execute("SELECT openalex, citekey FROM candidates WHERE citekey IS NOT NULL"):
        page = SOURCES / f"{citekey}.md"
        text = page.read_text(encoding="utf-8") if page.exists() else ""
        if text.startswith("---"):
            fm = yaml.safe_load(text.split("---", 2)[1]) or {}
            out[oa] = {"citekey": citekey, "tags": sorted(str(t) for t in fm.get("tags") or [] if not str(t).startswith("status/"))}
    return out


def cmd_tags(conn, qset: dict, sample: str, model: str, threshold: float) -> None:
    """Wiki-vocabulary tags per paper: Jev's answers from the abstract, replaced by the source page's tags once
    the paper is ingested (the full text wins), with the differences reported."""
    tag_map = qset.get("tag_map") or sys.exit("tags: this question set has no tag_map")
    qs = {n: q for n, q in qset["questions"].items() if n != "holistic_in_scope"}
    answers = load_answers(conn, qs, model, complete=False)
    full = source_page_tags(conn)
    rows = [r for r in sample_rows(conn, sample) if r["openalex"] in answers or r["openalex"] in full]
    if not rows:
        sys.exit(f"tags: no stored answers or source pages for sample '{sample}'")
    records, counts, asked, compare = [], Counter(), Counter(), Counter()
    cuts = qset.get("thresholds", {})  # per-question cuts, calibrated against blind readers (tag_audit.py)
    cut = lambda x: cuts.get(x.split("=")[0], threshold)  # noqa: E731
    for r in rows:
        f = flatten(answers.get(r["openalex"], {}), qs)
        abstract_tags, abstract_asked = {}, set()
        for tag, feats in tag_map.items():
            have = [(f[x], cut(x)) for x in feats if x in f]
            if have:
                abstract_asked.add(tag)
                if any(p >= c for p, c in have):
                    abstract_tags[tag] = round(max(p for p, _ in have), 3)
        rec = {"openalex": r["openalex"], "title": r["title"], "year": r["year"], "decision": r["decision"]}
        if r["openalex"] in full:
            ft = set(full[r["openalex"]]["tags"])
            rec |= {"basis": "full text", "citekey": full[r["openalex"]]["citekey"], "tags": sorted(ft),
                    "abstract_tags": abstract_tags}
            if abstract_asked:  # compare only tags whose questions Jev was asked for this paper
                added = sorted(t for t in ft & abstract_asked if t not in abstract_tags)
                removed = sorted(t for t in abstract_tags if t not in ft)
                rec["corrections"] = {"added_by_full_text": added, "removed_by_full_text": removed}
                for t in abstract_asked:
                    fam = t.split("/")[0]
                    compare[(fam, "both")] += t in ft and t in abstract_tags
                    compare[(fam, "abstract only")] += t in abstract_tags and t not in ft
                    compare[(fam, "full text only")] += t in ft and t not in abstract_tags
            final, covered = ft, set(tag_map)
        else:
            rec |= {"basis": "abstract", "tags": abstract_tags}
            final, covered = set(abstract_tags), abstract_asked
        for t in covered:
            asked[t] += 1
        for t in final:
            counts[t] += 1
        rec["fields"] = {field: [label for label, feats in opts.items() if any(f.get(x, 0.0) >= cut(x) for x in feats)]
                         for field, opts in qset.get("field_map", {}).items()}  # from the abstract; the source page has its own
        rec["facets"] = {n: round(p, 3) for n, p in f.items() if "=" not in n and p >= cut(n)}
        rec["answered"], rec["of"] = len(answers.get(r["openalex"], {})), len(qs)
        records.append(rec)
    DISCOVERY.mkdir(exist_ok=True)
    with (DISCOVERY / "facet-tags.jsonl").open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def crosstab(row_tags, col_tags, title):
        cols = [c for c in col_tags if counts[c]]
        out = [f"### {title}", "", "| | " + " | ".join(c.split("/")[-1] for c in cols) + " |", "|---" * (len(cols) + 1) + "|"]
        for rt in row_tags:
            if counts[rt]:
                out.append(f"| {rt} | " + " | ".join(str(sum(1 for rec in records if rt in rec["tags"] and c in rec["tags"]))
                                                     for c in cols) + " |")
        return out + [""]

    state = [t for t in tag_map if t.startswith("state/")]
    species = [t for t in tag_map if t.startswith("species/")]
    systems = {"auditory cortex": "auditory_cortex", "subcortical auditory": "auditory_subcortical",
               "visual": "visual_system", "somatosensory": "somatosensory_system", "olfactory": "olfactory_system"}
    n_full = sum(1 for rec in records if rec["basis"] == "full text")
    lines = [f"# Subcategories of the {sample} papers ({now()[:10]})", "",
             f"Generated by `litwik facets tags`. {len(rows)} papers: {len(rows) - n_full} tagged by Jev from the title and "
             f"abstract (model `{model}`, question set `{qset.get('version')}`; a tag is set at probability >= {threshold}"
             + (f", except at these per-question cuts: {', '.join(f'{k} {v}' for k, v in cuts.items())}" if cuts else "")
             + "), and "
             f"{n_full} tagged from the full text on their source pages, which replace the abstract tags (CLAUDE.md section 6, "
             "Ingest step 5). 'Answered' counts the papers whose tag question has been asked (full-text papers count for every "
             "tag). From an abstract, a missing method, preparation, cell-type, layer or area tag usually means the abstract "
             "does not say, not that the study did not do it. Per-paper tags: `discovery/facet-tags.jsonl`.", ""]
    audit_path = DISCOVERY / "facets-tag-audit.json"  # written by litwik tag_audit compare
    audit = json.loads(audit_path.read_text(encoding="utf-8")) if audit_path.exists() else {}
    check = audit.get("tags", {}) if (audit.get("model"), audit.get("qset")) == (model, qset.get("version")) else {}

    def checked(t: str) -> str:
        s = check.get(t)
        if not s:
            return ""
        pr = f"{s['tp'] / (s['tp'] + s['fp']):.0%}" if s["tp"] + s["fp"] else "n/a"
        rc = f"{s['tp'] / (s['tp'] + s['fn']):.0%}" if s["tp"] + s["fn"] else "n/a"
        return f"{pr} / {rc} ({s['tp'] + s['fp']} / {s['tp'] + s['fn']}" + (f" of {s['n']})" if "n" in s else ")")

    if check:
        where = (f"random includes pooled across the audits whose readers saw the current wording (up to {audit['papers']} "
                 f"per tag; `{audit['file']}`)" if audit.get("pooled") else
                 f"{audit['papers']} random includes (`{audit['file']}`)")
        lines += [f"The last column checks Jev against two blind Claude readers of the same abstracts, on {where}. Precision "
                  "is the share of Jev's tags the readers confirm, recall the share of the readers' tags Jev finds; the "
                  "brackets give Jev's tags and the readers' tags in the sample, and the papers checked. Low precision means "
                  "the count above is inflated, low recall that it is too small.", ""]
    lines += ["| tag | papers | answered |" + (" precision / recall vs blind readers |" if check else ""),
              "|---|---|---|" + ("---|" if check else "")]
    lines += [f"| {t} | {counts[t]} | {asked[t]} |" + (f" {checked(t)} |" if check else "") for t in tag_map if asked[t]]
    missing = [t for t in tag_map if not asked[t]]
    if missing:
        lines += ["", f"Not asked yet: {', '.join(missing)}."]
    if compare:
        fams = sorted({fam for fam, _ in compare})
        lines += ["", "## Abstract tags checked against the full text", "",
                  f"For the {n_full} ingested papers, Jev's abstract-based tags against the tags on their source pages, counting "
                  "only tags whose question Jev was asked. Source-page tags come from Claude reading the full text; they are "
                  "not human-verified, and a page may leave out a tag that applies.", "",
                  "| tag family | both | abstract only | full text only |", "|---|---|---|---|"]
        lines += [f"| {fam} | {compare[(fam, 'both')]} | {compare[(fam, 'abstract only')]} | {compare[(fam, 'full text only')]} |"
                  for fam in fams]
        fixes = [rec for rec in records if rec.get("corrections") and any(rec["corrections"].values())]
        if fixes:
            lines += ["", "Corrections by paper:", ""]
            lines += [f"- [[{rec['citekey']}]]: added {', '.join(rec['corrections']['added_by_full_text']) or 'none'}; "
                      f"removed {', '.join(rec['corrections']['removed_by_full_text']) or 'none'}" for rec in fixes]
    lines += ["", "## Cross-tabulations", ""]
    if state:  # the AC wiki's vocabulary: state variables against species and against sensory system
        lines += crosstab(state, species, "State variable by species (papers)")
        sys_cols = {}
        for label, q in systems.items():
            sys_cols[label] = q
        sys_lines = ["### State variable by sensory system (papers)", "",
                     "| | " + " | ".join(sys_cols) + " |", "|---" * (len(sys_cols) + 1) + "|"]
        for st in state:
            if counts[st]:
                sys_lines.append(f"| {st} | " + " | ".join(str(sum(1 for rec in records if st in rec["tags"] and q in rec["facets"]))
                                                           for q in sys_cols.values()) + " |")
        lines += sys_lines + [""]
    else:  # any other vocabulary: each tag family against species
        families: dict[str, list[str]] = {}
        for t in tag_map:
            families.setdefault(t.split("/")[0], []).append(t)
        tables = [crosstab(tags, species, f"{fam.capitalize()} by species (papers)")
                  for fam, tags in families.items() if fam != "species" and any(counts[t] for t in tags)] if any(counts[t] for t in species) else []
        lines += [line for table in tables for line in table] or ["No two tag families with papers in both to cross-tabulate yet.", ""]
    (DISCOVERY / "facet-tags-summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"tags: {len(rows)} papers; wrote {DISCOVERY / 'facet-tags.jsonl'} and {DISCOVERY / 'facet-tags-summary.md'}")
    print("  " + ", ".join(f"{t} {counts[t]}" for t in tag_map if counts[t]))


def cmd_shortlist(conn, qset: dict, model: str, cut: float, audit: float, apply: bool) -> None:
    """Rank undecided candidates by Jev's in-scope verdict and mark those at or above the cut (plus a random audit
    sample below it) as pending for the LLM title/abstract check. Without --apply it only reports."""
    question = select(qset, "screen")
    name = next(iter(question))
    answers = load_answers(conn, question, model)
    pool = conn.execute("SELECT openalex FROM candidates WHERE "
                        "decision IS NULL AND status IN ('harvested', 'parked', 'pending') ORDER BY openalex").fetchall()
    scored = [(r["openalex"], answers[r["openalex"]][name]["noul"]) for r in pool if r["openalex"] in answers]
    if len(scored) < len(pool):
        print(f"shortlist: {len(pool) - len(scored)} of {len(pool)} undecided candidates have no verdict yet; they are left as they are")
    # pool recall and precision at the cut, from the calibration sample (weights = inverse sampling probability)
    # a wiki that has not drawn a calibration sample yet (snowball sample) has no such table: the cut is then
    # applied as given, with no estimate of what it keeps
    sampled = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'calib'").fetchone() is not None
    cal = [(w, answers[oa][name]["noul"], d == "include") for oa, w, d in conn.execute(
        "SELECT c.openalex, c.weight, k.decision FROM calib c JOIN candidates k USING (openalex)") if oa in answers] if sampled else []
    if not cal:
        print("shortlist: this wiki has no calibration sample with verdicts yet, so how much of the in-scope literature the cut keeps is not estimated")
    w = np.array([c[0] for c in cal])
    p = np.array([c[1] for c in cal])
    y = np.array([c[2] for c in cal], dtype=float)
    keep = p >= cut
    est = {"recall": round(float((w * y)[keep].sum() / (w * y).sum()), 3),
           "precision": round(float((w * y)[keep].sum() / max(w[keep].sum(), 1e-9)), 3)} if len(cal) else {}
    rng = random.Random(f"shortlist:{cut}:{len(scored)}")
    above = sum(1 for _, s in scored if s >= cut)
    picked = [(oa, s, s >= cut, s < cut and rng.random() < audit) for oa, s in scored]
    report = {"cut": cut, "scored": len(scored), "shortlist": above, "audit": sum(1 for x in picked if x[3]),
              "parked": sum(1 for x in picked if not x[2] and not x[3]), "calibration_estimate": est,
              "model": model, "question": name, "at": now()}
    print(json.dumps(report, indent=1))
    if not apply:
        print("shortlist: dry run; add --apply to write statuses")
        return
    migrate_candidates(conn)
    conn.executemany("UPDATE candidates SET score = ?, status = ?, audit = ?, audit_of = ? WHERE openalex = ?",
                     [(s, "pending" if (k or a) else "parked", int(a), "jev" if a else None, oa)
                      for oa, s, k, a in picked])
    conn.execute("INSERT OR REPLACE INTO meta VALUES ('jev_shortlist', ?)", (json.dumps(report),))
    conn.commit()
    print("shortlist: statuses written; `litwik discover batches` now orders pending candidates by the verdict")


def main() -> int:
    parser = argparse.ArgumentParser(description="Decision-model questions about each candidate (the model in the wiki's decision seat).")
    parser.add_argument("step", choices=["dry", "ask", "eval", "tags", "shortlist", "migrate", "purge"])
    parser.add_argument("--cut", type=float, default=0.2, help="shortlist: in-scope probability at or above which a "
                        "candidate goes to the LLM check")
    parser.add_argument("--audit", type=float, default=0.02, help="shortlist: share of the rest sampled for the check")
    parser.add_argument("--apply", action="store_true", help="shortlist: write the statuses (default: report only)")
    parser.add_argument("--set", dest="set_name", help="named question set (screen, facets, scope, tags) or all")
    parser.add_argument("--sample", choices=list(SAMPLES))
    parser.add_argument("--limit", type=int)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--backend", choices=["api", "mock"], default="api")
    parser.add_argument("--model", help="eval/tags/purge: model id whose answers to use (default: the pinned Jev model)")
    parser.add_argument("--threshold", type=float, default=0.5, help="tags: probability at which a tag is set")
    parser.add_argument("--qset", default=str(QSET_PATH), help="question file (default the wiki's facets file; "
                        "earlier versions are kept as facets-<version>.json)")
    parser.add_argument("--ids", help="dry/ask: only these papers (one OpenAlex ID per line, or JSONL with 'openalex')")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    conn = connect()
    conn.executescript(DDL)
    migrate_candidates(conn)  # the samples filter on duplicate_of
    qset = load_qset(args.qset)
    model = args.model or ("mock" if args.backend == "mock" else MODEL)
    ids = read_ids(args.ids) if args.ids else None
    if args.step == "dry":
        cmd_dry(conn, qset, args.set_name, args.sample or "pool", ids)
    elif args.step == "ask":
        if not args.sample:
            sys.exit("ask: choose --sample")
        cmd_ask(conn, qset, args.set_name, args.sample, args.limit, args.workers, args.backend, ids)
    elif args.step == "eval":
        cmd_eval(conn, qset, args.set_name, model)
    elif args.step == "tags":
        cmd_tags(conn, qset, args.sample or "included", model, args.threshold)
    elif args.step == "shortlist":
        cmd_shortlist(conn, qset, model, args.cut, args.audit, args.apply)
    elif args.step == "migrate":
        cmd_migrate(conn)
    else:
        if model != "mock":
            sys.exit("purge: only --model mock can be purged")
        n = conn.execute("DELETE FROM facet_qa WHERE model = 'mock'").rowcount
        conn.execute("DELETE FROM facet_requests WHERE model = 'mock'")
        conn.commit()
        print(f"purge: removed {n} mock answers")
    return 0


if __name__ == "__main__":
    sys.exit(main())
