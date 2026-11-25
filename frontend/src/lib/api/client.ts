import type {
  CharacterCreateInput, CharacterUpdateInput, ChubImportInput, ContextPreviewInput, FolderCreateInput,
  FolderUpdateInput, MessageCreateInput, MessageUpdateInput, ProfileCreateInput,
  ProfileUpdateInput, ProfileModelsDiscoverInput, PromptConfigUpdateInput, SessionCreateInput, SessionUpdateInput,
  SwipeCreateInput, WorldbookRegexConfigUpdateInput, WorldBookCreateInput, WorldBookUpdateInput
} from "./contracts";
import { download, request, upload } from "./http";
import type { components } from "./generated";
import type {
  APIProfile, AuthLogin, AuthStatus, UserProfile, Character, CharacterSummary,
  ChatSession, ContextPreview, GenerationRun, GlobalPromptConfig, GlobalWorldbookRegexConfig, Message,
  SessionFolder, SessionTree, BranchSelection, MessageDeleteScope, MessageTreeMutation, WorldBook,
  SillyTavernImportReport, ImportedResource, SavedCredential
} from "./types";
export const api = {
  setupAccounts: (payload: components["schemas"]["UserCreate"]) =>
    request<AuthStatus>("/api/auth/setup", { method: "POST", body: JSON.stringify(payload) }),
  updateUserProfile: (display_name: string) =>
    request<UserProfile>("/api/auth/profile", { method: "PATCH", body: JSON.stringify({ display_name }) }),
  changePassword: (current_password: string, password: string) =>
    request<AuthStatus>("/api/auth/password", { method: "POST", body: JSON.stringify({ current_password, password }) }),
  users: () => request<UserProfile[]>("/api/auth/users"),
  createUser: (payload: components["schemas"]["UserCreate"]) =>
    request<UserProfile>("/api/auth/users", { method: "POST", body: JSON.stringify(payload) }),
  updateUser: (id: string, payload: components["schemas"]["UserUpdate"]) =>
    request<UserProfile>(`/api/auth/users/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify(payload) }),
  previewSillyTavern: (payload: { ssh_host: string; directory: string; user: string }) =>
    request<SillyTavernImportReport>("/api/imports/sillytavern/preview", { method: "POST", body: JSON.stringify(payload) }),
  applySillyTavern: (token: string, activate: boolean) =>
    request<SillyTavernImportReport>("/api/imports/sillytavern/apply", { method: "POST", body: JSON.stringify({ token, activate }) }),
  importedResources: (kind: string) => request<ImportedResource[]>(`/api/imports/resources?kind=${encodeURIComponent(kind)}`),
  savedCredentials: () => request<SavedCredential[]>("/api/saved-credentials"),
  bindCredential: (profileId: string, credential_id: string) =>
    request<APIProfile>(`/api/api-profiles/${profileId}/credential`, { method: "POST", body: JSON.stringify({ credential_id }) }),
  authStatus: () => request<AuthStatus>("/api/auth/status"),
  authLogin: (payload: AuthLogin) =>
    request<AuthStatus>("/api/auth/login", { method: "POST", body: JSON.stringify(payload) }),
  authLogout: () => request<AuthStatus>("/api/auth/logout", { method: "POST", body: "{}" }),
  profiles: () => request<APIProfile[]>("/api/api-profiles"),
  createProfile: (payload: ProfileCreateInput) =>
    request<APIProfile>("/api/api-profiles", { method: "POST", body: JSON.stringify(payload) }),
  copyProfile: (profileId: string) =>
    request<APIProfile>(`/api/api-profiles/${profileId}/copy`, { method: "POST" }),
  updateProfile: (profileId: string, payload: ProfileUpdateInput) =>
    request<APIProfile>(`/api/api-profiles/${profileId}`, { method: "PATCH", body: JSON.stringify(payload) }),
  deleteProfile: (profileId: string) =>
    request<{ ok: boolean }>(`/api/api-profiles/${profileId}`, { method: "DELETE" }),
  refreshProfileModels: (profileId: string) =>
    request<components["schemas"]["ModelsRefreshOut"]>(`/api/api-profiles/${profileId}/models/refresh`, { method: "POST", body: "{}" }),
  discoverProfileModels: (payload: ProfileModelsDiscoverInput, signal?: AbortSignal) =>
    request<components["schemas"]["ModelsRefreshOut"]>("/api/api-profiles/models/discover", { method: "POST", body: JSON.stringify(payload), signal }),
  globalPromptConfig: () => request<GlobalPromptConfig>("/api/settings/prompt"),
  updateGlobalPromptConfig: (payload: PromptConfigUpdateInput) =>
    request<GlobalPromptConfig>("/api/settings/prompt", { method: "PUT", body: JSON.stringify(payload) }),
  globalWorldbookRegexConfig: () => request<GlobalWorldbookRegexConfig>("/api/settings/worldbooks-regex"),
  updateGlobalWorldbookRegexConfig: (payload: WorldbookRegexConfigUpdateInput) =>
    request<GlobalWorldbookRegexConfig>("/api/settings/worldbooks-regex", { method: "PUT", body: JSON.stringify(payload) }),
  characters: () => request<CharacterSummary[]>("/api/characters"),
  character: (characterId: string) => request<Character>(`/api/characters/${characterId}`),
  createCharacter: (payload: CharacterCreateInput) =>
    request<Character>("/api/characters", { method: "POST", body: JSON.stringify(payload) }),
  importCharacter: (file: File) => upload<Character>("/api/characters/import", file),
  importChubCharacter: (url_or_path: string) =>
    request<Character>("/api/characters/import/chub", { method: "POST", body: JSON.stringify({ url_or_path } satisfies ChubImportInput) }),
  updateCharacter: (characterId: string, payload: CharacterUpdateInput) =>
    request<Character>(`/api/characters/${characterId}`, { method: "PATCH", body: JSON.stringify(payload) }),
  deleteCharacter: (characterId: string) => request<{ ok: boolean }>(`/api/characters/${characterId}`, { method: "DELETE" }),
  exportCharacter: (characterId: string, name = "character.json") => download(`/api/characters/${characterId}/export`, name),
  worldbooks: () => request<WorldBook[]>("/api/worldbooks"),
  createWorldbook: (payload: WorldBookCreateInput) =>
    request<WorldBook>("/api/worldbooks", { method: "POST", body: JSON.stringify(payload) }),
  importWorldbook: (file: File) => upload<WorldBook>("/api/worldbooks/import", file),
  importChubWorldbook: (url_or_path: string) =>
    request<WorldBook>("/api/worldbooks/import/chub", { method: "POST", body: JSON.stringify({ url_or_path } satisfies ChubImportInput) }),
  updateWorldbook: (worldbookId: string, payload: WorldBookUpdateInput) =>
    request<WorldBook>(`/api/worldbooks/${worldbookId}`, { method: "PATCH", body: JSON.stringify(payload) }),
  deleteWorldbook: (worldbookId: string) => request<{ ok: boolean }>(`/api/worldbooks/${worldbookId}`, { method: "DELETE" }),
  exportWorldbook: (worldbookId: string, name = "worldbook.json") => download(`/api/worldbooks/${worldbookId}/export`, name),
  folders: () => request<SessionFolder[]>("/api/session-folders"),
  createFolder: (payload: FolderCreateInput) =>
    request<SessionFolder>("/api/session-folders", { method: "POST", body: JSON.stringify(payload) }),
  updateFolder: (folderId: string, payload: FolderUpdateInput) =>
    request<SessionFolder>(`/api/session-folders/${folderId}`, { method: "PATCH", body: JSON.stringify(payload) }),
  deleteFolder: (folderId: string) =>
    request<{ ok: boolean }>(`/api/session-folders/${folderId}`, { method: "DELETE" }),
  sessions: (params?: { folder_id?: string; search?: string; archived?: boolean }) => {
    const searchParams = new URLSearchParams();
    if (params?.folder_id) searchParams.set("folder_id", params.folder_id);
    if (params?.search) searchParams.set("search", params.search);
    if (params?.archived !== undefined) searchParams.set("archived", String(params.archived));
    const qs = searchParams.toString();
    return request<ChatSession[]>(`/api/sessions${qs ? "?" + qs : ""}`);
  },
  createSession: (payload: SessionCreateInput) =>
    request<ChatSession>("/api/sessions", { method: "POST", body: JSON.stringify(payload) }),
  copySession: (sessionId: string) =>
    request<ChatSession>(`/api/sessions/${sessionId}/copy`, { method: "POST" }),
  updateSession: (sessionId: string, payload: SessionUpdateInput) =>
    request<ChatSession>(`/api/sessions/${sessionId}`, { method: "PATCH", body: JSON.stringify(payload) }),
  deleteSession: (sessionId: string) =>
    request<{ ok: boolean }>(`/api/sessions/${encodeURIComponent(sessionId)}`, { method: "DELETE" }),
  tree: (sessionId: string, signal?: AbortSignal) => request<SessionTree>(`/api/sessions/${sessionId}/tree`, { signal }),
  appendMessage: (sessionId: string, payload: MessageCreateInput) =>
    request<Message>(`/api/sessions/${sessionId}/messages`, { method: "POST", body: JSON.stringify(payload) }),
  updateMessage: (messageId: string, payload: MessageUpdateInput) =>
    request<Message>(`/api/messages/${messageId}`, { method: "PATCH", body: JSON.stringify(payload) }),
  deleteMessage: (messageId: string, scope: MessageDeleteScope) =>
    request<MessageTreeMutation>(`/api/messages/${encodeURIComponent(messageId)}?scope=${scope}`, { method: "DELETE" }),
  pruneEmptyBranches: (sessionId: string) =>
    request<MessageTreeMutation>(`/api/sessions/${encodeURIComponent(sessionId)}/prune-empty-branches`, { method: "POST", body: "{}" }),
  selectMessage: (sessionId: string, payload: components["schemas"]["BranchSelectionIn"]) =>
    request<BranchSelection | components["schemas"]["BranchVersionsRequired"]>(`/api/sessions/${encodeURIComponent(sessionId)}/select`, {
      method: "POST", body: JSON.stringify(payload)
    }),
  createSwipe: (messageId: string, payload: SwipeCreateInput) =>
    request<SessionTree>(`/api/messages/${messageId}/swipes`, { method: "POST", body: JSON.stringify(payload) }),
  activeGenerations: () => request<components["schemas"]["ActiveGenerationOut"][]>("/api/generation-runs/active"),
  cancelGeneration: (runId: string) =>
    request<GenerationRun>(`/api/generation-runs/${encodeURIComponent(runId)}/cancel`, { method: "POST", body: "{}" }),
  contextPreview: (sessionId: string, apiProfileId?: string | null, signal?: AbortSignal) =>
    request<ContextPreview>(`/api/sessions/${sessionId}/context/preview`, {
      method: "POST",
      signal,
      body: JSON.stringify({ api_profile_id: apiProfileId || null } satisfies ContextPreviewInput)
    })
};
