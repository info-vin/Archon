#!/usr/bin/env python3
"""
Web UI health check entrypoint for the GitHub Actions backup workflow.

The probe lives in ``patrol.check_web_ui_health`` and is also run hourly by
Clockwork (``ui_health_check``). This script only exits non-zero on failure so
the workflow can send its existing Telegram alert. It does not send Telegram.
"""

import asyncio
import sys

from src.server.services.scheduler.jobs.patrol import check_web_ui_health


async def main() -> None:
    results = await check_web_ui_health()
    if any(not result.ok for result in results):
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(main())
