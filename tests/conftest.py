import logging

import pytest


@pytest.fixture(autouse=True)
def _scheduler_logs(caplog):
    caplog.set_level(logging.INFO, logger="zoom_scheduler")
    logging.getLogger("zoom_scheduler").propagate = True
