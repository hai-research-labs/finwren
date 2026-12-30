"""POST /help: the help chat's address, with its limits. Questions are metered like all others,
and their text is kept for a while (settings.help_retention_days) to see what is missing."""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable
from dataclasses import asdict
from typing import Annotated, Any

from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, Field, StringConstraints

from finsight.config import Settings
from finsight.help.bot import HelpBot
from finsight.help.sections import HelpIndex, Section
from finsight.llm import LLM, DecodingParams, OpenRouterLLM
from finsight.ops.identity import Tenant
from finsight.ops.limits import RateLimiter
from finsight.ops.meter import Meter, MeteredLLM
from finsight.ops.storage import HelpRow

log = logging.getLogger("finsight")

_DAY_S = 86_400
_SESSION_S = 1_800
_EVERYONE = "everyone"

HelpText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=500)]


class HelpRequest(BaseModel):
    question: HelpText
    previous: list[HelpText] = Field(
        default=[], max_length=3, description="This visitor's last questions, oldest first"
    )
    last_answer: str = Field(default="", max_length=2_000)


def build_help_llm(settings: Settings) -> LLM | None:
    """The model that writes the answers; None without a key."""
    key = settings.help_api_key.get_secret_value().strip()
    if not key:
        log.info("help chat: no key, so it shows the matching sections only")
        return None
    names = [name.strip() for name in settings.help_models.split(",") if name.strip()]
    return OpenRouterLLM(key, names, settings.help_timeout_s, settings.openrouter_url)


def build_endpoint(
    settings: Settings,
    sections: list[Section],
    companies: Callable[[], dict[str, str]],
    meter: Meter,
    visitor: Callable[[Request, Response], Tenant],
    llm: LLM | None = None,
) -> Callable[[HelpRequest, Request, Response], dict[str, Any]]:
    model = llm or build_help_llm(settings)
    bot = HelpBot(
        settings.help_name,
        settings.product_name,
        HelpIndex(sections),
        MeteredLLM(model, large=True) if model else None,
        DecodingParams(max_new_tokens=settings.help_max_tokens),
        companies,
    )
    requests = RateLimiter(settings.help_per_minute)  # also of those that need no model
    session = RateLimiter(settings.help_per_session, _SESSION_S)
    address = RateLimiter(settings.help_per_address_a_day, _DAY_S)
    everyone = RateLimiter(settings.help_a_day, _DAY_S)

    # Not async: FastAPI runs it in a thread, so waiting for the provider stops nobody.
    def ask_for_help(body: HelpRequest, request: Request, response: Response) -> dict[str, Any]:
        """Answer a question about the product from its own pages. Company figures are the
        work of POST /ask."""
        tenant = visitor(request, response)
        client = request.client.host if request.client else "unknown"
        check = "x-release-check" in request.headers
        entry = meter.start(tenant, "check" if check else "web", "help")
        if not requests.allow(client):
            entry.ended("rate_limited")
            raise HTTPException(
                status_code=429,
                detail="Too many questions. Please wait a minute.",
                headers={"Retry-After": str(requests.retry_after(client))},
            )

        def allowed() -> bool:
            return (
                session.allow(tenant.tenant_id)
                and address.allow(client)
                and everyone.allow(_EVERYONE)
            )

        try:
            reply = bot.reply(body.question, body.previous, body.last_answer, allowed)
        except Exception:
            entry.ended("failed", "new")
            raise
        answered = reply.kind in ("answer", "main_chat")
        entry.ended("answered" if answered else "declined", "new", reply.reason or reply.kind)
        links = "\n".join(link.url for link in reply.links)
        try:
            meter.store.add_help_question(
                tenant, HelpRow(body.question, reply.kind, reply.reason, reply.text, links)
            )
        except sqlite3.Error:  # a full or locked database must not cost the visitor the answer
            log.exception("a question to the help chat was not kept")
        return asdict(reply)

    return ask_for_help
