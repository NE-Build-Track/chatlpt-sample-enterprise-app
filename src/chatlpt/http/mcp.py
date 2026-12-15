"""MCP: ChatLPT for Claude Code, ChatGPT and other MCP clients, as the person signed in there (plan 11, D39).

The engine serves the endpoint and its own tools (builder-core ISS-30); ChatLPT adds its tools on the same
server. The engine's gate has already resolved the access token to a ChatLPT user
(``adapters/engine_auth.py``), so a tool reads the user's id from the actor and nothing from its arguments.

``chatlpt_ask`` is a normal reply: stored in the user's conversations, charged and allotted as on the web. It
pays as that user through ``ChatService``, never with the actor of the gate, which may only read.
"""

import asyncio
import logging
from decimal import Decimal
from typing import Annotated, Any
from uuid import UUID

from fastapi import FastAPI
from livepeer_builder.http.mcp import mount_mcp
from livepeer_builder.mcp_server import actor_of
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import BaseModel, Field

from chatlpt.contracts import NOT_CONNECTED, GeneratedImage, Message, NewMessage, ReplyEvent, User
from chatlpt.errors import AppError
from chatlpt.runtime import CONNECT_PATH, Application, McpHost, public_url

_LOG = logging.getLogger(__name__)
Ctx = Context[Any, Any]


class Reply(BaseModel):
    conversation_id: UUID = Field(description="Pass it to chatlpt_ask again to carry on this conversation")
    conversation_url: str = Field(description="The conversation in ChatLPT, for the user to open")
    text: str
    images: list[str] = Field(description="Pictures it drew; each opens in a browser signed in to ChatLPT")
    cost_usd: str = Field(description="What the user pays for this reply, pictures included")
    cut_off: bool = Field(description="The answer reached the output limit and is incomplete")
    problem: str | None = Field(description="What failed after the part of the reply that is here")


class ConversationRow(BaseModel):
    conversation_id: UUID
    title: str
    updated_at: str
    url: str


class Conversations(BaseModel):
    conversations: list[ConversationRow]


def mount_chatlpt_mcp(api: FastAPI, app: Application, host: McpHost) -> None:
    """Serve MCP on ``api``. Call it before a catch-all route: the path and its metadata are plain routes."""
    mount_mcp(api, host.engine, host.settings, tools=lambda server: _register(server, app))


def _register(server: MCPServer[Any], app: Application) -> None:
    @server.tool(
        title="Ask ChatLPT",
        annotations=ToolAnnotations(
            read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=True
        ),
    )
    async def chatlpt_ask(
        ctx: Ctx,
        prompt: Annotated[str, Field(min_length=1, max_length=32_000)],
        conversation_id: Annotated[
            UUID | None, Field(description="Carry on this conversation; leave it out to start a new one")
        ] = None,
    ) -> Reply:
        """Ask ChatLPT's assistant. It answers in text and can draw a picture when asked to. The reply is
        saved in the user's ChatLPT conversations and costs them money, as on the website. It can take a
        minute or more; if the call is dropped, the reply is still finished and saved there."""
        user = await _user(ctx, app)
        try:
            if conversation_id is None:
                conversation = await app.conversations.create(user)
            else:
                conversation = await app.conversations.get(user, conversation_id)
        except AppError as error:
            raise ToolError(str(error)) from error
        # detached, as on the web: a client that hangs up does not abandon a reply that is being paid for
        events = app.chat.start_reply(user, conversation.id, NewMessage(content=prompt))
        done, drawn, problem = await _finished(events)
        paid = [m.retail for m in done] + [image.retail for image in drawn]
        cost = sum((money.amount for money in paid if money is not None), Decimal(0))
        _log(user, "chatlpt_ask", jobs=[str(m.job_id) for m in done if m.job_id], cost_usd=str(cost))
        if not done and not drawn:
            raise ToolError(problem or "the reply failed")
        base = app.settings
        return Reply(
            conversation_id=conversation.id,
            conversation_url=public_url(base, f"/c/{conversation.id}"),
            text="\n\n".join(m.content for m in done if m.content),
            images=[public_url(base, f"/api/images/{image.id}") for image in drawn],
            cost_usd=str(cost),
            cut_off=bool(done) and done[-1].finish_reason == "length",
            problem=problem,
        )

    @server.tool(
        title="List ChatLPT conversations",
        annotations=ToolAnnotations(read_only_hint=True, open_world_hint=False),
    )
    async def chatlpt_conversations(ctx: Ctx) -> Conversations:
        """The user's ChatLPT conversations, newest first, to carry one on with chatlpt_ask. Free."""
        user = await _user(ctx, app)
        rows = [
            ConversationRow(
                conversation_id=c.id,
                title=c.title,
                updated_at=c.updated_at.isoformat(),
                url=public_url(app.settings, f"/c/{c.id}"),
            )
            for c in await app.conversations.list_for(user)
        ]
        _log(user, "chatlpt_conversations")
        return Conversations(conversations=rows)


async def _user(ctx: Ctx, app: Application) -> User:
    request = ctx.request_context.request
    assert request is not None  # served over HTTP only
    actor_id = actor_of(request.scope).actor_id
    if actor_id == NOT_CONNECTED:
        raise ToolError(
            "The user's company account is not connected to ChatLPT yet. Ask them to open "
            f"{public_url(app.settings, CONNECT_PATH)}, connect it there, and then try again."
        )
    try:
        return await app.auth.current(UUID(actor_id))
    except AppError as error:
        raise ToolError(str(error)) from error


async def _finished(
    events: asyncio.Queue[ReplyEvent | None],
) -> tuple[list[Message], list[GeneratedImage], str | None]:
    """The finished messages, the pictures and the error that ended the reply. A picture is read as it is
    drawn: it is charged then, and stays charged when the reply fails after it."""
    done: list[Message] = []
    drawn: list[GeneratedImage] = []
    problem: str | None = None
    while (event := await events.get()) is not None:
        if event.type == "done" and event.message is not None:
            done.append(event.message)
        elif event.type == "image" and event.image is not None:
            drawn.append(event.image)
        elif event.type == "error":
            problem = event.error
    return done, drawn, problem


def _log(user: User, tool: str, **details: Any) -> None:
    _LOG.info(
        "mcp tool call",
        extra={"event": "mcp.tool_call", "user_id": str(user.id), "tool": tool, **details},
    )
