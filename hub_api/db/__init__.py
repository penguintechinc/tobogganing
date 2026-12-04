"""Database module providing penguin-dal integration.

penguin-dal is mandatory; an import failure raises at import time (fail loud).
"""

from __future__ import annotations

from penguin_dal.quart_ext import get_db, init_dal

__all__ = ["init_dal", "get_db"]
