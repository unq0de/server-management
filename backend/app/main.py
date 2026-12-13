import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.exception_handlers import http_exception_handler
from starlette.exceptions import HTTPException as StarletteHTTPException
from . import i18n, history, core, auth_routes, system_routes, services_routes, shell_routes, power_routes, admin_routes, maintenance, files_routes, shares_routes, links_routes, vm_console_routes, drives_routes, firewall_routes, vm_routes

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(app):
    core.load_env()
    core.init_db()
    history.start()
    yield
    history.stop()


class TranslatedJSON(JSONResponse):
    def render(self, content):
        return super().render(i18n.translate_msgs(content))


# Kein CORS (Frontend kommt per Caddy vom selben Origin), keine Doku-Endpunkte
app = FastAPI(title="Server Management", lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None, default_response_class=TranslatedJSON)
app.add_middleware(i18n.LangMiddleware)


@app.exception_handler(StarletteHTTPException)
async def translated_http_exception(request, exc):
    if isinstance(exc.detail, str):
        exc = StarletteHTTPException(exc.status_code, i18n.t(exc.detail), headers=getattr(exc, "headers", None))
    return await http_exception_handler(request, exc)


app.include_router(auth_routes.r)
app.include_router(system_routes.r)
app.include_router(services_routes.r)
app.include_router(shell_routes.r)
app.include_router(power_routes.r)
app.include_router(admin_routes.r)
app.include_router(maintenance.r)
app.include_router(files_routes.r)
app.include_router(shares_routes.r)
app.include_router(links_routes.r)
app.include_router(links_routes.pub)
app.include_router(vm_console_routes.r)
app.include_router(vm_routes.r)
app.include_router(drives_routes.r)
app.include_router(firewall_routes.r)
