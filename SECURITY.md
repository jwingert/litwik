# Security

litwik runs on your own computer: a service on `127.0.0.1` that the app in the browser and local agents talk to. It
reads papers and web pages that other people wrote, runs model agents over them, and keeps API keys in files under
`~/.litwik`. What it does to keep those apart is described in [The local service](docs/service.md) and
[The wiki builder](docs/wiki-builder.md).

## Reporting a problem

Please report a security problem privately, not in a public issue: on the repository's **Security** tab, choose
**Report a vulnerability**. Say what you did, what happened and which commit you ran.

litwik is early and has one maintainer. There is no release line to backport to: fixes go to `main`.

## What to keep in mind when using it

- Open a wiki someone else made only if you trust them: its `wiki.toml` and pages are read by the tools and by agents.
- A chat with **Full tools** ticked can run commands after asking you. What a command you allow does is yours to judge.
- The service answers your own account only: every request must show its token, a random secret in
  `~/.litwik/service_token` that only you can read (on Linux and macOS litwik makes the file 0600 and `~/.litwik` 0700).
  The browser gets it once, from `litwik open`, and keeps it as a cookie; `litwik server` and the app's chat read it
  from the file. Other people logged in to the same computer can reach the service's port but not use it. Anyone who
  can read your files (an administrator) can, as they can read your keys. To change the token, delete the file and run
  `litwik open` again. A token file that is a link, belongs to another account or can be read by others is replaced,
  and litwik stops if `~/.litwik` belongs to another account.
- Another account can listen on the service's port while your service is down. `litwik server` and `litwik open`
  therefore send the token only to a program that first shows it holds the token (an HMAC of a random challenge and
  the port), over that same connection; a program that cannot is told nothing, and `litwik open` says so.
- On Linux and macOS other accounts can see programs' command lines while they run, so there `litwik open` prints the
  address with the token for you to paste instead of handing it to your browser, and `litwik service --open` opens
  nothing. Better still, reach the service from your own computer through an SSH tunnel.
- Ports do not keep cookies apart: a browser sends the litwik cookie to every page at `http://127.0.0.1:<any port>`,
  and anyone on the computer can serve such a page, on a port your own programs use while they are stopped
  (Vite's 5173 included). In the browser that holds the cookie, open no `127.0.0.1` address but litwik's while you are
  logged in to a shared computer; best, use that computer's litwik only through an SSH tunnel from your own computer,
  where nobody else serves pages, and run `npm run dev` there too.
- Keys are stored as plain files readable by your user account.
