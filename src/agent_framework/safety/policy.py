
from enum import Enum


class ToolAccessLevel(str, Enum):
    UNKNOWN = "unknown"
    READ_ONLY = "read_only"
    EXECUTION = "execution"
    WRITE = "write"
    DESTRUCTIVE = "destructive"

class SafetyPolicy:

    def __init__(self, allowed_access_levels=None):

        if allowed_access_levels is None:
            allowed_access_levels = {
                ToolAccessLevel.READ_ONLY
            }

        self.allowed_access_levels = frozenset(
            allowed_access_levels
        )

    def is_allowed(self, access_level: ToolAccessLevel) -> bool:

        return access_level in self.allowed_access_levels

    def authorize(
        self,
        tool_name: str,
        access_level: ToolAccessLevel,
    ) -> None:

        if not self.is_allowed(access_level):
            raise PermissionError(
                f"Tool '{tool_name}' is not permitted "
                f"under the current safety policy. "
                f"Access level: {access_level.value}"
            )
