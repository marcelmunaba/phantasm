# phantasm

MCP tool scanner - find the invisible intentions in your agent's tools.

> **Status:** early planning. No scanner code yet.

## What it is

Phantasm is a static scanner for [MCP](https://modelcontextprotocol.io) servers. It reads a server's source code and tool definitions, without running the server, and flags risky capabilities and hidden intent.

## Why another scanner

Existing tools cover tool poisoning, permissions and taint flows (see [Related work](#related-work)). Phantasm adds a per-server combined-capability check (private data, untrusted input and outbound actions together) and measures per-rule precision by hand on a public corpus.

## Related work

- **[SkillSpector](https://github.com/NVIDIA/skillspector)** (NVIDIA): a general scanner for agent skills with 71 patterns. Its MCP checks cover tool poisoning (hidden instructions, Unicode tricks, parameter-description injection, and an LLM-based description-versus-behavior check) and least privilege (code capabilities compared with a declared `permissions` field). It also has taint tracking, YARA rules and dependency lookups. Its README describes static analysis as high recall with moderate precision and gives no per-rule precision figures. Phantasm uses it as the baseline to compare against.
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

## Plan

1. Build the extractor and rules for Python and TypeScript servers.
2. Run them on 30-50 public MCP server repos (pinned commits, cloned only, never executed).
3. Hand-label the findings and report precision per rule with 95% confidence intervals.
4. Compare against SkillSpector on the same corpus.

## Next steps

**Week of Nov 9 (about 4-5 h): read and scope**
- [ ] Check SkillSpector's docs and source for any combined-capability rule
- [ ] Install SkillSpector and run it on 2-3 small public MCP servers (clone only, never run the servers)
- [ ] Read MCP-SecLint and "MCP at First Glance"
- [ ] Write precise definitions for R2, R3 and R4 (what counts as private data, untrusted input and an outbound action)
- [ ] Decide the project name (check GitHub, PyPI and npm)

**After that**
- [ ] Nov 17 - Dec 7: build the extractor and rules R1-R6 with a small set of hand-made test servers
- [ ] Dec 8 - 21: build the corpus (30-50 repos), run the scanner and SkillSpector, hand-label the findings
- [ ] Dec 22 - Jan 11: write up precision per rule and the comparison with SkillSpector

## Safety

Phantasm only reads code. It never installs or runs the servers it scans.
