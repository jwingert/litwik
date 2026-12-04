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
   subnets.
4. After each release, restart `litwik serve` (stop the process, then step 3 again). A running server keeps serving
   the release it started with.
5. To take a member out: `litwik members remove <name>`. Their token is refused from its next request.
   `litwik members list` shows the members.

## Member (Linux or macOS)

Each step runs from a fresh shell.

1. Install litwik ([Install](install.md)).
2. Connect to the server, then paste the token the owner gave you when it asks for it:

   ```
   litwik connect http://hyena:8766 --as lab-ac
   ```

   The token goes to `~/.litwik/keys/remote-lab-ac.txt`, readable by your account only.
3. Start the service and open the app: `litwik service --open` (when the service already runs, `litwik open`). The
   wiki is in the wiki drop-down, under "Lab server".
4. Optional: for Claude Code, Codex or Cursor, add the `.mcp.json` entry that `litwik connect` printed, and run the
   `export` line it printed (`export LITWIK_LAB_AC_TOKEN="$(cat ~/.litwik/keys/remote-lab-ac.txt)"`) in the shell
   that starts the client. The entry names the variable, never the token.

To remove it: `litwik disconnect lab-ac` (this also deletes the token file).

## What to know

- The server uses HTTP on the LAN. Tokens go over the network unencrypted (D11).
- A chat on a server wiki sends passages to the member's own model provider (Claude, or the OpenAI-compatible
  endpoint the member set) (A3).
- Server wikis are read-only: reads, search and MCP. Nothing can be written to the server from a member's litwik.
- The in-app chat on a server wiki needs one local wiki on the member's computer (N5). Without one, use the
  `.mcp.json` entry (step 4).
