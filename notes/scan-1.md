# Corpus scan 1: first pass on the 50 sampled servers (Nov 28, 2026)

First scan of the evaluation corpus (`corpus/corpus.csv`), at the pinned commits. Clone only
(`corpus/clone_corpus.py`); nothing was installed or run. Servers are referred to by their row
number in `corpus.csv` and their star stratum, not by name (see `corpus/SAMPLING.md`, "Use of the repositories").
Per-server reports stay in the git-ignored `scratch/results/`.

**Disclosure: the scanner was tuned on this corpus.** The first pass (v0.0.1) found tools in only
41 of 50 servers. The fixes below (v0.0.2) were made after looking at the misses. They target
patterns, each with a fixture and test, not single servers, but recall figures for v0.0.2 come
from the same servers that motivated the changes. Precision is still measured by hand-labeling
the findings of the frozen version.

## Numbers

| | v0.0.1 | v0.0.2 |
| --- | --- | --- |
| servers with tools found | 41 | 49 |
| tools found | 1,026 | 1,288 |
| servers with any R2/R3/R4 tag | 21 | 29 |
| servers with R1 / R2 / R3 / R4 | 2 / 13 / 8 / 8 | 2 / 17 / 15 / 13 |
| servers where R5 fires | 1 | 2 |
| crashes | 0 | 0 |

The rule columns count servers, not findings. v0.0.2 by stratum:

| Stars | Servers | Tools found in | Tools | R1 | R2 | R3 | R4 | R5 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 10-30 | 13 | 13 | 319 | 1 | 5 | 5 | 5 | 1 |
| 31-100 | 13 | 12 | 439 | 0 | 2 | 4 | 2 | 0 |
| 101-500 | 12 | 12 | 314 | 1 | 3 | 3 | 2 | 0 |
| 500+ | 12 | 12 | 216 | 0 | 7 | 3 | 4 | 1 |

A scan of all 50 takes about 45 seconds. Compared with v0.0.1 on every tool (name and file) and
every (rule, tool, evidence line), v0.0.2 keeps everything v0.0.1 reported but one evidence line:
a literal placeholder `Authorization` header, dropped on purpose by the hard-coded-credential
change below. Of the new findings, 59 are on newly found tools, 122 come from the deeper call
following, 2 are R5, and 19 come from the new signatures and call-through rules (each checked by
reading the line).

## Extraction misses and fixes

| Pattern in the wild | Servers | Fix |
| --- | --- | --- |
| Repo-defined decorator factories that call `mcp.tool(...)(fn)` inside, e.g. `@my_tool("Title")` or `@my_tool(mcp, ...)` | 4 | factories are found by their body; a decorator counts only if the factory is defined in the file or imported from a repo module, so an imported LangChain `@tool` does not |
| A decorator factory storing the function in a name-to-handler table | 1 | the table key gives the tool name |
| `mcp.tool(fn)`, without the extra call | 1 | registration call |
| `mcp.tool(...)(wrap(fn))`: an error guard around the function | 1 | unwrap to the function |
| `self.mcp.tool(name="x")(self.method)` in a class | 1 | the tool is that method, analyzed with its class |
| `app.tool()(fn)` with `fn` imported from another module | 1 | follow the import |
| Handler classes, one per tool, each with a run method and a `Tool(...)` spec, registered by passing an instance to a registry function | 1 | the tool is the run method; name, description and parameters from the class |
| A file starting with a UTF-8 byte-order mark failed to parse | 1 | read as `utf-8-sig` |
| Example code under a docs folder was scanned | 1 | skip the same not-shipped folders and file names as corpus verification, narrowed so a tool module named like `_tests.py` and package subfolders such as `pkg/benchmark/` are still scanned |

One server that also contains an MCP client was wrongly called a corpus mistake in the first-pass
summary. It builds a `FastMCP` server and registers its tools through a decorator factory; it
stays in the corpus.

**Deferred** (left as known misses, since each needs data-driven guessing):
- #23 (31-100 stars) builds its tool list from `(name, method, description, schema)` tuples returned by a
  method of each tool class, and registers them in a loop. 0 tools found.
- #35 (101-500 stars) registers most of its tools the same way, from a list in a loop. 1 tool found.

## Tagging misses and fixes

| Cause | Servers | Fix |
| --- | --- | --- |
| Helpers run through `asyncio.to_thread(fn, ...)` / `loop.run_in_executor(None, fn, ...)` were not followed | 1+ | call-through table in `signatures.py` |
| Helpers re-exported by a package `__init__.py` (`from .impl import helper`) were not resolved | 1+ | follow re-exports |
| `guard(obj.method)(...)`: a repo wrapper returning the function it is given | 1 | analyze the wrapped call |
| Call chains deeper than 2 (tool -> service -> client -> HTTP) | many | depth 3: on the corpus, depth 2/3/4/5 tagged 256/298/307/313 tools; 3 keeps most of the gain and R5 does not change beyond it |
| Redis client missing from the signatures | 1 | `redis.Redis` and friends: R2, like `sqlite3.connect` |
| Playwright page loads missing (imported by several untagged servers) | - | `Page.goto` on a model-chosen URL: R3 (resolves only when the page's type is known) |

Signature additions were picked by ranking third-party imports across the untagged servers. Most
of the remaining untagged servers are local tools (desktop apps, file formats, calculators) and
should stay untagged; "untagged" is not "missed".

**Precision change:** credentials written in the source (`auth=("user", "pass")` as a literal or a
module constant, or a literal header value) no longer give R2. One server sends a public
search-API key shipped with its code this way; it is the author's credential, not the user's.

## Open questions for labeling

- **One call site, many tools.** In one server, 40 tools reach the same token POST (depth 3,
  through a shared client helper), so its R4 count went from 1 to 40. In another, 76 tools share
  one `stream(method, path)` helper whose method is a variable. Should findings be counted and
  labeled per call site rather than per tool?
- **Token requests as R4.** Is a POST to the server's own auth endpoint "sending data out"?
- **R5** fires on 2 servers. In one, the R2 side now rests only on reading a file at a
  model-chosen path inside a build input. Is that private data?
- **R1 secrecy phrases** (telling the model not to tell or show the user something) fire on 2
  servers; at least one is about not revealing tokens and may be benign. They are the first R1
  labels.
- **R3 on a relative path with a fixed base URL**: the whole path comes from a tool argument, but
  the client's host is fixed. Probably not R3.
