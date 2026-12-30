"""The operator's page at /admin: what visitors ask the help chat, what it could not answer,
what it costs, a switch for the written answers, and a chat without a limit of questions.

It exists only with a password (settings.admin_password), which the browser asks for. No page
links to it. Visitors are not named on it: the questions come without ids.
"""

from __future__ import annotations

import hmac
import time
from collections.abc import Callable
from dataclasses import asdict
from importlib.resources import files
from typing import Annotated, Any

from fastapi import Depends, Header, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel

from finsight.brand import render
from finsight.config import Settings
from finsight.help.bot import HelpBot
from finsight.help.routes import SWITCH, HelpRequest, answer
from finsight.ops.identity import Tenant
from finsight.ops.limits import RateLimiter
from finsight.ops.meter import Meter

_OPERATOR = Tenant("operator", "operator")
_DAY_S = 86_400
_MIN_PASSWORD = 12
_BASIC = HTTPBasic(auto_error=False)
_WRONG = "Wrong name or password."
_PRIVATE = {"Cache-Control": "no-store", "X-Robots-Tag": "noindex, nofollow"}


class Switch(BaseModel):
    on: bool


def admin_routes(
    settings: Settings, bot: HelpBot, meter: Meter
) -> list[tuple[str, str, Callable[..., Any], list[Any]]]:
    """Method, address, function and what is checked before it, for the app to add."""
    password = settings.admin_password.get_secret_value().strip()
    if password and (len(password) < _MIN_PASSWORD or not password.isascii()):
        raise ValueError(
            f"admin_password needs {_MIN_PASSWORD} characters or more, without accents"
        )
    page = files("finsight") / "static" / "admin.html"
    html = render(page.read_text(encoding="utf-8"), settings, "/admin")
    attempts = RateLimiter(10, window_s=900)  # wrong passwords from one address

    def operator(
        request: Request,
        given: Annotated[HTTPBasicCredentials | None, Depends(_BASIC)],
    ) -> None:
        if not password:
            raise HTTPException(status_code=404)
        client = request.client.host if request.client else "unknown"
        if given is not None:
            if not attempts.has_room(client):
                raise HTTPException(status_code=429, detail="Too many wrong passwords.")
            if hmac.compare_digest(given.password.encode(), password.encode()):
                return
            attempts.allow(client)
        raise HTTPException(401, _WRONG, {"WWW-Authenticate": 'Basic realm="admin"'})

    def from_the_page(x_admin: Annotated[str | None, Header()] = None) -> None:
        """A browser adds the password to requests that other sites make too, but not this
        header, which only our own page may send."""
        if x_admin is None:
            raise HTTPException(status_code=403)

    def show() -> HTMLResponse:
        return HTMLResponse(html, headers=_PRIVATE)

    def data() -> dict[str, Any]:
        now = time.time()
        return {
            "on": meter.store.is_on(SWITCH),
            "model": bot.model,
            "days": {days: meter.store.help_use(now - days * _DAY_S) for days in (1, 7, 30)},
            "questions": meter.store.help_questions(),
        }

    def switch(body: Switch) -> dict[str, bool]:
        meter.store.turn(SWITCH, body.on)
        return {"on": meter.store.is_on(SWITCH)}

    def ask(body: HelpRequest) -> dict[str, Any]:
        """Like POST /help, without its limits. The question is not among those of visitors."""
        return asdict(answer(bot, body, meter.start(_OPERATOR, "admin", "help")))

    look, change = [Depends(operator)], [Depends(operator), Depends(from_the_page)]
    return [
        ("GET", "/admin", show, look),
        ("GET", "/admin/data", data, look),
        ("POST", "/admin/switch", switch, change),
        ("POST", "/admin/help", ask, change),
    ]
