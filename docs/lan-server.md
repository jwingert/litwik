# The lab server

Part of litwik's documentation; the short introduction is the [README](../README.md).

One computer of the lab (hyena) builds a wiki and serves a read-only copy of it to the lab network. Each lab member
gets in with a token of their own, and their own litwik lists the server wiki beside their local wikis. The commands
are in [The local service](service.md).

## Owner (hyena)

Each step runs from a fresh shell.

1. Publish a release. The builder must be idle: no run going (a release taken while it writes is refused).

   ```
   litwik --wiki ac-state-behavior release --to /mnt/data/wingertj/litwik/releases/ac
   ```

2. Add each member. The token is printed once; give it to the member privately (not in a shared channel or email
   list). The server keeps only its sha256, in `~/.litwik/members.toml`.

   ```
   litwik members add <name>
   ```

3. Start the server, detached, with one `--allow` for each lab subnet:

   ```
   setsid nohup litwik serve --release /mnt/data/wingertj/litwik/releases/ac --allow 10.230.10.192/27 \
       > ~/litwik-serve.log 2>&1 &
   ```

   Add `--allow <CIDR>` for each other lab subnet. It listens on port 8766; that port must be open to the lab
   subnets. It loads the search models at the first search and lets them go after three minutes without one
   (`--idle MINUTES`; 0 keeps them loaded).
4. After each release, restart `litwik serve` (stop the process, then step 3 again). A running server keeps serving
   the release it started with.
5. To take a member out: `litwik members remove <name>`. Their token is refused from its next request.
   `litwik members list` shows the members.
   Adding or removing a member needs no restart: `litwik serve` reads the members file on each request.
6. `litwik usage` prints today's use (`--day YYYY-MM-DD` for another day);
   `litwik --wiki ac-state-behavior usage --queue 5` queues up to five of the most-requested works that are candidates
   of that wiki and not yet in it; add `--from ac` to count only the requests to the served wiki `ac`. The Wiki page's
   "Requested papers first" setting (and "Requests from server wiki" to pick one) does the same before each weekly
   batch.

## Member (Linux or macOS)

1. Install litwik ([Install](install.md)).
2. Start the service and open the app: `litwik service --open` (when the service already runs, `litwik open`), or
   litwik in the menu.
3. Open **Lab servers** (in the rail of any wiki; with no wiki yet, "Connect a lab server wiki" on the first-run
   page). Give the URL (`http://hyena:8766`), a name for it (`lab-ac`) and the token the owner gave you, then
   **Connect**. Give the server wiki only when the server has more than one (the refusal names them). The token goes to
   `~/.litwik/keys/remote-lab-ac.txt`, readable by your account only; the app does not show it again.
4. The wiki is in the wiki drop-down, under "Lab server", and **Open** in Lab servers opens it.
5. Optional: for Claude Code, Codex or Cursor, add the `.mcp.json` entry that Lab servers shows after the connect,
   and run the `export` line it shows (`export LITWIK_LAB_AC_TOKEN="$(cat ~/.litwik/keys/remote-lab-ac.txt)"`) in
   the shell that starts the client. The entry names the variable, never the token.

To remove it: **Disconnect** in Lab servers (this also deletes the token file).

### In a terminal

`litwik connect` stays the terminal way. Each step runs from a fresh shell.

1. Connect to the server, then paste the token the owner gave you when it asks for it:

   ```
   litwik connect http://hyena:8766 --as lab-ac
   ```

   It prints the `.mcp.json` entry and the `export` line of step 5 above.
2. Start the service and open the app: `litwik service --open` (when the service already runs, `litwik open`).

To remove it: `litwik disconnect lab-ac` (this also deletes the token file).

## What to know

- The server uses HTTP on the LAN. Tokens go over the network unencrypted (D11).
- A chat on a server wiki sends passages to the member's own model provider (Claude, or the OpenAI-compatible
  endpoint the member set) (A3).
- Server wikis stay read-only: reads, search and MCP. Nothing can be written to the server from a member's litwik.
  A member writes their own documents on a lab wiki (the Write tab), in their own documents folder, citing and
  checking through the server, and a writer chat may edit the open document.
- The in-app chat works on a server wiki with no local wiki on the member's computer. The `.mcp.json` entry (step 5)
  is for Claude Code, Codex or Cursor.
- The server logs who called which tool, when, with what query, and which works it returned (~/.litwik/usage.sqlite
  on the server). The Lab servers usage panel shows counts only, never query text.
