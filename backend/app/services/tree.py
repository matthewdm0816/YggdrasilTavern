from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Sequence
from typing import List, Literal, Optional

from sqlalchemy import delete, func, inspect as sa_inspect, select, update
from sqlalchemy.orm import Session, joinedload, load_only, selectinload
from sqlalchemy.sql.base import ExecutableOption

from .. import models, schemas
from .errors import ApplicationError
from .token_counter import count_text_tokens
from .macros import expand_message_content


def get_session_or_404(db: Session, session_id: str) -> models.ChatSession:
    session = db.get(models.ChatSession, session_id)
    if not session:
        raise ApplicationError(status_code=404, detail="Session not found")
    return session


def get_message_or_404(db: Session, message_id: str) -> models.Message:
    message = db.get(models.Message, message_id)
    if not message:
        raise ApplicationError(status_code=404, detail="Message not found")
    return message


def list_messages(db: Session, session_id: str, *, ids: Optional[Sequence[str]] = None) -> List[models.Message]:
    stmt = (
        select(models.Message)
        .options(selectinload(models.Message.generation_run).defer(models.GenerationRun.prompt_snapshot))
        .where(models.Message.session_id == session_id)
        .order_by(models.Message.parent_id.is_not(None), models.Message.sort_order, models.Message.created_at)
    )
    if ids is not None:
        stmt = stmt.where(models.Message.id.in_(ids)).execution_options(populate_existing=True)
    return list(db.scalars(stmt))


def siblings(db: Session, message: models.Message) -> List[models.Message]:
    stmt = (
        select(models.Message)
        .where(models.Message.session_id == message.session_id, models.Message.parent_id == message.parent_id)
        .order_by(models.Message.sort_order, models.Message.created_at)
    )
    if message.parent_id is None:
        stmt = (
            select(models.Message)
            .where(models.Message.session_id == message.session_id, models.Message.parent_id.is_(None))
            .order_by(models.Message.sort_order, models.Message.created_at)
        )
    return list(db.scalars(stmt))


def _next_sort_order(db: Session, session_id: str, parent_id: Optional[str]) -> int:
    stmt = select(func.max(models.Message.sort_order)).where(models.Message.session_id == session_id)
    if parent_id is None:
        stmt = stmt.where(models.Message.parent_id.is_(None))
    else:
        stmt = stmt.where(models.Message.parent_id == parent_id)
    max_order = db.scalar(stmt)
    return int(max_order or 0) + 1


def selected_child(db: Session, parent: models.Message) -> Optional[models.Message]:
    if not parent.selected_child_id:
        return None
    child = db.get(models.Message, parent.selected_child_id)
    if not child or child.session_id != parent.session_id or child.parent_id != parent.id:
        return None
    return child


def _cached_identity_message(db: Session, message_id: str) -> Optional[models.Message]:
    cached = db.identity_map.get(db.identity_key(models.Message, message_id))
    if cached is None:
        return None
    state = sa_inspect(cached)
    if state.expired or state.deleted:
        return None
    return cached


def _walk_active_path(
    session: models.ChatSession,
    messages: Sequence[models.Message],
) -> List[models.Message]:
    by_id = {message.id: message for message in messages if message.session_id == session.id}
    current: Optional[models.Message] = None
    if session.active_root_child_id:
        root = by_id.get(session.active_root_child_id)
        if root is not None and root.parent_id is None:
            current = root

    if current is None:
        current = next(
            (message for message in messages if message.session_id == session.id and message.parent_id is None),
            None,
        )

    path: List[models.Message] = []
    seen: set[str] = set()
    while current is not None and current.id not in seen:
        seen.add(current.id)
        path.append(current)
        if not current.selected_child_id:
            break
        child = by_id.get(current.selected_child_id)
        if child is None or child.parent_id != current.id:
            break
        current = child
    return path


def active_path(
    db: Session,
    session: models.ChatSession,
    *,
    messages: Optional[Sequence[models.Message]] = None,
    options: Sequence[ExecutableOption] = (),
) -> List[models.Message]:
    if messages is not None:
        return _walk_active_path(session, messages)

    if not options and session.active_root_child_id:
        root = _cached_identity_message(db, session.active_root_child_id)
        if root is not None and root.session_id == session.id and root.parent_id is None:
            cached_path: List[models.Message] = []
            seen: set[str] = set()
            current: Optional[models.Message] = root
            complete = True
            while current is not None and current.id not in seen:
                seen.add(current.id)
                cached_path.append(current)
                if not current.selected_child_id:
                    break
                child = _cached_identity_message(db, current.selected_child_id)
                if child is None:
                    complete = False
                    break
                if child.session_id != session.id or child.parent_id != current.id:
                    break
                current = child
            if complete:
                return cached_path

    stmt = (
        select(models.Message)
        .where(models.Message.session_id == session.id)
        .order_by(models.Message.sort_order, models.Message.created_at)
    )
    if options:
        stmt = stmt.options(*options)
    loaded = list(db.scalars(stmt))
    return _walk_active_path(session, loaded)


def active_path_ids(
    db: Session,
    session: models.ChatSession,
    *,
    messages: Optional[Sequence[models.Message]] = None,
) -> List[str]:
    return [message.id for message in active_path(db, session, messages=messages)]


def ancestor_path(
    db: Session,
    message: models.Message,
    *,
    include_self: bool = True,
) -> List[models.Message]:
    """Return the immutable parent chain from the root to ``message``.

    The tree may be loaded from an older database whose foreign-key checks were
    disabled, so fail loudly on a broken cross-session link or a cycle instead
    of silently compiling the wrong conversation history.
    """

    if not include_self and not message.parent_id:
        return []
    if include_self and not message.parent_id:
        return [message]

    by_id: Optional[dict[str, models.Message]] = None

    def resolve_message(message_id: Optional[str]) -> Optional[models.Message]:
        nonlocal by_id
        if not message_id:
            return None
        if by_id is None:
            cached = _cached_identity_message(db, message_id)
            if cached is not None:
                return cached
            by_id = {
                row.id: row
                for row in db.scalars(
                    select(models.Message).where(models.Message.session_id == message.session_id)
                )
            }
            by_id.setdefault(message.id, message)
        found = by_id.get(message_id)
        if found is not None:
            return found
        # Fall back to primary-key lookup only for dangling or cross-session links.
        return db.get(models.Message, message_id)

    reverse_path: List[models.Message] = []
    current: Optional[models.Message] = message if include_self else resolve_message(message.parent_id)
    seen: set[str] = set()
    while current is not None:
        if current.id in seen:
            raise ApplicationError(status_code=409, detail="Message tree contains a parent cycle")
        if current.session_id != message.session_id:
            raise ApplicationError(status_code=409, detail="Message parent belongs to another session")
        seen.add(current.id)
        reverse_path.append(current)
        current = resolve_message(current.parent_id)
    reverse_path.reverse()
    return reverse_path


def _select_path(db: Session, session: models.ChatSession, path: List[models.Message]) -> None:
    if not path:
        return
    root = path[0]
    if root.parent_id is not None or root.session_id != session.id:
        raise ApplicationError(status_code=409, detail="Selected message does not have a valid session root")
    session.active_root_child_id = root.id
    for parent, child in zip(path, path[1:]):
        if child.parent_id != parent.id or child.session_id != session.id:
            raise ApplicationError(status_code=409, detail="Selected message has an invalid ancestor chain")
        parent.selected_child_id = child.id


def select_message(db: Session, message: models.Message) -> models.ChatSession:
    message_id = message.id
    session = get_session_or_404(db, message.session_id)
    try:
        serialize_session_writes(db, session)
        refreshed_message = db.get(models.Message, message_id, populate_existing=True)
        if refreshed_message is None:
            raise ApplicationError(status_code=404, detail="Message not found")
        _select_path(db, session, ancestor_path(db, refreshed_message))
        session.last_activity_at = models.utc_now()
        db.commit()
        db.refresh(session)
        return session
    except Exception:
        db.rollback()
        raise


def select_cached_branch(
    db: Session, session_id: str, request: schemas.BranchSelectionIn,
) -> schemas.BranchSelectionOut | schemas.BranchVersionsRequired:
    session = get_session_or_404(db, session_id)
    msg = models.Message
    try:
        serialize_session_writes(db, session)
        nodes = list(db.scalars(
            select(msg).where(msg.session_id == session_id).options(
                load_only(msg.id, msg.session_id, msg.parent_id, msg.selected_child_id, msg.updated_at),
                joinedload(msg.generation_run).load_only(models.GenerationRun.id, models.GenerationRun.updated_at),
            )
        ))
        by_id = {node.id: node for node in nodes}
        target = by_id.get(request.message_id)
        if target is None:
            raise ApplicationError(status_code=404, detail="Message not found in this session")
        versions = {node.id: node.tree_version for node in nodes}
        if request.known_versions is None and request.tree_revision != schemas.tree_revision(versions):
            db.rollback()
            return schemas.BranchVersionsRequired()
        known = request.known_versions if request.known_versions is not None else versions
        changed_ids = [key for key, version in versions.items() if known.get(key) != version]
        removed_ids = sorted(known.keys() - versions.keys())

        # All parent links are already in the identity map; the existing chain
        # validation also handles older databases with dangling or cyclic links.
        path = ancestor_path(db, target)
        parents = [p for p, child in zip(path, path[1:]) if p.selected_child_id != child.id]
        _select_path(db, session, path)
        session.last_activity_at = models.utc_now()
        db.flush()
        for parent in parents:
            versions[parent.id] = parent.tree_version
        changed = []
        for start in range(0, len(changed_ids), 500):
            changed.extend(list_messages(db, session_id, ids=changed_ids[start:start + 500]))
        result = schemas.BranchSelectionOut(
            session=session,
            active_path_ids=active_path_ids(db, session, messages=nodes),
            tree_revision=schemas.tree_revision(versions),
            selected_children=[schemas.SelectedChildUpdate(
                id=p.id, selected_child_id=p.selected_child_id, updated_at=p.updated_at, tree_version=versions[p.id],
            ) for p in parents],
            changed_messages=changed,
            removed_ids=removed_ids,
        )
        db.commit()
        return result
    except Exception:
        db.rollback()
        raise


def create_message(
    db: Session,
    session: models.ChatSession,
    *,
    parent_id: Optional[str],
    role: str,
    content: str,
    thinking_content: str = "",
    speaker: str = "",
    status: str = "complete",
    select_new: bool = True,
    model: str | None = None,
    commit: bool = True,
) -> models.Message:
    if parent_id:
        parent = get_message_or_404(db, parent_id)
        if parent.session_id != session.id:
            raise ApplicationError(status_code=400, detail="Parent message belongs to another session")

    message = models.Message(
        session_id=session.id,
        parent_id=parent_id,
        role=role,
        content=content,
        thinking_content=thinking_content,
        speaker=speaker,
        status=status,
        token_count=count_text_tokens(expand_message_content(session, content), model),
        thinking_token_count=count_text_tokens(expand_message_content(session, thinking_content), model),
        sort_order=_next_sort_order(db, session.id, parent_id),
    )
    db.add(message)
    db.flush()
    if select_new:
        _select_path(db, session, ancestor_path(db, message))
    session.last_activity_at = models.utc_now()
    if commit:
        db.commit()
        db.refresh(message)
    else:
        db.flush()
    return message


def create_swipe(
    db: Session,
    base_message: models.Message,
    *,
    role: Optional[str],
    content: str,
    thinking_content: str = "",
    speaker: Optional[str],
    status: str = "complete",
    model: str | None = None,
) -> models.Message:
    base_message_id = base_message.id
    session = get_session_or_404(db, base_message.session_id)
    try:
        serialize_session_writes(db, session)
        refreshed_base = db.get(models.Message, base_message_id, populate_existing=True)
        if refreshed_base is None:
            raise ApplicationError(status_code=404, detail="Message not found")
        return create_message(
            db,
            session,
            parent_id=refreshed_base.parent_id,
            role=role or refreshed_base.role,
            content=content,
            thinking_content=thinking_content,
            speaker=refreshed_base.speaker if speaker is None else speaker,
            model=model,
            status=status,
            select_new=True,
        )
    except Exception:
        db.rollback()
        raise


def last_active_message(db: Session, session: models.ChatSession) -> Optional[models.Message]:
    path = active_path(db, session)
    return path[-1] if path else None


def serialize_session_writes(db: Session, session: models.ChatSession) -> None:
    """Take the session's SQLite write lock before reading the tree for a write."""
    db.execute(
        update(models.ChatSession)
        .where(models.ChatSession.id == session.id)
        .values(updated_at=models.ChatSession.updated_at)
    )
    db.refresh(session)


def prepare_tree_mutation(
    db: Session,
    session: models.ChatSession,
    *,
    busy_detail: str = "此会话正在生成消息，请先停止生成，再删除分支或切换消息角色",
) -> None:
    """Serialize SQLite writes before inspecting the tree and generation state."""
    serialize_session_writes(db, session)
    running_message = db.scalar(
        select(models.Message.id).where(
            models.Message.session_id == session.id, models.Message.status == "streaming",
        ).limit(1)
    )
    running_generation = db.scalar(
        select(models.GenerationRun.id).where(
            models.GenerationRun.session_id == session.id, models.GenerationRun.status == "streaming",
        ).limit(1)
    )
    if running_message is not None or running_generation is not None:
        raise ApplicationError(status_code=409, detail=busy_detail)


def _tree_postorder(messages: List[models.Message]) -> tuple[list[models.Message], dict[Optional[str], list[models.Message]]]:
    """Order children before parents without recursion, including inactive roots."""
    by_id = {message.id: message for message in messages}
    children: dict[Optional[str], list[models.Message]] = defaultdict(list)
    for message in messages:
        if message.parent_id is not None and message.parent_id not in by_id:
            raise ApplicationError(status_code=409, detail="消息树包含缺失的父消息或跨会话连接，请先修复消息树")
        children[message.parent_id].append(message)
    remaining_children = {message.id: len(children[message.id]) for message in messages}
    pending = deque(message for message in messages if remaining_children[message.id] == 0)
    postorder: list[models.Message] = []
    while pending:
        message = pending.popleft()
        postorder.append(message)
        if message.parent_id is not None:
            remaining_children[message.parent_id] -= 1
            if remaining_children[message.parent_id] == 0:
                pending.append(by_id[message.parent_id])
    if len(postorder) != len(messages):
        raise ApplicationError(status_code=409, detail="消息树包含循环连接，请先修复消息树")
    return postorder, children


def _replacement_selection(
    selected_id: Optional[str], siblings: list[models.Message], deleted_ids: set[str],
) -> Optional[str]:
    if selected_id not in deleted_ids:
        return selected_id
    selected_index = next((index for index, message in enumerate(siblings) if message.id == selected_id), None)
    if selected_index is None:
        return next((message.id for message in siblings if message.id not in deleted_ids), None)
    # Prefer the previous swipe; when deleting the first swipe, select the next.
    candidates = [*reversed(siblings[:selected_index]), *siblings[selected_index + 1:]]
    return next((message.id for message in candidates if message.id not in deleted_ids), None)


def _delete_tree_messages(
    db: Session,
    session: models.ChatSession,
    postorder: list[models.Message],
    children: dict[Optional[str], list[models.Message]],
    deleted_ids: set[str],
) -> int:
    if not deleted_ids:
        return 0
    session.active_root_child_id = _replacement_selection(session.active_root_child_id, children[None], deleted_ids)
    for message in postorder:
        if message.id not in deleted_ids:
            message.selected_child_id = _replacement_selection(message.selected_child_id, children[message.id], deleted_ids)
    session.last_activity_at = models.utc_now()
    db.flush()
    ordered_ids = [message.id for message in postorder if message.id in deleted_ids]
    # Batches stay below SQLite's legacy parameter limit and retain child-first
    # order so Message.parent_id foreign keys remain valid after every batch.
    for offset in range(0, len(ordered_ids), 500):
        db.execute(delete(models.Message).where(models.Message.id.in_(ordered_ids[offset:offset + 500])))
    return len(deleted_ids)


def delete_message_branch(
    db: Session, message_id: str, *, scope: Literal["swipe", "layer"] = "swipe",
) -> tuple[models.ChatSession, int]:
    try:
        message = get_message_or_404(db, message_id)
        session = get_session_or_404(db, message.session_id)
        prepare_tree_mutation(db, session)
        message = db.get(models.Message, message_id, populate_existing=True)
        if message is None:
            raise ApplicationError(status_code=404, detail="Message not found")
        postorder, children = _tree_postorder(list_messages(db, session.id))
        roots = children[message.parent_id] if scope == "layer" else [message]
        deleted_ids: set[str] = set()
        pending = list(roots)
        while pending:
            current = pending.pop()
            if current.id in deleted_ids:
                continue
            deleted_ids.add(current.id)
            pending.extend(children[current.id])
        count = _delete_tree_messages(db, session, postorder, children, deleted_ids)
        db.commit()
        db.refresh(session)
        return session, count
    except Exception:
        db.rollback()
        raise


def prune_empty_branches(db: Session, session_id: str) -> tuple[models.ChatSession, int]:
    try:
        session = get_session_or_404(db, session_id)
        prepare_tree_mutation(db, session)
        postorder, children = _tree_postorder(list_messages(db, session.id))
        deleted_ids: set[str] = set()
        for message in postorder:
            if (not message.content.strip() and not message.thinking_content.strip()
                    and all(child.id in deleted_ids for child in children[message.id])):
                deleted_ids.add(message.id)
        count = _delete_tree_messages(db, session, postorder, children, deleted_ids)
        db.commit()
        db.refresh(session)
        return session, count
    except Exception:
        db.rollback()
        raise
