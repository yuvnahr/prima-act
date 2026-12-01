"""PRIMA-ACT deterministic integration fixture."""
import sys

if sys.implementation.name != "cpython" or sys.version_info[:2] != (3, 14):
    raise RuntimeError("PRIMA-ACT requires CPython 3.14.x")
