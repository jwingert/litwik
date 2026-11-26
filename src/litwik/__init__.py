"""litwik: tools that build and serve an LLM-maintained literature wiki and its knowledge base.

One wiki per folder, described by its wiki.toml (config.py). Run the tools with `litwik <tool>` (cli.py).
"""

import os

__version__ = "0.1.0"

# litwik starts its own tools as `python -m litwik ...` with a wiki's folder as the working folder. Python would put that
# folder first on the import path, and Windows would look in it first for a tool such as pdftotext, so a file left in a
# shared or synced wiki (json.py, pdftotext.bat) would run in their place. These keep the working folder out of both, for
# every process litwik starts. Either can be set otherwise in the environment. SET_HERE names the ones litwik set itself,
# so that a program that is not litwik's own (the app's chat: Claude Code and the commands it runs) can be given the
# environment as it was.
SET_HERE = tuple(name for name in ("PYTHONSAFEPATH", *(("NoDefaultCurrentDirectoryInExePath",) if os.name == "nt" else ()))
                 if name not in os.environ)
for _name in SET_HERE:
    os.environ[_name] = "1"
