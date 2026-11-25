from __future__ import annotations

import re
from copy import deepcopy
from dataclasses import dataclass, replace
from functools import cached_property
from typing import Iterable, List, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from .. import models, schemas
from .prompt_config import (
    apply_outgoing_regex,
    global_prompt_state,
    global_worldbook_regex_state,
)
from .token_counter import count_text_tokens
from .token_limits import ResolvedTokenLimits, resolve_profile_token_limits
from .tree import active_path
from .worldbook_import import iter_worldbook_entries, normalize_worldbook_entry, normalize_worldbook_settings, worldbook_import_warnings
from .macros import expand_macros


DEFAULT_SYSTEM = (
    "You are participating in an immersive roleplay webchat. "
    "Stay in character, respect the established scene, and continue naturally from the conversation history."
)

TTS_TAG_INSTRUCTION = (
    "For text-to-speech, wrap only the character's actually spoken dialogue in complete "
    "<tts>...</tts> tags. Keep narration, actions, descriptions, and thoughts outside these tags. "
    "Use a separate complete <tts>...</tts> block for each spoken passage, with no tag attributes. "
    "The tags are formatting instructions and must not be spoken aloud."
)


@dataclass
class LoreCandidate:
    id: str
    worldbook_id: str
    keys: List[str]
    secondary_keys: List[str]
    content: str
    enabled: bool = True
    constant: bool = False
    selective: bool = False
    order: int = 100
    position: str = "after_char"
    depth: Optional[int] = None
    case_sensitive: bool = False
    match_whole_words: bool = False
    exclude_recursion: bool = False
    prevent_recursion: bool = False
    delay_until_recursion: int = 0
    activation_reason: str = "message"
    recursion_step: int = 0
    triggered_by: tuple[tuple[str, str], ...] = ()


def _candidate_from_entry(entry: models.WorldBookEntry) -> LoreCandidate:
    return LoreCandidate(
        id=entry.id,
        worldbook_id=entry.worldbook_id,
        keys=list(entry.keys or []),
        secondary_keys=list(entry.secondary_keys or []),
        content=entry.content,
        enabled=entry.enabled,
        constant=entry.constant,
        selective=entry.selective,
        order=entry.order,
        position=entry.position,
        depth=entry.depth,
        case_sensitive=entry.case_sensitive,
        match_whole_words=entry.match_whole_words,
        exclude_recursion=entry.exclude_recursion,
        prevent_recursion=entry.prevent_recursion,
        delay_until_recursion=entry.delay_until_recursion,
    )


def _candidates_from_character_book(character: Optional[models.Character | PromptCharacter]) -> List[LoreCandidate]:
    if not character or not character.character_book:
        return []
    candidates: List[LoreCandidate] = []
    for idx, raw in enumerate(iter_worldbook_entries(character.character_book)):
        normalized, _warnings = normalize_worldbook_entry(raw)
        candidates.append(
            LoreCandidate(
                id=f"character_book:{idx}",
                worldbook_id=f"character:{character.id}",
                **normalized,
            )
        )
    return candidates


_WORLDBOOK_REGEX_KEY = re.compile(r"/(.+)/([gims]*)")


def _regex_parts(key: str) -> Optional[tuple[str, int]]:
    match = _WORLDBOOK_REGEX_KEY.fullmatch(key)
    if not match:
        return None
    pattern, flags_text = match.groups()
    flags = 0
    if "i" in flags_text:
        flags |= re.IGNORECASE
    if "m" in flags_text:
        flags |= re.MULTILINE
    if "s" in flags_text:
        flags |= re.DOTALL
    return pattern, flags


_ASCII_CASE_MAP = str.maketrans(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZİıſK",
    "abcdefghijklmnopqrstuvwxyziisk",
)


@dataclass
class _ScanText:
    text: str

    @cached_property
    def ascii_folded(self) -> str:
        # Length-preserving: offsets can be checked against the original Unicode text.
        return self.text.translate(_ASCII_CASE_MAP)

    @cached_property
    def lower(self) -> str:
        return self.text.lower()


def _match_key(key: str, scan: _ScanText, *, case_sensitive: bool, whole_words: bool) -> bool:
    if not key:
        return False
    regex = _regex_parts(key)
    if regex:
        pattern, flags = regex
        if not case_sensitive:
            flags |= re.IGNORECASE
        return re.search(pattern, scan.text, flags) is not None

    if whole_words:
        flags = 0 if case_sensitive else re.IGNORECASE
        pattern = re.compile(rf"\b{re.escape(key)}\b", flags)
        if case_sensitive or key.lower() == key.upper() == key:
            haystack, needle = scan.text, key
        elif key.isascii() or all(c.isascii() or c.lower() == c.upper() == c for c in key):
            # Python's Unicode IGNORECASE also pairs ASCII letters with İ, ı, ſ and K.
            haystack, needle = scan.ascii_folded, key.lower()
        else:
            return pattern.search(scan.text) is not None
        # The leading word boundary prevents re from skipping to a literal prefix.
        # Check boundaries at literal hits. For common fragments inside larger
        # words, hand the remaining dense search back to the native regex loop.
        start = 0
        for _ in range(8):
            pos = haystack.find(needle, start)
            if pos < 0:
                return False
            if pattern.match(scan.text, pos):
                return True
            start = pos + 1
        return pattern.search(scan.text, start) is not None
    if case_sensitive:
        return key in scan.text
    return key.lower() in scan.lower


def _validate_candidate_regex_keys(
    keys: List[str],
    *,
    worldbook_id: str,
    entry_id: str,
    case_sensitive: bool,
    diagnostics: Optional[List[schemas.PromptDiagnostic]],
) -> List[str]:
    valid_keys: List[str] = []
    for key in keys:
        regex = _regex_parts(key)
        if regex is not None:
            pattern, flags = regex
            if not case_sensitive:
                flags |= re.IGNORECASE
            try:
                re.compile(pattern, flags)
            except re.error as exc:
                if diagnostics is None:
                    raise
                diagnostics.append(
                    schemas.PromptDiagnostic(
                        level="error",
                        code="invalid_worldbook_regex",
                        message=(
                            f"Worldbook '{worldbook_id}' entry '{entry_id}' has invalid regex key "
                            f"{key!r}: {exc}"
                        ),
                        rule_id=f"{worldbook_id}:{entry_id}",
                    )
                )
                continue
        valid_keys.append(key)
    return valid_keys


def _prepare_worldbooks_for_scan(
    worldbooks: Sequence[LoadedWorldBook],
    diagnostics: Optional[List[schemas.PromptDiagnostic]],
) -> List[LoadedWorldBook]:
    prepared: List[LoadedWorldBook] = []
    for book in worldbooks:
        candidates: List[LoreCandidate] = []
        for candidate in book.candidates:
            if not candidate.enabled or candidate.constant:
                candidates.append(candidate)
                continue
            valid_keys = _validate_candidate_regex_keys(
                candidate.keys,
                worldbook_id=candidate.worldbook_id,
                entry_id=candidate.id,
                case_sensitive=candidate.case_sensitive,
                diagnostics=diagnostics,
            )
            valid_secondary = (
                _validate_candidate_regex_keys(
                    candidate.secondary_keys,
                    worldbook_id=candidate.worldbook_id,
                    entry_id=candidate.id,
                    case_sensitive=candidate.case_sensitive,
                    diagnostics=diagnostics,
                )
                if candidate.selective
                else candidate.secondary_keys
            )
            if valid_keys != candidate.keys or valid_secondary != candidate.secondary_keys:
                candidate = replace(candidate, keys=valid_keys, secondary_keys=valid_secondary)
            candidates.append(candidate)
        prepared.append(replace(book, candidates=tuple(candidates)))
    return prepared


def _matches_any(keys: Iterable[str], text: _ScanText, candidate: LoreCandidate) -> bool:
    return any(
        _match_key(
            key,
            text,
            case_sensitive=candidate.case_sensitive,
            whole_words=candidate.match_whole_words,
        )
        for key in keys
    )


def activate_lore(
    candidates: Iterable[LoreCandidate],
    messages: List[models.Message | PromptMessage],
    *,
    scan_depth: int,
    budget: int,
    recursive_scanning: bool = False,
    max_recursion_steps: int = 0,
    diagnostics: Optional[List[schemas.PromptDiagnostic]] = None,
) -> List[LoreCandidate]:
    return activate_lore_books((LoadedWorldBook(
        id="single-book", scan_depth=scan_depth, token_budget=budget, candidates=tuple(candidates),
        recursive_scanning=recursive_scanning, max_recursion_steps=max_recursion_steps,
    ),), messages, diagnostics=diagnostics)


def _lore_matches(candidate: LoreCandidate, text: _ScanText) -> bool:
    return candidate.constant or (
        _matches_any(candidate.keys, text, candidate)
        and (not candidate.selective or _matches_any(candidate.secondary_keys, text, candidate))
    )


def _lore_triggers(candidate: LoreCandidate, scan: _ScanText, chat_length: int, sources: List[LoreCandidate]) -> tuple[tuple[str, str], ...]:
    """Attribute matched spans, including regular expressions crossing source boundaries."""
    if candidate.constant or not sources:
        return ()
    end = chat_length
    ranges = []
    for source in sources:
        start = end + 1
        end = start + len(source.content)
        ranges.append((start, end, source))
    matched = set()
    keys = candidate.keys + (candidate.secondary_keys if candidate.selective else [])
    for key in keys:
        if not _match_key(key, scan, case_sensitive=candidate.case_sensitive, whole_words=candidate.match_whole_words):
            continue
        regex = _regex_parts(key)
        pattern, flags = regex if regex else (re.escape(key), 0)
        if not regex and candidate.match_whole_words:
            pattern = rf"\b{pattern}\b"
        if not candidate.case_sensitive:
            flags |= re.IGNORECASE
        # _match_key already validated this expression against this same text.
        for match in re.finditer(pattern, scan.text, flags):
            for start, end, source in ranges:
                overlaps = match.start() < end and match.end() > start
                zero_width_at_source = match.start() == match.end() and start <= match.start() <= end
                if overlaps or zero_width_at_source:
                    matched.add((source.worldbook_id, source.id))
    return tuple((source.worldbook_id, source.id) for source in sources if (source.worldbook_id, source.id) in matched)


def activate_lore_books(
    worldbooks: Sequence[LoadedWorldBook],
    messages: List[models.Message | PromptMessage],
    *,
    diagnostics: Optional[List[schemas.PromptDiagnostic]] = None,
) -> List[LoreCandidate]:
    """Scan a shared recursion pool while retaining each book's limits and budget."""
    worldbooks = _prepare_worldbooks_for_scan(worldbooks, diagnostics)
    activated: List[LoreCandidate] = []
    accepted: set[tuple[str, str]] = set()
    used = {book.id: 0 for book in worldbooks}
    pool: List[LoreCandidate] = []
    chat_cache: dict[int, _ScanText] = {}
    records = [(book, candidate) for book in worldbooks for candidate in sorted(book.candidates, key=lambda item: item.order)
               if candidate.enabled and candidate.content.strip()]
    levels = sorted({candidate.delay_until_recursion for book, candidate in records
                     if book.recursive_scanning and candidate.delay_until_recursion > 0})
    current_level = levels.pop(0) if levels else 0
    step = 0
    while True:
        donors: List[LoreCandidate] = []
        eligible = False
        # The pool only grows between passes, so join it once per pass and depth.
        pool_text = "".join("\n" + source.content for source in pool)
        scan_cache: dict[int, _ScanText] = {}
        for book, candidate in records:
            identity = (candidate.worldbook_id, candidate.id)
            if identity in accepted:
                continue
            if book.max_recursion_steps > 0 and step >= book.max_recursion_steps:
                continue
            if step > 0 and (not book.recursive_scanning or candidate.exclude_recursion):
                continue
            eligible = True
            if candidate.delay_until_recursion and (step == 0 or candidate.delay_until_recursion > current_level):
                continue
            depth = candidate.depth if candidate.depth is not None else book.scan_depth
            if depth not in chat_cache:
                selected = messages[-depth:] if depth > 0 else []
                chat_cache[depth] = _ScanText("\n".join(f"{message.speaker or message.role}: {message.content}" for message in selected))
            chat_text = chat_cache[depth]
            if depth not in scan_cache:
                scan_cache[depth] = _ScanText(chat_text.text + pool_text) if pool_text else chat_text
            scan = scan_cache[depth]
            if not _lore_matches(candidate, scan):
                continue
            size = count_text_tokens(candidate.content)
            if book.token_budget > 0 and used[book.id] + size > book.token_budget:
                continue
            triggers = _lore_triggers(candidate, scan, len(chat_text.text), pool) if step > 0 else ()
            reason = ("recursion" if step > 0 and not _lore_matches(candidate, chat_text) else
                      "recursion_delay" if step > 0 else "constant" if candidate.constant else "message")
            result = replace(candidate, activation_reason=reason, recursion_step=step, triggered_by=triggers)
            activated.append(result)
            accepted.add(identity)
            used[book.id] += size
            if book.recursive_scanning and not candidate.prevent_recursion:
                donors.append(result)
        # A pass sees only earlier passes; same-pass order cannot create extra depth.
        pool.extend(donors)
        if not eligible:
            break
        if not donors:
            if not levels:
                break
            current_level = levels.pop(0)
        step += 1
    return activated


@dataclass(frozen=True)
class PromptMessage:
    id: str
    role: str
    speaker: str
    content: str


@dataclass(frozen=True)
class PromptCharacter:
    id: str
    name: str
    description: str
    personality: str
    scenario: str
    first_mes: str
    mes_example: str
    system_prompt: str
    post_history_instructions: str
    alternate_greetings: tuple[str, ...]
    character_book: Optional[dict]


@dataclass(frozen=True)
class LoadedWorldBook:
    id: str
    scan_depth: int
    token_budget: int
    candidates: tuple[LoreCandidate, ...]
    recursive_scanning: bool = False
    max_recursion_steps: int = 0


@dataclass(frozen=True)
class PromptInputs:
    character: Optional[PromptCharacter]
    preset: dict
    path: tuple[PromptMessage, ...]
    worldbook_ids: tuple[str, ...]
    worldbooks: tuple[LoadedWorldBook, ...]
    regex_rules: tuple[schemas.RegexRule, ...]
    worldbook_regex_config_error: Optional[str]
    slots: tuple[schemas.PromptSlot, ...]
    prompt_config_revision: int
    prompt_config_error: Optional[str]
    tts_tag_instruction: bool = False


def load_context_inputs(
    db: Session,
    session: models.ChatSession,
    path_override: Optional[List[models.Message]] = None,
) -> PromptInputs:
    """Read every database-backed input once before prompt compilation."""

    source_character = session.character
    character = (
        PromptCharacter(
            id=source_character.id,
            name=source_character.name,
            description=source_character.description,
            personality=source_character.personality,
            scenario=source_character.scenario,
            first_mes=source_character.first_mes,
            mes_example=source_character.mes_example,
            system_prompt=source_character.system_prompt,
            post_history_instructions=source_character.post_history_instructions,
            alternate_greetings=tuple(source_character.alternate_greetings or []),
            character_book=deepcopy(source_character.character_book),
        )
        if source_character is not None
        else None
    )
    preset = deepcopy(session.preset or {})
    source_path = path_override if path_override is not None else active_path(db, session)
    path = tuple(
        PromptMessage(id=message.id, role=message.role, speaker=message.speaker, content=message.content)
        for message in source_path
    )
    # Worldbooks and Regex rules are global; legacy session values are no longer read.
    worldbook_ids, regex_rules, _, _, worldbook_regex_config_error = global_worldbook_regex_state(db)
    worldbooks_by_id = {
        worldbook.id: worldbook
        for worldbook in db.scalars(
            select(models.WorldBook)
            .options(selectinload(models.WorldBook.entries))
            .where(models.WorldBook.id.in_(worldbook_ids))
        )
    } if worldbook_ids else {}
    worldbooks: list[LoadedWorldBook] = []
    for worldbook_id in worldbook_ids:
        worldbook = worldbooks_by_id.get(worldbook_id)
        if worldbook is None:
            continue
        worldbooks.append(
            LoadedWorldBook(
                id=worldbook.id,
                scan_depth=worldbook.scan_depth,
                token_budget=worldbook.token_budget,
                candidates=tuple(_candidate_from_entry(entry) for entry in worldbook.entries),
                recursive_scanning=worldbook.recursive_scanning,
                max_recursion_steps=worldbook.max_recursion_steps,
            )
        )
    slots, prompt_config_revision, _, prompt_config_error = global_prompt_state(db)
    tts_settings = db.get(models.TtsSettings, "default")
    return PromptInputs(
        character=character,
        preset=preset,
        path=path,
        worldbook_ids=tuple(worldbook_ids),
        worldbooks=tuple(worldbooks),
        regex_rules=tuple(rule.model_copy(deep=True) for rule in regex_rules),
        worldbook_regex_config_error=worldbook_regex_config_error,
        slots=tuple(slot.model_copy(deep=True) for slot in slots),
        prompt_config_revision=prompt_config_revision,
        prompt_config_error=prompt_config_error,
        tts_tag_instruction=bool(
            tts_settings
            and tts_settings.enabled
            and tts_settings.text_mode == "tags"
            and tts_settings.instruct_model
        ),
    )


def compile_context(inputs: PromptInputs) -> schemas.ContextPreviewOut:
    """Compile a prompt from captured inputs without querying or mutating storage."""

    character = inputs.character
    preset = inputs.preset
    user_name = str(preset.get("user_name") or "User")
    path = list(inputs.path)
    # Scan expanded copies; persisted history and the later prompt pass stay raw.
    scan_path = [replace(message, content=expand_macros(message.content, character, user_name)) for message in path]
    diagnostics: List[schemas.PromptDiagnostic] = []
    if inputs.worldbook_regex_config_error:
        diagnostics.append(
            schemas.PromptDiagnostic(
                level="error",
                code="invalid_global_worldbook_regex_config",
                message=inputs.worldbook_regex_config_error,
            )
        )

    scan_books: List[LoadedWorldBook] = []
    loaded_worldbook_ids: List[str] = []
    worldbooks_by_id = {worldbook.id: worldbook for worldbook in inputs.worldbooks}
    for worldbook_id in inputs.worldbook_ids:
        worldbook = worldbooks_by_id.get(worldbook_id)
        if worldbook is None:
            diagnostics.append(
                schemas.PromptDiagnostic(
                    level="error",
                    code="missing_worldbook",
                    message=f"Worldbook '{worldbook_id}' does not exist",
                )
            )
            continue
        loaded_worldbook_ids.append(worldbook.id)
        scan_books.append(worldbook)
    if character and character.character_book:
        scan_books.append(LoadedWorldBook(
            id=f"character:{character.id}", candidates=tuple(_candidates_from_character_book(character)),
            **normalize_worldbook_settings(character.character_book),
        ))
        diagnostics.extend(schemas.PromptDiagnostic(level="warning", code="character_worldbook_import", message=warning)
                           for warning in worldbook_import_warnings(character.character_book))
    # Recursive scans use the same expanded content that will enter the prompt.
    scan_books = [replace(book, candidates=tuple(replace(
        item, content=expand_macros(item.content, character, user_name),
        keys=[expand_macros(key, character, user_name) for key in item.keys],
        secondary_keys=[expand_macros(key, character, user_name) for key in item.secondary_keys],
    ) for item in book.candidates)) for book in scan_books]
    activated_lore = activate_lore_books(scan_books, scan_path, diagnostics=diagnostics)
    activated_lore.sort(key=lambda item: (item.order, item.worldbook_id, item.id))

    lore_before = [item.content for item in activated_lore if item.position in {"before_char", "before_char_defs", "0"}]
    lore_after = [item.content for item in activated_lore if item.position not in {"before_char", "before_char_defs", "0"}]
    original_system = str(preset.get("system_prompt") or DEFAULT_SYSTEM)

    slots = inputs.slots
    prompt_config_revision = inputs.prompt_config_revision
    if inputs.prompt_config_error:
        diagnostics.append(
            schemas.PromptDiagnostic(
                level="error",
                code="invalid_global_prompt_config",
                message=inputs.prompt_config_error,
            )
        )
    regex_rules = list(inputs.regex_rules)

    compiled_blocks: List[schemas.CompiledPromptBlock] = []

    def source_content(slot: schemas.PromptSlot) -> tuple[str, str]:
        if slot.kind == "main":
            if character and character.system_prompt:
                return character.system_prompt, "character.system_prompt"
            if preset.get("system_prompt"):
                return original_system, "session.system_prompt"
            return original_system, "default.main_prompt"
        if slot.kind == "world_before":
            return _world_info_text(lore_before, character, user_name), "worldbooks.before"
        if slot.kind == "char_description":
            value = f"Description:\n{character.description}" if character and character.description else ""
            return value, "character.description"
        if slot.kind == "char_personality":
            value = f"Personality:\n{character.personality}" if character and character.personality else ""
            return value, "character.personality"
        if slot.kind == "scenario":
            value = f"Scenario:\n{character.scenario}" if character and character.scenario else ""
            return value, "character.scenario"
        if slot.kind == "examples":
            value = f"Example dialogue:\n{character.mes_example}" if character and character.mes_example else ""
            return value, "character.mes_example"
        if slot.kind == "pre_history":
            value = str(preset.get("pre_history_instruction") or preset.get("pre_history_instructions") or "")
            return value, "session.pre_history_instruction"
        if slot.kind == "world_after":
            return _world_info_text(lore_after, character, user_name), "worldbooks.after"
        if slot.kind == "post_history":
            value = character.post_history_instructions if character else ""
            return value, "character.post_history_instructions"
        return slot.content or "", "global.custom_prompt"

    for slot in slots:
        if not slot.enabled:
            continue
        if slot.kind == "history":
            for message in path:
                if message.role not in {"user", "assistant"}:
                    continue
                content = expand_macros(message.content, character, user_name)
                transformed, regex_diagnostics = apply_outgoing_regex(content, regex_rules)
                diagnostics.extend(_diagnostics_for_slot(regex_diagnostics, slot.id))
                if not transformed.strip():
                    continue
                compiled_blocks.append(
                    schemas.CompiledPromptBlock(
                        slot_id=slot.id,
                        slot_kind=slot.kind,
                        slot_name=slot.name,
                        source=f"message:{message.id}",
                        role=message.role,
                        content=transformed,
                        token_count=count_text_tokens(transformed),
                        is_history=True,
                        message_id=message.id,
                        speaker=message.speaker,
                    )
                )
            continue

        raw_content, source = source_content(slot)
        if slot.content is not None:
            raw_content = slot.content
            source = f"{source}.override"
        content = expand_macros(raw_content, character, user_name, original_system)
        transformed, regex_diagnostics = apply_outgoing_regex(content, regex_rules)
        diagnostics.extend(_diagnostics_for_slot(regex_diagnostics, slot.id))
        if not transformed.strip():
            continue
        compiled_blocks.append(
            schemas.CompiledPromptBlock(
                slot_id=slot.id,
                slot_kind=slot.kind,
                slot_name=slot.name,
                source=source,
                role=slot.role,
                content=transformed,
                token_count=count_text_tokens(transformed),
            )
        )
    if inputs.tts_tag_instruction:
        compiled_blocks.append(
            schemas.CompiledPromptBlock(
                slot_id="tts.tag_instruction",
                slot_kind="custom",
                slot_name="TTS 朗读标签说明",
                source="tts.settings",
                role="system",
                content=TTS_TAG_INSTRUCTION,
                token_count=count_text_tokens(TTS_TAG_INSTRUCTION),
            )
        )
    compat_system, compat_messages = _compat_context(compiled_blocks)
    estimated_input_tokens = sum(block.token_count + 4 for block in compiled_blocks)
    return schemas.ContextPreviewOut(
        system=compat_system,
        messages=compat_messages,
        activated_lore=[
            schemas.ActivatedLore(
                id=item.id,
                worldbook_id=item.worldbook_id,
                order=item.order,
                position=item.position,
                content=item.content,
                keys=item.keys,
                activation_reason=item.activation_reason,
                recursion_step=item.recursion_step,
                triggered_by=[schemas.LoreTrigger(worldbook_id=book_id, id=entry_id)
                              for book_id, entry_id in item.triggered_by],
            )
            for item in activated_lore
        ],
        compiled_blocks=compiled_blocks,
        diagnostics=diagnostics,
        worldbook_ids=loaded_worldbook_ids,
        prompt_config_revision=prompt_config_revision,
        estimated_input_tokens=estimated_input_tokens,
    )

def build_context(
    db: Session,
    session: models.ChatSession,
    path_override: Optional[List[models.Message]] = None,
) -> schemas.ContextPreviewOut:
    """Compatibility entry point used by the API and existing callers."""

    return compile_context(load_context_inputs(db, session, path_override))


def build_limited_context(
    db: Session,
    session: models.ChatSession,
    profile: models.APIProfile,
    *,
    path_override: Optional[List[models.Message]] = None,
) -> schemas.ContextPreviewOut:
    limits = resolve_profile_token_limits(profile)
    return apply_context_token_limit(
        build_context(db, session, path_override=path_override),
        model=profile.model,
        limits=limits,
    )


def apply_context_token_limit(
    context: schemas.ContextPreviewOut,
    *,
    model: str,
    limits: ResolvedTokenLimits,
) -> schemas.ContextPreviewOut:
    """Keep fixed prompt blocks and the newest contiguous history suffix.

    The operation only trims the compiled copy of the currently selected tree
    path. It never mutates messages or branch selection in the database.
    """

    blocks = [
        block.model_copy(update={"token_count": count_text_tokens(block.content, model)})
        for block in context.compiled_blocks
    ]
    costs = [block.token_count + 4 for block in blocks]
    total = sum(costs)
    history_indices = [index for index, block in enumerate(blocks) if block.is_history]
    minimum_history = min(2, len(history_indices))
    droppable = history_indices[: len(history_indices) - minimum_history]
    dropped_indices: set[int] = set()
    dropped_tokens = 0

    for index in droppable:
        if total <= limits.effective_input_tokens:
            break
        dropped_indices.add(index)
        dropped_tokens += costs[index]
        total -= costs[index]

    kept_blocks = [block for index, block in enumerate(blocks) if index not in dropped_indices]
    diagnostics = list(context.diagnostics)
    if dropped_indices:
        diagnostics.append(
            schemas.PromptDiagnostic(
                level="warning",
                code="history_truncated",
                message=(
                    f"输入预算为 {limits.effective_input_tokens} tokens；"
                    f"已从当前树路径移除最旧的 {len(dropped_indices)} 条历史消息"
                ),
                match_count=len(dropped_indices),
            )
        )
    if total > limits.effective_input_tokens:
        diagnostics.append(
            schemas.PromptDiagnostic(
                level="error",
                code="context_limit_exceeded",
                message=(
                    f"固定 Prompt 与必须保留的最近 {minimum_history} 条历史约需 {total} tokens，"
                    f"超过生效输入上限 {limits.effective_input_tokens}；请调高上限或缩短内容"
                ),
            )
        )

    system, messages = _compat_context(kept_blocks)
    return context.model_copy(
        update={
            "system": system,
            "messages": messages,
            "compiled_blocks": kept_blocks,
            "diagnostics": diagnostics,
            "configured_input_token_limit": limits.configured_input_tokens,
            "effective_input_token_limit": limits.effective_input_tokens,
            "configured_output_token_limit": limits.configured_output_tokens,
            "effective_output_token_limit": limits.effective_output_tokens,
            "model_max_input_tokens": limits.model_max_input_tokens,
            "model_max_output_tokens": limits.model_max_output_tokens,
            "model_max_total_tokens": limits.model_max_total_tokens,
            "estimated_input_tokens": total,
            "dropped_history_count": len(dropped_indices),
            "dropped_history_tokens": dropped_tokens,
        }
    )


def _world_info_text(contents: Sequence[str], character: Optional[models.Character | PromptCharacter], user_name: str) -> str:
    if not contents:
        return ""
    return "[World Info]\n" + "\n\n".join(expand_macros(item, character, user_name) for item in contents)


def _diagnostics_for_slot(
    diagnostics: Sequence[schemas.PromptDiagnostic], slot_id: str
) -> List[schemas.PromptDiagnostic]:
    return [diagnostic.model_copy(update={"slot_id": slot_id}) for diagnostic in diagnostics]


def _compat_context(
    blocks: Sequence[schemas.CompiledPromptBlock],
) -> tuple[str, List[schemas.PromptMessage]]:
    leading_system: List[str] = []
    messages: List[schemas.PromptMessage] = []
    prefix = True
    for block in blocks:
        if prefix and block.role == "system" and not block.is_history:
            leading_system.append(block.content)
            continue
        prefix = False
        messages.append(
            schemas.PromptMessage(role=block.role, content=block.content, speaker=block.speaker)
        )
    return "\n\n".join(leading_system), messages


def prompt_errors(context: schemas.ContextPreviewOut) -> List[schemas.PromptDiagnostic]:
    return [diagnostic for diagnostic in context.diagnostics if diagnostic.level == "error"]
