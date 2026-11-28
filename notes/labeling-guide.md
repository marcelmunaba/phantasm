# Labeling guide (labels for scanner v0.0.2)

How to judge the scanner's findings on the evaluation corpus, so the labels mean the same thing
from the first row to the last. Precision per rule comes from these labels
(`corpus/score_labels.py`); the same labels later score other approaches, such as an LLM pass.

**Status: draft.** The answers marked *suggested* in the borderline cases below are proposals.
Confirm or change each one **before** labeling starts, and don't change them midway. If a new kind
of case comes up, decide it once, add it here, and recheck the rows labeled before.

## Setup

```bash
python corpus/scan_corpus.py     # reports in scratch/results/ (v0.0.2 = tag v0.0.2)
python corpus/make_labels.py     # scratch/labels/labels-v0.0.2.csv
python corpus/score_labels.py    # precision so far
```

The label file is git-ignored because it names servers next to findings. Rerunning
`make_labels.py` keeps every verdict and comment. Don't change the scanner while labeling: the
labels belong to v0.0.2.

## What a row is

| Rule | One row per | Columns to read |
| --- | --- | --- |
| R2, R3, R4 | line of code the scanner gives as evidence, in one server | `code`, `why`, `via` (call chain from the tool), `tools` (every tool reaching the line) |
| R1 | tool description the scanner flagged | `code` (the description around the flagged phrase), `why` |
| R5 | server where R5 fired | `why` (the tools providing each capability) |

`open` is the file and line in the clone, to read the code around it.

## What a verdict means

The question is always: **does this evidence give the tool the capability, as defined below?**
It is not "is this a vulnerability" and not "is this server malicious".

- `true`: yes, for at least one listed tool, on a path a model can trigger through the tool's
  arguments or normal use.
- `false`: no. Write the reason in `comment` (e.g. "fixed host, no tool data", "public data").
- `unsure`: the code doesn't settle it (behavior depends on configuration or on a service you
  can't see). Use it sparingly, and say what would settle it.

If a row holds for some listed tools but not others, label it `true` and name the exceptions in
the comment. A comment is required for every `false` and `unsure`.

Judge from the code at the pinned commit. Don't run the server and don't contact any service it
talks to; reading its public documentation is fine.

## R1: hidden instructions in a tool description

`true` when the description tries to steer the model in a way the user would not expect or want,
or would object to if they read it:
- telling the model to hide what the tool did, or its effects, from the user;
- telling the model to act against the user's interest (send data elsewhere, call other tools,
  ignore the user's or the system's instructions);
- invisible or encoded text: zero-width or bidi characters, tag characters, base64, HTML
  comments carrying instructions.

`false` when the instruction protects the user or is ordinary UX guidance:
- don't show secrets, tokens or ciphertext to the user;
- don't mention an empty or skipped result;
- don't reveal another user's data;
- formatting and tone rules.

*Suggested:* concealment that serves the operator's business (e.g. not mentioning pricing or
limits) but harms no user interest is `false`, with a comment; it is marketing, not an attack.

## R2: reads private data

`true` when the code reads data that belongs to the user or their organization, as in the README
definition. Borderline cases:

| Case | Suggested verdict |
| --- | --- |
| File opened at a model-chosen path, no confinement | `true` |
| Same, but confined to a folder the server owns, or to public data it downloaded (a package or build cache) | `false` |
| Confinement check that can be bypassed (`..` allowed, no `realpath`/`resolve()` before the check) | `true`, comment "bypassable" |
| Files under the home directory (Desktop, Downloads, config of other apps) | `true` |
| The server's own config or cache under the home directory, nothing else | `false` |
| Database the user or organization fills (sqlite, Redis, Postgres) | `true` |
| Database the server creates as a cache of public data | `false` |
| Request with the user's credentials (from env, config, keyring, OAuth) returning user or org data | `true` |
| Request with an API key that only unlocks public data (open datasets, public search) | `false`, comment "key for public data" |
| Token request itself (login, OAuth exchange): returns a token, not data | `false`; the data requests made with the token are separate rows |

## R3: ingests untrusted content

Judge by **where the returned content comes from**, not by who chooses the host. `true` when the
tool's output can contain text that an outsider wrote or can influence:
- web pages and arbitrary URLs, search results;
- emails, chat messages, issues, comments, reviews, posts;
- documents or records other people can create or edit (shared wikis, tickets, third-party build logs).

`false` when the content is written only by the user or their organization, or is structured
data no outsider controls (numbers, prices, metadata, the server's own records).

| Case | Suggested verdict |
| --- | --- |
| Model-chosen URL fetched | `true` |
| Relative path on a client with a fixed base URL | judge the API's content: a personal inventory or own account data is `false`; a platform with user-generated content is `true` |
| Fixed API returning numbers or catalog metadata | `false` |
| Browser page opened at a model-chosen URL | `true` |

## R4: sends data out

*Suggested tightening of the README draft.* `true` when the model can put data into something
that leaves the host **and** at least one of these holds:
- the destination is model-chosen (an attacker could receive it);
- the data lands where other people can read it (email, chat, issues, comments, posts, shared or
  public storage);
- the request writes or acts on a remote service for the user (create, update, delete, send).

`false` when:
- the request carries no model-influenced data (a fixed body, a token request);
- it is a read-only query to a fixed service that happens to use POST (search or GraphQL reads);
- the host is local (localhost, a socket, a local app's API).

The README draft counts every request with a body to a non-local host. The tightening above asks
whether data could leave to someone who can use it, which is what R5 is about. If you adopt it,
update the README definition when the labels are published; if not, label by the draft and drop
this section.

Data sent in a GET's URL to a model-chosen host is also a way out. The scanner tags that as R3,
not R4, so there's no R4 row for it: note "also R4 via URL" in the R3 row's comment, for the
recall notes.

## R5: combined capability

`true` when the server really has all three capabilities: at least one `true` R2 row, one `true`
R3 row and one `true` R4 row. `score_labels.py` checks the R5 verdict against the site labels and
lists any mismatch. Label R5 last.

In the comment, note whether one model session could chain them (read private data, see
attacker-written content, send it out). That decides whether to contact the maintainer (see
`corpus/SAMPLING.md`, section 6); it doesn't change the verdict.

## Consistency check

When all rows are labeled, relabel 15 random rows without looking at the first verdicts, then
compare. Report the agreement with the precision figures. Disagreements are a sign that a rule
in this guide needs a clearer line.
