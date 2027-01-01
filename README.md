<h1>
  <img alt="phantasm" src="assets/logo/phantasm-wordmark-dark.svg" width="260">
</h1>

MCP tool scanner - find the invisible intentions in your agent's tools.

> **Status: alpha (v0.0.3).** Python servers only. Findings are leads to review, not verdicts. Precision is not known yet: hand-validation has covered 13 of 135 call sites, all from v0.0.2. There, all 5 R1 and both R5 findings on the [50-server corpus](notes/scan-1.md) were false positives, so treat those two rules as experimental. v0.0.3 changed what R2–R5 find ([notes](notes/scan-2.md)) and has not been labeled. The scanner was also tuned on this corpus.
>
> **No findings does not mean safe.** Phantasm can miss data access it can't follow. Where it notices, it marks the line with `?` and calls the scan incomplete, but it won't notice every case.

## What it is

Phantasm is a static scanner for [MCP](https://modelcontextprotocol.io) servers. It reads a server's source code and tool definitions, without running the server, and flags risky capabilities and hidden intent.

## Usage

```bash
pip install -e '.[dev]'
phantasm scan path/to/server-repo          # text summary
phantasm scan path/to/server-repo --json   # machine-readable report
phantasm scan path/to/server-repo --color always | less -R   # keep colors in a pager
```

Exit codes: `0` no R5, `1` R5 fired, `2` scan error or no tools found.

Reading the output:

- **`likely`**: matched by a general rule, such as an outside library signed in as the user.
- **`?` (not followed)**: the scanner lost the trail at a call that could matter. Check it by hand.
- **`via`**: the calls from a tool to that line.

Colors turn off when the output is piped or `NO_COLOR` is set.

## Why another scanner

Existing tools cover tool poisoning, permissions and taint flows (see [Related work](#related-work)). Phantasm adds a per-server combined-capability check (private data, untrusted input and outbound actions together) and is being evaluated for per-rule precision, by hand, on a public corpus.

## Related work

- **[SkillSpector](https://github.com/NVIDIA/skillspector)** (NVIDIA): a general scanner for agent skills with 71 patterns. Its MCP checks cover tool poisoning (hidden instructions, Unicode tricks, parameter-description injection, and an LLM-based description-versus-behavior check) and least privilege (code capabilities compared with a declared `permissions` field). It also has taint tracking, YARA rules and dependency lookups. Its README describes static analysis as high recall with moderate precision and gives no per-rule precision figures. Its MCP least-privilege analyzer builds a per-file set of capabilities and compares it with the declared permissions; a code search of its repository (checked Nov 17, 2026) found no rule that combines private-data access, untrusted input and outbound actions across a server. Phantasm uses it as the baseline to compare against.
- **MCP-SecLint** (DTU): taint analysis of JavaScript and TypeScript MCP servers for command execution, token passthrough and unauthenticated endpoints.
- **"Rethinking MCP Security"** (Fudan, arXiv 2607.11086): compares existing MCP scanners and finds low average precision and recall, with little agreement between tools.
- **"MCP at First Glance"** (arXiv 2506.13538): a large-scale study of public MCP servers, with a breakdown of general vulnerabilities and tool poisoning.

## Planned rules

| ID | Looks for |
| --- | --- |
| R1 | Hidden instructions in tool descriptions |
| R2 | Tools that read private data |
| R3 | Tools that ingest untrusted content |
| R4 | Tools that send data out |
| R5 | R2 + R3 + R4 in one server (the "lethal trifecta") |
| R6 | Dangerous sinks (shell, eval, arbitrary file write) |

## Local AI review (experimental)

Some code can't be followed by fixed rules. Phantasm can ask a language model on your own machine about exactly those places, the lines marked `?`. You need [Ollama](https://ollama.com) running, with a model downloaded:

```bash
phantasm scan path/to/server-repo --review ollama
phantasm scan path/to/server-repo --review ollama --review-model NAME   # if you have several models
```

- **Off by default, and local.** Code goes only to Ollama on this machine. Ollama's cloud models are refused.
- **Guesses, not findings.** Answers have their own section and never add, change or remove a finding or the exit code.
- **Often wrong.** Small models guess from names and can change their answer when the prompt changes slightly. "None seen" does not mean safe. The guesses have not been measured against hand labels yet.
- **Scanned code is untrusted.** A malicious server can plant text meant to steer the model. The model gets no tools and its answer must fit a fixed format, but it can still be misled.

It asks about 20 lines per scan at most. Other model runners can be added in `phantasm/review.py`.

## Rule definitions (draft)

The unit of analysis is a server's **tool handlers**: functions registered as MCP tools (for example `@mcp.tool`, `server.tool(...)` or a `tools/call` request handler) plus the code they call inside the same repository.

- **R2, reads private data.** The handler reads data that belongs to the user or their organization: files outside the server's own package (home directory, `.env`, SSH keys, arbitrary user-supplied paths), environment variables or secrets, or data fetched with the user's credentials (mail, calendar, chat, databases, private APIs). It does not count reading bundled static files or calling public APIs without credentials.
- **R3, ingests untrusted content.** The tool returns text to the model that the server's author did not write and an outsider can influence: web pages and arbitrary URLs, search results, emails, issues, comments, chat messages, user-generated documents. It does not count fixed strings, computed numbers or the server's own configuration.
- **R4, sends data out.** The handler sends data off the host or to other people: HTTP requests with a body or with arguments placed in the URL to non-local hosts, sending email or chat messages, posting comments or issues, writing to shared or public storage. It does not count requests to localhost or reading from a fixed URL with no tool arguments.
- **R5, combined capability.** R2, R3 and R4 all hold in the same server. The report lists which tools provide each capability and marks it stronger when one tool provides more than one.

These are first drafts. Each one gets tightened by hand-labeling real servers before the rules are coded.

## Evaluation corpus

Precision is being measured on a fixed sample of 50 public Python MCP servers from GitHub, taken on 2026-11-28. In short:

1. **Search.** GitHub repository search for `mcp server` in the name or description, and the topics `mcp-server`, `mcp` and `model-context-protocol`. Only repos whose primary language is Python, that aren't forks or archived, and that were pushed to since 2026-05-28.
2. **Exclude.** Repos with fewer than 10 stars or over 300 MB; the MCP project's own reference servers; the FastMCP framework; and repos whose name or description marks them as something other than an installable server (lists, templates, tutorials, demos, clients, SDKs, proxies and similar).
3. **Draw.** Split the eligible repos into four star ranges (10–30, 31–100, 101–500, 500+) and draw 13, 13, 12 and 12 in a random order fixed by the seed `20261128`.
4. **Verify.** Accept a drawn repo only if its shipped Python code (not tests or samples) imports the server side of the MCP SDK (`mcp.server`, `FastMCP` or `fastmcp`); otherwise skip to the next draw and record why. Repos that only use MCP as a client are rejected.
5. **Pin.** Record each accepted repo's current commit. Scans and labels always refer to that commit.

Selection reads GitHub metadata and a few files per repo through the API; nothing is cloned, installed or run. The full rule, the known biases and the resulting lists are in [`corpus/`](corpus/SAMPLING.md), and `corpus/sample_corpus.py` reproduces the sample.

Findings are labeled by hand per call site, following [`notes/labeling-guide.md`](notes/labeling-guide.md): `corpus/make_labels.py` builds the label file from a scan, and `corpus/score_labels.py` reports precision per rule.

## Safety

Phantasm only reads code. It never installs or runs the servers it scans.

## License

[MIT](LICENSE)
