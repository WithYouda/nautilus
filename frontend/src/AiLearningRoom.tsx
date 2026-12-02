import StudyQuestionDock from './StudyQuestionDock';
import { StudyImageRoom } from './StudyImageRoom';
import {InlineChoicesContext} from './SearchSelect';
import ComposerDrawer from './ComposerDrawer';
import { clearUnavailableInteractiveDrafts } from "./interactive-drafts";
import { InteractiveContext } from "./InteractiveLearning";
import { pendingInteractiveId, type InteractionSubmission as InteractiveAttempt } from "./interactive-learning";
import { deviceDraftKey, writeLocalDraft, acceptDraftAttachments, readDraftStorage, writeDraftStorage } from './device-drafts';
import { useNextSuggestion } from './useNextSuggestion';
import AnswerInfo, { AnswerMetrics } from './AnswerInfo';
import ConversationModelPicker from './ConversationModelPicker';
import BranchSourceLink from './BranchSourceLink';
import { moveHubConversation } from './conversation-hub-api';
import { dissolveElement } from './deleteDissolve';
import { useRoomQueue, type QueuedModel } from './RoomQueue';
import { useRoomNavigation } from './useRoomNavigation';
import './styles/study-room.css';
import './styles/study-room-conversation.css';
import { recordAiDisplayTiming, type AiRunProgress } from './api';
import { PythonContext } from "./PythonCode";
import { COACH_SESSION_KEY, coachKey, getCoachConversation, listCoachConversations, openCoachConversation, type CoachConversationDetail, type CoachMessageContext } from './coach-conversation-api';
import { CoachActions } from './CoachConversation';
import CoachPurgeDialog from './CoachPurgeDialog';
import useConversationState, { isStateConflict, isStateRejected } from './useConversationState';
import ConversationStateNotice from './ConversationStateNotice';
import { ModelControlEditor, ModelControlNotice, useModelControl } from './ModelControl';
import ReasoningControl, { reasoningLabel } from './ReasoningControl';
import BranchMap from './BranchMap';
import MergedConversationContext from './MergedConversationContext';
import useReplyHistory from "./useReplyHistory";
import { LearningChatPanel, LearningComposer, LearningMessage, LearningUserMessage, LearningReplyActions } from "./LearningRoomLayout";
import QuestionDiscussion from "./QuestionDiscussion";
import { setReviewLocation } from "./LearningRecords";
import { FormEvent, KeyboardEvent, memo, useMemo, useLayoutEffect, useCallback, useEffect, useRef, useState, type RefObject, type ReactNode } from "react";
import { useSyncRefresh } from './SyncUpdates';
import { Archive, ArrowLeft, Bot, Check, ChevronRight, GitBranch, BookOpen, CircleAlert, History, MoreHorizontal, ListChecks, MapPin, Pencil, Plus, RefreshCw, ShieldCheck, Sparkles, Square, SlidersHorizontal, Trash2, X } from "lucide-react";
import LearningMarkdown from "./LearningMarkdown";
import SearchControls, { freezeSearchSelection, type SearchSelection } from "./SearchControls";
import OutboundApproval from './OutboundApproval';
import type { SearchTrace } from "./SearchResults";
import AssistantResponse, { type GenerationTrace } from "./AssistantResponse";
import HelpControls from "./HelpControls";
import HelpRecord, { HelpRecordFacts, helpRequestLabels } from "./HelpRecord";
import ComposerAttachments from './ComposerAttachments';
import MessageAttachments from './MessageAttachments';
import { attachmentError } from './AttachmentSupport';
import TaskMaterials, { MaterialUse, emptySourceScope, webMaterialCandidates } from './TaskMaterials';
import {
  ApiError,
  recordLearningRoomEntry,
  recordAiHelpDisplay,
  cancelAiRun,
  continueAiMessage,
  branchAiConversation,
  createAiConversation,
  getAiConversation,
  getAiContextPreview,
  getLearningRoom,
  getReturnReview,
  chooseReturnReview,
  selectLearningRoomConversation,
  regenerateAiConversationTitle,
  listAiProviders,
  listAiConversations,
  renameAiConversation,
  setAiConversationConfig,
  sendAiMessage,
  streamAiRun,
  type AiConversation,
  type AiConversationDetail,
  type AiMessage,
  type HelpRequestKind,
  type TeachingSelection,
  type TeachingAction,
  type AiProvider,
  type AiContextScope,
  type AiLearningContext,
  type AiRun,
  type AiStreamEvent,
  type SourceScope,
  type MaterialVersion,
  type LearningRoomBrief,
  type Task,
  type ModelOverride,
} from "./api";
import DialogPortal from "./DialogPortal";
import useDismissibleLayer from "./useDismissibleLayer";
import LearningVerification from "./LearningVerification";
import LearningPosition from "./LearningPosition";
import TeachingState, { conversationTeachingEntries } from './TeachingState';
import { CoachImmediateSignal } from './BackgroundCoach';
import LearningCompletion from "./LearningCompletion";

const SESSION_KEY = "nautilus.ai.learning-room";
const MAX_RECONNECT_ATTEMPTS = 3;
const LEARNING_PROMPT_ID_PREFIX = "learning-start:";

type RoomStatus = "loading" | "idle" | "submitting" | "streaming" | "reconnecting" | "succeeded" | "failed" | "canceled";

type PendingSubmission = {
  interactiveAttemptJson?: string;
  taskId: string | null;
  contextScope: AiContextScope;
  targetId: string | null;
  conversationId: string | null;
  clientMessageId: string;
  modelOverride?: ModelOverride | null;
  modelConfigToken?: string | null;
  search?: SearchSelection;
  sourceScope?: SourceScope;
  attachmentVersionIds?: string[];
  helpRequest?: HelpRequestKind | null;
  teachingMode?: TeachingSelection | null;
  teachingAction?: TeachingAction | null;
  regenerateMessageId?: string;
  editMessageId?: string;
  parentMessageId?: string;
};

type DeviceDraft = { text: string; searchSelection?: SearchSelection; pending?: PendingSubmission; pendingText?: string; clearOnAccept?: boolean };
function readDeviceDraft(key: string | null): DeviceDraft {
  try {
    const value = key ? JSON.parse(readDraftStorage(key) ?? 'null') : null;
    if (typeof value?.text === 'string') return {
      text: value.text,
      searchSelection: ['off', 'external', 'native'].includes(value.searchSelection?.mode) ? value.searchSelection : undefined,
      ...(typeof value.pending?.clientMessageId === 'string' && typeof value.pendingText === 'string'
        ? { pending: value.pending, pendingText: value.pendingText, clearOnAccept: value.clearOnAccept === true } : {}),
    };
  } catch { /* The controlled input remains usable if storage is unavailable. */ }
  return { text: '' };
}
function writeDeviceDraft(key: string | null, value: DeviceDraft): boolean {
  if (!key) return true;
  try {
    return writeDraftStorage(key, value.text || value.pending || value.searchSelection ? JSON.stringify(value) : null);
  } catch { return false; }
}
function acceptedDeviceDraft(value: DeviceDraft): DeviceDraft {
  return { text: value.clearOnAccept && value.text === value.pendingText ? '' : value.text };
}

type DraftConfig = {
  providerProfileId: string;
  providerModelId: string;
};

type RoomSession = {
  taskId: string | null;
  contextScope: AiContextScope;
  targetId: string | null;
  conversationId: string | null;
  runId: string | null;
  initialDraft?: string | null;
  open?: boolean;
  pending?: PendingSubmission;
  draftConfig?: DraftConfig | null;
  learningBrief?: LearningRoomBrief;
};

function readSession(storageKey = SESSION_KEY): RoomSession | null {
  try {
    const raw = window.sessionStorage.getItem(storageKey);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<RoomSession>;
    const legacyTaskId = typeof parsed.taskId === "string" ? parsed.taskId : null;
    const contextScope = isContextScope(parsed.contextScope)
      ? parsed.contextScope
      : legacyTaskId ? "task" : "independent";
    const targetId = typeof parsed.targetId === "string" ? parsed.targetId : legacyTaskId;
    return {
      taskId: legacyTaskId,
      contextScope,
      targetId,
      conversationId: typeof parsed.conversationId === "string" ? parsed.conversationId : null,
      runId: typeof parsed.runId === "string" ? parsed.runId : null,
      initialDraft: typeof parsed.initialDraft === "string" ? parsed.initialDraft : null,
      open: parsed.open === true,
      pending: parsed.pending && typeof parsed.pending === "object"
        ? {
            taskId: typeof parsed.pending.taskId === "string" ? parsed.pending.taskId : null,
            contextScope: isContextScope(parsed.pending.contextScope)
              ? parsed.pending.contextScope
              : typeof parsed.pending.taskId === "string" ? "task" : "independent",
            targetId: typeof parsed.pending.targetId === "string"
              ? parsed.pending.targetId
              : typeof parsed.pending.taskId === "string" ? parsed.pending.taskId : null,
            conversationId: typeof parsed.pending.conversationId === "string" ? parsed.pending.conversationId : null,
            regenerateMessageId: parsed.pending.regenerateMessageId,
            editMessageId: parsed.pending.editMessageId,
            parentMessageId: parsed.pending.parentMessageId,
            interactiveAttemptJson: typeof parsed.pending.interactiveAttemptJson === "string" ? parsed.pending.interactiveAttemptJson : undefined,
            clientMessageId: typeof parsed.pending.clientMessageId === "string" ? parsed.pending.clientMessageId : "",
            modelOverride: parsed.pending.modelOverride,
            modelConfigToken: parsed.pending.modelConfigToken,
            search: parsed.pending.search && typeof parsed.pending.search === "object" && ["off", "external", "native"].includes(parsed.pending.search.mode) ? parsed.pending.search : undefined,
            attachmentVersionIds: Array.isArray(parsed.pending.attachmentVersionIds) ? parsed.pending.attachmentVersionIds.filter((value): value is string => typeof value === 'string') : [],
            sourceScope: parsed.pending.sourceScope && ['unspecified', 'reference', 'only'].includes(parsed.pending.sourceScope.mode) && Array.isArray(parsed.pending.sourceScope.version_ids) ? parsed.pending.sourceScope : undefined,
            helpRequest: ["hint", "explain_step", "example", "try_first"].includes(parsed.pending.helpRequest ?? "") ? parsed.pending.helpRequest : null,
            teachingMode: ['stepwise', 'socratic', 'feynman', 'default'].includes(parsed.pending.teachingMode ?? '') ? parsed.pending.teachingMode : null,
            teachingAction: ['practice', 'retell', 'continue'].includes(parsed.pending.teachingAction ?? '') ? parsed.pending.teachingAction : null,
          }
        : undefined,
      learningBrief: parsed.learningBrief,
      draftConfig: parsed.draftConfig && typeof parsed.draftConfig === "object"
        && typeof parsed.draftConfig.providerProfileId === "string"
        && typeof parsed.draftConfig.providerModelId === "string"
        ? {
            providerProfileId: parsed.draftConfig.providerProfileId,
            providerModelId: parsed.draftConfig.providerModelId,
          }
        : null,
    };
  } catch {
    return null;
  }
}

function isContextScope(value: unknown): value is AiContextScope {
  return value === "independent" || value === "global" || value === "plan" || value === "task";
}

function writeSession(session: RoomSession | null, storageKey = SESSION_KEY) {
  try {
    if (!session) window.sessionStorage.removeItem(storageKey);
    else window.sessionStorage.setItem(storageKey, JSON.stringify({
      ...session,
      pending: session.pending ? {
        ...session.pending,
      } : undefined,
    }));
  } catch {
    // Storage may be unavailable in private browsing; in-memory state still works.
  }
}

function makeClientMessageId() {
  return typeof crypto.randomUUID === "function" ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`;
}

function fallbackConversationTitle(content: string) {
  const cleaned = content
    .replace(/^\s*(?:#{1,6}\s*|[-*+]\s+|\d+[.)、]\s*)/, "")
    .replace(/[`*_~]+/g, "")
    .replace(/\s+/g, " ")
    .trim()
    .replace(/^[，。！？!?：:；;、—\-"'“”‘’\s]+|[，。！？!?：:；;、—\-"'“”‘’\s]+$/g, "");
  return cleaned.slice(0, 32) || "新的学习对话";
}

function upsertAssistantMessage(
  messages: AiMessage[],
  messageId: string | null,
  content: string,
  status: AiMessage["status"],
  reasoningContent?: string,
  searchTrace?: SearchTrace | null,
  generationTrace?: GenerationTrace | null,
  coach?: CoachMessageContext | null,
): AiMessage[] {
  if (!messageId) return messages;
  let found = false;
  const next = messages.map((message) => {
    if (message.id !== messageId) return message;
    found = true;
    return {
      ...message,
      content,
      reasoning_content: reasoningContent ?? message.reasoning_content,
      search_trace: searchTrace === undefined ? message.search_trace : searchTrace,
      generation_trace: generationTrace === undefined ? message.generation_trace : generationTrace,
      status,
      ...(coach === undefined ? {} : { coach }),
      updated_at: new Date().toISOString(),
    };
  });
  return found ? next : messages;
}

function conversationListItem(detail: AiConversationDetail): AiConversation {
  const targetId = detail.context?.scope_kind === "task"
    ? detail.context.task_id
    : detail.context?.scope_kind === "plan" ? detail.context.goal_id : null;
  return {
    ...detail.conversation,
    link_type: detail.context?.scope_kind === "task" ? "task" : detail.context?.scope_kind === "plan" ? "goal" : null,
    link_target_id: targetId,
  };
}

function upsertConversation(items: AiConversation[], item: AiConversation, moveToFront = false) {
  const remaining = items.filter((candidate) => candidate.id !== item.id);
  if (moveToFront) return [item, ...remaining];
  const index = items.findIndex((candidate) => candidate.id === item.id);
  if (index < 0) return [item, ...items];
  const next = [...items];
  next[index] = item;
  return next;
}

function conversationMatchesEntry(item: AiConversation, scope: AiContextScope, targetId: string | null) {
  if (item.context_scope !== scope) return false;
  if (scope === "task") return item.link_type === "task" && item.link_target_id === targetId;
  if (scope === "plan") return item.link_type === "goal" && item.link_target_id === targetId;
  return item.link_target_id == null;
}

function conversationContext(detail: AiConversationDetail): { scope: AiContextScope; targetId: string | null } {
  const { conversation, context } = detail;
  return {
    scope: conversation.context_scope,
    targetId: conversation.context_scope === "task"
      ? conversation.link_target_id ?? (context?.scope_kind === "task" ? context.task_id : null)
      : conversation.context_scope === "plan"
        ? conversation.link_target_id ?? (context?.scope_kind === "plan" ? context.goal_id : null)
        : null,
  };
}

function scopeLabel(item: AiConversation, entryScope: AiContextScope, entryTargetId: string | null) {
  const current = conversationMatchesEntry(item, entryScope, entryTargetId);
  if (item.context_scope === "task") return current ? "当前任务" : "任务对话";
  if (item.context_scope === "plan") return current ? "当前计划" : "计划对话";
  if (item.context_scope === "global") return "全局 AI";
  return "";
}

declare global {
  interface Window {
    NautilusIme?: { setOverlay(enabled: boolean): void };
  }
}

export default function AiLearningRoom({
  task,
  draftOwnerId,
  coachMode = false,
  teacherName = "老师",
  sceneClock,
  initialConversationId,
  initialAnchor,
  newConversation = false,
  contextScope,
  targetId,
  initialDraft,
  learningBrief,
  provider,
  onBack,
  onProviderOpen,
}: {
  task: Task | null;
  draftOwnerId: string | null;
  coachMode?: boolean;
  teacherName?: string;
  sceneClock?: ReactNode;
  initialConversationId?: string;
  initialAnchor?: LearningRoomBrief["path_anchor"];
  newConversation?: boolean;
  contextScope?: AiContextScope;
  targetId?: string | null;
  initialDraft?: string;
  learningBrief?: LearningRoomBrief;
  provider: AiProvider | null;
  onBack: () => void;
  onProviderOpen: () => void;
}) {
  const scene = Boolean(sceneClock) && !coachMode;
  const storageKey = coachMode ? COACH_SESSION_KEY : SESSION_KEY;
  const readCurrentSession = () => readSession(storageKey);
  const readConversation = useCallback((id: string) => coachMode ? getCoachConversation(id) : getAiConversation(id), [coachMode]);
  const listConversations = useCallback(async () => {
    const [ordinary, roles] = await Promise.all([listAiConversations(), listCoachConversations()]);
    const ids = new Set(roles.items.filter(item => !item.purged_at).map(item => item.conversation_id));
    return ordinary.filter(item => coachMode ? ids.has(item.id) : item.status === 'active' && !ids.has(item.id));
  }, [coachMode]);
  const coachCreationKey = useRef<string | null>(null);
  const effectiveScope: AiContextScope = contextScope ?? (task ? "task" : "independent");
  const effectiveTargetId = targetId ?? (effectiveScope === "task" ? task?.id ?? null : null);
  const [detail, setDetail] = useState<AiConversationDetail | null>(null);
  const [context, setContext] = useState<AiLearningContext | null>(null);
  const [status, setStatus] = useState<RoomStatus>("loading");
  const [entryReady, setEntryReady] = useState(false);
  const [completionOpen, setCompletionOpen] = useState(false);
  const [helpHistoryOpen, setHelpHistoryOpen] = useState(false);
  const [failedHelpDisplays, setFailedHelpDisplays] = useState<Record<string, number>>({});
  const helpHistoryTriggerRef = useRef<HTMLButtonElement>(null);
  useEffect(() => { setCompletionOpen(false); }, [learningBrief?.delegation_id]);
  const entryDraftKey = draftOwnerId ? 'nautilus.device-draft:' + JSON.stringify([draftOwnerId, 'entry', coachMode, effectiveScope, effectiveTargetId, learningBrief?.session_id ?? null]) : null;
  const draftKey = useRef<string | null>(entryDraftKey);
  const conversationDraftKey = (id: string) => draftOwnerId ? 'nautilus.device-draft:' + JSON.stringify([draftOwnerId, 'conversation', id]) : null;
  const [draft, setDraft] = useState(coachMode ? initialDraft ?? '' : '');
  function saveDraft(value: DeviceDraft, key = draftKey.current) {
    const saved = writeDeviceDraft(key, value);
    if (!saved) setError('草稿暂时无法保存到本机，请先保留输入内容。');
    return saved;
  }
  function changeDraft(text: string) {
    setDraft(text);
    saveDraft({ ...readDeviceDraft(draftKey.current), text });
  }
  const [error, setError] = useState("");
  const [providers, setProviders] = useState<AiProvider[]>([]);
  const [conversations, setConversations] = useState<AiConversation[]>([]);
  const [historyLoading, setHistoryLoading] = useState(true);
  const [historyError, setHistoryError] = useState("");
  const [historyActionError, setHistoryActionError] = useState("");
  const [historyActionBusy, setHistoryActionBusy] = useState<string | null>(null);
  const [editingConversationId, setEditingConversationId] = useState<string | null>(null);
  const [editingTitle, setEditingTitle] = useState("");
  const [deleteTarget, setDeleteTarget] = useState<AiConversation | null>(null);
  const [historyDismissSuspended, setHistoryDismissSuspended] = useState(false);
  const [draftConfig, setDraftConfig] = useState<DraftConfig | null>(readCurrentSession()?.draftConfig ?? null);
  const [roomPage,setRoomPage]=useState<'menu'|'learning'|'help'|null>(null);
  const [sceneMap,setSceneMap]=useState(false);
  const menuTrigger=useRef<HTMLButtonElement>(null);
  const [openLayer, setOpenLayer] = useState<"history" | "config" | "context" | null>(null);
  const [verificationOpen, setVerificationOpen] = useState(learningBrief?.open_verification === true);
  const [verificationCompleted, setVerificationCompleted] = useState(false);
  const [discussionId, setDiscussionId] = useState<string | null>(() => new URLSearchParams(window.location.search).get("discussion"));
  const [discussionReviewVersion, setDiscussionReviewVersion] = useState(0);
  const [composerExpanded, setComposerExpanded] = useState(false);
  const overlayEnabled = scene && !verificationOpen && !completionOpen && !discussionId && !composerExpanded;
  useLayoutEffect(() => {
    if (!overlayEnabled || !window.NautilusIme) return;
    const ime = window.NautilusIme;
    ime.setOverlay(true);
    return () => ime.setOverlay(false);
  }, [overlayEnabled]);
  const [titleBusy, setTitleBusy] = useState(false);
  const abortRef = useRef<AbortController | null>(null);
  const reconnectTimerRef = useRef<number | null>(null);
  const titlePollTimerRef = useRef<number | null>(null);
  const runIdRef = useRef<string | null>(null);
  const contentEpochRef = useRef(0);
  const [runProgress, setRunProgress] = useState<{id:string;progress:AiRunProgress}|null>(null);
  const sendMetrics = useRef<{started:number;runId:string|null;accepted:number;subscribed:number;visible:Map<AiRunProgress['phase'],number>;reported:Set<AiRunProgress['phase']>}|null>(null);
  function flushDisplayMetrics() {
    const metric=sendMetrics.current;
    if (!metric?.runId || !metric.subscribed) return;
    for (const [phase,elapsed_ms] of metric.visible) {
      if (metric.reported.has(phase)) continue;
      metric.reported.add(phase);
      void recordAiDisplayTiming(metric.runId,{phase,elapsed_ms,accepted_ms:metric.accepted,subscription_delay_ms:metric.subscribed-metric.accepted}).catch(()=>undefined);
    }
  }

  const conversationIdRef = useRef<string | null>(null);
  const creationEpoch = useRef(0);
  const [attachmentContext, setAttachmentContext] = useState(0);
  const creatingConversation = useRef<Promise<AiConversationDetail> | null>(null);
  const currentRunRef = useRef<AiRun | null>(null);
  const subscribeRef = useRef<(run: AiRun, attempt?: number) => Promise<void>>(async () => undefined);
  const cancelRequestedRef = useRef(false);
  const mountedRef = useRef(true);
  const conversationContextRef = useRef<{ scope: AiContextScope; targetId: string | null } | null>(null);
  const configLayerRef = useRef<HTMLDivElement | null>(null);
  const historyLayerRef = useRef<HTMLDivElement | null>(null);
  const contextLayerRef = useRef<HTMLDivElement | null>(null);
  const roomRef = useRef<HTMLDivElement | null>(null);
  const composerRef = useRef<HTMLTextAreaElement | null>(null);
  // The device-local draft retains unresolved submission metadata across process death.
  // It is never exported as a message or synchronization object.
  const pendingSubmissionRef = useRef<PendingSubmission | null>(readCurrentSession()?.pending ?? null);
  const pendingContentRef = useRef<string | null>(null);
  const initialDraftSentRef = useRef<string | null>(null);
  const sendingRef = useRef(false);
  const [mapLocation, setMapLocation] = useState<{ id: string; source: string } | null>(null);
  const branchKeysRef = useRef<Record<string, string>>({});
  const branchBusyRef = useRef(false);
  const [branchBusy, setBranchBusy] = useState(false);
  const [continuingMessageId, setContinuingMessageId] = useState<string | null>(null);
  const [editingMessageId, setEditingMessageId] = useState<string | null>(null);
  const [materialVersions, setMaterialVersions] = useState<MaterialVersion[]>([]);
  const [attachmentDraftIds, setAttachmentDraftIds] = useState<string[]>([]);
  const [pinTurn, setPinTurn] = useState({ nonce: 0, messageId: null as string | null });
  const [attachmentClearSignal, setAttachmentClearSignal] = useState(0);
  const [attachmentBusy, setAttachmentBusy] = useState(false);
  const [selectedTeachingMode, setSelectedTeachingMode] = useState<TeachingSelection | null>(null);

  const dismissLayer = useCallback(() => setOpenLayer(null), []);
  const closeHelpHistory = useCallback(() => setHelpHistoryOpen(false), []);
  useDismissibleLayer(!scene && openLayer === "config", [configLayerRef], dismissLayer);
  useDismissibleLayer(!scene && openLayer === "history" && !historyDismissSuspended, [historyLayerRef], dismissLayer);
  useDismissibleLayer(!scene && openLayer === "context", [contextLayerRef], dismissLayer);
  useEffect(() => {
    if (!scene) return;
    const disclosures = () => Array.from(roomRef.current?.querySelectorAll<HTMLDetailsElement>('details.room-more[open], details.room-clock[open], details.scene-composer-tools[open]') ?? []);
    const outside = (event: PointerEvent) => {
      // Dialogs are portaled; preserve the disclosure that owns their return-focus target.
      if (document.querySelector('[role="dialog"]')) return;
      for (const node of disclosures()) if (!node.contains(event.target as Node)) node.open = false;
    };
    const escape = (event: globalThis.KeyboardEvent) => {
      if (event.key !== 'Escape' || openLayer || document.querySelector('[role="dialog"]')) return;
      const node = disclosures().at(-1);
      if (node) { event.preventDefault(); node.open = false; node.querySelector<HTMLElement>('summary')?.focus(); }
    };
    document.addEventListener('pointerdown', outside);
    document.addEventListener('keydown', escape);
    return () => { document.removeEventListener('pointerdown', outside); document.removeEventListener('keydown', escape); };
  }, [scene, openLayer]);


  useEffect(() => {
    creationEpoch.current++; creatingConversation.current = null;
  }, [effectiveScope, effectiveTargetId, coachMode]);
  useEffect(() => {
    const update = () => { void listAiProviders().then(setProviders).catch(() => {}); };
    window.addEventListener('nautilus:image-settings-changed', update);
    window.addEventListener('nautilus:model-settings-changed', update);
    return () => { window.removeEventListener('nautilus:image-settings-changed', update); window.removeEventListener('nautilus:model-settings-changed', update); };
  }, []);
  const currentRun = detail?.active_run ?? null;
  useEffect(() => {
    const metric=sendMetrics.current;
    const phase=status==='submitting' ? 'preparing' : currentRun?.id===runProgress?.id ? runProgress?.progress.phase : null;
    if (!metric || !phase) return;
    // React has committed the stage. Sample on the next rendering frame;
    // server and browser monotonic clocks are never subtracted from each other.
    const frame=requestAnimationFrame(()=>{
      if (metric!==sendMetrics.current) return;
      if (!metric.visible.has(phase)) metric.visible.set(phase,performance.now()-metric.started);
      flushDisplayMetrics();
    });
    return ()=>cancelAnimationFrame(frame);
  },[status,currentRun?.id,runProgress?.id,runProgress?.progress.phase]);

  const conversationId = detail?.conversation.id ?? null;
  const modelControl = useModelControl(conversationId ? 'conversation' : learningBrief?.action_id ? 'task' : 'global', conversationId ?? learningBrief?.action_id ?? 'default');
  const modelEffective = modelControl.config?.effective;
  const sharedState = useConversationState('conversation', detail?.conversation.identity_id ?? null, conversationId, async () => {
    if (!conversationId) return;
    const epoch = contentEpochRef.current;
    const next = await readConversation(conversationId);
    if (conversationIdRef.current === conversationId && contentEpochRef.current === epoch) setDetail(next);
  });
  const sourceScope = sharedState.sourceScope;
  useSyncRefresh(async () => {
    await reloadConversationHistory();
    if (conversationId) await sharedState.reload();
  }, !entryReady || sharedState.busy || branchBusy || !!editingMessageId || !!currentRun ||
    ['loading', 'submitting', 'streaming', 'reconnecting'].includes(status));
  const setSourceScope = (value: SourceScope) => sharedState.save({ source_scope: value });
  const searchChoice = sharedState.search;
  function changeSearchSelection(value: SearchSelection) {
    if (!conversationIdRef.current) saveDraft({ ...readDeviceDraft(draftKey.current), searchSelection: value });
    searchChoice.change(value);
  }
  function resetSearchSelection() {
    if (!conversationIdRef.current) saveDraft({ ...readDeviceDraft(draftKey.current), searchSelection: undefined });
    searchChoice.reset();
  }
  const restoredEntrySearch = useRef<string | null>(null);
  useEffect(() => {
    if (conversationId) { restoredEntrySearch.current = null; return; }
    if (!entryReady || !sharedState.ready || restoredEntrySearch.current === entryDraftKey) return;
    restoredEntrySearch.current = entryDraftKey;
    const saved = readDeviceDraft(entryDraftKey).searchSelection;
    if (saved) searchChoice.change(saved);
  }, [conversationId, entryReady, sharedState.ready, entryDraftKey]);
  const searchSelection = searchChoice.value;
  const historyNodes = useMemo(() => (detail?.messages ?? []).map(message => ({
    id: message.id, parentId: message.parent_message_id ?? null,
  })), [detail?.messages]);
  const replyHistory = useReplyHistory(conversationId ?? '', historyNodes, currentRun?.response_message_id, { leaf: sharedState.snapshot.leaf_id, paths: sharedState.snapshot.paths, ready: sharedState.ready, select: (leaf_id, paths) => sharedState.save({ leaf_id, paths }) });
  const appliedPathAnchor = useRef<string | null>(null);
  const [anchorRetry,setAnchorRetry]=useState(0);
  const [anchorRestoreFailed,setAnchorRestoreFailed]=useState(false);
  useEffect(() => {
    const anchor=initialAnchor ?? learningBrief?.path_anchor;
    if (!anchor?.conversation_id || anchor.conversation_id !== conversationId || !sharedState.ready) return;
    const key=`${learningBrief?.session_id}:${anchor.conversation_id}:${anchor.leaf_id ?? ''}:${anchorRetry}`;
    if (appliedPathAnchor.current===key) return;
    appliedPathAnchor.current=key;
    setAnchorRestoreFailed(false);
    if (anchor.leaf_id && !detail?.messages.some(message=>message.id===anchor.leaf_id)) {
      setEntryReady(false);setError('原回答位置已不可读取，请返回路径选择当前可用任务。');return;
    }
    if (!anchor.leaf_id) { setEntryReady(true);return; }
    if (sharedState.snapshot.leaf_id===anchor.leaf_id && JSON.stringify(sharedState.snapshot.paths)===JSON.stringify(anchor.paths ?? {})) { setEntryReady(true);return; }
    setEntryReady(false);
    void sharedState.save({leaf_id:anchor.leaf_id,paths:anchor.paths ?? {}}).then(saved=>{
      if (!mountedRef.current || conversationIdRef.current!==anchor.conversation_id) return;
      if (saved) setEntryReady(true);
      else {setAnchorRestoreFailed(true);setError('原位置未能恢复。请核对后重试，或返回路径选择可用任务。');}
    });
  },[initialAnchor,learningBrief?.session_id,learningBrief?.path_anchor?.conversation_id,learningBrief?.path_anchor?.leaf_id,conversationId,sharedState.ready,anchorRetry]);
  const visibleMessages = useMemo(() => {
    const byId = new Map(detail?.messages.map(message => [message.id, message]));
    return replyHistory.path.map(id => byId.get(id)!);
  }, [detail?.messages, replyHistory.path]);
  const shareItems = useMemo(() => visibleMessages.flatMap(message =>
    (message.role === 'user' || message.role === 'assistant') && message.content
      ? [{ id: message.id, role: message.role, content: message.content, created_at: message.created_at }]
      : []), [visibleMessages]);
  const interactiveAttempts = useMemo(() => visibleMessages.flatMap(message =>
    message.interactive_attempt ? [message.interactive_attempt] : []), [visibleMessages]);
  const lastAnswer = visibleMessages.at(-1);
  const nextSuggestion = useNextSuggestion('conversation', conversationId,
    lastAnswer?.role === 'assistant' && lastAnswer.status === 'complete' && !lastAnswer.source_scope?.purged ? lastAnswer.id : null,
    entryReady && sharedState.ready && !sharedState.blocked && !branchBusy && !currentRun && !editingMessageId && !pendingSubmissionRef.current && !['loading', 'submitting', 'streaming', 'reconnecting'].includes(status), JSON.stringify(sourceScope));
  const teachingPath = replyHistory.path.join(':');
  useEffect(() => { setSelectedTeachingMode(null); }, [conversationId, teachingPath]);
  useEffect(() => {
    if (!mapLocation || conversationId !== mapLocation.id || !detail?.messages.some(item => item.id === mapLocation.source)) return;
    if (!sharedState.ready) return;
    if (replyHistory.leaf !== mapLocation.source) {
      const source = mapLocation.source; setMapLocation(null);
      void Promise.resolve(replyHistory.locate(source)).then(saved => { if (saved) requestAnimationFrame(() => document.getElementById(`answer-${source}`)?.scrollIntoView({ block: 'center' })); });
      return;
    }
    const frame = requestAnimationFrame(() => {
      document.getElementById(`answer-${mapLocation.source}`)?.scrollIntoView({ block: 'center' });
      setMapLocation(null);
    });
    return () => cancelAnimationFrame(frame);
  }, [mapLocation, conversationId, detail, replyHistory.leaf, sharedState.ready]);


  useEffect(() => {
    setEditingMessageId(null); setMaterialVersions([]); setHelpHistoryOpen(false); setFailedHelpDisplays({});
  }, [conversationId]);

  conversationIdRef.current = conversationId;
  currentRunRef.current = currentRun;

  function sessionContext() {
    return conversationContextRef.current ?? { scope: effectiveScope, targetId: effectiveTargetId };
  }

  function persistSession(extra: Partial<RoomSession> = {}) {
    if (!mountedRef.current) return;
    const current = sessionContext();
    const previous = readCurrentSession();
    writeSession({
      taskId: current.scope === "task" ? current.targetId : null,
      contextScope: current.scope,
      targetId: current.targetId,
      conversationId: conversationIdRef.current ?? previous?.conversationId ?? null,
      runId: currentRunRef.current?.id ?? runIdRef.current ?? previous?.runId ?? null,
      initialDraft: previous?.initialDraft ?? null,
      open: true,
      draftConfig: previous?.draftConfig ?? null,
      learningBrief,
      ...extra,
    }, storageKey);
  }

  const saveCurrentSession = useCallback((extra: Partial<RoomSession> = {}) => {
    persistSession(extra);
  }, [effectiveScope, effectiveTargetId, coachMode]);

  const pollTitle = useCallback(async (id: string, attempt = 0) => {
    if (!mountedRef.current || attempt >= 25) return;
    const next = await readConversation(id);
    if (!mountedRef.current || conversationIdRef.current !== id) return;
    setDetail(previous => previous?.conversation.id === id && next.conversation.title_revision >= previous.conversation.title_revision
      ? { ...previous, conversation: next.conversation } : previous);
    setConversations((items) => upsertConversation(items, conversationListItem(next)));
    const pending = ["queued", "running"].includes(next.conversation.title_generation_status);
    const awaitingQueue = next.conversation.title_generation_status === "pending"
      && ["placeholder", "fallback"].includes(next.conversation.title_source)
      && attempt < 5;
    setTitleBusy(pending);
    if (pending || awaitingQueue) {
      titlePollTimerRef.current = window.setTimeout(() => void pollTitle(id, attempt + 1), 800);
    }
  }, [readConversation]);

  const reconcile = useCallback(async (id: string) => {
    const epoch = contentEpochRef.current;
    const next = await readConversation(id);
    if (!mountedRef.current || conversationIdRef.current !== id || contentEpochRef.current !== epoch) return next;
    setDetail(next);
    setConversations((items) => upsertConversation(items, conversationListItem(next), true));
    if (next.active_run) {
      runIdRef.current = next.active_run.id;
      saveCurrentSession({ conversationId: id, runId: next.active_run.id });
    } else {
      runIdRef.current = null;
      const previous = readCurrentSession();
      persistSession(previous?.pending
        ? { conversationId: id, runId: null, pending: previous.pending }
        : { conversationId: id, runId: null });
    }
    return next;
  }, [effectiveScope, effectiveTargetId, saveCurrentSession, readConversation]);

  const subscribe = useCallback(async (run: AiRun, attempt = 0) => {
    if (!mountedRef.current) return;
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    runIdRef.current = run.id;
    cancelRequestedRef.current = false;
    setStatus(attempt ? "reconnecting" : "streaming");
    if (!attempt && sendMetrics.current?.runId===run.id) {
      sendMetrics.current.subscribed=performance.now()-sendMetrics.current.started;
      flushDisplayMetrics();
    }
    saveCurrentSession({ runId: run.id });
    let terminal = false;
    let frame = 0;
    let contentDelta = '', reasoningDelta = '';
    let latestTrace: GenerationTrace | undefined;
    let hasTrace = false;
    const flush = () => {
      frame = 0;
      if (controller.signal.aborted || runIdRef.current !== run.id || !mountedRef.current) return;
      const content = contentDelta, reasoning = reasoningDelta, trace = latestTrace;
      contentDelta = reasoningDelta = '';
      latestTrace = undefined;
      setDetail(previous => {
        if (!previous) return previous;
        const id = run.response_message_id;
        const message = previous.messages.find(item => item.id === id);
        return { ...previous, messages: upsertAssistantMessage(previous.messages, id,
          (message?.content ?? '') + content, 'streaming', (message?.reasoning_content ?? '') + reasoning,
          undefined, trace) };
      });
    };
    try {
      await streamAiRun(run.id, (event: AiStreamEvent) => {
        if (!mountedRef.current || runIdRef.current !== run.id) return;
        contentEpochRef.current++;
        if (event.type === 'progress') {
          if (event.data.run_id===run.id) setRunProgress({id:run.id,progress:event.data.progress});
          return;
        }
        // Older service versions may close an overloaded subscription while
        // the same generation is still alive. Reconnect instead of failing it.
        if (event.type === "error" && event.data.kind === "subscriber_lag") {
          throw new Error("正在恢复回答连接");
        }
        if (event.type === "start") {
          cancelAnimationFrame(frame);
          frame = 0;
          latestTrace = undefined;
          hasTrace = Boolean(event.data.generation_trace);
          contentDelta = reasoningDelta = '';
          if (event.data.progress) setRunProgress({id:run.id,progress:event.data.progress});
          setError("");
          setStatus("streaming");
          terminal = false;
          setDetail((previous) => previous ? {
            ...previous,
            active_run: { ...(previous.active_run ?? run), status: event.data.status },
            messages: upsertAssistantMessage(
              previous.messages,
              event.data.message_id,
              event.data.content,
              "streaming",
              event.data.reasoning_content,
              event.data.search_trace,
              event.data.generation_trace,
              event.data.coach,
            ),
          } : previous);
          return;
        }
        if (event.type === "search") {
          if (event.data.run_id !== run.id) return;
          setDetail(previous => previous ? { ...previous, messages: previous.messages.map(message => message.id === event.data.message_id ? { ...message, search_trace: event.data.trace } : message) } : previous);
          return;
        }
        if (event.type === 'process' || event.type === 'delta') {
          if (event.type === 'process') {
            if (event.data.run_id !== run.id) return;
            hasTrace = true;
            latestTrace = event.data.trace;
          } else if (event.data.kind === 'content') contentDelta += event.data.text;
          else reasoningDelta += event.data.text;
          // The process snapshot drives this view. Fold raw text deltas into
          // the next snapshot instead of repainting the room a second time.
          if (!frame && (!hasTrace || event.type === 'process')) frame = requestAnimationFrame(flush);
          return;
        }
        cancelAnimationFrame(frame);
        frame = 0;
        terminal = true;
        if (event.type === "done") {
          setStatus(event.data.status === "canceled" ? "canceled" : "succeeded");
        } else {
          setError(event.data.message || "AI 运行失败");
          setStatus("failed");
        }
        setDetail((previous) => previous ? {
          ...previous,
          active_run: null,
          messages: upsertAssistantMessage(
            previous.messages,
            event.data.message_id,
            event.data.content,
            event.type === "done" && event.data.status === "succeeded" ? "complete" : event.type === "done" ? "canceled" : "failed",
            event.data.reasoning_content,
            event.data.search_trace,
            event.data.generation_trace,
            event.data.coach,
          ),
        } : previous);
        persistSession({ conversationId: run.conversation_id, runId: null });
      }, controller.signal);
      if (!terminal && !controller.signal.aborted && !cancelRequestedRef.current) {
        throw new Error("流式连接提前结束");
      }
      if (terminal && mountedRef.current && runIdRef.current === run.id && conversationIdRef.current === run.conversation_id) {
        const next = await reconcile(run.conversation_id);
        if (["pending", "queued", "running"].includes(next.conversation.title_generation_status)
          && ["placeholder", "fallback"].includes(next.conversation.title_source)) {
          setTitleBusy(["queued", "running"].includes(next.conversation.title_generation_status));
          void pollTitle(run.conversation_id);
        }
      }
    } catch (reason: unknown) {
      if (controller.signal.aborted || cancelRequestedRef.current || !mountedRef.current) return;
      if (attempt < MAX_RECONNECT_ATTEMPTS) {
        setStatus("reconnecting");
        reconnectTimerRef.current = window.setTimeout(() => {
          void subscribeRef.current(run, attempt + 1);
        }, 500 * 2 ** attempt);
      } else {
        setStatus("failed");
        setError(reason instanceof Error ? reason.message : "流式连接失败，请重试");
      }
    } finally {
      cancelAnimationFrame(frame);
    }
  }, [effectiveScope, effectiveTargetId, pollTitle, reconcile, saveCurrentSession]);

  subscribeRef.current = subscribe;

  const activateConversation = useCallback(async (id: string) => {
    if (learningBrief?.session_id) await selectLearningRoomConversation(learningBrief.session_id, id);
    const next = await readConversation(id);
    if (!mountedRef.current) return;
    conversationIdRef.current = id;
    draftKey.current = conversationDraftKey(id);
    let savedDraft = readDeviceDraft(draftKey.current);
    if (savedDraft.pending?.conversationId === id) {
      const accepted = next.messages.some(message => message.client_message_id === savedDraft.pending!.clientMessageId);
      if (accepted) {
        acceptDraftAttachments(draftOwnerId, 'conversation', id, savedDraft.pending.attachmentVersionIds ?? []);
        if (savedDraft.pending.editMessageId) writeLocalDraft(deviceDraftKey(draftOwnerId, 'edit-conversation', savedDraft.pending.editMessageId), null);
        savedDraft = acceptedDeviceDraft(savedDraft);
        saveDraft(savedDraft);
        pendingSubmissionRef.current = null;
        pendingContentRef.current = null;
        persistSession({ pending: undefined });
      } else {
        pendingSubmissionRef.current = savedDraft.pending;
        pendingContentRef.current = savedDraft.pendingText ?? null;
        setError('上次发送结果尚未确认，请用原问题重试。');
      }
    }
    setDraft(savedDraft.text);
    setDetail(next);
    conversationContextRef.current = conversationContext(next);
    setDraftConfig(null);
    setConversations((items) => upsertConversation(items, conversationListItem(next)));
    const titlePending = ["queued", "running"].includes(next.conversation.title_generation_status);
    setTitleBusy(titlePending);
    if (titlePending) void pollTitle(id);
    if (next.active_run) {
      runIdRef.current = next.active_run.id;
      persistSession({ conversationId: id, runId: next.active_run.id });
      void subscribeRef.current(next.active_run);
    } else {
      runIdRef.current = null;
      persistSession({ conversationId: id, runId: null });
      setStatus("idle");
    }
    return next;
  }, [effectiveScope, effectiveTargetId, pollTitle, learningBrief?.session_id, readConversation, draftOwnerId]);

  const loadRoom = useCallback(async () => {
    setEntryReady(false);
    setStatus("loading");
    setError("");
    setHistoryLoading(true);
    setHistoryError("");
    setHistoryActionError("");
    const saved = readCurrentSession();
    const savedForEntry = saved?.contextScope === effectiveScope && saved.targetId === effectiveTargetId
      && saved.learningBrief?.session_id === learningBrief?.session_id ? saved : null;
    try {
      const [entryContext, conversationItems, providerList, room] = await Promise.all([
        coachMode ? Promise.resolve(null) : getAiContextPreview(effectiveScope, effectiveTargetId),
        listConversations().catch((reason: unknown) => {
          setHistoryError(reason instanceof Error ? reason.message : "对话历史加载失败");
          return [] as AiConversation[];
        }),
        listAiProviders(),
        learningBrief?.session_id ? getLearningRoom(learningBrief.session_id) : Promise.resolve(null),
      ]);
      if (!mountedRef.current) return;
      if (room && (room.brief.delegation_id !== learningBrief?.delegation_id || room.brief.action_id !== learningBrief?.action_id)) {
        throw new Error('学习室与当前任务不一致，已停止恢复，请返回后重新进入。');
      }
      if (room && learningBrief?.session_id && !learningBrief.history_only) await recordLearningRoomEntry(learningBrief.session_id);
      if (room && learningBrief?.continuity_review_id && learningBrief.session_id && !learningBrief.history_only) {
        await chooseReturnReview(learningBrief.continuity_review_id, "entered", `entered:${learningBrief.continuity_review_id}:${learningBrief.session_id}`, undefined, learningBrief.session_id);
      }
      setContext(entryContext);
      setProviders(providerList);
      setConversations(room ? conversationItems.filter((item) => room.conversation_ids.includes(item.id)) : conversationItems);
      setHistoryLoading(false);
      setDraftConfig(savedForEntry?.draftConfig ?? null);
      const savedConversation = savedForEntry?.conversationId
        ? conversationItems.find((item) => item.id === savedForEntry.conversationId)
        : null;
      let candidate = (!initialDraft || coachMode) && savedConversation && conversationMatchesEntry(savedConversation, effectiveScope, effectiveTargetId)
        ? savedConversation.id
        : null;
      if (room) {
        const anchorConversation=learningBrief?.path_anchor?.conversation_id;
        if (anchorConversation && !room.conversation_ids.includes(anchorConversation)) {
          throw new Error('原对话位置已不可读取，请返回路径选择当前可用任务。');
        }
        candidate=initialConversationId ?? anchorConversation ?? room.conversation_id;
      }
      if (initialConversationId) candidate = initialConversationId;
      if (newConversation) candidate = null;
      if (!newConversation && !room && !candidate && (!initialDraft || coachMode)) {
        candidate = conversationItems.find((item) => conversationMatchesEntry(item, effectiveScope, effectiveTargetId))?.id ?? null;
      }
      if (candidate) {
        try {
          const restored = await activateConversation(candidate);
          if (savedForEntry?.pending && !readDeviceDraft(conversationDraftKey(candidate)).pending) {
            const accepted = restored?.messages.some(message => message.client_message_id === savedForEntry.pending!.clientMessageId);
            pendingSubmissionRef.current = accepted ? null : savedForEntry.pending;
            pendingContentRef.current = null;
            if (accepted) persistSession({ pending: undefined });
            else setError('上次发送结果尚未确认，请用原问题重试。');
          }
        } catch (reason) {
          if (initialConversationId || learningBrief?.path_anchor?.conversation_id) throw reason;
          pendingSubmissionRef.current = null;
          pendingContentRef.current = null;
          conversationContextRef.current = null;
          persistSession({ conversationId: null, runId: null });
          setStatus("idle");
        }
      } else {
        setDetail(null);
        draftKey.current = entryDraftKey;
        setDraft(readDeviceDraft(entryDraftKey).text || (coachMode ? initialDraft ?? '' : ''));
        setStatus("idle");
      }
      if (mountedRef.current && !(initialAnchor ?? learningBrief?.path_anchor)?.leaf_id) setEntryReady(true);
    } catch (reason: unknown) {
      if (!mountedRef.current) return;
      setHistoryLoading(false);
      setStatus("failed");
      setError(reason instanceof Error ? reason.message : "学习室加载失败");
    }
  }, [activateConversation, initialConversationId, initialAnchor, newConversation, effectiveScope, effectiveTargetId, initialDraft, learningBrief?.session_id, learningBrief?.path_anchor?.conversation_id, learningBrief?.path_anchor?.leaf_id, coachMode, listConversations]);

  useEffect(() => {
    mountedRef.current = true;
    void loadRoom();
    return () => {
      mountedRef.current = false;
      abortRef.current?.abort();
      if (reconnectTimerRef.current !== null) window.clearTimeout(reconnectTimerRef.current);
      if (titlePollTimerRef.current !== null) window.clearTimeout(titlePollTimerRef.current);
    };
  }, [loadRoom]);

  useEffect(() => {
    const content = initialDraft?.trim();
    if (!searchChoice.ready || !content || !entryReady || !modelEffective?.available || !modelEffective.has_api_key || status !== "idle" || (!coachMode && detail?.messages.some((message) => message.role === "user")) || initialDraftSentRef.current === content) return;
    const timer = window.setTimeout(() => {
      if (mountedRef.current) void submitMessage(content, Boolean(draft && draft.trim() !== content));
    }, 0);
    return () => window.clearTimeout(timer);
  }, [detail, initialDraft, draft, provider, providers, status, searchChoice.ready, modelControl.config?.token, modelControl.busy, entryReady, coachMode]);


  useEffect(() => {
    if (openLayer === "history") return;
    setEditingConversationId(null);
    setEditingTitle("");
  }, [openLayer]);

  async function ensureConversation(): Promise<AiConversationDetail> {
    if (detail) return detail;
    if (creatingConversation.current) return creatingConversation.current;
    const current = creationEpoch.current;
    const stillCurrent = () => mountedRef.current && creationEpoch.current === current;
    const create = async () => {
      if (coachMode) coachCreationKey.current ??= coachKey();
      let created: AiConversationDetail = coachMode ? await openCoachConversation(coachCreationKey.current!, true) : await createAiConversation(effectiveScope, effectiveTargetId);
      if (!stillCurrent()) throw new Error('对话已切换，请在当前对话重新上传。');
      if (learningBrief?.session_id) await selectLearningRoomConversation(learningBrief.session_id, created.conversation.id);
      if (draftConfig) {
        await setAiConversationConfig(created.conversation.id, {
          provider_profile_id: draftConfig.providerProfileId,
          provider_model_id: draftConfig.providerModelId,
        });
        created = await readConversation(created.conversation.id);
        setDraftConfig(null);
        saveCurrentSession({ conversationId: created.conversation.id, draftConfig: null });
      }
      if (!stillCurrent()) throw new Error('对话已切换，请在当前对话重新上传。');
      await sharedState.initializeNew(created.conversation.id);
      if (!stillCurrent()) throw new Error('对话已切换，请在当前对话重新上传。');
      if (stillCurrent()) {
        const previousKey = draftKey.current;
        const nextKey = conversationDraftKey(created.conversation.id);
        if (saveDraft(readDeviceDraft(previousKey), nextKey)) writeDeviceDraft(previousKey, { text: '' });
        draftKey.current = nextKey;
        setDetail(created);
        conversationContextRef.current = conversationContext(created);
        conversationIdRef.current = created.conversation.id;
        setConversations((items) => upsertConversation(items, conversationListItem(created), true));
        saveCurrentSession({ conversationId: created.conversation.id, runId: null });
      }
      return created;
    };
    const pending = create(); creatingConversation.current = pending;
    try { return await pending; }
    finally { if (creatingConversation.current === pending) creatingConversation.current = null; }
  }

  function openModelConfig() {
    setOpenLayer('config');
    void ensureConversation().catch(reason => setError(reason instanceof Error ? reason.message : '无法建立对话'));
  }

  async function handleRegenerateTitle() {
    if (!conversationId || titleBusy || !detail?.messages.some((message) => message.status === "complete")) return;
    setTitleBusy(true);
    setError("");
    try {
      await regenerateAiConversationTitle(conversationId);
      void pollTitle(conversationId);
    } catch (reason: unknown) {
      setTitleBusy(false);
      setError(reason instanceof Error ? reason.message : "重新生成标题失败");
    }
  }

  async function handleSend(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (scene && currentRun) { queueDraft(true); return; }
    await submitMessage(draft.trim() || nextSuggestion);
  }

  async function submitMessage(content: string, preserveDraft = false, regenerateMessageId?: string, editMessageId?: string, requestedHelp?: HelpRequestKind | null, requestedAction?: TeachingAction | null, interactiveAttempt?: InteractiveAttempt, queuedId?: string, queuedModel?: QueuedModel): Promise<boolean> {
    if (attachmentBusy || !entryReady || !content || branchBusyRef.current || sendingRef.current || status === "submitting" || status === "streaming" || status === "reconnecting") return false;
    if (!searchChoice.ready && !sharedState.blocked) return false;
    if (sharedState.blocked) { setError("请先确认或修复当前学习状态，再发送消息。"); return false; }
    if (!coachMode && sourceScope.mode !== 'unspecified' && sourceScope.version_ids.length === 0 && !sourceScope.knowledge_base && !pendingSubmissionRef.current) { setError('请先选择至少一个资料版本或知识库，或改为未指定资料。'); return false; }
    const unresolved = pendingSubmissionRef.current;

    if (unresolved && ((pendingContentRef.current !== null && pendingContentRef.current !== content) || unresolved.regenerateMessageId !== regenerateMessageId || unresolved.editMessageId !== editMessageId)) {
      setError("上次发送结果尚未确认。请先用原问题重试，或重新打开对话核对已保存的消息。");
      return false;
    }
    if (!unresolved && (!modelEffective?.available || !modelEffective.has_api_key)) {
      setError("请先配置并启用 AI 提供方");
      return false;
    }
    setError("");
    setStatus("submitting");
    sendMetrics.current={started:performance.now(),runId:null,accepted:0,subscribed:0,visible:new Map(),reported:new Set()};
    sendingRef.current = true;
    const sendEpoch = creationEpoch.current;
    // Creating the first conversation changes the displayed path. Capture the
    // user's choice before that asynchronous change clears the unsent choice.
    const requestedTeachingMode = regenerateMessageId
      ? detail?.messages.find(message => message.id === regenerateMessageId)?.teaching?.requested_mode ?? null
      : selectedTeachingMode;
    const stillCurrent = () => mountedRef.current && creationEpoch.current === sendEpoch;
    let conversation: AiConversationDetail;
    try {
      conversation = await ensureConversation();
      if (!stillCurrent() || conversationIdRef.current !== conversation.conversation.id) return false;
      const savedPending = pendingSubmissionRef.current ?? readCurrentSession()?.pending;
      const canReusePending = Boolean(
        savedPending &&
        savedPending.contextScope === effectiveScope &&
        savedPending.targetId === effectiveTargetId &&
        savedPending.conversationId === conversation.conversation.id &&
        savedPending.regenerateMessageId === regenerateMessageId &&
        savedPending.editMessageId === editMessageId &&
        (!pendingContentRef.current || pendingContentRef.current === content),
      );
      const automatic = !regenerateMessageId && !editMessageId && Boolean(learningBrief && initialDraft?.trim() === content);
      const clientMessageId = canReusePending ? savedPending!.clientMessageId : queuedId ?? `${automatic ? LEARNING_PROMPT_ID_PREFIX : ""}${makeClientMessageId()}`;
      const parentMessageId = canReusePending ? savedPending!.parentMessageId : (!regenerateMessageId && !editMessageId ? replyHistory.leaf ?? undefined : undefined);
      const interactiveAttemptJson = canReusePending ? savedPending!.interactiveAttemptJson : interactiveAttempt ? JSON.stringify(interactiveAttempt) : undefined;
      const frozenSearch = coachMode ? { mode: "off" as const } : canReusePending ? savedPending!.search ?? { mode: "off" as const } : automatic ? { mode: "off" as const } : freezeSearchSelection(searchSelection);
      const frozenHelp = coachMode ? null : canReusePending ? savedPending!.helpRequest ?? null : requestedHelp !== undefined ? requestedHelp : regenerateMessageId ? detail?.messages.find(message => message.id === regenerateMessageId)?.help_record?.request?.kind ?? null : null;
      const frozenTeachingMode = coachMode ? null : canReusePending ? savedPending!.teachingMode ?? null : requestedTeachingMode;
      const frozenTeachingAction = coachMode ? null : canReusePending ? savedPending!.teachingAction ?? null : regenerateMessageId
        ? detail?.messages.find(message => message.id === regenerateMessageId)?.teaching?.requested_action ?? null : requestedAction ?? null;
      const frozenScope = coachMode ? emptySourceScope() : canReusePending ? savedPending!.sourceScope ?? emptySourceScope() : sourceScope;
      const frozenAttachments = coachMode || interactiveAttemptJson ? [] : canReusePending ? savedPending!.attachmentVersionIds ?? [] : regenerateMessageId || editMessageId || automatic ? [] : attachmentDraftIds.filter(id => frozenScope.version_ids.includes(id));
      const frozenModel = canReusePending
        ? { model_override: savedPending!.modelOverride ?? null, model_config_token: savedPending!.modelConfigToken ?? null }
        : queuedModel ? { model_override: queuedModel.model_override, model_config_token: queuedModel.model_config_token }
        : await modelControl.forSend('conversation', conversation.conversation.id);
      if (!stillCurrent()) return false;
      const pending: PendingSubmission = { interactiveAttemptJson, modelOverride: frozenModel.model_override, modelConfigToken: frozenModel.model_config_token, attachmentVersionIds: frozenAttachments, search: frozenSearch, sourceScope: frozenScope, helpRequest: frozenHelp, teachingMode: frozenTeachingMode, teachingAction: frozenTeachingAction, regenerateMessageId, editMessageId, parentMessageId, taskId: effectiveScope === "task" ? effectiveTargetId : null, contextScope: effectiveScope, targetId: effectiveTargetId, conversationId: conversation.conversation.id, clientMessageId };
      pendingSubmissionRef.current = pending;
      pendingContentRef.current = content;
      persistSession({ conversationId: conversation.conversation.id, runId: null, pending });
      saveDraft({ text: preserveDraft ? draft : content, pending, pendingText: content, clearOnAccept: !preserveDraft });
      if (!preserveDraft) setDraft("");
      const result = await sendAiMessage(conversation.conversation.id, content, clientMessageId, { ...frozenModel, ...(interactiveAttemptJson ? { interactive_attempt: JSON.parse(interactiveAttemptJson) as InteractiveAttempt } : {}), current_state_revision: sharedState.revisionFor(conversation.conversation.id), regenerate_message_id: regenerateMessageId, edit_message_id: editMessageId, parent_message_id: parentMessageId, help_request: frozenHelp, teaching_mode: frozenTeachingMode, teaching_action: frozenTeachingAction, source_scope: frozenScope, attachment_version_ids: frozenAttachments, ...(frozenSearch.mode !== "off" ? { search: frozenSearch } : {}) }, !coachMode);
      if (!stillCurrent() || conversationIdRef.current !== conversation.conversation.id) return false;
      if (sendMetrics.current) {sendMetrics.current.runId=result.run.id;sendMetrics.current.accepted=performance.now()-sendMetrics.current.started;}
      setPinTurn(previous => ({ nonce: previous.nonce + 1, messageId: result.run.request_message_id }));
      setRunProgress({id:result.run.id,progress:{phase:'queued',timings:{}}});
      if (!regenerateMessageId && !editMessageId && !automatic && !interactiveAttemptJson) setAttachmentClearSignal(value => value + 1);
      if (initialDraft?.trim() === content) { initialDraftSentRef.current = content; persistSession({ initialDraft: null }); }
      if (!queuedModel) modelControl.clearOnce();
      pendingSubmissionRef.current = null;
      pendingContentRef.current = null;
      const storedDraft = readDeviceDraft(draftKey.current);
      if (storedDraft.pending?.clientMessageId === clientMessageId) saveDraft(acceptedDeviceDraft(storedDraft));
      contentEpochRef.current++;
      const localTitle = fallbackConversationTitle(content);
      setDetail((previous) => {
        const current = previous ?? conversation;
        const shouldUseFallback = current.conversation.title_source === "placeholder"
          && current.conversation.title_generation_status === "pending";
        return {
          ...current,
          conversation: shouldUseFallback ? {
            ...current.conversation,
            title: localTitle,
            title_source: "fallback",
            title_revision: current.conversation.title_revision + 1,
          } : current.conversation,
          messages: result.messages.map(message => ({ ...message, search_trace: message.search_trace === undefined ? current.messages.find(old => old.id === message.id)?.search_trace : message.search_trace })),
          active_run: result.run,
        };
      });
      setConversations((items) => upsertConversation(items, {
        ...conversationListItem(conversation),
        title: conversation.conversation.title_source === "placeholder" ? localTitle : conversation.conversation.title,
        title_source: conversation.conversation.title_source === "placeholder" ? "fallback" : conversation.conversation.title_source,
        last_message_at: new Date().toISOString(),
      }, true));
      runIdRef.current = result.run.id;
      persistSession({ conversationId: conversation.conversation.id, runId: result.run.id, initialDraft: null, pending: undefined });
      void subscribe(result.run);
      // Refresh only selection/revision metadata after subscribing. A delayed
      // full conversation fetch must not overwrite newly streamed content.
      void sharedState.reload(false, conversation.conversation.id, { refreshContent: false });
      return true;
    } catch (reason: unknown) {
      if (!stillCurrent()) return false;
      const stateRejected = isStateRejected(reason);
      if (stateRejected) await sharedState.reload(isStateConflict(reason));
      if (!stillCurrent()) return false;
      if (stateRejected || (reason instanceof ApiError && [400, 409, 422].includes(reason.status ?? 0))) {
        pendingSubmissionRef.current = null;
        pendingContentRef.current = null;
        persistSession({ pending: undefined });
        saveDraft({ text: preserveDraft ? draft : content });
        if (!regenerateMessageId) setSelectedTeachingMode(requestedTeachingMode);
        if (reason instanceof ApiError && reason.status === 409) void modelControl.reload().catch(() => {});
      }
      if (!preserveDraft) setDraft(content);
      setStatus("failed");
      setError(stateRejected ? "消息未发送，请核对最新状态后重新发送。" : attachmentError(reason));
      return false;
    } finally {
      if (creationEpoch.current === sendEpoch) sendingRef.current = false;
    }
  }

  function handleComposerKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (
      event.key !== "Enter" ||
      event.shiftKey ||
      event.ctrlKey ||
      event.metaKey ||
      event.altKey ||
      event.nativeEvent.isComposing ||
      event.nativeEvent.keyCode === 229 ||
      (!canSend && !(scene && currentRun)) ||
      (!draft.trim() && !nextSuggestion)
    ) {
      return;
    }
    event.preventDefault();
    event.currentTarget.form?.requestSubmit();
  }

  async function handleCancel() {
    const run = currentRunRef.current;
    if (!run) return true;
    if (cancelRequestedRef.current) return false;
    cancelRequestedRef.current = true;
    try {
      await cancelAiRun(run.id);
      if (conversationIdRef.current !== run.conversation_id || !mountedRef.current) return false;
      const next = await reconcile(run.conversation_id);
      if (next.active_run) return true; // its existing stream still owns the terminal event
      if (runIdRef.current && runIdRef.current !== run.id) return true;
      abortRef.current?.abort();
      setStatus("canceled");
      return true;
    } catch (reason) {
      if (mountedRef.current) setError(reason instanceof Error ? reason.message : "取消 AI 请求失败");
      return false;
    } finally { cancelRequestedRef.current = false; }
  }

  async function handleRetry() {
    const answer = [...visibleMessages].reverse().find(message => message.role === 'assistant');
    const question = detail?.messages.find(message => message.id === answer?.parent_message_id);
    if (answer && question) await submitMessage(question.content, true, answer.id);
  }

  async function handleContinue(message: AiMessage) {
    if (!message.can_continue || sendingRef.current || branchBusy || currentRun || editingMessageId) return;
    const conversationId = message.conversation_id;
    const epoch = creationEpoch.current;
    sendingRef.current = true;
    setContinuingMessageId(message.id);
    setStatus('submitting');
    setError('');
    sendMetrics.current = { started: performance.now(), runId: null, accepted: 0, subscribed: 0, visible: new Map(), reported: new Set() };
    try {
      const result = await continueAiMessage(conversationId, message.id, !coachMode);
      if (!mountedRef.current || creationEpoch.current !== epoch || conversationIdRef.current !== conversationId) return;
      if (sendMetrics.current) { sendMetrics.current.runId = result.run.id; sendMetrics.current.accepted = performance.now() - sendMetrics.current.started; }
      setRunProgress({ id: result.run.id, progress: { phase: 'queued', timings: {} } });
      setDetail(previous => previous?.conversation.id === conversationId
        ? { ...previous, messages: result.messages, active_run: result.run }
        : previous);
      runIdRef.current = result.run.id;
      persistSession({ conversationId, runId: result.run.id });
      void subscribeRef.current(result.run);
      void sharedState.reload(false, conversationId, { refreshContent: false });
    } catch (reason) {
      if (!mountedRef.current || creationEpoch.current !== epoch) return;
      setStatus('idle');
      setError(reason instanceof Error ? reason.message : '无法继续这次回答，请重新加载后重试。');
    } finally {
      if (creationEpoch.current === epoch) {
        sendingRef.current = false;
        setContinuingMessageId(null);
      }
    }
  }

  function handleNewConversation() {
    setRoomPage(null);
    if (!entryReady || branchBusyRef.current) return;
    coachCreationKey.current = null;
    if (coachMode) initialDraftSentRef.current = initialDraft?.trim() ?? null;
    creationEpoch.current++; creatingConversation.current = null; sendingRef.current = false; setAttachmentContext(value => value + 1);
    abortRef.current?.abort();
    runIdRef.current = null;
    pendingSubmissionRef.current = null;
    pendingContentRef.current = null;
    setDetail(null);
    conversationContextRef.current = null;
    setDraftConfig(null);
    setOpenLayer(null);
    setEditingConversationId(null);
    setEditingTitle("");
    setHistoryActionError("");
    setTitleBusy(false);
    setError("");
    draftKey.current = entryDraftKey;
    setDraft(readDeviceDraft(entryDraftKey).text);
    setSelectedTeachingMode(null);
    setStatus("idle");
    persistSession({ conversationId: null, runId: null, draftConfig: null });
  }

  async function handleConversationSwitch(id: string) {
    setRoomPage(null);
    if (branchBusyRef.current) return;
    if (id === conversationId) {
      setOpenLayer(null);
      return;
    }
    creationEpoch.current++; creatingConversation.current = null; sendingRef.current = false; setAttachmentContext(value => value + 1);
    abortRef.current?.abort();
    if (titlePollTimerRef.current !== null) window.clearTimeout(titlePollTimerRef.current);
    runIdRef.current = null;
    pendingSubmissionRef.current = null;
    pendingContentRef.current = null;
    setOpenLayer(null);
    setError("");
    setStatus("loading");
    try {
      await activateConversation(id);
    } catch (reason: unknown) {
      if (!mountedRef.current) return;
      setStatus("failed");
      setError(reason instanceof Error ? reason.message : "切换对话失败");
    }
  }

  async function reloadConversationHistory() {
    setHistoryLoading(true); setHistoryError('');
    try {
      const [items, room] = await Promise.all([listConversations(), learningBrief?.session_id ? getLearningRoom(learningBrief.session_id) : Promise.resolve(null)]);
      if (mountedRef.current) setConversations(room ? items.filter(item => room.conversation_ids.includes(item.id)) : items);
    } catch (reason) { if (mountedRef.current) setHistoryError(reason instanceof Error ? reason.message : '对话历史无法读取，请重试。'); }
    finally { if (mountedRef.current) setHistoryLoading(false); }
  }

  async function handleBranch(messageId: string) {
    if (!conversationId || !detail || branchBusyRef.current || sendingRef.current || pendingSubmissionRef.current || currentRun || !entryReady || ['loading', 'submitting', 'streaming', 'reconnecting'].includes(status)) return;
    if (sharedState.blocked) return;
    const sourceId = conversationId;
    const key = `${sourceId}:${messageId}`;
    const requestKey = branchKeysRef.current[key] ?? makeClientMessageId();
    branchKeysRef.current[key] = requestKey;
    branchBusyRef.current = true; setBranchBusy(true); setError('');
    try {
      const created = await branchAiConversation(sourceId, messageId, requestKey);
      if (!mountedRef.current) return;
      const nextId = created.conversation.id;
      await sharedState.initializeNew(nextId, { leaf_id: created.messages.at(-1)?.id ?? null, source_scope: created.branch_source_scope ?? emptySourceScope(), search_override: searchSelection });
      saveDraft({ text: draft }, conversationDraftKey(nextId));
      await activateConversation(nextId);
      delete branchKeysRef.current[key];
    } catch (reason) {
      if (mountedRef.current) setError(reason instanceof Error ? reason.message : '创建分支失败，请重试。');
    } finally {
      branchBusyRef.current = false; if (mountedRef.current) setBranchBusy(false);
    }
  }

  function handleStartRename(item: AiConversation) {
    setHistoryActionError("");
    setEditingConversationId(item.id);
    setEditingTitle(item.title);
  }

  function handleCancelRename() {
    if (historyActionBusy) return;
    setEditingConversationId(null);
    setEditingTitle("");
  }

  async function handleRenameConversation(item: AiConversation) {
    const title = editingTitle.trim();
    if (!title) {
      setHistoryActionError("对话标题不能为空");
      return;
    }
    if (title === item.title) {
      handleCancelRename();
      return;
    }
    setHistoryActionBusy(item.id);
    setHistoryActionError("");
    try {
      const next = await renameAiConversation(item.id, title);
      setConversations((items) => upsertConversation(items, conversationListItem(next)));
      if (item.id === conversationId) setDetail(next);
      setEditingConversationId(null);
      setEditingTitle("");
    } catch (reason: unknown) {
      setHistoryActionError(reason instanceof Error ? reason.message : "修改对话标题失败");
    } finally {
      setHistoryActionBusy(null);
    }
  }

  async function moveHistoryItem(target: AiConversation, action: 'archive'|'trash', element: HTMLElement | null) {
    if (historyActionBusy) return;
    setHistoryActionBusy(target.id);
    setHistoryActionError("");
    try {
      await moveHubConversation(target.id, action);
      if (action === 'trash' && element) await dissolveElement(element);
      if (!mountedRef.current) return;
      const remaining = conversations.filter((item) => item.id !== target.id);
      setConversations(remaining);
      if (target.id === conversationId) {
        abortRef.current?.abort();
        if (titlePollTimerRef.current !== null) window.clearTimeout(titlePollTimerRef.current);
        runIdRef.current = null;
        pendingSubmissionRef.current = null;
        pendingContentRef.current = null;
        const replacement = remaining.find((item) => conversationMatchesEntry(item, effectiveScope, effectiveTargetId)) ?? null;
        if (replacement) {
          await activateConversation(replacement.id);
        } else {
          handleNewConversation();
        }
      }
    } catch (reason: unknown) {
      setHistoryActionError(reason instanceof Error ? reason.message : "对话移动失败");
    } finally {
      setHistoryActionBusy(null);
    }
  }

  function closeDeleteDialog() {
    setDeleteTarget(null);
    window.setTimeout(() => {
      if (mountedRef.current) setHistoryDismissSuspended(false);
    }, 0);
  }

  const displayContext = detail ? detail.context : context;
  const displayScope = detail?.conversation.context_scope ?? effectiveScope;
  const contextTitle = coachMode ? "当前学习安排" : learningContextTitle(displayContext, displayScope);
  const conversationTitle = detail?.conversation.title ?? (coachMode ? "新的教练对话" : "新的学习对话");
  const coachActionEpoch = creationEpoch.current;
  useEffect(() => {
    if (detail) clearUnavailableInteractiveDrafts(draftOwnerId, 'conversation', detail.conversation.id, detail.messages.filter(m => m.role === 'assistant'));
  }, [detail, draftOwnerId]);

  const canSend = entryReady && !branchBusy && !sharedState.blocked && Boolean(
    pendingSubmissionRef.current || (!modelControl.busy && modelEffective?.available && modelEffective.has_api_key),
  ) && !["loading", "submitting", "streaming", "reconnecting"].includes(status);
  function captureQueueModel(): QueuedModel | null {
    const { config, saved, busy, runOverride } = modelControl;
    if (!config?.effective.available || !saved || busy || !config.effective.has_api_key) return null;
    const model = config.effective;
    return { model_config_token: config.token, model_override: runOverride, scopeToken: saved.token,
      label: [model.model_display_name || model.model_id, reasoningLabel(model.reasoning)].filter(Boolean).join(' · ') };
  }
  const generatingModel = currentRun && detail?.messages.find(message => message.id === currentRun.response_message_id)?.model_config;
  const queue = useRoomQueue({
    scopeToken: modelControl.saved?.token, captureModel: captureQueueModel, consumeOnce: modelControl.clearOnce,
    storageKey: scene && conversationId ? deviceDraftKey(draftOwnerId, 'room-queue', conversationId) : null,
    active: Boolean(currentRun), report: setError, stop: handleCancel,
    ready: Boolean(scene && canSend && !currentRun && !runIdRef.current && sharedState.ready && !sharedState.busy && searchChoice.ready && !editingMessageId && !attachmentBusy),
    accepted: new Set(detail?.messages.flatMap(message => message.client_message_id ? [message.client_message_id] : [])),
    send: item => submitMessage(item.text, true, undefined, undefined, undefined, undefined, undefined, item.id, item.model),
  });
  function queueDraft(immediate: boolean, text = draft) {
    if (!scene || !currentRun || !text.trim()) return;
    const model = captureQueueModel();
    if (!model) { setError('请等模型设置就绪后再排队。'); return; }
    const item = { id: makeClientMessageId(), text: text.trim(), model };
    if (!queue.add(item, immediate)) return;
    modelControl.clearOnce();
    changeDraft('');
    if (immediate) void queue.promote(item);
  }
  const origin = detail?.branch_origin;
  const parentAvailable = origin && origin.available !== false;
  function backFromRoom() {
    if (branchBusy) return;
    if (editingMessageId) { setEditingMessageId(null); return; }
    if (scene && parentAvailable) {
      void handleConversationSwitch(origin.conversation_id).then(() => setMapLocation({id: origin.conversation_id, source: origin.message_id}));
    } else onBack();
  }
  const navigation = useRoomNavigation({
    enabled:scene, parent:Boolean(parentAvailable), blocked:Boolean(branchBusy || sceneMap || roomPage || openLayer || editingMessageId || verificationOpen || discussionId || completionOpen),
    exit:onBack, back:() => {
      if (sceneMap) return;
      if (roomPage || openLayer) { backSheet(); return; }
      if (discussionId) { setDiscussionId(null); setVerificationOpen(true); return; }
      if (verificationOpen) { setVerificationOpen(false); return; }
      if (completionOpen) { setCompletionOpen(false); return; }
      backFromRoom();
    }
  });
  const teaching = <TeachingState
    key={conversationId ?? 'new'} kind="conversation" scopeId={conversationId ?? ''} pathKey={teachingPath}
    entries={conversationTeachingEntries(visibleMessages)} standalone={!learningBrief && !scene} showImmediate={!learningBrief && !scene}
    defaultMode={sharedState.teachingDefault} selectedMode={pendingSubmissionRef.current ? pendingSubmissionRef.current.teachingMode ?? null : selectedTeachingMode} onModeChange={setSelectedTeachingMode}
    onAction={(action, label) => {setRoomPage(null);void submitMessage(label, true, undefined, undefined, undefined, action)}}
    disabled={!entryReady || attachmentBusy || sharedState.blocked || branchBusy || Boolean(currentRun) || ['loading', 'submitting', 'streaming', 'reconnecting'].includes(status) || Boolean(editingMessageId) || Boolean(pendingSubmissionRef.current)}
    onUpdated={(answerId, record) => setDetail(previous => previous?.conversation.id === conversationId
      ? { ...previous, messages: previous.messages.map(message => message.id === answerId ? { ...message, teaching: record } : message) } : previous)} />;

  const contextControl = (<div className="ai-room-layer-anchor" ref={contextLayerRef}>
            <button
              className={`ai-room-tool-trigger ai-context-trigger${openLayer === "context" ? " is-open" : ""}`}
              type="button"
              aria-label="当前对话信息"
              title="当前对话信息"
              aria-expanded={openLayer === "context"}
              aria-controls="ai-conversation-context-panel"
              onClick={() => setOpenLayer((value) => value === "context" ? null : "context")}
            >
              <MapPin size={14} /><span>{contextTitle}</span>
            </button>
            {openLayer === "context" && <div id="ai-conversation-context-panel" className="ai-layer-panel ai-context-panel">
              <div className="ai-layer-heading"><div><small>{displayScope.toUpperCase()} CONTEXT</small><strong>{contextTitle}</strong></div><button className="icon-button" type="button" onClick={() => setOpenLayer(null)} aria-label="关闭当前对话信息"><X size={15} /></button></div>
              <p className="ai-context-panel-route">{learningContextRoute(displayContext, displayScope)}</p>
              {coachMode ? <p className="coach-context-summary">{(detail as CoachConversationDetail | null)?.coach_context?.summary ?? "打开对话后可核对当前学习安排。"}</p> : displayContext ? <ContextFacts context={displayContext} /> : learningBrief ? <LearningRoomBriefDetails brief={learningBrief} /> : <p>本次对话不自动注入计划数据。</p>}
            </div>}
          </div>);
  const branchMap = (!coachMode && conversationId && <BranchMap {...(scene?{visible:sceneMap,onVisibleChange:setSceneMap}:{})} kind="conversation" id={conversationId} revision={`${detail?.conversation.title}:${detail?.messages.at(-1)?.status}:${detail?.messages.length}`} disabled={branchBusy || Boolean(currentRun) || !entryReady || ['loading', 'submitting', 'streaming', 'reconnecting'].includes(status) || Boolean(editingMessageId) || Boolean(pendingSubmissionRef.current)}
        onNavigate={async (id, source) => { await handleConversationSwitch(id); if (source) setMapLocation({ id, source }); }}
        onRenamed={async () => { const [next, list] = await Promise.all([readConversation(conversationId), listConversations()]); if (conversationIdRef.current === conversationId) { setDetail(next); setConversations(list); } }} />);
  const learningControls = (<>{learningBrief && <><LearningRoomBriefCard brief={learningBrief} conversationId={conversationId} visibleMessages={visibleMessages} teaching={teaching} chatBusy={Boolean(currentRun) || status === "submitting" || status === "streaming" || status === "reconnecting"} /><div className="return-room-actions">
        <button className="button button--quiet" disabled={branchBusy} onClick={async () => { try { const card = await getReturnReview(); if (card) await chooseReturnReview(card.id, "stop_for_now", `room-stop:${card.id}`); onBack(); } catch (reason) { setError(reason instanceof Error ? reason.message : "暂停未保存"); } }}>今天先停</button>
        {learningBrief.delegation_id && !learningBrief.history_only && <button className="button button--quiet" type="button" aria-expanded={completionOpen} onClick={() => setCompletionOpen(value => !value)}>记录本次完成</button>}
        {learningBrief.continuity_review_id && <button className="text-button" onClick={async () => { try { await chooseReturnReview(learningBrief.continuity_review_id!, "corrected", `corrected:${learningBrief.continuity_review_id}`); onBack(); } catch { setError("纠正未保存，请重试"); } }}>恢复错了，重新选择</button>}
      </div></>}
      {!coachMode && !learningBrief && teaching}</>);
  const historyList = (<>
              {historyActionError && <p className="ai-history-action-error" role="alert">{historyActionError}</p>}
              <div className="ai-history-list" aria-label="对话列表">
                {historyLoading ? <p className="ai-history-state">正在加载对话…</p> : historyError ? <><p className="ai-history-state is-error" role="alert">{historyError}</p><button className="text-button" type="button" onClick={() => void reloadConversationHistory()}>重读对话历史</button></> : conversations.length === 0 ? <p className="ai-history-state">还没有历史对话。</p> : conversations.map((item) => {
                  const scope = coachMode ? '学习教练' : scopeLabel(item, effectiveScope, effectiveTargetId);
                  const editing = editingConversationId === item.id;
                  const busy = historyActionBusy === item.id;
                  return <div key={item.id} data-conversation-id={item.id} className={`ai-history-item${item.id === conversationId ? " is-current" : ""}`}>
                    {editing ? <form className="ai-history-edit" onSubmit={(event) => { event.preventDefault(); void handleRenameConversation(item); }}>
                      <input
                        autoFocus
                        aria-label="编辑对话标题"
                        value={editingTitle}
                        maxLength={60}
                        disabled={busy}
                        onChange={(event) => setEditingTitle(event.target.value)}
                        onKeyDown={(event) => {
                          if (event.key === "Escape") {
                            event.preventDefault();
                            handleCancelRename();
                          }
                        }}
                      />
                      <button className="icon-button" type="submit" aria-label="保存对话标题" title="保存" disabled={busy || !editingTitle.trim()}><Check size={14} /></button>
                      <button className="icon-button" type="button" aria-label="取消修改标题" title="取消" disabled={busy} onClick={handleCancelRename}><X size={14} /></button>
                    </form> : <>
                      <button className="ai-history-select" type="button" disabled={branchBusy} aria-current={item.id === conversationId ? "true" : undefined} onClick={() => void handleConversationSwitch(item.id)}>
                        <span><strong>{item.title}</strong>{scope&&<small>{scope}</small>}</span>
                        {item.id === conversationId && <span className="ai-history-current">当前</span>}
                      </button>
                      <div className="ai-history-item-actions">
                        <button className="icon-button" type="button" aria-label={`编辑对话标题：${item.title}`} title="修改标题" disabled={Boolean(historyActionBusy)} onClick={() => handleStartRename(item)}><Pencil size={13} /></button>
                        {!coachMode && <button type="button" className="icon-button" aria-label={`归档对话：${item.title}`}
                          disabled={Boolean(historyActionBusy) || item.id === conversationId && Boolean(detail?.active_run)}
                          onClick={event => void moveHistoryItem(item,'archive',event.currentTarget.closest('.ai-history-item'))}><Archive size={13}/></button>}
                        <button
                          className="icon-button ai-history-delete"
                          type="button"
                          aria-label={`${coachMode ? "清除教练内容" : "删除对话"}：${item.title}`}
                          title={coachMode ? "清除教练内容" : item.id === conversationId && Boolean(detail?.active_run) ? "请先取消当前回答" : "删除对话"}
                          disabled={Boolean(historyActionBusy) || (!coachMode && item.id === conversationId && Boolean(detail?.active_run))}
                          onClick={event => {
                            if (!coachMode) { void moveHistoryItem(item,'trash',event.currentTarget.closest('.ai-history-item')); return; }
                            setHistoryActionError(""); setHistoryDismissSuspended(true); setDeleteTarget(item);
                          }}
                        ><Trash2 size={13} /></button>
                      </div>
                    </>}
                  </div>;
                })}
              </div>
  </>);
  const roomActions = (<div className="ai-room-actions">
          {!coachMode && <button ref={helpHistoryTriggerRef} className="ai-room-tool-trigger" type="button" aria-label="当前对话提示与回答记录" title="提示与回答记录" aria-haspopup="dialog" onClick={() => { setOpenLayer(null); setHelpHistoryOpen(true); }}>
            <ListChecks size={14} /><span>提示与回答记录</span>
          </button>}
          <div className="ai-room-layer-anchor" ref={historyLayerRef}>
            <button
              className={`ai-room-tool-trigger${openLayer === "history" ? " is-open" : ""}`}
              type="button"
              aria-label="对话历史"
              title="对话历史"
              aria-expanded={openLayer === "history"}
              aria-controls="ai-conversation-history-panel"
              onClick={() => setOpenLayer((value) => value === "history" ? null : "history")}
            >
              <History size={14} /><span>对话历史</span>
            </button>
            {openLayer === "history" && <div id="ai-conversation-history-panel" className="ai-layer-panel ai-history-panel">
              <div className="ai-layer-heading"><div><small>HISTORY</small><strong>{coachMode ? "教练对话" : "学习对话"}</strong></div><button className="icon-button" type="button" onClick={() => setOpenLayer(null)} aria-label="关闭对话历史"><X size={15} /></button></div>
              <button className="button button--quiet button--with-icon ai-history-new" type="button" disabled={branchBusy} onClick={handleNewConversation}><Plus size={13} />新建{coachMode ? "教练" : scopeNoun(effectiveScope)}对话</button>
              {historyList}
            </div>}
          </div>
          {!scene && contextControl}
          <div className="ai-room-layer-anchor" ref={configLayerRef}>
            <button
              className={`ai-config-trigger${openLayer === "config" ? " is-open" : ""}`}
              type="button"
              aria-expanded={openLayer === "config"}
              title="对话配置"
              aria-controls="ai-conversation-config-panel"
              onClick={() => { if (openLayer === "config") setOpenLayer(null); else openModelConfig(); }}
            >
              <SlidersHorizontal size={14} /><span>对话配置</span>
            </button>
            {openLayer === "config" && <div id="ai-conversation-config-panel" className="ai-layer-panel ai-config-panel">
              <div className="ai-layer-heading"><div><small>CONVERSATION</small><strong>本次对话配置</strong></div><button className="icon-button" type="button" onClick={() => setOpenLayer(null)} aria-label="关闭对话配置"><X size={15} /></button></div>
              <ModelControlEditor control={modelControl} allowOnce disabled={!conversationId || Boolean(pendingSubmissionRef.current) || status === 'submitting'} />
              {!modelEffective?.has_api_key && <div className="ai-provider-note"><button className="text-button" onClick={onProviderOpen}>配置提供方</button></div>}
              <div className="ai-config-actions">
                <button className="button button--quiet button--with-icon" type="button" disabled={!conversationId || titleBusy || !detail?.messages.some((message) => message.status === "complete")} onClick={() => void handleRegenerateTitle()}><Sparkles size={13} />重新生成标题</button>
              </div>
              <p className="ai-title-note">{detail?.conversation.title_generation_status === "failed" ? "上次标题生成失败，当前保留本地标题。" : "首轮回答成功后自动生成一次；也可在这里手动重生成。"}</p>
            </div>}
          </div>
          {!coachMode && <button className="button button--quiet button--compact button--with-icon" onClick={onProviderOpen} disabled={branchBusy} aria-label="AI 提供方设置" title="AI 提供方设置">
            <SlidersHorizontal size={15} /><span>AI 提供方设置</span>
          </button>}
              {learningBrief?.action_id && learningBrief.delegation_id && <button className="button button--accent button--compact button--with-icon" type="button" disabled={branchBusy} aria-label={verificationCompleted ? "查看验证结果" : "进入验证"} onClick={() => setVerificationOpen(true)}>
            <ShieldCheck size={15} /><span>{verificationCompleted ? "查看验证结果" : "进入验证"}</span>
          </button>}
          <button className="icon-button icon-button--bordered" onClick={handleNewConversation} disabled={!entryReady || branchBusy} title="新建对话" aria-label="新建对话"><Plus size={16} /></button>

        </div>);

  const roomHeader = (
      <header className="ai-room-header">
        <div className="ai-room-heading">
          <button data-room-back={scene || undefined} className="button button--quiet button--compact button--with-icon" onClick={navigation.clickBack} disabled={branchBusy} aria-label={parentAvailable && scene ? "返回来源对话" : "返回工作区"}>
            <ArrowLeft size={15} /><span>返回工作区</span>
          </button>
          {scene ? <h1 className="room-title-badge" title={conversationTitle}><i aria-hidden="true"/><span>{conversationTitle}</span><i aria-hidden="true"/></h1> : <div>
            <p className="eyebrow">{coachMode ? "NAUTILUS" : "LEARNING ROOM"}</p>
            <h1>{coachMode ? teacherName : "学习室"}</h1>
          </div>}
        </div>
        {scene ? <button className="room-menu-trigger" ref={menuTrigger} aria-label="对话更多操作" aria-haspopup="dialog" aria-expanded={!!roomPage||!!openLayer} onClick={()=>setRoomPage('menu')}><MoreHorizontal size={22}/></button> : roomActions}

      </header>
  );

  const helpView=(inline:boolean)=><ConversationHelpDialog inline={inline} key={conversationId ?? 'new'} messages={detail?.messages ?? []} title={conversationTitle} failedDisplays={failedHelpDisplays} triggerRef={scene?menuTrigger:helpHistoryTriggerRef} onRetryDisplay={async message => {
        const characters = failedHelpDisplays[message.id];
        if (!characters || message.conversation_id !== conversationIdRef.current) return;
        const record = await recordAiHelpDisplay(message.conversation_id, message.id, characters);
        setFailedHelpDisplays(previous => { const next = { ...previous }; delete next[message.id]; return next; });
        setDetail(previous => previous?.conversation.id === message.conversation_id ? {
          ...previous, messages: previous.messages.map(item => item.id === message.id ? { ...item, help_record: record } : item),
        } : previous);
      }} onClose={closeHelpHistory} />;
  const sheetPage=openLayer??roomPage;
  const lastPage=useRef<NonNullable<typeof sheetPage>>('menu');
  if(sheetPage)lastPage.current=sheetPage;
  const presented=sheetPage??lastPage.current;
  const titles={menu:'对话操作',help:'提示与回答记录',history:'对话历史',learning:learningBrief?'学习方式与安排':'学习方式',context:'对话详情',config:'对话配置'};
  function backSheet(){if(sheetPage==='menu'){setRoomPage(null);}else if(sheetPage==='config'){setOpenLayer(null);}else if(sheetPage==='help'){showLayer('context');}else{setOpenLayer(null);setRoomPage('menu');}}
  function showLayer(value:'history'|'context'|'config'){setRoomPage(null);setOpenLayer(value);}
  const sheetAction=(name:string,Icon:typeof Plus,action:()=>void,disabled=false)=>(
    <button type="button" disabled={disabled} onClick={action}><Icon size={19}/><span>{name}</span></button>);
  useEffect(()=>{if(verificationOpen||completionOpen){setRoomPage(null);setOpenLayer(null)}},[verificationOpen,completionOpen]);
  // History actions still use the current draft, attachment choices and model settings.
  const currentActions = { submitMessage, handleBranch, handleContinue, handleConversationSwitch,
    persistSession, backFromRoom, switchVersion: replyHistory.switchVersion };
  const actions = useRef(currentActions);
  useLayoutEffect(() => { actions.current = currentActions; });
  const sending = sendingRef.current;
  const pendingSubmission = pendingSubmissionRef.current;
  const messageList = useMemo(() => visibleMessages.length ? visibleMessages.map((message, index) => {
      if (message.role === 'user' && message.branch_conclusion) return null;
      const versions = message.role === 'user'
        ? detail!.messages.filter(item => item.role === 'user' && (item.question_version_id ?? item.id) === (message.question_version_id ?? message.id))
        : detail!.messages.filter(item => item.role === 'assistant' && item.parent_message_id === message.parent_message_id);
      const versionIndex = versions.findIndex(item => item.id === message.id);
      return <div key={message.id} data-message-id={message.id}><InteractiveContext.Provider value={!coachMode && message.role === 'assistant' && !message.source_scope?.purged ? {
        owner: draftOwnerId, kind: 'conversation', id: message.conversation_id, answerId: message.id, definitions: message.interactive,
        attempts: interactiveAttempts, complete: message.status === 'complete', streaming: message.status === 'streaming',
        disabled: !entryReady || branchBusy || sharedState.blocked || Boolean(currentRun) || ["loading", "submitting", "streaming", "reconnecting"].includes(status) || Boolean(editingMessageId), pendingAttemptId: pendingSubmission ? pendingInteractiveId(pendingSubmission.interactiveAttemptJson) : undefined,
        onSubmit: (text, attempt) => actions.current.submitMessage(text, true, undefined, undefined, undefined, undefined, attempt),
      } : null}><MessageBubble scene={scene} editDraftKey={deviceDraftKey(draftOwnerId, 'edit-conversation', message.id)} assistantLabel={scene ? teacherName : undefined} phase={currentRun?.response_message_id===message.id && runProgress?.id===currentRun.id ? runProgress.progress.phase : undefined} coachMode={coachMode} message={message} mergeContinued={visibleMessages.length > index + 1} onMergeNavigate={async (target, source) => { try { await actions.current.handleConversationSwitch(target); setMapLocation({ id: target, source }); } catch (reason) { setError(reason instanceof Error ? reason.message : "来源暂时无法打开"); } }} materialVersions={materialVersions} retryDisabled={!canSend || Boolean(editingMessageId)} branchDisabled={message.status === 'streaming' || Boolean(message.source_scope?.purged) || branchBusy || sending || !!pendingSubmission || Boolean(currentRun) || !entryReady || ['loading', 'submitting', 'streaming', 'reconnecting'].includes(status) || Boolean(editingMessageId)} onBranch={!coachMode && message.role === 'assistant' ? () => void actions.current.handleBranch(message.id) : undefined}
        shareItems={shareItems}
        onHelpDisplay={async characters => {
          try {
            const record = await recordAiHelpDisplay(message.conversation_id, message.id, characters);
            setFailedHelpDisplays(previous => { const next = { ...previous }; delete next[message.id]; return next; });
            setDetail(previous => previous?.conversation.id === message.conversation_id ? {
              ...previous, messages: previous.messages.map(item => item.id === message.id ? { ...item, help_record: record } : item),
            } : previous);
            return record;
          } catch (reason) {
            if (conversationIdRef.current === message.conversation_id) setFailedHelpDisplays(previous => ({ ...previous, [message.id]: characters }));
            throw reason;
          }
        }}
        editing={editingMessageId === message.id}
        editDisabled={!entryReady || branchBusy || Boolean(currentRun) || status === "submitting" || (Boolean(editingMessageId) && editingMessageId !== message.id)}
        sendDisabled={!canSend}
        onStartEdit={() => setEditingMessageId(message.id)}
        onCancelEdit={() => {
          setEditingMessageId(null);
          if (pendingSubmissionRef.current?.editMessageId === message.id) {
            pendingSubmissionRef.current = null; pendingContentRef.current = null;
            actions.current.persistSession({ pending: undefined }); setError("");
            if (status === "failed") setStatus("idle");
          }
        }}
        onSendEdit={text => actions.current.submitMessage(text, true, undefined, message.id)}
        version={{ disabled: branchBusy || Boolean(currentRun) || status === "submitting" || Boolean(editingMessageId), index: versionIndex, count: versions.length,
          onPrevious: () => actions.current.switchVersion(versions[versionIndex - 1].id),
          onNext: () => actions.current.switchVersion(versions[versionIndex + 1].id) }}
        onRetry={message.role === 'assistant' ? () => {
          const question = detail!.messages.find(item => item.id === message.parent_message_id);
          if (question) void actions.current.submitMessage(question.content, true, message.id);
        } : undefined}
        onContinue={message.can_continue ? () => void actions.current.handleContinue(message) : undefined}
        continueDisabled={!entryReady || branchBusy || Boolean(currentRun) || sending || !!pendingSubmission || ['loading', 'submitting', 'streaming', 'reconnecting'].includes(status) || Boolean(editingMessageId)}
        continuing={continuingMessageId === message.id}
        automatic={message.role === "user" && (Boolean(message.client_message_id?.startsWith(LEARNING_PROMPT_ID_PREFIX))
          || Boolean(learningBrief && index === 0 && message.content.startsWith("我正在执行下面这次学习安排。当前阶段只做资料整理、教学和答疑，不进入验证。")
            && ["学习目标：", "本次任务：", "希望形成的能力：", "学习边界：", "停止条件："].every(label => message.content.includes(label))))} /></InteractiveContext.Provider>{scene && origin && message.role === 'assistant' && message.inherited_from?.message_id === origin.message_id && message.inherited_from?.conversation_id === origin.conversation_id && <BranchSourceLink available={!!origin.available} title={origin.title ?? '来源对话'} disabled={!parentAvailable || branchBusy} onClick={() => actions.current.backFromRoom()}/>}
        {coachMode && conversationId && message.role === "assistant" && message.status === "complete" && message.coach?.content_available && <CoachActions conversationId={conversationId} actions={message.coach.actions} canNavigate={() => mountedRef.current && conversationIdRef.current === conversationId && creationEpoch.current === coachActionEpoch} />}</div>;
    }) : (
      <div className="ai-empty-chat">
        <Bot size={24} />
        <h2>{coachMode ? "今天从哪里开始？" : "从一个学习问题开始"}</h2>
        <p>{coachMode ? "说说你有多少时间、精力如何，或一起找回学习节奏。" : emptyRoomCopy(effectiveScope)}</p>
        {coachMode && conversationId && <CoachActions current conversationId={conversationId} actions={(detail as CoachConversationDetail | null)?.coach_context?.actions ?? []} canNavigate={() => mountedRef.current && conversationIdRef.current === conversationId && creationEpoch.current === coachActionEpoch} />}
      </div>
    ), [visibleMessages, detail, shareItems, interactiveAttempts, coachMode, draftOwnerId, entryReady,
    branchBusy, sharedState.blocked, currentRun, status, editingMessageId, pendingSubmission, sending,
    scene, teacherName, runProgress, materialVersions, canSend, continuingMessageId, learningBrief,
    origin, parentAvailable, conversationId, coachActionEpoch, effectiveScope]);
  return (
    <>
      {learningBrief?.action_id && learningBrief.delegation_id && <div className="verification-scroll" hidden={!verificationOpen || Boolean(discussionId)}>
      <LearningVerification
        brief={learningBrief}
        reviewRefreshKey={String(discussionReviewVersion)}
        onBack={() => setVerificationOpen(false)}
        onDiscuss={id => { setDiscussionId(id); setReviewLocation("discussion", id); }}
        onCompleted={() => { setVerificationCompleted(true); onBack(); }}
      />
      </div>}
    {discussionId && <QuestionDiscussion id={discussionId} onNavigate={id => { setDiscussionId(id); setReviewLocation("discussion", id); }} onBack={() => { setDiscussionId(null); setReviewLocation("discussion", null); setDiscussionReviewVersion(value => value + 1); setVerificationOpen(true); }} />}
    {learningBrief?.delegation_id && !learningBrief.history_only && <div className="verification-scroll" hidden={!completionOpen || verificationOpen || Boolean(discussionId)}><div className="verification-page">
      <button className="button button--quiet" type="button" onClick={() => setCompletionOpen(false)}>返回学习室</button>
      <LearningCompletion key={learningBrief.delegation_id} delegationId={learningBrief.delegation_id} onCompleted={onBack} />
    </div></div>}
    <div ref={roomRef} {...navigation.handlers} className={`ai-room${coachMode ? " coach-room" : ""}${scene ? " scene-study-room" : ""}`} style={verificationOpen || completionOpen || discussionId ? { display: "none" } : undefined}>
      {scene && <span className="room-edge-pill" ref={navigation.pill} aria-hidden="true"><ArrowLeft size={20}/></span>}
      {!scene && roomHeader}

    <ModelControlNotice control={modelControl} onOpen={openModelConfig} />
    {(learningBrief || scene) && <CoachImmediateSignal signal={learningBrief || conversationTeachingEntries(visibleMessages).at(-1)?.teaching?.status === 'applied' ? conversationTeachingEntries(visibleMessages).at(-1)?.teaching?.assignment_signal : null} />}
    {!scene && learningControls}

      <div className="ai-chat-with-map">
      <ConversationStateNotice state={sharedState} onSelectPath={() => { void sharedState.save({ leaf_id: detail?.messages.filter(message => !message.source_scope?.purged).at(-1)?.id ?? null, paths: {} }); }} />
      {anchorRestoreFailed && <button className="text-button" type="button" disabled={sharedState.busy} onClick={() => {void sharedState.reload().then(()=>{setError('');setAnchorRetry(value=>value+1);});}}>重试恢复原位置</button>}
      {!scene && branchMap}
      <StudyImageRoom kind="conversation" id={coachMode ? null : conversationId}><LearningChatPanel title={conversationTitle} pinTurnNonce={pinTurn.nonce} pinMessageId={pinTurn.messageId} followSignal={lastAnswer} scrollHeader={scene ? roomHeader : undefined} scrollKey={conversationId ?? 'new'} notice={<>
          {status==='submitting' && <p role="status">准备请求…</p>}
          <OutboundApproval kind="conversation" scopeId={conversationId} active={Boolean(currentRun && detail?.messages.some(m => m.ai_run_id === currentRun.id && m.search_trace?.mode === 'external' && m.search_trace.status === 'running'))} />
          {!scene && detail?.branch_origin && <p className="ai-branch-origin">从另一对话分出 · <button className="text-button" type="button" disabled={branchBusy} onClick={() => void handleConversationSwitch(detail.branch_origin!.conversation_id)}>返回原对话</button></p>}
          {searchChoice.error && <p role="status">{searchChoice.error}</p>}
          {error && <div className="ai-room-error" role="alert"><CircleAlert size={15} /><span>{error}</span></div>}
          {status === "failed" && pendingSubmissionRef.current?.helpRequest && pendingContentRef.current && <button className="button button--quiet ai-retry-button button--with-icon" type="button" onClick={() => void submitMessage(pendingContentRef.current!, true, undefined, undefined, pendingSubmissionRef.current!.helpRequest)}><RefreshCw size={15} />重试发送帮助请求</button>}
          {status === "failed" && pendingSubmissionRef.current?.teachingAction && pendingContentRef.current && <button className="button button--quiet ai-retry-button button--with-icon" type="button" onClick={() => void submitMessage(pendingContentRef.current!, true, undefined, undefined, undefined, pendingSubmissionRef.current!.teachingAction)}><RefreshCw size={15} />重试发送</button>}
          {status === "failed" && !pendingSubmissionRef.current && !editingMessageId && detail?.messages.some((message) => message.role === "user") && (
            <button className="button button--quiet ai-retry-button button--with-icon" onClick={() => void handleRetry()}><RefreshCw size={15} />重新生成</button>
          )}
      </>} composer={<StudyQuestionDock kind="conversation" scopeId={conversationId} active={!coachMode && !!currentRun}><LearningComposer onExpandedChange={setComposerExpanded} queueTray={queue.tray} onQueue={scene && currentRun ? () => queueDraft(false) : undefined} inputError={error} clock={sceneClock} collapseSignal={attachmentClearSignal} nextSuggestion={nextSuggestion} modelSelector={scene && <ConversationModelPicker runningModel={generatingModel?.model_display_name || generatingModel?.model_id || undefined} onProviderOpen={onProviderOpen} onConfigure={openModelConfig} control={modelControl} providers={providers} disabled={!entryReady || branchBusy || sharedState.blocked || Boolean(pendingSubmissionRef.current) || ['loading', 'submitting'].includes(status) || Boolean(editingMessageId)} contextKey={`${effectiveScope}:${effectiveTargetId}:${attachmentContext}`} onPrepare={async () => (await ensureConversation()).conversation.id}/>} scene={scene} onStop={detail?.active_run ? () => void handleCancel() : undefined} id="ai-learning-question" textareaRef={composerRef}
        sendSettings={<ReasoningControl control={modelControl} contextKey={`${effectiveScope}:${effectiveTargetId}:${attachmentContext}`}
          onPrepare={async () => (await ensureConversation()).conversation.id}
          disabled={!entryReady || branchBusy || sharedState.blocked || Boolean(pendingSubmissionRef.current) || ['loading', 'submitting'].includes(status) || Boolean(editingMessageId)} />}
        voiceContext={`${effectiveScope}:${effectiveTargetId}:${attachmentContext}:${conversationId ?? ''}`}
        onVoiceSend={verificationOpen || completionOpen || discussionId ? undefined : text => { if (currentRun) queueDraft(true, text); else void submitMessage(text); }}
        value={draft} onChange={changeDraft} onSubmit={handleSend} onKeyDown={handleComposerKeyDown}
        label={coachMode ? `和${teacherName}说说今天` : "输入学习问题"} sendLabel={coachMode ? "发送" : "发送问题"}
        placeholder={sharedState.busy ? "正在同步当前状态…" : sharedState.blocked ? "请先确认或修复当前学习状态" : currentRun ? "思考中也可随时输入，选择排队或立即打断…" : canSend ? coachMode ? "说说今天的时间、精力，或遇到的困难" : detail?.messages.some(item => item.branch_conclusion && !item.source_scope?.purged) ? "基于合并内容，继续提问…" : `输入关于${scopeNoun(effectiveScope)}的问题` : "请先配置 AI 提供方"}
        attachments={slot => !coachMode && <ComposerAttachments triggerSlot={slot} kind="conversation" id={conversationId} identity={detail?.conversation.identity_id ?? null} contextKey={`${effectiveScope}:${effectiveTargetId}:${attachmentContext}`} scope={sourceScope} versions={materialVersions} onChange={setSourceScope} onVersions={setMaterialVersions} onEnsure={async () => (await ensureConversation()).conversation.id} supportsImages={modelEffective?.supports_image_input} onDraftChange={setAttachmentDraftIds} clearSignal={attachmentClearSignal} onBusyChange={setAttachmentBusy} disabled={!sharedState.ready || Boolean(currentRun) || status === 'submitting' || Boolean(editingMessageId)} />}
        disabled={(!canSend && !(scene && currentRun && !sharedState.blocked)) || Boolean(editingMessageId)} sendDisabled={attachmentBusy || !searchChoice.ready} suggestions={!coachMode && <HelpControls disabled={!canSend || attachmentBusy || Boolean(editingMessageId)} onChoose={(kind, label) => void submitMessage(label, true, undefined, undefined, kind)} />} tools={!coachMode && <><SearchControls value={searchSelection} onChange={changeSearchSelection} onReset={resetSearchSelection} overridden={searchChoice.overridden} disabled={!searchChoice.ready || branchBusy || Boolean(currentRun) || status === 'submitting' || Boolean(editingMessageId)} modelId={modelEffective?.model_id} modelDisplayName={modelEffective?.model_display_name} provider={providers.find(p => p.id === modelEffective?.provider_profile_id)} providerKind={modelEffective?.provider_kind ?? undefined} /><TaskMaterials compact={scene} kind="conversation" id={conversationId} identity={detail?.conversation.identity_id ?? null} scope={sourceScope} onChange={setSourceScope} onVersions={setMaterialVersions} evidenceVersionIds={(detail?.messages ?? []).flatMap(message => message.source_scope?.version_ids ?? [])} disabled={!sharedState.ready || Boolean(currentRun) || status === 'submitting' || Boolean(editingMessageId)} onEnsure={async () => (await ensureConversation()).conversation.id} onPurged={async () => { if (conversationId) { const next = await readConversation(conversationId); if (conversationIdRef.current === conversationId) { setDetail(next); await sharedState.reload(); } } }} candidates={webMaterialCandidates((detail?.messages ?? []).filter(message => message.role === 'assistant').map(message => ({ runId: message.ai_run_id, trace: message.search_trace, complete: message.status === 'complete' })))} /></>} actions={detail?.active_run && <button className="button button--danger button--with-icon" type="button" onClick={() => void handleCancel()}><Square size={14} fill="currentColor" />取消生成</button>}
      /></StudyQuestionDock>}>
        {messageList}
      </LearningChatPanel></StudyImageRoom>
      </div>
      {scene&&<>{branchMap}<InlineChoicesContext.Provider value><ComposerDrawer open={!!sheetPage} suspended={!!deleteTarget} anchor={menuTrigger} title={titles[presented]} onClose={backSheet} className="room-actions-sheet" layerClassName="room-actions-layer">
        {presented!=='menu'&&<header><button type="button" aria-label={presented==='config'||presented==='help'?'返回对话信息':'返回对话操作'} onClick={backSheet}><ArrowLeft size={19}/></button><h2>{titles[presented]}</h2></header>}
        <div className="room-action-content" key={presented}>
        {presented==='menu'&&<div className="room-action-list">
          {sheetAction(titles.learning,BookOpen,()=>setRoomPage('learning'))}
          {conversationId&&sheetAction('分支图',GitBranch,()=>{setRoomPage(null);setSceneMap(true)})}
          {detail?.messages.some(m=>m.role==='assistant' && m.content) && sheetAction('对话详情',ListChecks,()=>showLayer('context'))}
        </div>}
        {presented==='help'&&helpView(true)}
        {presented==='history'&&historyList}
        {presented==='learning'&&<>{learningControls}{learningBrief?.action_id && learningBrief.delegation_id&&
          <button type="button" className="room-action-link" onClick={()=>setVerificationOpen(true)} disabled={branchBusy}>{verificationCompleted?'查看验证结果':'进入验证'}<ChevronRight size={15}/></button>}</>}
        {presented==='context'&&<div className="room-info-content">{displayScope!=='independent'&&<p>{contextTitle}</p>}
          {displayContext?<ContextFacts context={displayContext}/>:learningBrief?<LearningRoomBriefDetails brief={learningBrief}/>:null}
          <div className="room-action-list">
          {conversationId&&detail?.messages.some(m=>m.status==='complete')&&sheetAction(titleBusy?'标题生成中…':'重新生成标题',Sparkles,()=>void handleRegenerateTitle(),titleBusy)}</div>
          {detail?.conversation.title_generation_status==='failed'&&<p role="status">上次标题生成失败，可重新生成。</p>}</div>}
        {presented==='config'&&<><ModelControlEditor compact control={modelControl} allowOnce disabled={!conversationId||Boolean(pendingSubmissionRef.current)||status==='submitting'}/>
          {!modelEffective?.has_api_key&&<button className="room-action-link" onClick={()=>{setOpenLayer(null);onProviderOpen()}}>配置提供方<ChevronRight size={15}/></button>}</>}
        </div>
      </ComposerDrawer></InlineChoicesContext.Provider></>}
      {helpHistoryOpen&&helpView(false)}
      {coachMode && deleteTarget && <CoachPurgeDialog conversation={deleteTarget} onClose={closeDeleteDialog} onCleared={() => { writeDeviceDraft(conversationDraftKey(deleteTarget.id), { text: '' }); setConversations(items => items.filter(item => item.id !== deleteTarget.id)); if (deleteTarget.id === conversationId) { abortRef.current?.abort(); runIdRef.current = null; conversationIdRef.current = null; pendingSubmissionRef.current = null; pendingContentRef.current = null; draftKey.current = entryDraftKey; setDetail(null); setDraft(readDeviceDraft(entryDraftKey).text); setError(""); setStatus("idle"); persistSession({ conversationId: null, runId: null, pending: undefined, initialDraft: null }); } }} />}
    </div>
    </>
  );
}

function scopeNoun(scope: AiContextScope) {
  return { independent: "独立", global: "全局", plan: "当前计划", task: "当前任务" }[scope];
}

function ConversationHelpDialog({ inline, messages, title, failedDisplays, triggerRef, onRetryDisplay, onClose }: {
  inline:boolean; messages: AiMessage[]; title: string; failedDisplays: Record<string, number>;
  triggerRef: RefObject<HTMLButtonElement | null>;
  onRetryDisplay: (message: AiMessage) => Promise<void>;
  onClose: () => void;
}) {
  const dialogRef = useRef<HTMLElement>(null);
  const [retryingId, setRetryingId] = useState<string | null>(null);
  const [retryErrorId, setRetryErrorId] = useState<string | null>(null);
  const entries = messages.filter(message => message.role === 'assistant' && message.help_record);
  useEffect(() => {
    if(inline)return;
    dialogRef.current?.querySelector<HTMLButtonElement>('button')?.focus();
    const onKeyDown = (event: globalThis.KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
      if (event.key !== 'Tab' || !dialogRef.current) return;
      const buttons = Array.from(dialogRef.current.querySelectorAll<HTMLButtonElement>('button:not([disabled])'));
      const first = buttons[0], last = buttons.at(-1);
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus(); }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); }
    };
    document.addEventListener('keydown', onKeyDown);
    return () => { document.removeEventListener('keydown', onKeyDown); triggerRef.current?.focus(); };
  }, [inline,onClose,triggerRef]);

  const content=<div className="ai-help-dialog-body">
        {entries.length === 0 ? <p>当前对话还没有回答记录。</p> : entries.map(message => {
          const question = messages.find(item => item.id === message.parent_message_id);
          const questionVersions = question ? messages.filter(item => item.role === 'user' && (item.question_version_id ?? item.id) === (question.question_version_id ?? question.id)) : [];
          const questionIndex = questionVersions.findIndex(item => item.id === question?.id) + 1;
          const answerVersions = messages.filter(item => item.role === 'assistant' && item.parent_message_id === message.parent_message_id);
          const answerIndex = answerVersions.findIndex(item => item.id === message.id) + 1;
          return <article key={message.id} className="ai-help-dialog-entry">
            <h3>{questionVersions.length===1&&answerVersions.length===1 ? (question?.content ?? '原问题不可用') : <>问题版本 {questionIndex || '?'} / {questionVersions.length || '?'} · 回答版本 {answerIndex} / {answerVersions.length}</>}</h3>
            {message.inherited_from && <p>原对话记录</p>}
            {(questionVersions.length!==1||answerVersions.length!==1)&&<p className="ai-help-dialog-question">{question?.content ?? '原问题不可用'}</p>}
            {inline ? <>
              {message.help_record?.request && <p>{helpRequestLabels[message.help_record.request.kind]}</p>}
              {message.content && <p className="room-help-answer">{message.content}</p>}
              <details className="room-help-details"><summary>查看记录详情</summary><HelpRecordFacts record={message.help_record!}/></details>
            </> : <HelpRecordFacts record={message.help_record!} />}
            {!message.inherited_from && failedDisplays[message.id] && !message.help_record?.display && <p role="alert">页面呈现记录未保存。
              <button className="text-button" type="button" disabled={retryingId === message.id} onClick={async () => {
                setRetryingId(message.id); setRetryErrorId(null);
                try { await onRetryDisplay(message); } catch { setRetryErrorId(message.id); }
                finally { setRetryingId(null); }
              }}>{retryingId === message.id ? '重试中' : '重试保存'}</button>
              {retryErrorId === message.id && ' 重试失败，请稍后再试。'}
            </p>}
          </article>;
        })}
      </div>;
  if(inline)return content;
  return <DialogPortal><div className="dialog-backdrop" role="presentation" onMouseDown={event => { if (event.target === event.currentTarget) onClose(); }}>
    <section ref={dialogRef} tabIndex={-1} className="ai-help-dialog" role="dialog" aria-modal="true" aria-labelledby="ai-help-dialog-title">
      <header className="dialog-header"><div><h2 id="ai-help-dialog-title">提示与回答记录</h2><p className="ai-help-dialog-title">{title}</p></div><button className="icon-button" type="button" aria-label="关闭提示与回答记录" onClick={onClose}><X size={18} /></button></header>
      {content}
    </section>
  </div></DialogPortal>;
}

function learningContextTitle(context: AiLearningContext | null, scope: AiContextScope) {
  if (context?.scope_kind === "task") return context.task_title;
  if (context?.scope_kind === "plan") return context.goal_title;
  if (context?.scope_kind === "global") return "全局学习工作区";
  return scope === "global" ? "全局学习工作区" : scope === "plan" ? "当前计划" : scope === "task" ? "当前任务" : "对话信息";
}

function learningContextRoute(context: AiLearningContext | null, scope: AiContextScope) {
  if (context?.scope_kind === "task") return context.route;
  if (context?.scope_kind === "plan") return `${context.goal_title} / ${context.subject_count} 个科目 / ${context.task_count} 项任务`;
  if (context?.scope_kind === "global") return `全部活动计划 / ${context.plan_counts.total} 个计划 / ${context.task_counts.total} 项待执行任务`;
  return scope === "independent" ? "未关联计划或任务" : "上下文正在加载";
}

function ContextFacts({ context }: { context: AiLearningContext }) {
  if (context.scope_kind === "task") return <dl><div><dt>状态</dt><dd>{context.status}</dd></div><div><dt>截止</dt><dd>{context.due_date}</dd></div><div><dt>进度</dt><dd>{context.progress}%</dd></div></dl>;
  if (context.scope_kind === "plan") return <dl><div><dt>状态</dt><dd>{context.status}</dd></div><div><dt>任务</dt><dd>{context.completed_task_count} / {context.task_count}</dd></div><div><dt>进度</dt><dd>{context.progress}%</dd></div></dl>;
  return <dl><div><dt>计划</dt><dd>{context.plan_counts.total}</dd></div><div><dt>待执行</dt><dd>{context.task_counts.total}</dd></div><div><dt>逾期</dt><dd>{context.task_counts.overdue}</dd></div></dl>;
}

function LearningRoomBriefCard({ brief, conversationId, visibleMessages, chatBusy, teaching }: { brief: LearningRoomBrief; conversationId: string | null; visibleMessages: AiMessage[]; chatBusy: boolean; teaching: ReactNode }) {
  return (
    <section className="ai-room-brief" aria-label="本次学习安排">
      <details>
        <summary>学习安排 · {brief.action_title}</summary>
        <div className="ai-room-brief__route">{brief.goal_title ? `${brief.goal_title} / ${brief.plan_title}` : brief.plan_title}</div>
        <div className="ai-room-brief__items">
          <span><b>成果</b>{brief.outcome_object}；{brief.outcome_behavior}</span>
          {brief.boundaries && <span><b>边界</b>{brief.boundaries}</span>}
          <span><b>停止</b>{brief.stop_conditions}</span>
        </div>
        {teaching}
        {/* Learning position remains a separate, revisable note. */}
        {brief.session_id && <LearningPosition key={`${brief.session_id}:${conversationId}`} sessionId={brief.session_id} conversationId={conversationId} visibleMessages={visibleMessages} chatBusy={chatBusy} />}
      </details>
    </section>
  );
}

function LearningRoomBriefDetails({ brief }: { brief: LearningRoomBrief }) {
  return (
    <dl>
      <>{brief.goal_title && <div><dt>目标</dt><dd>{brief.goal_title}</dd></div>}</>
      <div><dt>任务</dt><dd>{brief.action_title}</dd></div>
      <div><dt>成果</dt><dd>{brief.outcome_object}；{brief.outcome_behavior}</dd></div>
      {brief.boundaries && <div><dt>边界</dt><dd>{brief.boundaries}</dd></div>}
      <div><dt>停止</dt><dd>{brief.stop_conditions}</dd></div>
    </dl>
  );
}

function emptyRoomCopy(scope: AiContextScope) {
  return {
    global: "我会综合多个计划、今日任务和近期截止项，帮助你规划整体学习节奏。",
    plan: "我会围绕当前计划的科目、主题、任务、排期和进度回答。",
    task: "我会结合当前任务及其完整学习路径，帮助你拆解概念、练习和复习。",
    independent: "这个对话不自动注入计划数据，适合自由探索一个学习问题。",
  }[scope];
}

const MessageBubble = memo(function MessageBubble({ scene, editDraftKey, message, assistantLabel, phase, mergeContinued = false, onMergeNavigate, coachMode = false, automatic = false, onRetry, retryDisabled, onContinue, continueDisabled, continuing = false, onBranch, branchDisabled, version, editing, editDisabled, sendDisabled, onStartEdit, onCancelEdit, onSendEdit, onHelpDisplay, materialVersions, shareItems }: {
  scene: boolean; editDraftKey: string | null; message: AiMessage; assistantLabel?: string; phase?: AiRunProgress['phase']; mergeContinued?: boolean; onMergeNavigate: (id: string, sourceId: string) => void; coachMode?: boolean; automatic?: boolean; onRetry?: () => void; retryDisabled?: boolean; onContinue?: () => void; continueDisabled?: boolean; continuing?: boolean; onBranch?: () => void; branchDisabled?: boolean; materialVersions: MaterialVersion[];
  onHelpDisplay: (characters: number) => Promise<NonNullable<AiMessage['help_record']>>; shareItems?: import('./LearningRoomLayout').ShareMessage[];
  version?: { disabled?: boolean; index: number; count: number; onPrevious: () => void; onNext: () => void };
  editing: boolean; editDisabled: boolean; sendDisabled: boolean; onStartEdit: () => void; onCancelEdit: () => void; onSendEdit: (text: string) => Promise<boolean>;
}) {
  const isUser = message.role === "user";
  if (message.branch_conclusion) return isUser ? null : <div id={`answer-${message.id}`}><MergedConversationContext points={message.merge_points} content={message.content} sources={message.merge_sources ?? []} continued={mergeContinued} onNavigate={onMergeNavigate} disabled={branchDisabled} config={message.model_config} purged={Boolean(message.source_scope?.purged)} /></div>;
  if (isUser) return <LearningUserMessage scene={scene} draftKey={editDraftKey} content={message.content} createdAt={message.created_at} shareItems={shareItems} automatic={automatic} version={version}
    editing={editing} editDisabled={editDisabled || Boolean(message.branch_conclusion)} sendDisabled={sendDisabled}
    onStartEdit={onStartEdit} onCancelEdit={onCancelEdit} onSendEdit={onSendEdit}
    attachments={!coachMode && <MessageAttachments kind="conversation" id={message.conversation_id} versionIds={message.attachment_version_ids ?? []} versions={materialVersions} />} />;
  return (
    <LearningMessage assistantLabel={assistantLabel ?? (coachMode ? '学习教练' : 'AI 学习伙伴')} id={`answer-${message.id}`} role="assistant" state={message.status !== "complete" ? message.status : undefined} status={message.status !== "complete" ? (message.status === "streaming" ? ({queued:'等待处理',preparing:'准备请求',waiting:'等待模型响应',reasoning:'思考中',content:'正在回答'}[phase ?? 'queued']) : message.status === "failed" ? "失败" : "已取消") : undefined}>
      {message.inherited_from && <small className="ai-inherited-answer">继承的历史回答</small>}
      <PythonContext.Provider value={!coachMode && message.status === "complete" && !message.inherited_from && !message.source_scope?.purged ? {kind:"conversation",id:message.conversation_id,answer_id:message.id}:null}><AssistantResponse unsuccessful={message.status !== "complete" && message.status !== "streaming"} scene={scene} model={message.model_config?.model_id} key={message.id} trace={message.generation_trace} content={message.content} reasoningContent={message.reasoning_content} searchTrace={message.search_trace} streaming={message.status === "streaming"} /></PythonContext.Provider>
      {message.failure && message.status === 'failed' && <details className="ai-run-failure">
        <summary>错误详情</summary><p>{message.failure.message}</p>
        <div>错误类型：<code>{message.failure.kind}</code></div>
        {message.ai_run_id && <div>运行编号：<code>{message.ai_run_id}</code></div>}
      </details>}
      {message.can_continue && onContinue && <div className="ai-continuation-actions" role="group" aria-label="继续这次回答">
        <p>原回答会保留，续跑结果将作为新的回答版本。</p>
        <button className="button button--quiet ai-retry-button" type="button" disabled={continueDisabled || continuing} onClick={onContinue}>
          {continuing ? '正在生成新回答版本…' : '继续并生成新回答版本'}
        </button>
      </div>}
      {!coachMode && !message.inherited_from && <HelpRecord key={`help:${message.id}`} record={message.help_record} body={message.content} terminal={message.status !== 'streaming'} showDetails={false} onDisplay={onHelpDisplay} />}
      <AnswerMetrics trace={message.generation_trace} />
      {message.status !== 'streaming' && <LearningReplyActions info={<AnswerInfo config={message.model_config} trace={message.generation_trace}/>} hideBranch={coachMode} version={version} content={message.content} onRetry={onRetry} retryDisabled={retryDisabled || Boolean(message.branch_conclusion)} onBranch={onBranch} branchDisabled={branchDisabled} more={!coachMode && <MaterialUse search={scene ? message.search_trace : undefined} process={scene ? message.generation_trace : undefined} scope={message.source_scope} versions={materialVersions} kind="conversation" scopeId={message.conversation_id} />} />}
    </LearningMessage>
  );
});
