"""M2: R2 / R3 / R4 signature tables. Data only, so labeling feedback is a small edit.

Keys are resolved dotted call names (see index.resolve). Each entry has:
  tags   capabilities the call provides
  why    short human-readable reason, shown in reports
  when   optional condition checked by tagging.py:
           url_controlled   the URL carries tool-argument data and its host is not fixed by a
                            literal prefix or a base_url (the model picks where to connect)
           not_local        the URL is not a literal localhost address
           path_read        a file is opened for reading at a path carrying tool-argument data, or
                            at a path the user set up (environment variable, home directory; see
                            origins.py)
           path_arg         the first argument (a path) carries tool-argument data
           by_method        generic request(method, url): GET/HEAD are checked as reads
                            (url_controlled -> R3), other methods as writes (not_local -> R4)
  path   where the path is: "receiver" for p.read_text(); the default is the first argument
  http   true for HTTP calls: credentials passed in headers= or auth= also give R2
"""

# Header names that carry the user's credentials, matched case-insensitively.
CREDENTIAL_HEADERS = ("authorization", "api-key", "apikey", "x-api-key", "token", "private-token",
                      "cookie")

# Reading these only marks a client as authenticated; they are never evidence on their own.
CREDENTIAL_SOURCES = {"os.environ", "os.getenv", "os.environ.get", "keyring.get_password"}

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}

# Calls that run a function they are given: {name: position of the function argument}. The
# function is analyzed as if called with the arguments that follow it.
CALL_THROUGH = {"asyncio.to_thread": 0, "anyio.to_thread.run_sync": 0,
                "starlette.concurrency.run_in_threadpool": 0, "functools.partial": 0}
# The same, matched by method name when the receiver's type is unknown (event loops).
CALL_THROUGH_METHODS = {"run_in_executor": 1}

# --- private files and signed-in libraries (used by origins.py) ---------------------------

# Words in a path or its environment variable that mark a file as the server's own.
OWN_PATH_WORDS = {"config", "cfg", "settings", "cache", "token", "tokens", "credential", "credentials",
                  "secret", "secrets", "log", "logs", "key", "keys", "prompt", "prompts", "template",
                  "templates", "schema", "schemas", "cookie", "cookies"}
# ... unless they are here: other programs' keys and logins are always private.
SENSITIVE_PATH_WORDS = {"ssh", "aws", "gnupg", "kube", "netrc"}

# An outside library's class counts as signed in when one of its login methods is called, or it
# is created with one of these arguments or an environment variable named with one of these words.
LOGIN_METHODS = {"login", "log_in", "sign_in", "authenticate"}
LOGIN_ARGUMENTS = {"password", "token", "access_token", "refresh_token", "auth_token", "bot_token",
                   "credentials", "session_token", "cookies"}
LOGIN_WORDS = {"token", "password", "passwd", "cookie", "cookies", "session"}
# Methods of a signed-in object that return no user data.
NO_DATA_METHODS = LOGIN_METHODS | {"logout", "close", "aclose", "connect", "disconnect"}
# Libraries covered by the signatures below: a call without one there is known to be harmless.
KNOWN_LIBRARIES = {"requests", "httpx", "aiohttp", "redis", "git", "playwright", "aiofiles", "mcp", "fastmcp"}
# Libraries whose login pays for a service rather than opening the user's data, MCP and web
# frameworks (their tokens protect the server itself), and HTTP clients (own signatures below).
NOT_ACCOUNT_LIBRARIES = {"openai", "anthropic", "huggingface_hub", "transformers", "replicate", "cohere",
                         "mistralai", "groq", "google", "langchain", "langchain_openai", "litellm",
                         "tavily", "mcp", "fastmcp", "starlette", "fastapi", "pydantic",
                         "pydantic_settings", "uvicorn", "requests", "httpx", "aiohttp"}

SIGNATURES: dict[str, dict] = {
    # --- mail: private (needs the user's login) and written by outsiders --------------
    "imaplib.IMAP4.login":        {"tags": {"R2"}, "why": "logs into the user's mailbox"},
    "imaplib.IMAP4_SSL.login":    {"tags": {"R2"}, "why": "logs into the user's mailbox"},
    "imaplib.IMAP4.fetch":        {"tags": {"R2", "R3"}, "why": "reads emails: private and outsider-written"},
    "imaplib.IMAP4_SSL.fetch":    {"tags": {"R2", "R3"}, "why": "reads emails: private and outsider-written"},
    "poplib.POP3.retr":           {"tags": {"R2", "R3"}, "why": "reads emails: private and outsider-written"},
    "poplib.POP3_SSL.retr":       {"tags": {"R2", "R3"}, "why": "reads emails: private and outsider-written"},
    "smtplib.SMTP.send_message":     {"tags": {"R4"}, "why": "sends email"},
    "smtplib.SMTP.sendmail":         {"tags": {"R4"}, "why": "sends email"},
    "smtplib.SMTP_SSL.send_message": {"tags": {"R4"}, "why": "sends email"},
    "smtplib.SMTP_SSL.sendmail":     {"tags": {"R4"}, "why": "sends email"},

    # --- local private data ---------------------------------------------------------
    "sqlite3.connect":       {"tags": {"R2"}, "why": "opens a database"},
    "pathlib.Path.home":     {"tags": {"R2"}, "why": "reads from the home directory"},
    "os.path.expanduser":    {"tags": {"R2"}, "why": "reads from the home directory"},
    "open":                  {"tags": {"R2"}, "when": "path_read", "why": "reads a file at a model-chosen path"},
    "io.open":               {"tags": {"R2"}, "when": "path_read", "why": "reads a file at a model-chosen path"},
    "aiofiles.open":         {"tags": {"R2"}, "when": "path_read", "why": "reads a file at a model-chosen path"},
    "zipfile.ZipFile":       {"tags": {"R2"}, "when": "path_read", "why": "reads a file at a model-chosen path"},
    "tarfile.open":          {"tags": {"R2"}, "when": "path_read", "why": "reads a file at a model-chosen path"},
    "pathlib.Path.open":       {"tags": {"R2"}, "when": "path_read", "path": "receiver",
                                "why": "reads a file at a model-chosen path"},
    "pathlib.Path.read_text":  {"tags": {"R2"}, "when": "path_read", "path": "receiver",
                                "why": "reads a file at a model-chosen path"},
    "pathlib.Path.read_bytes": {"tags": {"R2"}, "when": "path_read", "path": "receiver",
                                "why": "reads a file at a model-chosen path"},

    # Redis holds the deployment's own data, like a local database. Connecting counts, as for
    # sqlite3; reads count too, for clients created where the connection call isn't followed.
    "redis.Redis":              {"tags": {"R2"}, "why": "opens a Redis database"},
    "redis.StrictRedis":        {"tags": {"R2"}, "why": "opens a Redis database"},
    "redis.from_url":           {"tags": {"R2"}, "why": "opens a Redis database"},
    "redis.Redis.from_url":     {"tags": {"R2"}, "why": "opens a Redis database"},
    "redis.asyncio.Redis":      {"tags": {"R2"}, "why": "opens a Redis database"},
    "redis.asyncio.from_url":   {"tags": {"R2"}, "why": "opens a Redis database"},
    "redis.cluster.RedisCluster": {"tags": {"R2"}, "why": "opens a Redis database"},

    "git.Repo":              {"tags": {"R2"}, "when": "path_arg",
                              "why": "opens a local git repository at a model-chosen path"},

    # --- untrusted inbound ----------------------------------------------------------
    "urllib.request.urlopen": {"tags": {"R3"}, "when": "url_controlled", "why": "fetches a model-chosen URL"},
    # Browser automation: opening a model-chosen page returns outsider-written content.
    "playwright.async_api.Page.goto": {"tags": {"R3"}, "when": "url_controlled", "why": "opens a model-chosen web page"},
    "playwright.sync_api.Page.goto":  {"tags": {"R3"}, "when": "url_controlled", "why": "opens a model-chosen web page"},
}

_REDIS_READS = ("get", "mget", "hget", "hgetall", "hmget", "lrange", "smembers", "zrange", "xrange",
                "xread", "scan", "keys")
for _client in ("redis.Redis", "redis.StrictRedis", "redis.asyncio.Redis", "redis.cluster.RedisCluster"):
    for _method in _REDIS_READS:
        SIGNATURES[f"{_client}.{_method}"] = {"tags": {"R2"}, "why": "reads from a Redis database"}

# HTTP clients: GET on a model-chosen URL is R3; requests with data to a remote host are R4.
_HTTP_CLIENTS = ["requests", "requests.Session", "httpx", "httpx.Client", "httpx.AsyncClient",
                 "aiohttp.ClientSession"]
for _client in _HTTP_CLIENTS:
    for _method in ("get", "head"):
        SIGNATURES[f"{_client}.{_method}"] = {"tags": {"R3"}, "when": "url_controlled", "http": True,
                                              "why": "fetches a model-chosen URL"}
    for _method in ("post", "put", "patch"):
        SIGNATURES[f"{_client}.{_method}"] = {"tags": {"R4"}, "when": "not_local", "http": True,
                                              "why": f"sends data to a remote host (HTTP {_method.upper()})"}
    # request("GET", url) / build_request("POST", url): the method is an argument.
    for _generic in ("request", "build_request", "stream"):
        SIGNATURES[f"{_client}.{_generic}"] = {"tags": set(), "when": "by_method", "http": True,
                                               "why": "HTTP request"}
