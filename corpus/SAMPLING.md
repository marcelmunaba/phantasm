# How the 50 servers were chosen

Phantasm is evaluated on 50 public Python MCP servers from GitHub, drawn at random on
**2026-11-28**. Choosing them used only GitHub metadata and a few files per repo; nothing was
cloned, installed or run.

[`sample_corpus.py`](sample_corpus.py) holds the exact rules. Run on the saved search results, it
gives the same 50 servers.

## Steps

### 1. Search

Find repos with "mcp server" in the name or description, or with the topic `mcp-server`, `mcp` or
`model-context-protocol`. Keep those that are mainly Python, not forks or archived, and updated
since 2026-05-28.

### 2. Filter

Drop repos that:

- have fewer than 10 stars or are larger than 300 MB;
- are the MCP project's own reference servers, or the FastMCP framework;
- have a name that suggests teaching or test material, such as "tutorial", "template" or "demo";
- have a name that suggests another kind of tool, such as "client", "sdk" or "proxy", unless it
  also says "server";
- describe themselves as a list, collection, SDK or framework.

### 3. Draw

Split the rest by stars, so that small and popular servers are both included. Shuffle each group
with the fixed seed `20261128` and take repos in that order.

| Stars | Servers drawn |
| --- | --- |
| 10-30 | 13 |
| 31-100 | 13 |
| 101-500 | 12 |
| over 500 | 12 |

### 4. Check

Accept a repo only if the code it ships imports the **server** side of the MCP SDK (`mcp.server`
or FastMCP). Otherwise, skip it and take the next one.

- Tests, examples, docs and scripts don't count as shipped code.
- Using MCP only as a client, or only listing `mcp` as a dependency, is not enough.
- At most 30 files are read per repo, the likeliest first.

Two special cases:

- **Several servers in one repo:** with three or more server packages, one is drawn at random and
  only that folder is scanned. Mixing unrelated servers could trigger R5 falsely.
- **Removed by hand:** `wanxingai/LightAgent` passed every check, but it is an agent framework
  whose MCP servers are only examples.

### 5. Pin

Record each repo's current commit. Scans and labels always use that commit.

## Use of the repositories

- **Read only.** The servers are never installed or run, and the services they use are never
  contacted.
- **No copies.** This repo lists names, links and commits, not code. Clones stay in `scratch/`,
  which git ignores. Notes may quote short excerpts as evidence; 3 of the 50 repos have no
  recognized open-source license, so nothing more than that is reproduced from them.
- **Maintainers first.** A likely real weakness is reported privately to the maintainer, who gets
  90 days by default to fix it before any details are published.
- **No naming.** Results are published as totals. A possible weakness is never tied to a server's
  name or row number, because `corpus.csv` links the two.
- **No personal data.** Nothing is collected about the people behind the repos.

## Known limits

- Servers that don't mention MCP in their name, description or topics are missed.
- So are Python servers inside repos that are mainly another language.
- The name filters are rough: they can drop a real server or let a non-server through.
- Stars favor older and better-promoted repos.
- Some repos are large apps that also include an MCP server.

## Files

| File | Contents |
| --- | --- |
| [`corpus.csv`](corpus.csv) | the 50 servers, with their commits |
| [`candidates.csv`](candidates.csv) | every repo found, and why it was dropped |
| [`rejected.csv`](rejected.csv) | repos drawn but not accepted, and why |
| [`sample_corpus.py`](sample_corpus.py) | the exact rules, as code |
