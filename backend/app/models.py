from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, event, inspect
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def uuid_str() -> str:
    return str(uuid.uuid4())


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        nullable=False,
    )


class APIProfile(TimestampMixin, Base):
    __tablename__ = "api_profiles"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=uuid_str)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    provider_type: Mapped[str] = mapped_column(String(40), nullable=False)
    base_url: Mapped[str] = mapped_column(String(500), nullable=False)
    path_override: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    model: Mapped[str] = mapped_column(String(200), nullable=False)
    # Direct credentials are intentionally write-only at the API layer.  The
    # legacy environment variable remains available for existing profiles, but
    # the desktop UI stores a key here so changing a profile takes effect
    # immediately without restarting the application.
    api_key: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    api_key_env: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    default_params: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    custom_headers: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    excluded_body_params: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    anthropic_prompt_cache: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    input_token_limit: Mapped[int] = mapped_column(Integer, default=262144, nullable=False)
    output_token_limit: Mapped[int] = mapped_column(Integer, default=32768, nullable=False)
    model_catalog: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    models_refreshed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    @property
    def has_api_key(self) -> bool:
        return bool(self.api_key)

    @property
    def custom_header_names(self) -> list[str]:
        return list((self.custom_headers or {}).keys())


class GlobalPromptConfig(TimestampMixin, Base):
    __tablename__ = "global_prompt_config"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default="default")
    prompt_slots: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class TtsSettings(TimestampMixin, Base):
    """One speech configuration in each user's isolated workspace database."""

    __tablename__ = "tts_settings"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default="default")
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    provider: Mapped[str] = mapped_column(String(40), default="minimax", nullable=False)
    endpoint: Mapped[str] = mapped_column(String(1000), default="https://api.minimax.cn/v1/t2a_v2", nullable=False)
    model: Mapped[str] = mapped_column(String(200), default="speech-2.8-hd", nullable=False)
    voice: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    api_key: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    speed: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    volume: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    pitch: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    emotion: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    language_boost: Mapped[str] = mapped_column(String(80), default="auto", nullable=False)
    text_mode: Mapped[str] = mapped_column(String(20), default="dialogue", nullable=False)
    trigger_mode: Mapped[str] = mapped_column(String(20), default="manual", nullable=False)
    instruct_model: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    @property
    def has_api_key(self) -> bool:
        return bool(self.api_key)


class GlobalWorldbookRegexConfig(TimestampMixin, Base):
    """Worldbooks and Regex rules shared by every session of this profile."""

    __tablename__ = "global_worldbook_regex_config"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default="default")
    worldbook_ids: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    regex_rules: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class ImportedResource(TimestampMixin, Base):
    """Source ledger and converted/read-only SillyTavern configuration."""

    __tablename__ = "imported_resources"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(String(80), nullable=False)
    source_key: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_id: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    raw_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    converted: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    warnings: Mapped[list] = mapped_column(JSON, default=list, nullable=False)


class SavedCredential(TimestampMixin, Base):
    """Imported secrets; only metadata may be returned through the API."""

    __tablename__ = "saved_credentials"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    secret_type: Mapped[str] = mapped_column(String(120), nullable=False)
    api_key: Mapped[str] = mapped_column(Text, nullable=False)


class DefaultSessionConfig(TimestampMixin, Base):
    __tablename__ = "default_session_config"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default="default")
    preset: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    api_profile_id: Mapped[Optional[str]] = mapped_column(
        ForeignKey("api_profiles.id", ondelete="SET NULL"), nullable=True,
    )


class Character(TimestampMixin, Base):
    __tablename__ = "characters"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=uuid_str)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    personality: Mapped[str] = mapped_column(Text, default="", nullable=False)
    scenario: Mapped[str] = mapped_column(Text, default="", nullable=False)
    first_mes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    mes_example: Mapped[str] = mapped_column(Text, default="", nullable=False)
    creator_notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    system_prompt: Mapped[str] = mapped_column(Text, default="", nullable=False)
    post_history_instructions: Mapped[str] = mapped_column(Text, default="", nullable=False)
    alternate_greetings: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    tags: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    creator: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    character_version: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    avatar_data_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    avatar_thumbnail_data_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    avatar_original_data_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    avatar_transform: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    raw_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    extensions: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    character_book: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)

    @property
    def import_warnings(self) -> list[str]:
        from .services.worldbook_import import worldbook_import_warnings

        return worldbook_import_warnings(self.character_book)

    sessions: Mapped[list["ChatSession"]] = relationship(back_populates="character")


@event.listens_for(Character, "before_insert")
@event.listens_for(Character, "before_update")
def _persist_character_thumbnail(_mapper, _connection, character: Character) -> None:
    state = inspect(character)
    if state.pending or state.attrs.avatar_data_url.history.has_changes():
        from .services.avatar_thumbnail import thumbnail_data_url

        character.avatar_thumbnail_data_url = thumbnail_data_url(character.avatar_data_url)


class WorldBook(TimestampMixin, Base):
    __tablename__ = "worldbooks"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=uuid_str)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    scan_depth: Mapped[int] = mapped_column(Integer, default=8, nullable=False)
    token_budget: Mapped[int] = mapped_column(Integer, default=4000, nullable=False)
    recursive_scanning: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    max_recursion_steps: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    raw_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)

    entries: Mapped[list["WorldBookEntry"]] = relationship(
        back_populates="worldbook",
        cascade="all, delete-orphan",
        order_by="WorldBookEntry.order",
    )

    @property
    def import_warnings(self) -> list[str]:
        from .services.worldbook_import import worldbook_import_warnings

        return worldbook_import_warnings(self.raw_json)


class WorldBookEntry(TimestampMixin, Base):
    __tablename__ = "worldbook_entries"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=uuid_str)
    worldbook_id: Mapped[str] = mapped_column(ForeignKey("worldbooks.id", ondelete="CASCADE"), nullable=False, index=True)
    uid: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    keys: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    secondary_keys: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    content: Mapped[str] = mapped_column(Text, default="", nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    constant: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    selective: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    order: Mapped[int] = mapped_column(Integer, default=100, nullable=False)
    position: Mapped[str] = mapped_column(String(80), default="after_char", nullable=False)
    depth: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    case_sensitive: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    match_whole_words: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    exclude_recursion: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    prevent_recursion: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    delay_until_recursion: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    raw_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)

    worldbook: Mapped[WorldBook] = relationship(back_populates="entries")


class SessionFolder(TimestampMixin, Base):
    __tablename__ = "session_folders"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=uuid_str)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    parent_id: Mapped[Optional[str]] = mapped_column(ForeignKey("session_folders.id", ondelete="CASCADE"), nullable=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    children: Mapped[list["SessionFolder"]] = relationship(
        back_populates="parent",
        cascade="all, delete-orphan",
        order_by="SessionFolder.sort_order",
    )
    parent: Mapped[Optional["SessionFolder"]] = relationship(remote_side=[id], back_populates="children")
    sessions: Mapped[list["ChatSession"]] = relationship(back_populates="folder")


class ChatSession(TimestampMixin, Base):
    __tablename__ = "sessions"
    __table_args__ = (
        Index("ix_sessions_archived_pinned_last_activity_at", "archived", "pinned", "last_activity_at"),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True, default=uuid_str)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    character_id: Mapped[Optional[str]] = mapped_column(
        ForeignKey("characters.id", ondelete="SET NULL"), nullable=True, index=True
    )
    api_profile_id: Mapped[Optional[str]] = mapped_column(ForeignKey("api_profiles.id", ondelete="SET NULL"), nullable=True)
    worldbook_id: Mapped[Optional[str]] = mapped_column(ForeignKey("worldbooks.id", ondelete="SET NULL"), nullable=True)
    folder_id: Mapped[Optional[str]] = mapped_column(ForeignKey("session_folders.id", ondelete="SET NULL"), nullable=True)
    pinned: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    archived: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    preset: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    active_root_child_id: Mapped[Optional[str]] = mapped_column(
        ForeignKey(
            "messages.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_sessions_active_root_child_id_messages",
        ),
        nullable=True,
        index=True,
    )
    last_activity_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)

    character: Mapped[Optional[Character]] = relationship(back_populates="sessions")
    api_profile: Mapped[Optional[APIProfile]] = relationship()
    worldbook: Mapped[Optional[WorldBook]] = relationship()
    folder: Mapped[Optional[SessionFolder]] = relationship(back_populates="sessions")
    messages: Mapped[list["Message"]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        foreign_keys="Message.session_id",
    )
    generation_runs: Mapped[list["GenerationRun"]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        foreign_keys="GenerationRun.session_id",
    )


class Message(TimestampMixin, Base):
    __tablename__ = "messages"
    __table_args__ = (
        Index("ix_messages_session_id_parent_id_sort_order", "session_id", "parent_id", "sort_order"),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True, default=uuid_str)
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False)
    parent_id: Mapped[Optional[str]] = mapped_column(ForeignKey("messages.id"), nullable=True, index=True)
    selected_child_id: Mapped[Optional[str]] = mapped_column(
        ForeignKey("messages.id", ondelete="SET NULL", name="fk_messages_selected_child_id_messages"),
        nullable=True,
        index=True,
    )
    role: Mapped[str] = mapped_column(String(40), nullable=False)
    speaker: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    content: Mapped[str] = mapped_column(Text, default="", nullable=False)
    thinking_content: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(40), default="complete", nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    thinking_token_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cached_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    provider_metadata: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    usage: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    session: Mapped[ChatSession] = relationship(back_populates="messages", foreign_keys=[session_id])
    parent: Mapped[Optional["Message"]] = relationship(
        remote_side=[id], back_populates="children", foreign_keys=[parent_id]
    )
    children: Mapped[list["Message"]] = relationship(
        back_populates="parent",
        cascade="all, delete-orphan",
        order_by="Message.sort_order",
        foreign_keys=[parent_id],
    )
    generation_run: Mapped[Optional["GenerationRun"]] = relationship(
        back_populates="output_message",
        foreign_keys="GenerationRun.output_message_id",
        uselist=False,
    )

    @property
    def tree_version(self) -> str:
        # SQLite reads UTC datetimes back without tzinfo. A just-flushed row
        # must have the same version as the next request's freshly loaded row.
        stamp = self.updated_at.replace(tzinfo=None).isoformat()
        run = self.generation_run
        if run is not None:
            stamp += f"|{run.id}|{run.updated_at.replace(tzinfo=None).isoformat()}"
        return hashlib.blake2s(stamp.encode(), digest_size=12).hexdigest()


class GenerationRun(TimestampMixin, Base):
    __tablename__ = "generation_runs"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=uuid_str)
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    base_message_id: Mapped[Optional[str]] = mapped_column(
        ForeignKey("messages.id", ondelete="SET NULL"), nullable=True, index=True
    )
    output_message_id: Mapped[Optional[str]] = mapped_column(
        ForeignKey("messages.id", ondelete="SET NULL"), nullable=True, unique=True
    )
    api_profile_id: Mapped[Optional[str]] = mapped_column(ForeignKey("api_profiles.id", ondelete="SET NULL"), nullable=True)
    profile_name: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    provider_type: Mapped[str] = mapped_column(String(40), nullable=False)
    base_url: Mapped[str] = mapped_column(String(500), default="", nullable=False)
    model: Mapped[str] = mapped_column(String(200), nullable=False)
    parameters: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    prompt_snapshot: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    prompt_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(40), default="streaming", nullable=False, index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, nullable=False)
    first_token_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_seconds: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    usage: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    usage_source: Mapped[str] = mapped_column(String(40), default="estimated", nullable=False)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cached_input_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    tokens_per_second: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    session: Mapped[ChatSession] = relationship(back_populates="generation_runs", foreign_keys=[session_id])
    base_message: Mapped[Optional[Message]] = relationship(foreign_keys=[base_message_id])
    output_message: Mapped[Optional[Message]] = relationship(
        back_populates="generation_run",
        foreign_keys=[output_message_id],
    )
    api_profile: Mapped[Optional[APIProfile]] = relationship(foreign_keys=[api_profile_id])
