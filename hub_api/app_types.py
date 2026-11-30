"""Typed Quart application subclass for hub-api.

Declares the custom attributes ``create_app`` attaches to the app (config,
module registry, DAL handle) so mypy can check every access instead of each
call site needing ``# type: ignore[attr-defined]``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from quart import Quart, current_app

if TYPE_CHECKING:
    from penguin_dal import AsyncDB

    from hub_api.config import Config
    from hub_api.registry import ModuleRegistry


class HubApp(Quart):
    """Quart app carrying hub-api's typed runtime attributes.

    ``config_obj`` and ``registry`` are set during ``create_app``; ``db`` is set
    in ``before_serving`` once the DAL is initialised.
    """

    config_obj: Config
    registry: ModuleRegistry
    db: AsyncDB
    hubauth_grpc_server: Any
    usage_reporter: Any
    keepalive_task: Any


def hub_app() -> HubApp:
    """Return ``current_app`` typed as :class:`HubApp`.

    Must be called inside an app context of an app built by ``create_app``.
    """
    return cast(HubApp, current_app)
