import json
import os

CACHE = ""


class SWTOR:
    error = ""

    def __init__(self, cfg, cache):
        self.dir = cfg["swtor_dir"]

    def open(self):
        with open(os.path.join(self.dir, "world.json")) as f:
            self.world = json.load(f)
        if self.world.get("broken"):
            self.error = "the archives are damaged"
            return None
        return self

    def read(self, path):
        return self.world["rooms"].get(path.rsplit("/", 1)[-1][:-4])

    def exists(self, path):
        return path in self.world["files"]
