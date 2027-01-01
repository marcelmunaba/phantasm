# Corpus scan 2: following more code (v0.0.3, Jan 1, 2027)

Why: a scan of a Python health-data server outside the corpus found all 23 tools but reported
"no findings", although most of them return the user's private data. Labeling can't show such misses, because
it only judges findings that exist.

**Disclosure: this version was also tuned on the corpus.** The changes were prompted by the
outside server, but two rules were narrowed after reading corpus results (marked * below).
Nothing here is a precision or recall figure. The v0.0.2 labels have not been redone.

## What changed

| Gap | Change |
| --- | --- |
| Global declared empty and filled in later (`_live: Source \| None = None`) | declared types are used; so are globals set through `global` in a function |
| `@property` / `@cached_property` | followed like calls; constructors, inherited methods and overrides of stub methods too |
| `Path.read_text`, `Path.read_bytes`, `zipfile`, `tarfile` | R2 when the model picks the path, or it comes from an environment variable or the home directory |
| Files that are the server's own | settings, cache, cookies, tokens and `~/.name/` are not R2. * A fixed file name in a configurable folder is reported as unclear |
| Outside library signed in with a password, token or saved login | R2, marked `likely`. An API key alone does not count |
| `getattr(client, name)(...)` | R2 `likely` when the client is signed in; otherwise reported as not followed |
| Lost trail | `?` (not followed) per tool, only if it could add a tag the tool does not have |
| * URL whose host is set by the server (`f"{base_url}/items/{id}"`) | no longer "model-chosen" |

## Numbers

| | v0.0.2 | v0.0.3 |
| --- | --- | --- |
| tools found | 1,288 | 1,288 |
| servers with R1 / R2 / R3 / R4 | 2 / 17 / 15 / 13 | 2 / 21 / 12 / 14 |
| call sites R2 / R3 / R4 | 69 / 29 / 30 | 112 / 19 / 36 |
| servers where R5 fires | 2 | 2 |
| tools with a lost trail | not reported | 296, in 27 servers |
| crashes | 0 | 0 |

- Outside server: 19 of 23 tools now get R2. Three more read private files and are reported as
  not followed. The last one only lists what is available.
- R5 is new on one server (not labeled yet) and no longer fires on another, where it was labeled
  false. Servers are not identified here: a row number leads to a name in `corpus.csv`.
- All 10 lost findings are R3 sites with a host set by the server. Some of those services may still
  return text written by outsiders, which this rule cannot tell.

## Known gaps

- No rule for SQLAlchemy, boto3, Google Cloud or Kubernetes clients; they show up as lost trails.
- Confinement checks are not recognized: a model-chosen path limited to one folder still gives R2.
- A server that hides its behavior on purpose has not been tested.
