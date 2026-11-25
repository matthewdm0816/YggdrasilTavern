import { Message, SessionTree } from "./api";

export function sortMessages(messages: Message[]): Message[] {
  return [...messages].sort((a, b) => a.sort_order - b.sort_order || a.created_at.localeCompare(b.created_at));
}

export type MessageIndex = {
  messagesById: ReadonlyMap<string, Message>;
  siblingsByParent: ReadonlyMap<Message["parent_id"], Message[]>;
};

export function buildMessageIndex(messages: readonly Message[]): MessageIndex {
  const messagesById = new Map<string, Message>();
  const siblingsByParent = new Map<Message["parent_id"], Message[]>();
  for (const message of messages) {
    // Match Array.find: the first occurrence wins if a snapshot contains duplicate IDs.
    if (!messagesById.has(message.id)) messagesById.set(message.id, message);
    const siblings = siblingsByParent.get(message.parent_id) || [];
    siblings.push(message);
    siblingsByParent.set(message.parent_id, siblings);
  }
  for (const [parentId, siblings] of siblingsByParent) {
    siblingsByParent.set(parentId, sortMessages(siblings));
  }
  return { messagesById, siblingsByParent };
}

export function activeMessages(tree?: SessionTree, index?: MessageIndex): Message[] {
  if (!tree) return [];
  return tree.active_path_ids.map((id) => index
    ? index.messagesById.get(id)
    : tree.messages.find((message) => message.id === id)).filter(Boolean) as Message[];
}

export function siblingsFor(tree: SessionTree | undefined, message: Message, index?: MessageIndex): Message[] {
  if (!tree) return [message];
  if (index) return index.siblingsByParent.get(message.parent_id) || [];
  return sortMessages(tree.messages.filter((item) => item.parent_id === message.parent_id));
}

// Swipe navigation wraps around at both ends; a lone sibling has no neighbours.
export function adjacentSiblings(siblings: Message[], index: number): { previous?: Message; next?: Message } {
  const count = siblings.length;
  if (count < 2) return {};
  return { previous: siblings[(index - 1 + count) % count], next: siblings[(index + 1) % count] };
}

function freshestStreamText(remote: string, local: string, field: string, messageId: string): string {
  if (local.startsWith(remote)) return local;
  if (remote.startsWith(local)) return remote;
  console.error("Streaming message buffers diverged while switching swipes.", {
    messageId,
    field,
    remoteLength: remote.length,
    localLength: local.length
  });
  return local.length >= remote.length ? local : remote;
}

function reconcileMessage(local: Message | undefined, remote: Message): Message {
  if (!local || local === remote) return remote;
  if (local.status !== "streaming" && remote.status === "streaming") return local;
  if (local.status === "streaming" && remote.status !== "streaming") return remote;
  if (local.status !== "streaming" && remote.status !== "streaming") {
    return local.updated_at > remote.updated_at ? local : remote;
  }
  return {
    ...remote,
    content: freshestStreamText(remote.content, local.content, "content", remote.id),
    thinking_content: freshestStreamText(remote.thinking_content, local.thinking_content, "thinking_content", remote.id),
    token_count: Math.max(remote.token_count, local.token_count),
    thinking_token_count: Math.max(remote.thinking_token_count, local.thinking_token_count),
    cached_tokens: Math.max(remote.cached_tokens, local.cached_tokens),
    provider_metadata: { ...remote.provider_metadata, ...local.provider_metadata },
    usage: { ...remote.usage, ...local.usage },
    generation_run: remote.generation_run || local.generation_run
  };
}

export function mergeStreamingMessages(current: SessionTree | undefined, incoming: SessionTree, removed?: ReadonlySet<string>): SessionTree {
  if (!current || current.session.id !== incoming.session.id) return incoming;
  const currentById = new Map(current.messages.map((message) => [message.id, message]));
  const incomingIds = new Set(incoming.messages.map((message) => message.id));
  const localOnly = current.messages.filter((local) => !incomingIds.has(local.id) && !removed?.has(local.id));
  return {
    ...incoming,
    ...(localOnly.length && { tree_revision: undefined }),
    // Read/selection snapshots can predate a locally created message.
    // Successful idle mutations replace the tree cache instead of using this merge.
    messages: [
      ...incoming.messages.map((remote) => reconcileMessage(currentById.get(remote.id), remote)),
      ...localOnly
    ]
  };
}
