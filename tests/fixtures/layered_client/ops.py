import requests


class Ops:
    def search(self, query: str) -> str:
        return _service(query)


def _service(query: str) -> str:
    return _client(query)


def _client(url: str) -> str:
    return requests.get(url, timeout=10).text
