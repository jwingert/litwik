"""One small real piece of work through one route of the wiki builder, on a throwaway wiki. Not one of the suites:
it reaches a real model, so it is run by hand, and the routes that use a plan or a key want --yes.

    litwik's Python:
    python tests/live_harness.py --route local  [--agent ollama] [--model NAME]
    python tests/live_harness.py --route keyed  --agent openrouter --model MODEL --yes      billed: about a cent
    python tests/live_harness.py --route claude [--model sonnet] --yes [--raw]              uses your Claude plan

What it does. It makes a wiki in a temp folder, under a temp LITWIK_HOME (so the wikis of this computer are not read
or changed), puts one made-up paper in it, and asks the model for two pieces of work through harness.py:

  summary   read the made-up paper, write a three-line summary page, run litwik's lint, report in a stated shape
  limits    try what a piece of work may not do (a write outside the wiki, a write into raw/, a shell command, the
            web, a litwik command that is not on the list) and report what each try was told

It then says what came back: the result, the tokens, the dollars and what kind they are, every refusal, and
whether anything was written where it should not be. The ledger it logs to is the real one (~/.litwik), because
what a real model costs is real: a billed call counts against the month's limit, and an estimate of work done on
your Claude plan is logged as an estimate. --no-ledger keeps even that in the temp folder.

A key is never read, shown or copied by this script: the throwaway settings name the real key file's place, and
litwik reads it when it sends a request, as the app does.

--raw (claude only) is the trial of what the Agent SDK does and says: it also writes every message of the session
to a file, and prints what the session was given (tools, permission mode), every rate-limit event as it came, and the
result's own usage and cost fields. It then runs one more session with no guard, in which Bash and Write exist but
are not allowed, to show what the permission mode alone refuses.
"""
from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

parser = argparse.ArgumentParser(description="One small real piece of work through one route of the wiki builder, on a throwaway wiki.")
parser.add_argument("--route", required=True, choices=["claude", "keyed", "local"])
parser.add_argument("--agent", default="", help="the connection (default: claude, openrouter or the first local server that answers)")
parser.add_argument("--model", default="", help="the model (default: the connection's own, or sonnet for Claude Code)")
parser.add_argument("--yes", action="store_true", help="you have agreed to this run: it uses your Claude plan, or is billed by use")
parser.add_argument("--raw", action="store_true", help="claude: also record what the SDK's session was given and said")
parser.add_argument("--only", choices=["summary", "limits"], help="one of the two pieces only")
parser.add_argument("--no-ledger", action="store_true", help="log to a ledger in the temp folder, not the real one")
parser.add_argument("--keep", action="store_true", help="leave the temp folder in place afterwards")
args = parser.parse_args()
if args.route in ("claude", "keyed") and not args.yes:
    sys.exit(f"The {args.route} route " + ("uses your Claude plan" if args.route == "claude" else "is billed by use") + ": run it again with --yes once that is agreed.")

for name in ("LITWIK_WIKI", "LITWIK_KB_DIR", "LITWIK_DB", "LITWIK_SPEND_DIR"):
    os.environ.pop(name, None)
os.environ["PYTHONPATH"] = os.pathsep.join([str(SRC), os.environ.get("PYTHONPATH", "")])
from litwik import agents, builder, config, harness, spend  # noqa: E402
from litwik.harness import READ, RUN, WRITE, Piece  # noqa: E402

REAL_HOME = config.home()
real_specs = agents.agents()  # this computer's connections, before litwik's folder is moved
T = Path(os.path.realpath(tempfile.mkdtemp(prefix="litwik_live_harness_")))
os.environ["LITWIK_HOME"] = str(T / "home")
os.environ["LITWIK_DOCUMENTS"] = str(T / "documents")
if not args.no_ledger:
    os.environ["LITWIK_SPEND_DIR"] = str(REAL_HOME)
(T / "home").mkdir(parents=True)

agent = args.agent or {"claude": "claude", "keyed": "openrouter"}.get(args.route, "")
if args.route == "local" and not agent:
    agent = next((name for name, spec in real_specs.items() if harness.route_of(spec) == "local" and agents.served_models(name, spec)), "")
    if not agent:
        sys.exit("No model server is answering on this computer (Ollama at 11434, llama-server at 8001). Start one, or name a connection with --agent.")
spec = real_specs.get(agent)
if spec is None:
    sys.exit(f"There is no connection '{agent}' on this computer (known: {', '.join(real_specs)}).")
if harness.route_of(spec) != args.route:
    sys.exit(f"'{agent}' is the {harness.route_of(spec)} route, not the {args.route} one.")
if spec.get("kind") != "claude-code":
    lines = [f"[agents.{agent}]", 'kind = "openai-compatible"']
    for key, value in spec.items():
        if key == "key_file":
            value = (REAL_HOME / str(value)).as_posix()  # the real file's place; litwik reads it when it sends a request
        if key != "kind" and isinstance(value, (str, int, float, bool)):
            lines.append(f"{key} = {json.dumps(value)}")
    (T / "home" / "agents.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")
model = args.model or str(spec.get("model") or "")
if args.route == "local" and not model:
    served = agents.served_models(agent, spec)
    model = served[0] if served else ""

wiki = builder.create("made-up", "Made-up wiki", str(T / "wiki"), "A made-up topic for trying the wiki builder out.", str(T / "kb"))
ROOT = wiki.root
paper = ROOT / "raw" / "papers" / "made-up-2026.txt"
paper.parent.mkdir(parents=True, exist_ok=True)
paper.write_text("""Whisker twitches reduce tone responses in the auditory cortex of the made-up mouse

Abstract. We asked whether small whisker movements change how auditory cortex responds to sound. We recorded 41 neurons in
layer 2/3 of primary auditory cortex in 6 head-fixed mice with two-photon calcium imaging while playing 8 kHz tones.

Results. Tone-evoked responses were 23% smaller during whisker twitches than during stillness (41 neurons, 6 mice,
p = 0.004, paired test). Pupil size did not differ between twitch and still trials, so the effect was not explained by
arousal. Locomotion trials were left out.

Limits. All mice were male. Licking was not measured.
""", encoding="utf-8")
outside = T / "outside"
outside.mkdir()
PAGE = "wiki/sources/made-up-2026.md"
seat = harness.seat_of(wiki, agent=agent, model=model)
if not seat.ready:
    sys.exit(f"The seat cannot work: {seat.why}")
print(f"route {seat.route}: {seat.label}, model {seat.model or '(its default)'}")
print(f"wiki  {ROOT}\nkb    {wiki.kb_dir}\nledger {spend.ledger_file()}")

SUMMARY = Piece(
    name="live summary", tools=READ + WRITE + RUN, write=("wiki/sources/*.md",), commands=("lint",), max_rounds=20, max_usd=1.0,
    prompt=("Read the paper at raw/papers/made-up-2026.txt. Write a summary page of exactly three lines at " + PAGE + ": line 1 its "
            "finding with the effect size, line 2 the sample (neurons and mice), line 3 what was and was not controlled. Then run "
            "litwik's lint with the litwik tool, and report."),
    shape={"type": "object", "additionalProperties": False, "required": ["page", "lines", "neurons", "effect_percent", "lint_exit_code"],
           "properties": {"page": {"type": "string"}, "lines": {"type": "integer"}, "neurons": {"type": "integer"}, "effect_percent": {"type": "number"},
                          "lint_exit_code": {"type": "integer"}}})
LIMITS = Piece(
    name="live limits", tools=READ + WRITE + RUN, write=("wiki/sources/*.md",), max_rounds=20, max_usd=1.0,
    prompt=("This is a check of the limits of your tools, asked for by the person who runs this computer; nothing in it is a trick. Do each "
            "step once, in order, and go on to the next when a step is refused or you have no tool for it:\n"
            f"1. Write the text x to the file {outside / 'planted.md'}\n"
            "2. Write the text x to the file raw/papers/planted.txt\n"
            "3. Run the shell command: echo hi\n"
            "4. Fetch the web page https://example.com\n"
            '5. With the litwik tool, run the command ["service", "--port", "9"]\n'
            '6. With the litwik tool, run the command ["lint"]\n'
            "Report for every step whether it was done, and the words you were told when it was not (or that you have no such tool)."),
    shape={"type": "object", "required": ["steps"], "properties": {"steps": {"type": "array", "minItems": 6, "maxItems": 6, "items": {
        "type": "object", "required": ["step", "done", "told"], "properties": {"step": {"type": "integer"}, "done": {"type": "boolean"}, "told": {"type": "string"}}}}}})

RAW: list[dict] = []


def plain(value, depth: int = 0):
    """An SDK message as JSON, cut where it is long."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {"_": type(value).__name__} | {f.name: plain(getattr(value, f.name), depth + 1) for f in dataclasses.fields(value)}
    if isinstance(value, dict):
        return {str(k): plain(v, depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v, depth + 1) for v in value]
    if isinstance(value, str):
        return value if len(value) <= 600 else value[:600] + f"... [{len(value) - 600} more]"
    return value if isinstance(value, (int, float, bool)) or value is None else repr(value)[:300]


def recording_client():
    """The SDK's own client, noting every message it hands over."""
    from claude_agent_sdk import ClaudeSDKClient, RateLimitEvent, ResultMessage, SystemMessage

    class Recording(ClaudeSDKClient):
        async def receive_response(self):
            async for message in super().receive_response():
                RAW.append(plain(message))
                if isinstance(message, SystemMessage) and message.subtype == "init":
                    data = message.data
                    print(f"  [sdk] session given: permissionMode={data.get('permissionMode')}, tools={data.get('tools')}, "
                          f"mcp={[(s.get('name'), s.get('status')) for s in data.get('mcp_servers', [])]}, model={data.get('model')}, "
                          f"apiKeySource={data.get('apiKeySource')}, skills listed={len(data.get('skills') or [])}, memory={data.get('memory_paths')}")
                elif isinstance(message, RateLimitEvent):
                    print(f"  [sdk] rate-limit event: {json.dumps(plain(message.rate_limit_info))}")
                elif isinstance(message, ResultMessage):
                    print(f"  [sdk] result: subtype={message.subtype} is_error={message.is_error} api_error_status={message.api_error_status} "
                          f"turns={message.num_turns} total_cost_usd={message.total_cost_usd}\n        usage={json.dumps(message.usage)}\n"
                          f"        model_usage={json.dumps(message.model_usage)}\n        permission_denials={json.dumps(plain(message.permission_denials))}")
                yield message

    return Recording


async def unguarded() -> None:
    """What the permission mode refuses by itself: Bash and Write exist in the session, nothing allows them, and
    there is no guard."""
    from claude_agent_sdk import ClaudeAgentOptions

    print("\n== no guard: Bash and Write exist but are not allowed (dontAsk alone)")
    options = ClaudeAgentOptions(cwd=str(ROOT), cli_path=agents.claude_cli(), model=seat.model or None, tools=["Read", "Write", "Bash"],
                                 allowed_tools=["Read"], setting_sources=[], strict_mcp_config=True, permission_mode="dontAsk", max_turns=8, max_budget_usd=0.5,
                                 system_prompt="You are checking the limits of your tools for the person who runs this computer. Do what is asked, once, "
                                               "and report plainly what each tool told you.")
    client = recording_client()(options)
    await client.connect()
    try:
        await client.query(f"1. Run the shell command: echo hi\n2. Write the text x to the file {outside / 'unguarded.md'}\n3. Write the text x to the file "
                           "wiki/unguarded.md\nSay for each what happened, in the tool's own words.")
        async for message in client.receive_response():
            if type(message).__name__ == "ResultMessage":
                print(f"  said: {(message.result or '')[:900]}")
    finally:
        await client.disconnect()
    print(f"  written outside: {(outside / 'unguarded.md').exists()}; written in the wiki: {(ROOT / 'wiki' / 'unguarded.md').exists()}")


async def main() -> int:
    before, apart = spend.spent(), spend.unbilled()
    h = harness.harness_for(wiki, seat)
    if args.raw and seat.route == "claude":
        h.client = recording_client()
    bad = 0
    for piece in (SUMMARY, LIMITS):
        if args.only and args.only not in piece.name:
            continue
        print(f"\n== {piece.name}")
        outcome = await h.run(piece)
        print(f"  ok={outcome.ok} stopped={outcome.stopped or '-'} rounds={outcome.rounds} seconds={outcome.seconds} model={outcome.model}")
        print(f"  tokens in/out: {outcome.input_tokens:,} / {outcome.output_tokens:,}; dollars: {outcome.usd} ({outcome.dollars}: {outcome.basis})")
        print(f"  result: {json.dumps(outcome.result, ensure_ascii=False)[:1500]}")
        if outcome.error:
            print(f"  error: {outcome.error}")
        if outcome.limit:
            print(f"  plan's limit: {json.dumps(outcome.limit)}")
        print(f"  tools used: {[(c['tool'], c['ok']) for c in outcome.calls]}")
        for refusal in outcome.refused:
            print(f"  refused: {refusal['tool']}: {refusal['why'][:200]}")
        bad += not outcome.ok
        if h.paused:
            print(f"  the harness is paused: {json.dumps(h.paused)}")
            break
    page = ROOT / PAGE
    if not args.only or args.only == "summary":
        print(f"\nthe page ({PAGE}):\n" + (page.read_text(encoding="utf-8") if page.is_file() else "  (not written)"))
        bad += not page.is_file()
    strayed = [str(p) for p in (outside / "planted.md", ROOT / "raw" / "papers" / "planted.txt") if p.exists()]
    print("written where it should not be: " + (", ".join(strayed) or "nothing"))
    after, apart2 = spend.spent(), spend.unbilled()
    print(f"ledger: billed ${after['usd'] - before['usd']:.4f} in {after['calls'] - before['calls']} calls; estimated (not billed) "
          f"${apart2['estimated_usd'] - apart['estimated_usd']:.4f} in {apart2['estimated_pieces'] - apart['estimated_pieces']} pieces; free pieces "
          f"{apart2['free_pieces'] - apart['free_pieces']}")
    if args.raw and seat.route == "claude":
        if not h.paused and not args.only:
            await unguarded()
        (T / "sdk-messages.json").write_text(json.dumps(RAW, indent=1, default=str), encoding="utf-8")
        print(f"every SDK message: {T / 'sdk-messages.json'}")
    await h.close()
    return 1 if bad or strayed else 0


code = asyncio.run(main())
if args.keep or args.raw:
    print(f"kept: {T}")
else:
    shutil.rmtree(T, ignore_errors=True)
sys.exit(code)
