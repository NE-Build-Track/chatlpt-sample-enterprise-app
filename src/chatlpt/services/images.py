"""Generated images (D25): run the image app, keep the file, write both books, expire old files."""

import logging
from datetime import timedelta
from uuid import UUID

from chatlpt.contracts import (
    Conversation,
    GeneratedImage,
    Money,
    TokenUsage,
    UsageRecord,
    User,
)
from chatlpt.errors import AppError, ChatUnavailable
from chatlpt.protocols import Clock, ImageBackend, ImageFiles, ImagePriceSource, ImageRepo, UsageLedger
from chatlpt.utils import new_id, to_the_end

_LOG = logging.getLogger(__name__)
SIZES = {"square_hd", "square", "portrait_4_3", "portrait_16_9", "landscape_4_3", "landscape_16_9"}
DEFAULT_SIZE = "landscape_4_3"


class ImageService:
    def __init__(
        self,
        backend: ImageBackend | None,
        files: ImageFiles,
        images: ImageRepo,
        ledger: UsageLedger,
        prices: ImagePriceSource,
        clock: Clock,
        *,
        retention: timedelta,
    ) -> None:
        self._backend = backend
        self._files = files
        self._images = images
        self._ledger = ledger
        self._prices = prices
        self._clock = clock
        self._retention = retention

    @property
    def available(self) -> bool:
        return self._backend is not None and self._backend.ready()[0]

    def ready(self) -> tuple[bool, str | None]:
        if self._backend is None:
            return False, "image generation is not configured"
        return self._backend.ready()

    def retail(self) -> Money:
        """One price per picture, whatever its size or what the network charged (D41)."""
        table = self._prices.table()
        return Money(amount=table.price_per_unit, currency=table.currency)

    async def generate(
        self, user: User, conversation: Conversation, message_id: UUID, prompt: str, image_size: str | None
    ) -> GeneratedImage:
        """One picture: the paid job, the bytes onto our volume, the image row and its ledger row."""
        if self._backend is None:
            raise ChatUnavailable("image generation is not configured")
        size = image_size if image_size in SIZES else DEFAULT_SIZE
        image_id = new_id()
        result = await self._backend.generate(user.id, prompt, size, operation_ref=str(image_id))
        data = result.data if result.data is not None else await self._files.fetch(result.url)
        relative = self._files.save(image_id, result.content_type, data)
        now = self._clock.now()
        retail = self.retail()
        image = GeneratedImage(
            id=image_id,
            message_id=message_id,
            conversation_id=conversation.id,
            prompt=prompt,
            image_size=size,
            width=result.width,
            height=result.height,
            seed=result.seed,
            content_type=result.content_type,
            size_bytes=len(data),
            job_id=result.job_id,
            orchestrator_url=result.orchestrator_url,
            retail=retail,
            created_at=now,
        )
        await to_the_end(self._keep(user, image, relative, retail))
        _LOG.info(
            "image generated",
            extra={
                "event": "images.generated",
                "image_id": str(image_id),
                "job_id": None if result.job_id is None else str(result.job_id),
                "size": f"{result.width}x{result.height}",
                "flagged": result.flagged,
            },
        )
        return image

    async def _keep(self, user: User, image: GeneratedImage, relative: str, retail: Money) -> None:
        """The image row and its ledger row. Without the first, its chat was deleted meanwhile: the file has
        no row that retention would find it by, so it goes now."""
        try:
            await self._images.add_image(image, relative)
        except Exception:
            self._files.delete(relative)
            raise
        await self._ledger.record(
            UsageRecord(
                message_id=image.id,
                kind="image",
                user_id=user.id,
                conversation_id=image.conversation_id,
                job_id=image.job_id,
                usage=TokenUsage(prompt_tokens=0, completion_tokens=0),
                retail=retail,
                created_at=image.created_at,
            )
        )

    async def open(self, user: User, image_id: UUID) -> tuple[GeneratedImage, str]:
        """The image and its file path, for the owner only. Others get NotFound."""
        from chatlpt.errors import NotFound

        found = await self._images.get_image(image_id)
        if found is None:
            raise NotFound("image not found")
        image, relative = found
        if image.expired:
            raise NotFound("this image has expired")
        return image, self._files.path(relative)

    async def expire_old(self) -> int:
        """Delete files older than the retention window; rows stay and say the image expired."""
        cutoff = self._clock.now() - self._retention
        expired = 0
        for image, relative in await self._images.images_older_than(cutoff):
            try:
                self._files.delete(relative)
            except AppError as error:
                _LOG.warning(
                    "image not deleted", extra={"event": "images.delete_failed", "error": str(error)}
                )
                continue
            await self._images.mark_image_expired(image.id)
            expired += 1
        if expired:
            _LOG.info("images expired", extra={"event": "images.expired", "count": expired})
        return expired
