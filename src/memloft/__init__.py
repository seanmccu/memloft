"""memloft: back up Claude Code's memories, sync them across machines, and consolidate them.

The command line (`memloft`, in cli.py) is the public interface. The Python API this package exports is internal.
"""

from importlib.metadata import version

__version__ = version("memloft")

__all__ = ["__version__"]
