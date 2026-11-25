from __future__ import annotations

import asyncio
from typing import Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session, selectinload

from .. import models, schemas
from ..database import get_db
from ..services.copy_names import copy_name
from ..services.live_generations import GenerationManager
from ..services.prompt_builder import apply_context_token_limit, build_context, build_limited_context
from ..services.macros import expand_message_content
from ..services.token_counter import cached_tokens_from_usage, count_text_tokens
from ..services.token_limits import default_token_limits
from ..services.tree import (
    active_path,
    active_path_ids,
    create_message,
    create_swipe,
    delete_message_branch,
    get_message_or_404,
    get_session_or_404,
    last_active_message,
    list_messages,
    prepare_tree_mutation,
    prune_empty_branches,
    select_cached_branch,
    select_message,
    serialize_session_writes,
)
from ._shared import (
    normalize_session_preset_or_422 as _normalize_session_preset_or_422,
    update_model as _update_model,
    validate_session_references as _validate_session_references,
    validate_session_worldbooks as _validate_session_worldbooks,
)

router = APIRouter()

@router.get("/sessions", response_model=List[schemas.SessionOut])
def list_sessions(
    db: Session = Depends(get_db),
    folder_id: Optional[str] = None,
    search: Optional[str] = None,
    pinned: Optional[bool] = None,
    archived: Optional[bool] = None,
) -> List[models.ChatSession]:
    stmt = select(models.ChatSession)
    if folder_id is not None:
        stmt = stmt.where(models.ChatSession.folder_id == folder_id)
    if pinned is not None:
        stmt = stmt.where(models.ChatSession.pinned == pinned)
    if archived is not None:
        stmt = stmt.where(models.ChatSession.archived == archived)
    else:
        # By default, hide archived sessions
        stmt = stmt.where(models.ChatSession.archived == False)
    if search:
        stmt = stmt.where(models.ChatSession.title.ilike(f"%{search}%"))
    stmt = stmt.order_by(models.ChatSession.pinned.desc(), models.ChatSession.last_activity_at.desc())
    return list(db.scalars(stmt))


@router.post("/sessions", response_model=schemas.SessionOut)
def create_session(payload: schemas.SessionCreate, db: Session = Depends(get_db)) -> models.ChatSession:
    data = payload.model_dump()
    defaults = db.get(models.DefaultSessionConfig, "default")
    if defaults:
        data["preset"] = {**defaults.preset, **data.get("preset", {})}
        if not data.get("api_profile_id"):
            data["api_profile_id"] = defaults.api_profile_id
    data["preset"] = _normalize_session_preset_or_422(data.get("preset"))
    _validate_session_references(db, data)
    character = db.get(models.Character, data["character_id"])
    if not character:
        raise HTTPException(status_code=400, detail="Character not found")
    if not data.get("title", "").strip():
        data["title"] = character.name
    _validate_session_worldbooks(db, legacy_worldbook_id=data.get("worldbook_id"), preset=data["preset"])
    if data.get("active_root_child_id") is not None:
        raise HTTPException(status_code=400, detail="A new session cannot select an existing message")
    session = models.ChatSession(**data)
    try:
        db.add(session)
        db.flush()
        character = db.get(models.Character, session.character_id)
        profile = db.get(models.APIProfile, session.api_profile_id) if session.api_profile_id else None
        if character and session.preset.get("auto_greeting", True):
            greetings = [character.first_mes, *list(character.alternate_greetings or [])]
            first_greeting_id: Optional[str] = None
            for greeting in greetings:
                if not isinstance(greeting, str) or not greeting.strip():
                    continue
                message = create_message(
                    db,
                    session,
                    parent_id=None,
                    role="assistant",
                    speaker=character.name,
                    content=greeting,
                    model=profile.model if profile else None,
                    select_new=first_greeting_id is None,
                    commit=False,
                )
                if first_greeting_id is None:
                    first_greeting_id = message.id
            session.active_root_child_id = first_greeting_id
        db.commit()
        db.refresh(session)
    except Exception:
        db.rollback()
        raise
    return session


@router.post("/sessions/{session_id}/copy", response_model=schemas.SessionOut)
def copy_session(session_id: str, db: Session = Depends(get_db)) -> models.ChatSession:
    source = get_session_or_404(db, session_id)
    serialize_session_writes(db, source)
    copied = models.ChatSession(
        title=copy_name(source.title, db.scalars(select(models.ChatSession.title))),
        character_id=source.character_id, api_profile_id=source.api_profile_id,
        worldbook_id=source.worldbook_id, folder_id=source.folder_id, preset=source.preset,
        archived=source.archived, pinned=source.pinned,
    )
    db.add(copied)
    db.flush()

    originals = list_messages(db, source.id)
    messages = {}
    for original in originals:
        data = {
            column.key: getattr(original, column.key)
            for column in models.Message.__table__.columns
            if column.key not in {"id", "session_id", "parent_id", "selected_child_id"}
        }
        if original.status == "streaming":
            data.update(status="interrupted", error="复制时原回复仍在生成，已保留当时的内容。")
        messages[original.id] = models.Message(session_id=copied.id, **data)
    db.add_all(messages.values())
    db.flush()

    # Insert first so every foreign key can point at a message in the copy.
    def copied_id(original_id: str | None) -> str | None:
        return messages[original_id].id if original_id is not None else None

    for original in originals:
        message = messages[original.id]
        message.parent_id = copied_id(original.parent_id)
        message.selected_child_id = copied_id(original.selected_child_id)
    copied.active_root_child_id = copied_id(source.active_root_child_id)
    db.commit()
    db.refresh(copied)
    return copied


@router.patch("/sessions/{session_id}", response_model=schemas.SessionOut)
def update_session(session_id: str, payload: schemas.SessionUpdate, db: Session = Depends(get_db)) -> models.ChatSession:
    session = get_session_or_404(db, session_id)
    data = payload.model_dump(exclude_unset=True)
    if "character_id" in data and data["character_id"] is None:
        raise HTTPException(status_code=422, detail="Chat session 必须保留一个角色")
    if "preset" in data:
        data["preset"] = _normalize_session_preset_or_422(data["preset"])
    _validate_session_references(db, data)
    prospective_preset = data.get("preset", session.preset or {})
    prospective_worldbook_id = data.get("worldbook_id", session.worldbook_id)
    _validate_session_worldbooks(db, legacy_worldbook_id=prospective_worldbook_id, preset=prospective_preset)
    selected_root_id = data.get("active_root_child_id")
    if selected_root_id is not None:
        selected_root = get_message_or_404(db, selected_root_id)
        if selected_root.session_id != session.id or selected_root.parent_id is not None:
            raise HTTPException(status_code=400, detail="Active root message is invalid for this session")
    for key, value in data.items():
        setattr(session, key, value)
    session.last_activity_at = models.utc_now()
    db.commit()
    db.refresh(session)
    return session


def _get_generation_manager(request: Request) -> Optional[GenerationManager]:
    return getattr(request.app.state, "generations", None)


@router.delete("/sessions/{session_id}")
async def delete_session(
    session_id: str,
    db: Session = Depends(get_db),
    manager: Optional[GenerationManager] = Depends(_get_generation_manager),
) -> Dict[str, bool]:
    get_session_or_404(db, session_id)
    if isinstance(manager, GenerationManager):
        db.rollback()
        engine = db.get_bind()
        while True:
            active_runs = [live for live in manager.active(engine) if live.session_id == session_id]
            if not active_runs:
                break
            await asyncio.gather(*(
                manager.stop(live, "cancelled", "Session deleted")
                for live in active_runs
            ))
    try:
        session = get_session_or_404(db, session_id)
        serialize_session_writes(db, session)
        # Clear self-referencing and root pointers before bulk-deleting session rows.
        db.execute(
            update(models.ChatSession)
            .where(models.ChatSession.id == session_id)
            .values(active_root_child_id=None)
            .execution_options(synchronize_session=False)
        )
        db.execute(
            update(models.Message)
            .where(models.Message.session_id == session_id)
            .values(selected_child_id=None, parent_id=None)
            .execution_options(synchronize_session=False)
        )
        db.execute(
            delete(models.GenerationRun)
            .where(models.GenerationRun.session_id == session_id)
            .execution_options(synchronize_session=False)
        )
        db.execute(
            delete(models.Message)
            .where(models.Message.session_id == session_id)
            .execution_options(synchronize_session=False)
        )
        db.execute(
            delete(models.ChatSession)
            .where(models.ChatSession.id == session_id)
            .execution_options(synchronize_session=False)
        )
        db.commit()
        db.expunge_all()
    except Exception:
        db.rollback()
        raise
    return {"ok": True}


@router.get("/sessions/{session_id}/tree", response_model=schemas.SessionTreeOut)
def get_session_tree(session_id: str, db: Session = Depends(get_db)) -> schemas.SessionTreeOut:
    session = get_session_or_404(db, session_id)
    messages = list_messages(db, session.id)
    return schemas.SessionTreeOut(
        session=session,
        messages=messages,
        active_path_ids=active_path_ids(db, session, messages=messages),
    )


@router.get("/sessions/{session_id}/active-path", response_model=List[schemas.MessageOut])
def get_active_path(session_id: str, db: Session = Depends(get_db)) -> List[models.Message]:
    session = get_session_or_404(db, session_id)
    return active_path(
        db,
        session,
        options=(selectinload(models.Message.generation_run).defer(models.GenerationRun.prompt_snapshot),),
    )


@router.post("/sessions/{session_id}/messages", response_model=schemas.MessageOut)
def append_message(session_id: str, payload: schemas.MessageCreate, db: Session = Depends(get_db)) -> models.Message:
    session = get_session_or_404(db, session_id)
    try:
        serialize_session_writes(db, session)
        parent_id = payload.parent_id
        if parent_id is None:
            last = last_active_message(db, session)
            parent_id = last.id if last else None
        if parent_id and get_message_or_404(db, parent_id).status == "streaming":
            raise HTTPException(status_code=409, detail="这条消息还在生成，请等它完成后再接着写")
        return create_message(
            db,
            session,
            parent_id=parent_id,
            role=payload.role,
            speaker=payload.speaker,
            content=payload.content,
            status=payload.status,
            model=session.api_profile.model if session.api_profile else None,
        )
    except Exception:
        db.rollback()
        raise


@router.patch("/messages/{message_id}", response_model=schemas.MessageOut)
def update_message(message_id: str, payload: schemas.MessageUpdate, db: Session = Depends(get_db)) -> models.Message:
    message = get_message_or_404(db, message_id)
    session = get_session_or_404(db, message.session_id)
    if "role" in payload.model_fields_set:
        if payload.role is None:
            raise HTTPException(status_code=422, detail="消息角色不能为空")
        prepare_tree_mutation(db, session)
        message = db.get(models.Message, message_id, populate_existing=True)
        if message is None:
            raise HTTPException(status_code=404, detail="Message not found")
    if message.status == "streaming":
        raise HTTPException(status_code=409, detail="这条消息正在生成，请停止生成后再修改，以免新内容覆盖编辑结果")
    _update_model(message, payload)
    if payload.role is not None and "speaker" not in payload.model_fields_set:
        if payload.role == "assistant":
            message.speaker = session.character.name if session.character else "Assistant"
        elif payload.role == "user":
            message.speaker = str((session.preset or {}).get("user_name") or "User")
        else:
            message.speaker = "System"
    model_name = session.api_profile.model if session.api_profile else None
    message.token_count = count_text_tokens(expand_message_content(session, message.content), model_name)
    message.thinking_token_count = count_text_tokens(expand_message_content(session, message.thinking_content), model_name)
    message.cached_tokens = cached_tokens_from_usage(message.usage)
    db.commit()
    db.refresh(message)
    return message


@router.delete("/messages/{message_id}", response_model=schemas.MessageTreeMutationOut)
def delete_message_endpoint(
    message_id: str,
    scope: Literal["swipe", "layer"] = "swipe",
    db: Session = Depends(get_db),
) -> schemas.MessageTreeMutationOut:
    session, deleted_count = delete_message_branch(db, message_id, scope=scope)
    messages = list_messages(db, session.id)
    return schemas.MessageTreeMutationOut(
        session=session, messages=messages,
        active_path_ids=active_path_ids(db, session, messages=messages), deleted_count=deleted_count,
    )


@router.post("/sessions/{session_id}/prune-empty-branches", response_model=schemas.MessageTreeMutationOut)
def prune_empty_branches_endpoint(session_id: str, db: Session = Depends(get_db)) -> schemas.MessageTreeMutationOut:
    session, deleted_count = prune_empty_branches(db, session_id)
    messages = list_messages(db, session.id)
    return schemas.MessageTreeMutationOut(
        session=session, messages=messages,
        active_path_ids=active_path_ids(db, session, messages=messages), deleted_count=deleted_count,
    )


@router.post("/sessions/{session_id}/select")
def select_session_branch(session_id: str, payload: schemas.BranchSelectionIn, db: Session = Depends(get_db)) -> schemas.BranchSelectionOut | schemas.BranchVersionsRequired:
    return select_cached_branch(db, session_id, payload)


@router.post("/messages/{message_id}/select", response_model=schemas.SessionTreeOut)
def select_message_endpoint(message_id: str, db: Session = Depends(get_db)) -> schemas.SessionTreeOut:
    message = get_message_or_404(db, message_id)
    session = select_message(db, message)
    messages = list_messages(db, session.id)
    return schemas.SessionTreeOut(
        session=session, messages=messages, active_path_ids=active_path_ids(db, session, messages=messages),
    )


@router.post("/messages/{message_id}/swipes", response_model=schemas.SessionTreeOut)
def create_swipe_endpoint(message_id: str, payload: schemas.SwipeCreate, db: Session = Depends(get_db)) -> schemas.SessionTreeOut:
    base = get_message_or_404(db, message_id)
    session = get_session_or_404(db, base.session_id)
    create_swipe(
        db,
        base,
        role=payload.role,
        speaker=payload.speaker,
        content=payload.content,
        thinking_content=payload.thinking_content,
        status=payload.status,
        model=session.api_profile.model if session.api_profile else None,
    )
    messages = list_messages(db, session.id)
    return schemas.SessionTreeOut(
        session=session, messages=messages, active_path_ids=active_path_ids(db, session, messages=messages),
    )


@router.post("/sessions/{session_id}/context/preview", response_model=schemas.ContextPreviewOut)
def context_preview(
    session_id: str,
    payload: Optional[schemas.ContextPreviewRequest] = None,
    db: Session = Depends(get_db),
) -> schemas.ContextPreviewOut:
    session = get_session_or_404(db, session_id)
    requested_profile_id = payload.api_profile_id if payload else None
    profile = db.get(models.APIProfile, requested_profile_id) if requested_profile_id else session.api_profile
    if profile:
        try:
            return build_limited_context(db, session, profile)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    return apply_context_token_limit(
        build_context(db, session),
        model="",
        limits=default_token_limits(),
    )
