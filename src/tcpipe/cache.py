"""Bounded store for assembled plan results.

The cache key is the whole request (rung, quality floor and limit): all three
decide the answer, so two requests that share a rung and limit but differ in
floor must never share a stored list.  The resident count is capped at
``capacity`` (a capacity of zero stores nothing); when a new key arrives at the
boundary the oldest resident is evicted, which keeps admission deterministic
and keeps every cached value an exact answer.

Values are handed back exactly as they were stored.
"""

from __future__ import annotations


class Cache:
    """A small key/value store with a bounded resident count."""

    def __init__(self, capacity=8):
        self.capacity = max(0, int(capacity))
        self._data = {}
        self.hits = 0
        self.misses = 0

    @staticmethod
    def key_of(spec):
        return (
            spec.get("rung"),
            spec.get("min_quality"),
            spec.get("limit"),
        )

    def get(self, spec):
        key = self.key_of(spec)
        if key in self._data:
            self.hits += 1
            return self._data[key]
        self.misses += 1
        return None

    def put(self, spec, value):
        key = self.key_of(spec)
        if key in self._data:
            self._data[key] = value
            return
        if self.capacity == 0:
            return
        if len(self._data) >= self.capacity:
            # Plain dicts keep insertion order; drop the oldest resident.
            self._data.pop(next(iter(self._data)))
        self._data[key] = value

    def stats(self):
        return {"hits": self.hits, "misses": self.misses, "size": len(self._data)}

    def keys(self):
        return sorted(self._data, key=repr)
