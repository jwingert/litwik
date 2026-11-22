"""Change single values in a TOML file and leave its comments and layout alone. Standard library only.

The standard library reads TOML (tomllib) and does not write it, and a settings file such as wiki.toml carries
comments worth keeping. `set_value` edits the one line that holds a key, adds the line (and its table) when it is
missing, and removes it for None. Every result is parsed again and checked before it is returned.

It handles what litwik's own files use: `key = value` on one line, in the top of the file or in a `[table]` or
`[dotted.table]`. A value that runs over several lines is refused, not half-replaced.
"""

from __future__ import annotations

import json
import re
import tomllib

HEADER = re.compile(r"^\s*\[\s*([^\[\]]+?)\s*\]\s*(?:#.*)?$")
BARE = re.compile(r"^[A-Za-z0-9_-]+$")


class TomlEditError(ValueError):
    pass


def fmt(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(fmt(v) for v in value) + "]"
    return json.dumps(str(value), ensure_ascii=False)  # a TOML basic string takes the same escapes as JSON


def _key(key: str) -> str:
    return key if BARE.match(key) else json.dumps(key, ensure_ascii=False)


def _split_comment(rest: str) -> tuple[str, str]:
    """The value part of a line and its trailing comment (with the spaces before it)."""
    quote, i = "", 0
    while i < len(rest):
        c = rest[i]
        if quote:
            if c == "\\" and quote == '"':
                i += 1
            elif c == quote:
                quote = ""
        elif c in "\"'":
            quote = c
        elif c == "#":
            value = rest[:i].rstrip()
            return value, rest[len(value):]
        i += 1
    return rest.rstrip(), ""


def _span(lines: list[str], table: str) -> tuple[int, int] | None:
    """The lines that belong to a table: (first, one past the last). "" is the top of the file."""
    if table == "":
        end = next((i for i, line in enumerate(lines) if line.lstrip().startswith("[")), len(lines))
        return 0, end
    for i, line in enumerate(lines):
        m = HEADER.match(line)
        if m and ".".join(p.strip().strip("\"'") for p in m.group(1).split(".")) == table:
            end = next((j for j in range(i + 1, len(lines)) if lines[j].lstrip().startswith("[")), len(lines))
            return i + 1, end
    return None


def set_value(text: str, table: str, key: str, value) -> str:
    """`text` with `key` in `table` set to `value` (None removes the key). `table` is "" for the top of the file,
    or a name such as "models" or "seats.decision"."""
    lines = text.splitlines()
    span = _span(lines, table)
    if span is None:
        if value is None:
            return text
        lines += ([""] if lines and lines[-1].strip() else []) + [f"[{table}]", f"{_key(key)} = {fmt(value)}"]
    else:
        start, end = span
        line_of = re.compile(rf"^(\s*)(?:{re.escape(key)}|\"{re.escape(key)}\"|'{re.escape(key)}')\s*=\s*(.*)$")
        for i in range(start, end):
            m = line_of.match(lines[i])
            if not m:
                continue
            old, comment = _split_comment(m.group(2))
            if old.startswith(('"""', "'''")) and (len(old) < 6 or not old.endswith(old[:3])) or old.count("[") != old.count("]") \
                    or old.count("{") != old.count("}"):
                raise TomlEditError(f"'{key}' has a value that runs over several lines; change it in the file itself")
            if value is None:
                del lines[i]
            else:
                lines[i] = f"{m.group(1)}{_key(key)} = {fmt(value)}{comment}"
            break
        else:
            if value is not None:
                at = end
                while at > start and not lines[at - 1].strip():
                    at -= 1
                lines.insert(at, f"{_key(key)} = {fmt(value)}")
                if table == "" and at < len(lines) - 1 and lines[at + 1].lstrip().startswith("["):
                    lines.insert(at + 1, "")
    new = "\n".join(lines) + "\n"
    try:
        data = tomllib.loads(new)
    except tomllib.TOMLDecodeError as exc:
        raise TomlEditError(f"the change would leave the file unreadable ({exc})")
    for part in (table.split(".") if table else []):
        data = data.get(part, {}) if isinstance(data, dict) else {}
    got = data.get(key) if isinstance(data, dict) else None
    want = list(value) if isinstance(value, tuple) else value
    if got != want:
        raise TomlEditError(f"'{key}' could not be set in [{table or 'top'}]: the file reads {got!r} after the change")
    return new


def set_values(text: str, changes: list[tuple[str, str, object]]) -> str:
    """Several (table, key, value) changes, one after another."""
    for table, key, value in changes:
        text = set_value(text, table, key, value)
    return text
