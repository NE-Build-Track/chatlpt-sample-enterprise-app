"""Providers layer: the ports services call. Implementations live in adapters/ and store/.

Imports only ``contracts`` and ``errors``. See ARCHITECTURE.md#layers.
"""

from collections.abc import AsyncIterator, Sequence
from datetime import datetime
from typing import Protocol
from uuid import UUID

from chatlpt.contracts import (
    BackgroundPicture,
    ChatParams,
    ChatTurn,
    Conversation,
    EngineJob,
    GeneratedImage,
    ImagePriceTable,
    IssuerIdentity,
    Job,
    Message,
    ModelInfo,
    NetworkTotals,
    OAuthIdentity,
    OAuthProviderName,
    PriceTable,
    ReplyChunk,
    ThinkingLevel,
    TokenUsage,
    ToolSpec,
    UsageRecord,
    UsageTotals,
    User,
    VoiceCall,
    VoiceEnding,
    VoicePriceTable,
    VoiceSetup,
    WholesaleCost,
)

# -- time -------------------------------------------------------------------------------------------


class Clock(Protocol):
    def now(self) -> datetime: ...  # timezone-aware UTC


# -- identity ---------------------------------------------------------------------------------------


class PasswordHasher(Protocol):
    def hash(self, password: str) -> str: ...

    def verify(self, password: str, hashed: str) -> bool: ...


class OAuthProvider(Protocol):
    """One configured provider. The HTTP layer owns the redirect; this owns the protocol exchange."""

    name: OAuthProviderName

    def authorization_url(self, redirect_uri: str, state: str, code_verifier: str) -> str:
        """The provider's consent URL, carrying ``state`` and the PKCE challenge for ``code_verifier``."""
        ...

    async def exchange(self, redirect_uri: str, code: str, code_verifier: str) -> OAuthIdentity:
        """Trade the code (with the PKCE verifier) for a verified identity. Raises NotAuthenticated."""
        ...


class IssuerAccounts(Protocol):
    """The company's issuer: proves which account there a person holds, to connect it (D39) or to sign in
    with it (D43)."""

    issuer: str

    async def authorization_url(self, redirect_uri: str, state: str, code_verifier: str) -> str:
        """As ``OAuthProvider``'s, read from the issuer first. Raises IssuerUnavailable."""
        ...

    async def exchange(self, redirect_uri: str, code: str, code_verifier: str) -> IssuerIdentity:
        """Trade the code for the account it proves. Raises NotAuthenticated, and WrongTenant for an
        account of another tenant."""
        ...


class IssuerLinkStore(Protocol):
    """Which company account is which user (D39): one account to one user, at each issuer."""

    async def create_company_user(self, user: User, identity: IssuerIdentity) -> None:
        """The user and their link, both or neither. Raises Conflict when the account is already a user's."""
        ...

    async def link_issuer(self, user_id: UUID, identity: IssuerIdentity) -> None:
        """Replaces the user's earlier account at this issuer, and any other user's link to this account."""
        ...

    async def user_by_issuer(self, issuer: str, subject: str) -> User | None: ...

    async def issuer_link(self, user_id: UUID, issuer: str) -> IssuerIdentity | None: ...

    async def unlink_issuer(self, user_id: UUID, issuer: str) -> None: ...


class UserStore(Protocol):
    async def create_user(self, user: User, password_hash: str | None) -> None: ...  # raises Conflict

    async def user_by_id(self, user_id: UUID) -> User | None: ...

    async def user_by_email(self, email: str) -> User | None: ...

    async def password_hash(self, user_id: UUID) -> str | None: ...

    async def set_password_hash(self, user_id: UUID, password_hash: str) -> None: ...

    async def link_identity(self, user_id: UUID, identity: OAuthIdentity) -> None: ...

    async def user_by_identity(self, provider: OAuthProviderName, subject: str) -> User | None: ...

    async def set_disabled(self, user_id: UUID, disabled: bool) -> None: ...

    async def set_admin(self, user_id: UUID, is_admin: bool) -> None: ...

    async def set_email_verified(self, user_id: UUID, verified: bool) -> None: ...

    async def claim_email(
        self, retired_id: UUID, placeholder_email: str, new_user: User, identity: OAuthIdentity
    ) -> None:
        """One transaction (D26): retire the unverified account (disabled, no password, not admin, email
        renamed to the placeholder), then create ``new_user`` and link ``identity`` to it."""
        ...

    async def list_users(self) -> list[User]: ...


# -- conversations ----------------------------------------------------------------------------------


class ConversationStore(Protocol):
    async def create_conversation(self, conversation: Conversation) -> None: ...

    async def get_conversation(self, conversation_id: UUID) -> Conversation | None: ...

    async def list_conversations(self, user_id: UUID, limit: int = 100) -> list[Conversation]: ...

    async def rename_conversation(self, conversation_id: UUID, title: str, updated_at: datetime) -> None: ...

    async def touch_conversation(self, conversation_id: UUID, updated_at: datetime) -> None: ...

    async def set_thinking(self, conversation_id: UUID, thinking: ThinkingLevel) -> None: ...

    async def delete_conversation(self, conversation_id: UUID) -> list[str]:
        """Its messages and images go and the usage stays. Returns the paths of the images' files, which
        nothing names any more: the caller deletes them."""
        ...

    async def add_message(self, message: Message) -> None: ...

    async def update_message(self, message: Message) -> None: ...

    async def get_message(self, message_id: UUID) -> Message | None: ...

    async def list_messages(self, conversation_id: UUID) -> list[Message]: ...

    async def end_streaming(self, error: str) -> int: ...  # every reply still "streaming" is now uncertain


# -- the two books ----------------------------------------------------------------------------------


class UsageLedger(Protocol):
    """The retail book. The network's is the engine's (D29)."""

    async def record(self, record: UsageRecord) -> None: ...

    async def records_between(self, start: datetime, end: datetime) -> list[UsageRecord]: ...

    async def totals(self, user_id: UUID | None, start: datetime, end: datetime) -> UsageTotals: ...

    async def totals_by_user(self, start: datetime, end: datetime) -> list[UsageTotals]: ...

    async def conversation_totals(self, conversation_id: UUID) -> UsageTotals: ...


class PriceSource(Protocol):
    def table(self) -> PriceTable: ...


# -- the model, through the engine -------------------------------------------------------------------


class ReplyStream(Protocol):
    """A reply as it arrives. ``job_id`` is known once the engine accepted the job."""

    @property
    def job_id(self) -> UUID | None: ...

    @property
    def orchestrator_url(self) -> str | None: ...

    def __aiter__(self) -> AsyncIterator[ReplyChunk]: ...


class ChatBackend(Protocol):
    """Everything the app asks of the model, buffered or streamed through the same port (D20)."""

    app: str  # the runner app, for example blueclaw/chat/qwen3.8-27b

    async def open_reply(
        self,
        user_id: UUID,
        turns: Sequence[ChatTurn],
        params: ChatParams,
        operation_ref: str,
        tools: Sequence[ToolSpec] = (),
    ) -> ReplyStream: ...

    async def model_info(self, user_id: UUID) -> ModelInfo: ...  # billed; cache it

    async def wholesale(self, user_id: UUID, job_id: UUID) -> WholesaleCost: ...  # NotFound if unknown

    async def network_totals(self, user_id: UUID, start: datetime, end: datetime) -> NetworkTotals: ...

    async def report_usage(self, user_id: UUID, job_id: UUID, usage: TokenUsage) -> None: ...

    def ready(self) -> tuple[bool, str | None]: ...  # (chat available, reason when not)


class ImageResult(Protocol):
    """What one image job produced."""

    @property
    def url(self) -> str: ...  # where the app keeps the image for a while; empty when ``data`` holds it

    @property
    def data(self) -> bytes | None: ...  # the image itself, when the app returned it in its answer (D30)

    @property
    def width(self) -> int: ...

    @property
    def height(self) -> int: ...

    @property
    def seed(self) -> int | None: ...

    @property
    def content_type(self) -> str: ...

    @property
    def flagged(self) -> bool: ...  # the safety checker flagged it (the bytes are black)

    @property
    def job_id(self) -> UUID | None: ...

    @property
    def orchestrator_url(self) -> str | None: ...


class ImageBackend(Protocol):
    """The image app, through the engine (D25)."""

    app: str

    async def generate(
        self, user_id: UUID, prompt: str, image_size: str, operation_ref: str
    ) -> ImageResult: ...

    def ready(self) -> tuple[bool, str | None]: ...


class ImageFiles(Protocol):
    """Where generated images live: fetched from the runner's temporary URL, or taken from its answer, and
    kept on our volume."""

    async def fetch(self, url: str) -> bytes: ...

    def save(self, image_id: UUID, content_type: str, data: bytes) -> str: ...  # returns the relative path

    def path(self, relative: str) -> str: ...  # absolute path for serving

    def delete(self, relative: str) -> None: ...


class ImagePriceSource(Protocol):
    def table(self) -> ImagePriceTable: ...


class ImageRepo(Protocol):
    async def add_image(self, image: GeneratedImage, path: str) -> None: ...

    async def get_image(self, image_id: UUID) -> tuple[GeneratedImage, str] | None: ...  # with its path

    async def images_for_messages(self, message_ids: Sequence[UUID]) -> dict[UUID, list[GeneratedImage]]: ...

    async def images_older_than(self, cutoff: datetime) -> list[tuple[GeneratedImage, str]]: ...

    async def mark_image_expired(self, image_id: UUID) -> None: ...


class ModelMetadataSource(Protocol):
    """What the runner said about the model in its discovery entry, if anything (free; D14)."""

    def model_from_discovery(self, app: str) -> ModelInfo | None: ...

    def thinks(self, app: str) -> bool:
        """False when a runner of the app declares that its model answers without reasoning (D35)."""
        ...


class ModelInfoCache(Protocol):
    async def get_model_info(self, app: str) -> ModelInfo | None: ...

    async def put_model_info(self, info: ModelInfo) -> None: ...


# -- voice (plan 09, D32) --------------------------------------------------------------------------------


class VoiceLink(Protocol):
    """One open, paid conversation with the voice runner: OpenAI Realtime events as JSON text frames."""

    @property
    def session_id(self) -> UUID: ...  # the engine's session, which is its job

    @property
    def ending(self) -> VoiceEnding | None: ...  # how the runner's side ended, once ``receive`` answered None

    async def receive(self) -> str | None: ...  # the runner's next event; None once it is closed

    async def send(self, event: str) -> None: ...

    async def close(self) -> None: ...  # ends the session: funding stops, the runner hangs up. Idempotent


class VoiceBackend(Protocol):
    """The network's persistent voice runner, reserved for one user and one call."""

    app: str

    def ready(self) -> tuple[bool, str | None]: ...

    async def open(self, user_id: UUID, call_id: UUID, setup: VoiceSetup) -> VoiceLink: ...  # VoiceRefused

    async def close(self, user_id: UUID, session_id: UUID) -> None: ...  # a session left by a restart


class ClientSocket(Protocol):
    """The browser's side of a call, as the HTTP layer hands it to the service."""

    async def receive(self) -> str | None: ...  # the next text frame; None once the browser left

    async def send(self, event: str) -> None: ...  # never raises: a frame to a browser that left is dropped

    async def close(self, code: int, reason: str) -> None: ...  # idempotent; never raises

    @property
    def restarting(self) -> bool: ...  # the socket was closed by this server's own shutdown, not the browser


class VoiceCallStore(Protocol):
    async def add_call(self, call: VoiceCall) -> None: ...

    async def update_call(self, call: VoiceCall) -> None: ...

    async def end_call(self, call: VoiceCall, record: UsageRecord | None) -> None:
        """Keep an ended call and its retail ledger row, if it has one, together: both or neither."""
        ...

    async def get_call(self, call_id: UUID) -> VoiceCall | None: ...

    async def active_calls(self, user_id: UUID | None = None) -> list[VoiceCall]: ...  # starting or live

    async def voice_seconds(self, user_id: UUID, since: datetime) -> int: ...  # live seconds of ended calls


class VoicePriceSource(Protocol):
    def table(self) -> VoicePriceTable: ...


# -- jobs in every mode (plan 12, D44) -------------------------------------------------------------------


class PictureJobs(Protocol):
    """Pictures as the engine's async jobs: asked for now, read back later by id."""

    def ready(self) -> tuple[bool, str | None]: ...

    async def submit(self, user_id: UUID, prompt: str, operation_ref: str) -> EngineJob:
        """Queue it and return. ChatUnavailable: the engine did not take it, and its ``failure`` says whether
        trying again can help. ReplyFailed: the engine will never take it."""
        ...

    async def find(self, user_id: UUID, operation_ref: str, since: datetime) -> EngineJob | None:
        """The job the engine has under this reference, created since then."""
        ...

    async def get(self, user_id: UUID, job_id: UUID) -> EngineJob: ...  # NotFound: no record of it

    async def picture(self, user_id: UUID, job_id: UUID) -> ImageResult:
        """The stored result of a succeeded job. NotFound: no longer kept. ReplyFailed: no usable picture."""
        ...

    async def cancel(self, user_id: UUID, job_id: UUID) -> EngineJob: ...  # Conflict: it has started


class BackgroundPictureStore(Protocol):
    async def add_background(self, picture: BackgroundPicture) -> None: ...

    async def get_background(self, picture_id: UUID) -> BackgroundPicture | None: ...

    async def open_backgrounds(self) -> list[BackgroundPicture]: ...  # not ended, oldest first

    async def update_background(self, picture: BackgroundPicture) -> None: ...  # nothing once it has ended

    async def end_background(self, picture: BackgroundPicture, record: UsageRecord | None) -> bool:
        """Keep an ended picture and its ledger row, if it has one, together: both or neither. False, and
        nothing written, when it had ended already: a picture is charged once."""
        ...

    async def backgrounds_to_expire(self, cutoff: datetime) -> list[BackgroundPicture]: ...

    async def expire_background(self, picture_id: UUID, at: datetime) -> None: ...


class JobHistory(Protocol):
    """A user's work in every mode, from the tables that hold it. Work whose chat was deleted is listed from
    the ledger."""

    async def list_jobs(
        self, user_id: UUID, limit: int, before: tuple[datetime, UUID] | None = None
    ) -> list[Job]: ...  # newest first by (created_at, id)

    async def find_job(self, user_id: UUID, record_id: UUID) -> Job | None: ...  # another user's is None


class AppStore(
    BackgroundPictureStore,
    JobHistory,
    UserStore,
    IssuerLinkStore,
    ConversationStore,
    UsageLedger,
    ModelInfoCache,
    ImageRepo,
    VoiceCallStore,
    Protocol,
):
    """Every app-owned record, behind one interface. SQL implementation: chatlpt.store."""

    async def close(self) -> None: ...
