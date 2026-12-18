"""Open LGRC reference implementation.

Validates and compiles the Open LGRC knowledge base (sources, principles, conflicts), applies
organization overlays, and evaluates contexts deterministically for people, tools and AI agents.
"""

__version__ = "0.1.0"

from .compiler import compile_workspace  # noqa: E402
from .engine import ContextError, Graph, evaluate  # noqa: E402

__all__ = ["__version__", "compile_workspace", "evaluate", "Graph", "ContextError"]
