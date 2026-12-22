"""Transport policy for this branch's desktop distribution."""
from typing import Literal

ConnectionMode = Literal["bluetooth", "wifi", "both"]
DEFAULT_CONNECTION_MODE: ConnectionMode = "wifi"
