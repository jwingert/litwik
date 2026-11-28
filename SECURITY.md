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
- The service has no password of its own: it answers requests from your own computer. Do not run it on a machine you
  share with people you do not trust.
- Keys are stored as plain files readable by your user account.
