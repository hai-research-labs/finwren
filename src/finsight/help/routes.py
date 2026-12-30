"""POST /help: the help chat's address, with its limits. Questions are metered like all others,
and their text is kept for a while (settings.help_retention_days) to see what is missing."""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable
from dataclasses import asdict
from typing import Annotated, Any

from fastapi import HTTPException, Request, Response
from pydantic import BaseModel, Field, SecretStr, StringConstraints

from finsight.config import Settings
from finsight.help.bot import HelpBot, Reply
from finsight.help.sections import HelpIndex
from finsight.llm import LLM, DecodingParams, OpenRouterLLM
from finsight.ops.identity import Tenant
from finsight.ops.limits import RateLimiter
from finsight.ops.meter import Entry, Meter, MeteredLLM
from finsight.ops.storage import HelpRow

log = logging.getLogger("finsight")

SWITCH = "help_model"  # the operator can switch the written answers off (finsight.help.admin)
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


def build_help_llm(settings: Settings, key: SecretStr | None = None) -> LLM | None:
    """The model that writes the answers; None without a key."""
    secret = (key or settings.help_api_key).get_secret_value().strip()
    if not secret:
        return None
    names = [name.strip() for name in settings.help_models.split(",") if name.strip()]
    return OpenRouterLLM(secret, names, settings.help_timeout_s, settings.openrouter_url)


def build_bot(
    settings: Settings,
    index: HelpIndex,
    companies: Callable[[], dict[str, str]],
    model: LLM | None,
) -> HelpBot:
    return HelpBot(
        settings.help_name,
        settings.product_name,
        index,
        MeteredLLM(model, large=True) if model else None,
        DecodingParams(max_new_tokens=settings.help_max_tokens),
        companies,
    )


def answer(
    bot: HelpBot, body: HelpRequest, entry: Entry, refused: Callable[[], str] = lambda: ""
) -> Reply:
    """The reply to one question, with its line in the meter."""
    try:
        reply = bot.reply(body.question, body.previous, body.last_answer, refused)
    except Exception:
        entry.ended("failed", "new")
        raise
    answered = reply.kind in ("answer", "main_chat")
    entry.ended("answered" if answered else "declined", "new", reply.reason or reply.kind)
    return reply


def build_endpoint(
    settings: Settings,
    bot: HelpBot,
    meter: Meter,
    visitor: Callable[[Request, Response], Tenant],
) -> Callable[[HelpRequest, Request, Response], dict[str, Any]]:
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

        def refused() -> str:
            if not meter.store.is_on(SWITCH):
                return "off"
            limits = ((session, tenant.tenant_id), (address, client), (everyone, _EVERYONE))
            return "" if all(limit.allow(who) for limit, who in limits) else "limit"

        reply = answer(bot, body, entry, refused)
        links = "\n".join(link.url for link in reply.links)
        try:
            meter.store.add_help_question(
                tenant, HelpRow(body.question, reply.kind, reply.reason, reply.text, links)
            )
        except sqlite3.Error:  # a full or locked database must not cost the visitor the answer
            log.exception("a question to the help chat was not kept")
        return asdict(reply)

    return ask_for_help
