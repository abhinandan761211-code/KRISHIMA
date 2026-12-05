"""Application logger.

One module-level logger keeps log lines consistent and lets the startup checks
(e.g. "is a pilot support operator configured?") write to the normal uvicorn log
stream instead of ``print``.
"""

import logging

logger = logging.getLogger("krishima")
