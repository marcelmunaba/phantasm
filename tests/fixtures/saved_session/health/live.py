from healthcloud import HealthCloud


def connect() -> HealthCloud:
    service = HealthCloud()
    service.login("saved-session")
    return service


class LiveSource:
    def __init__(self, connect_fn=None):
        self._connect = connect_fn or (lambda: connect())
        self._service = None

    @property
    def service(self) -> HealthCloud:
        return connect()

    def _call(self, method, *args):
        if self._service is None:
            self._service = self._connect()
        fn = getattr(self._service, method)
        return fn(*args)

    def sleep(self, day):
        return self._call("get_sleep", day)
