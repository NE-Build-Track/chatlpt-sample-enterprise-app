"""The AppStore contract: users, identities, conversations, messages, the ledger, model info."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from chatlpt.contracts import (
    Conversation,
    IssuerIdentity,
    Message,
    ModelInfo,
    Money,
    OAuthIdentity,
    TokenUsage,
    UsageRecord,
    User,
)
from chatlpt.errors import Conflict
from chatlpt.protocols import AppStore
from chatlpt.store import SqlStore

NOW = datetime(2026, 10, 19, 12, 0, tzinfo=UTC)


def user(email: str = "a@example.com") -> User:
    return User(id=uuid4(), email=email, display_name="A", is_admin=False, disabled=False, created_at=NOW)


async def test_users_identities_and_flags(app_store: AppStore) -> None:
    alice = user()
    await app_store.create_user(alice, "hash")
    assert await app_store.user_by_id(alice.id) == alice
    assert await app_store.user_by_email("A@EXAMPLE.COM") == alice
    assert await app_store.password_hash(alice.id) == "hash"
    with pytest.raises(Conflict):
        await app_store.create_user(user(), None)
    await app_store.link_identity(
        alice.id, OAuthIdentity(provider="github", subject="7", email="a@example.com")
    )
    assert await app_store.user_by_identity("github", "7") == alice
    assert await app_store.user_by_identity("google", "7") is None
    await app_store.set_disabled(alice.id, True)
    await app_store.set_admin(alice.id, True)
    loaded = await app_store.user_by_id(alice.id)
    assert loaded is not None and loaded.disabled and loaded.is_admin
    assert [u.id for u in await app_store.list_users()] == [alice.id]


async def test_email_verified_and_a_claim_in_one_step(app_store: AppStore) -> None:
    squat = user("carol@example.com")
    await app_store.create_user(squat, "squatters hash")
    await app_store.set_admin(squat.id, True)
    assert not (await app_store.user_by_id(squat.id)).email_verified  # type: ignore[union-attr]
    owner = user("carol@example.com").model_copy(update={"email_verified": True})
    identity = OAuthIdentity(provider="google", subject="g-carol", email="carol@example.com")
    await app_store.claim_email(squat.id, f"unclaimed+{squat.id}@invalid", owner, identity)
    retired = await app_store.user_by_id(squat.id)
    assert retired is not None and retired.disabled and not retired.is_admin and retired.unclaimed
    assert await app_store.password_hash(squat.id) is None
    assert await app_store.user_by_email("carol@example.com") == owner
    assert await app_store.user_by_identity("google", "g-carol") == owner
    other = user("dave@example.com")
    await app_store.create_user(other, None)
    await app_store.set_email_verified(other.id, True)
    assert (await app_store.user_by_id(other.id)).email_verified  # type: ignore[union-attr]


async def test_conversations_and_messages_round_trip(app_store: AppStore) -> None:
    alice = user()
    await app_store.create_user(alice, None)
    conversation = Conversation(
        id=uuid4(), user_id=alice.id, title="New chat", created_at=NOW, updated_at=NOW
    )
    await app_store.create_conversation(conversation)
    usage = TokenUsage(prompt_tokens=10, completion_tokens=3, reasoning_tokens=1, cached_prompt_tokens=2)
    reply = Message(
        id=uuid4(),
        conversation_id=conversation.id,
        role="assistant",
        content="hi",
        reasoning="think",
        state="complete",
        job_id=uuid4(),
        orchestrator_url="https://o",
        usage=usage,
        retail=Money(amount=Decimal("0.0000140")),
        created_at=NOW + timedelta(seconds=1),
    )
    question = Message(id=uuid4(), conversation_id=conversation.id, role="user", content="q", created_at=NOW)
    await app_store.add_message(question)
    await app_store.add_message(reply)
    assert await app_store.list_messages(conversation.id) == [question, reply]
    await app_store.rename_conversation(conversation.id, "Renamed", NOW + timedelta(minutes=1))
    loaded = await app_store.get_conversation(conversation.id)
    assert (
        loaded is not None and loaded.title == "Renamed" and loaded.updated_at == NOW + timedelta(minutes=1)
    )
    assert [c.id for c in await app_store.list_conversations(alice.id)] == [conversation.id]
    updated = reply.model_copy(update={"content": "hi there"})
    await app_store.update_message(updated)
    assert await app_store.get_message(reply.id) == updated
    await app_store.delete_conversation(conversation.id)
    assert await app_store.get_conversation(conversation.id) is None
    assert await app_store.list_messages(conversation.id) == []


async def test_ledger_totals_are_the_retail_book(app_store: AppStore) -> None:
    alice, bob = user("a@example.com"), user("b@example.com")
    await app_store.create_user(alice, None)
    await app_store.create_user(bob, None)
    conversation_id = uuid4()
    usage = TokenUsage(prompt_tokens=100, completion_tokens=50)

    def record(owner: User, retail: str, at: datetime) -> UsageRecord:
        return UsageRecord(
            message_id=uuid4(),
            user_id=owner.id,
            conversation_id=conversation_id,
            job_id=uuid4(),
            usage=usage,
            retail=Money(amount=Decimal(retail)),
            created_at=at,
        )

    await app_store.record(record(alice, "0.0002", NOW))
    await app_store.record(record(alice, "0.0003", NOW + timedelta(minutes=1)))
    await app_store.record(record(bob, "0.0005", NOW + timedelta(minutes=2)))
    await app_store.record(record(bob, "0.9", NOW + timedelta(days=40)))  # outside the window
    totals = await app_store.totals(alice.id, NOW - timedelta(days=1), NOW + timedelta(days=1))
    assert totals.replies == 2 and totals.prompt_tokens == 200
    assert totals.retail.amount == Decimal("0.0005")
    window = await app_store.records_between(NOW, NOW + timedelta(minutes=2))  # the end is not in it
    assert sorted(x.retail.amount for x in window) == [Decimal("0.0002"), Decimal("0.0003")]
    everyone = await app_store.totals(None, NOW - timedelta(days=1), NOW + timedelta(days=1))
    assert everyone.replies == 3 and everyone.retail.amount == Decimal("0.0010")
    by_user = {
        t.user_id: t for t in await app_store.totals_by_user(NOW - timedelta(days=1), NOW + timedelta(days=1))
    }
    assert by_user[bob.id].retail.amount == Decimal("0.0005")
    per_conversation = await app_store.conversation_totals(conversation_id)
    assert per_conversation.replies == 4 and per_conversation.retail.amount == Decimal("0.9010")


async def test_model_info_cache(app_store: AppStore) -> None:
    info = ModelInfo(
        app="blueclaw/chat/qwen3.8-27b", model_id="Qwen3.8-27B", max_model_len=40960, observed_at=NOW
    )
    assert await app_store.get_model_info(info.app) is None
    await app_store.put_model_info(info)
    assert await app_store.get_model_info(info.app) == info
    await app_store.put_model_info(info.model_copy(update={"max_model_len": 8192}))
    loaded = await app_store.get_model_info(info.app)
    assert loaded is not None and loaded.max_model_len == 8192


async def test_images_round_trip_group_and_expire(app_store: AppStore) -> None:
    from chatlpt.contracts import GeneratedImage

    alice = user("img@example.com")
    await app_store.create_user(alice, None)
    conversation = Conversation(
        id=uuid4(), user_id=alice.id, title="Pictures", created_at=NOW, updated_at=NOW
    )
    await app_store.create_conversation(conversation)
    tool_message = Message(
        id=uuid4(),
        conversation_id=conversation.id,
        role="assistant",
        kind="tool_call",
        content="",
        created_at=NOW,
    )
    await app_store.add_message(tool_message)
    image = GeneratedImage(
        id=uuid4(),
        message_id=tool_message.id,
        conversation_id=conversation.id,
        prompt="a fox",
        image_size="square",
        width=1024,
        height=768,
        seed=5,
        content_type="image/jpeg",
        size_bytes=1234,
        job_id=uuid4(),
        orchestrator_url="https://ai1",
        retail=Money(amount=Decimal("0.003")),
        created_at=NOW,
    )
    await app_store.add_image(image, f"{image.id}.jpg")
    found = await app_store.get_image(image.id)
    assert found is not None and found[0].prompt == "a fox" and found[1] == f"{image.id}.jpg"
    listed = await app_store.list_messages(conversation.id)
    assert listed[0].kind == "tool_call" and [i.id for i in listed[0].images] == [image.id]
    got = await app_store.get_message(tool_message.id)
    assert got is not None and got.images[0].width == 1024
    assert await app_store.images_for_messages([]) == {}
    await app_store.record(
        UsageRecord(
            message_id=image.id,
            kind="image",
            user_id=alice.id,
            conversation_id=conversation.id,
            job_id=image.job_id,
            usage=TokenUsage(prompt_tokens=0, completion_tokens=0),
            retail=Money(amount=Decimal("0.003")),
            created_at=NOW,
        )
    )
    totals = await app_store.conversation_totals(conversation.id)
    assert totals.images == 1 and totals.replies == 0
    other = image.model_copy(update={"id": uuid4()})
    await app_store.add_image(other, f"{other.id}.jpg")
    assert await app_store.images_older_than(NOW) == []
    old = await app_store.images_older_than(NOW + timedelta(days=1))
    assert {i.id for i, _ in old} == {image.id, other.id}
    await app_store.mark_image_expired(image.id)
    expired = await app_store.get_image(image.id)
    assert expired is not None and expired[0].expired
    assert [i.id for i, _ in await app_store.images_older_than(NOW + timedelta(days=1))] == [other.id]
    # deleting the chat names the files left to delete: not one that expired, whose file is gone already
    assert await app_store.delete_conversation(conversation.id) == [f"{other.id}.jpg"]
    assert await app_store.get_image(other.id) is None
    assert await app_store.delete_conversation(conversation.id) == []


async def test_voice_calls_and_their_spoken_messages(app_store: AppStore) -> None:
    from chatlpt.contracts import VoiceCall

    alice = user()
    await app_store.create_user(alice, None)
    conversation = Conversation(id=uuid4(), user_id=alice.id, title="t", created_at=NOW, updated_at=NOW)
    await app_store.create_conversation(conversation)
    call = VoiceCall(
        id=uuid4(),
        user_id=alice.id,
        conversation_id=conversation.id,
        state="starting",
        max_duration_s=120,
        voice="af_heart",
        created_at=NOW,
    )
    await app_store.add_call(call)
    assert await app_store.get_call(call.id) == call
    assert [c.id for c in await app_store.active_calls(alice.id)] == [call.id]
    assert await app_store.active_calls(uuid4()) == []
    ended = call.model_copy(
        update={
            "state": "ended",
            "ending": "funding_stopped",
            "session_id": uuid4(),
            "live_at": NOW,
            "ended_at": NOW + timedelta(seconds=42),
            "first_audio_ms": 900,
            "retail": Money(amount=Decimal("0.042")),
        }
    )
    await app_store.update_call(call.model_copy(update={"state": "live"}))
    assert [c.state for c in await app_store.active_calls(alice.id)] == ["live"]
    await app_store.end_call(ended, None)
    assert await app_store.get_call(call.id) == ended
    assert await app_store.active_calls() == []
    assert await app_store.voice_seconds(alice.id, NOW - timedelta(hours=1)) == 42
    assert await app_store.voice_seconds(alice.id, NOW + timedelta(seconds=1)) == 0
    spoken = Message(
        id=uuid4(),
        conversation_id=conversation.id,
        role="assistant",
        content="The capital of France is Paris.",
        voice_call_id=call.id,
        created_at=NOW,
    )
    await app_store.add_message(spoken)
    cut = spoken.model_copy(update={"content": "The capital of", "finish_reason": "interrupted"})
    await app_store.update_message(cut)
    loaded = await app_store.get_message(spoken.id)
    assert loaded is not None and loaded.voice_call_id == call.id
    assert (loaded.content, loaded.finish_reason) == ("The capital of", "interrupted")
    await app_store.delete_conversation(conversation.id)  # the call's row outlives it, as the ledger does
    assert await app_store.get_call(call.id) == ended


async def test_a_company_account_is_one_user_and_a_user_one_account_per_issuer(app_store: AppStore) -> None:
    ann, bob = user(), user("b@example.com")
    for person in (ann, bob):
        await app_store.create_user(person, None)
    here, there = "https://login.example/realms/" + "r" * 60, "https://other.example"
    first = IssuerIdentity(issuer=here, subject="s-1", email="a@corp.example")
    await app_store.link_issuer(ann.id, first)
    await app_store.link_issuer(ann.id, IssuerIdentity(issuer=there, subject="s-1"))
    assert await app_store.user_by_issuer(here, "s-1") == ann.model_copy(
        update={"company_email": "a@corp.example"}  # shown with the user, wherever they are read
    )
    assert await app_store.issuer_link(ann.id, here) == first
    assert await app_store.user_by_issuer("https://third.example", "s-1") is None  # a subject is per issuer

    await app_store.link_issuer(ann.id, IssuerIdentity(issuer=here, subject="s-2"))  # another account of hers
    assert await app_store.user_by_issuer(here, "s-1") is None
    assert await app_store.user_by_issuer(here, "s-2") == ann
    await app_store.link_issuer(bob.id, IssuerIdentity(issuer=here, subject="s-2"))  # the newest proof wins
    assert await app_store.user_by_issuer(here, "s-2") == bob
    assert await app_store.issuer_link(ann.id, here) is None
    assert await app_store.user_by_issuer(there, "s-1") == ann  # the other issuer's link is untouched

    await app_store.unlink_issuer(bob.id, here)
    assert await app_store.user_by_issuer(here, "s-2") is None


async def test_a_company_user_is_made_with_their_link_or_not_at_all(app_store: AppStore) -> None:
    ann = user("company+1@invalid")
    account = IssuerIdentity(issuer="https://login.example", subject="s-1", email="a@corp.example")
    await app_store.create_company_user(ann, account)
    shown = ann.model_copy(update={"company_email": "a@corp.example"})
    assert await app_store.user_by_issuer(account.issuer, "s-1") == shown
    assert await app_store.user_by_id(ann.id) == shown and await app_store.list_users() == [shown]
    assert await app_store.user_by_email("a@corp.example") is None  # shown, never looked up
    with pytest.raises(Conflict):
        await app_store.create_company_user(user("company+2@invalid"), account)
    assert await app_store.list_users() == [shown]


async def test_a_call_ends_with_its_ledger_row_or_not_at_all(tmp_path: object) -> None:
    from chatlpt.contracts import VoiceCall

    store = await SqlStore.connect(f"sqlite+aiosqlite:///{tmp_path}/store.db")
    try:
        alice = user()
        await store.create_user(alice, None)
        call = VoiceCall(
            id=uuid4(),
            user_id=alice.id,
            conversation_id=uuid4(),
            state="live",
            session_id=uuid4(),
            max_duration_s=120,
            voice="af_heart",
            created_at=NOW,
            live_at=NOW,
        )
        await store.add_call(call)
        retail = Money(amount=Decimal("0.042"))
        ended = call.model_copy(update={"state": "ended", "ended_at": NOW, "retail": retail})
        row = UsageRecord(
            message_id=call.id,
            kind="voice",
            user_id=alice.id,
            conversation_id=call.conversation_id,
            job_id=call.session_id,
            usage=TokenUsage(prompt_tokens=0, completion_tokens=0),
            retail=retail,
            created_at=NOW,
        )
        taken = row.model_copy(update={"message_id": uuid4()})
        await store.record(taken)
        with pytest.raises(IntegrityError):  # the ledger refuses the row
            await store.end_call(ended, taken)
        assert await store.get_call(call.id) == call
        await store.end_call(ended, row)
        assert await store.get_call(call.id) == ended
        assert (await store.conversation_totals(call.conversation_id)).voice_calls == 2
    finally:
        await store.close()
