"""litwik: tools that build and serve an LLM-maintained literature wiki and its knowledge base.

One wiki per folder, described by its wiki.toml (config.py). Run the tools with `litwik <tool>` (cli.py).
"""

import os

__version__ = "0.1.0"

# litwik starts its own tools as `python -m litwik ...` with a wiki's folder as the working folder. Python would put that
# folder first on the import path, and Windows would look in it first for a tool such as pdftotext, so a file left in a
# shared or synced wiki (json.py, pdftotext.bat) would run in their place. These keep the working folder out of both, for
# every process litwik starts. Either can be set otherwise in the environment.
os.environ.setdefault("PYTHONSAFEPATH", "1")
if os.name == "nt":
    os.environ.setdefault("NoDefaultCurrentDirectoryInExePath", "1")
