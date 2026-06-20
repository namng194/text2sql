from __future__ import annotations

from enum import Enum


class Intent(str, Enum):
    SOC_QUERY = "soc_query"
    GREETING = "greeting"
    OUT_OF_SCOPE = "out_of_scope"
