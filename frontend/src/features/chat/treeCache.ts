import { QueryClient } from "@tanstack/react-query";
import { api, BranchSelection, Message, SessionTree } from "../../lib/api";
import { mergeStreamingMessages } from "../../lib/tree";
import { SessionTreeEpoch } from "./SessionTreeEpoch";

export function treeQueryKey(sessionId: string) {
  return ["tree", sessionId] as const;
}

export async function selectCachedBranch(sessionId: string, messageId: string, base?: SessionTree) {
  if (base?.tree_revision) {
    const delta = await api.selectMessage(sessionId, { message_id: messageId, tree_revision: base.tree_revision });
    if (!("needs_versions" in delta)) return { session: delta.session, base, delta };
  }
  // A different tab or a stream changed the server tree. Identify exactly
  // which cached rows need replacing (including any unversioned local rows).
  const known = Object.fromEntries((base?.messages || []).map((msg) => [msg.id, msg.tree_version || ""]));
  const delta = await api.selectMessage(sessionId, { message_id: messageId, known_versions: known });
  if ("needs_versions" in delta) throw new Error("服务器无法核对当前聊天的消息版本，请刷新会话。");
  return { session: delta.session, base, delta };
}

export function applyBranchSelection(base: SessionTree | undefined, current: SessionTree | undefined, delta: BranchSelection): SessionTree {
  const removed = new Set(delta.removed_ids);
  const messages = new Map((base?.messages || []).filter((m) => !removed.has(m.id)).map((m) => [m.id, m]));
  for (const message of delta.changed_messages) messages.set(message.id, message);
  const incoming = { session: delta.session, messages: [...messages.values()], active_path_ids: delta.active_path_ids,
    tree_revision: delta.tree_revision };
  const next = mergeStreamingMessages(current, incoming, removed);
  // Selection owns the child links even when an in-flight SSE reply has newer text.
  const pointers = new Map(delta.selected_children.map((update) => [update.id, update]));
  if (pointers.size) {
    next.messages = next.messages.map((message) => {
      const pointer = pointers.get(message.id);
      return pointer ? { ...message, ...pointer } : message;
    });
  }
  return next;
}

export function reconcileTreeSnapshot(queryClient: QueryClient, incoming: SessionTree, options: { authoritative?: boolean } = {}): SessionTree {
  const key = treeQueryKey(incoming.session.id);
  const current = queryClient.getQueryData<SessionTree>(key);
  // Mutation responses obtained while generation is idle include deletions and
  // must replace the cache. Read/selection responses still merge local streams.
  const reconciled = options.authoritative ? incoming : mergeStreamingMessages(current, incoming);
  queryClient.setQueryData(key, reconciled);
  return reconciled;
}

export async function loadTreeSnapshot(
  queryClient: QueryClient,
  sessionId: string,
  load: () => Promise<SessionTree>,
  epoch: SessionTreeEpoch,
  signal?: AbortSignal
): Promise<SessionTree> {
  const revision = epoch.capture(sessionId);
  const incoming = await load();
  if (incoming.session.id !== sessionId) throw new Error("Session tree response belongs to another session.");
  const current = queryClient.getQueryData<SessionTree>(treeQueryKey(sessionId));
  if (signal?.aborted || !epoch.isCurrent(sessionId, revision)) {
    // A mutation completed after this GET began. Keep its newer path and messages.
    return current || incoming;
  }
  return mergeStreamingMessages(current, incoming);
}

export function upsertTreeMessage(tree: SessionTree | undefined, message: Message, activate = true): SessionTree | undefined {
  if (!tree || tree.session.id !== message.session_id) return tree;
  const exists = tree.messages.some((item) => item.id === message.id);
  const activeSiblingIndex = tree.active_path_ids.findIndex((id) => {
    const active = tree.messages.find((item) => item.id === id);
    return Boolean(active && active.parent_id === message.parent_id && active.id !== message.id);
  });
  const activePath = !activate
    ? tree.active_path_ids
    : activeSiblingIndex >= 0
      ? [...tree.active_path_ids.slice(0, activeSiblingIndex), message.id]
      : tree.active_path_ids.includes(message.id)
        ? tree.active_path_ids
        : [...tree.active_path_ids, message.id];
  return {
    ...tree,
    tree_revision: undefined,
    messages: exists ? tree.messages.map((item) => (item.id === message.id ? message : item)) : [...tree.messages, message],
    active_path_ids: activePath
  };
}
