"""FastAPI application entry point for the cumplo-investor service."""

from logging import CRITICAL, DEBUG, INFO, basicConfig, getLogger

import google.cloud.logging
from cumplo_common.dependencies import authenticate
from cumplo_common.middlewares import PubSubMiddleware
from fastapi import Depends, FastAPI

from cumplo_investor import routers
from cumplo_investor.utils.constants import IS_TESTING, LOG_FORMAT

# NOTE: Mute noisy third-party loggers
for module in ("google", "urllib3"):
    getLogger(module).setLevel(CRITICAL)

getLogger("cumplo_common").setLevel(DEBUG)

if IS_TESTING:
    basicConfig(level=INFO, format=LOG_FORMAT)
else:
    client = google.cloud.logging.Client()
    client.setup_logging(log_level=DEBUG)


app = FastAPI(dependencies=[Depends(authenticate)])
app.add_middleware(PubSubMiddleware)

app.include_router(routers.public.router)
app.include_router(routers.private.router)
