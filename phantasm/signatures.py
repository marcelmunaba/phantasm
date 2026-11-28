"""M2: R2 / R3 / R4 signature tables. Data only, so labeling feedback is a small edit.

Keys are resolved dotted call names (see index.resolve). Each entry has:
  tags   capabilities the call provides
  why    short human-readable reason, shown in reports
  when   optional condition checked by tagging.py:
           url_controlled   the URL argument carries tool-argument data (model picks the URL)
           not_local        the URL is not a literal localhost address
           path_read        a file is opened for reading at a path carrying tool-argument data
"""

# Reading these only marks a client as authenticated; they are never evidence on their own.
CREDENTIAL_SOURCES = {"os.environ", "os.getenv", "os.environ.get", "keyring.get_password"}

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}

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

    # --- untrusted inbound ----------------------------------------------------------
    "urllib.request.urlopen": {"tags": {"R3"}, "when": "url_controlled", "why": "fetches a model-chosen URL"},
}

# HTTP clients: GET on a model-chosen URL is R3; requests with data to a remote host are R4.
_HTTP_CLIENTS = ["requests", "requests.Session", "httpx", "httpx.Client", "httpx.AsyncClient",
                 "aiohttp.ClientSession"]
for _client in _HTTP_CLIENTS:
    SIGNATURES[f"{_client}.get"] = {"tags": {"R3"}, "when": "url_controlled",
                                    "why": "fetches a model-chosen URL"}
    for _method in ("post", "put", "patch"):
        SIGNATURES[f"{_client}.{_method}"] = {"tags": {"R4"}, "when": "not_local",
                                              "why": f"sends data to a remote host (HTTP {_method.upper()})"}
