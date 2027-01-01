import json
import os
from functools import cached_property
from pathlib import Path


class Archive:
    def __init__(self, path):
        self.path = Path(path).expanduser()

    def _load(self):
        return [json.loads((self.path / name).read_bytes()) for name in os.listdir(self.path)]

    @cached_property
    def workouts(self):
        return self._load()
