"""HTTP helpers shared by every data source. All sources are public and need no key."""
import logging
import re
import threading
import time
from collections import OrderedDict

import numpy as np
import requests

log = logging.getLogger("uvicorn.error")
HEADERS = {"User-Agent": "FloatChat/1.0"}


def get(url, params=None, timeout=20):
    response = requests.get(url, params=params, timeout=timeout, headers=HEADERS)
    response.raise_for_status()
    return response


class TTLCache:
    """Small bounded cache for sources that are queried when someone asks."""

    def __init__(self, size=300):
        self._items, self._size, self._lock = OrderedDict(), size, threading.Lock()

    def get(self, key, seconds, load):
        with self._lock:
            hit = self._items.get(key)
        if hit and time.monotonic() - hit[0] < seconds:
            return hit[1]
        value = load()
        with self._lock:
            self._items[key] = (time.monotonic(), value)
            self._items.move_to_end(key)
            while len(self._items) > self._size:
                self._items.popitem(last=False)
        return value

    def clear(self):
        with self._lock:
            self._items.clear()


cache = TTLCache()


def parse_dods(body):
    """Read the float arrays of an OPeNDAP (.dods) response into {name: array}."""
    header, _, data = body.partition(b"\nData:")
    if not data:
        raise ValueError("Not a .dods response")
    data, offset, arrays = data.lstrip(b"\r")[1:], 0, {}
    for kind, name, dims in re.findall(r"(Float32|Float64) (\w+)((?:\[[^\]]+\])+);", header.decode("ascii")):
        shape = [int(n) for n in re.findall(r"= (\d+)\]", dims)]
        count = int(np.prod(shape))
        if np.frombuffer(data, ">u4", 2, offset).tolist() != [count, count]:
            raise ValueError(f"Unexpected length for {name}")
        dtype = np.dtype(">f4" if kind == "Float32" else ">f8")
        arrays[name] = np.frombuffer(data, dtype, count, offset + 8).reshape(shape).astype("float64")
        offset += 8 + count * dtype.itemsize
    return arrays
