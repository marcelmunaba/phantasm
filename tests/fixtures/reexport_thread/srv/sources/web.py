import requests

from ..config import INDEX_AUTH


def _fetch(url: str) -> str:
    return requests.get(url, timeout=10).text


def _search_index(query: str) -> str:
    # A public key shipped with the server, not the user's credential.
    return requests.post("https://search.example.org/_search", json={"q": query},
                         auth=INDEX_AUTH, timeout=10).text
