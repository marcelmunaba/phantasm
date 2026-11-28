# phantasm

MCP tool scanner - find the invisible intentions in your agent's tools.

> **Status:** in development. Python servers only. Tool extraction, R2–R4 tagging and the R1 and R5 rules work on hand-made test servers; not yet tried on real servers.

## What it is

Phantasm is a static scanner for [MCP](https://modelcontextprotocol.io) servers. It reads a server's source code and tool definitions, without running the server, and flags risky capabilities and hidden intent.

## Usage

```bash
pip install -e '.[dev]'
phantasm scan path/to/server-repo          # text summary
phantasm scan path/to/server-repo --json   # machine-readable report
```

Exit codes: `0` no R5, `1` R5 fired, `2` scan error or no tools found.

## Why another scanner

Existing tools cover tool poisoning, permissions and taint flows (see [Related work](#related-work)). Phantasm adds a per-server combined-capability check (private data, untrusted input and outbound actions together) and measures per-rule precision by hand on a public corpus.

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

## Rule definitions (draft)

The unit of analysis is a server's **tool handlers**: functions registered as MCP tools (for example `@mcp.tool`, `server.tool(...)` or a `tools/call` request handler) plus the code they call inside the same repository.

- **R2, reads private data.** The handler reads data that belongs to the user or their organization: files outside the server's own package (home directory, `.env`, SSH keys, arbitrary user-supplied paths), environment variables or secrets, or data fetched with the user's credentials (mail, calendar, chat, databases, private APIs). It does not count reading bundled static files or calling public APIs without credentials.
- **R3, ingests untrusted content.** The tool returns text to the model that the server's author did not write and an outsider can influence: web pages and arbitrary URLs, search results, emails, issues, comments, chat messages, user-generated documents. It does not count fixed strings, computed numbers or the server's own configuration.
- **R4, sends data out.** The handler sends data off the host or to other people: HTTP requests with a body or with arguments placed in the URL to non-local hosts, sending email or chat messages, posting comments or issues, writing to shared or public storage. It does not count requests to localhost or reading from a fixed URL with no tool arguments.
- **R5, combined capability.** R2, R3 and R4 all hold in the same server. The report lists which tools provide each capability and marks it stronger when one tool provides more than one.

These are first drafts. Each one gets tightened by hand-labeling real servers before the rules are coded.

## Safety

Phantasm only reads code. It never installs or runs the servers it scans.
