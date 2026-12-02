import StudyQuestionDock from './StudyQuestionDock';
import { StudyImageRoom } from './StudyImageRoom';
import { clearUnavailableInteractiveDrafts } from "./interactive-drafts";
import { InteractiveContext } from "./InteractiveLearning";
import { pendingInteractiveId, type InteractionSubmission as InteractiveAttempt } from "./interactive-learning";
import { deviceDraftKey, readLocalDraft, writeLocalDraft, acceptDraftAttachments } from './device-drafts';
import { useNextSuggestion } from './useNextSuggestion';
import AnswerInfo, { AnswerMetrics } from './AnswerInfo';
import { PythonContext } from "./PythonCode";
import useConversationState, { isStateConflict, isStateRejected } from './useConversationState';
import ConversationStateNotice from './ConversationStateNotice';
import { ModelControlEditor, ModelControlNotice, useModelControl } from './ModelControl';
import ReasoningControl from './ReasoningControl';
import BranchMap from './BranchMap';
import BranchSourceLink from './BranchSourceLink';
import { useRoomNavigation } from './useRoomNavigation';
import MergedConversationContext from './MergedConversationContext';
import useReplyHistory from './useReplyHistory';
import { useEffect, useRef, useState } from 'react';
import { useSyncRefresh } from './SyncUpdates';
import { ArrowLeft, Bot, Square } from 'lucide-react';
import { LearningChatPanel, LearningComposer, LearningMessage, LearningUserMessage, LearningReplyActions } from './LearningRoomLayout';
import DiscussionSources from './DiscussionSources';
import QuestionFeedbackContent from './QuestionFeedbackContent';
import LearningMarkdown from './LearningMarkdown';
import SearchControls, { freezeSearchSelection, type SearchSelection } from './SearchControls';
import OutboundApproval from './OutboundApproval';
import AssistantResponse from './AssistantResponse';
import HelpControls from './HelpControls';
import HelpRecord, { HelpRecordFacts } from './HelpRecord';
import TeachingState, { discussionTeachingEntries } from './TeachingState';
import ComposerAttachments from './ComposerAttachments';
import MessageAttachments from './MessageAttachments';
import { attachmentError } from './AttachmentSupport';
import TaskMaterials, { MaterialUse, emptySourceScope, webMaterialCandidates } from './TaskMaterials';
import { ApiError, getQuestionDiscussion, branchQuestionDiscussion, continueDiscussionTurn, sendDiscussionMessage, streamDiscussionTurn, cancelDiscussionTurn, recordDiscussionHelpDisplay, recordReferenceHelpDisplay, type ModelOverride, type HelpRequestKind, type TeachingSelection, type TeachingAction, type QuestionDiscussion as Discussion, type SourceScope, type MaterialVersion } from './api';

type FrozenDiscussionSend = { interactiveAttemptJson?: string; modelOverride: ModelOverride | null; modelConfigToken: string | null; search: SearchSelection; content: string; helpRequest: HelpRequestKind | null; teachingMode: TeachingSelection | null; teachingAction: TeachingAction | null; sourceScope: SourceScope; attachmentVersionIds: string[]; parentTurnId?: string; regenerateTurnId?: string; editTurnId?: string; retry: boolean };
type DiscussionDraft = { text: string; request?: { key: string; snapshot: FrozenDiscussionSend; preserveDraft: boolean } };

const requestId = (): string => crypto.randomUUID?.() ?? `${Date.now()}-${Math.random()}`;
export default function QuestionDiscussion({ id, onBack, onNavigate, standaloneNavigation = false }: { id: string; onBack: () => void; onNavigate: (id: string) => void; standaloneNavigation?: boolean }) {
  const [mapLocation, setMapLocation] = useState<{ id: string; source: string } | null>(null);
  const [discussion, setDiscussion] = useState<Discussion | null>(null);
  const modelControl = useModelControl('discussion', id);
  const modelEntry = useRef<HTMLDetailsElement>(null);
  const modelEffective = modelControl.config?.effective;
  const [content, setContent] = useState('');
  const sharedState = useConversationState('discussion', discussion?.identity_id ?? null, id, async () => {
    const version = generation.current;
    const next = await getQuestionDiscussion(id);
    if (generation.current === version) setDiscussion(next);
  });
  const sourceScope = sharedState.sourceScope;
  const setSourceScope = (value: SourceScope) => sharedState.save({ source_scope: value });
  const searchChoice = sharedState.search;
  const searchSelection = searchChoice.value;
  const [busy, setBusy] = useState(false);
  const [continuingTurnId, setContinuingTurnId] = useState<string | null>(null);
  const [branchBusy, setBranchBusy] = useState(false);
  const [error, setError] = useState('');
  const [pending, setPending] = useState<{ content: string; key: string; failed: boolean; helpRequest: HelpRequestKind | null; teachingMode: TeachingSelection | null; teachingAction: TeachingAction | null; sourceScope: SourceScope; attachmentVersionIds: string[] } | null>(null);
  const [selectedTeachingMode, setSelectedTeachingMode] = useState<TeachingSelection | null>(null);
  const [materialVersions, setMaterialVersions] = useState<MaterialVersion[]>([]);
  const [attachmentDraftIds, setAttachmentDraftIds] = useState<string[]>([]);
  const [pinTurnNonce, setPinTurnNonce] = useState(0);
  const [attachmentClearSignal, setAttachmentClearSignal] = useState(0);
  const [attachmentBusy, setAttachmentBusy] = useState(false);
  const [reconnect, setReconnect] = useState(0);
  const [connectionLost, setConnectionLost] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [editingTurnId, setEditingTurnId] = useState<string | null>(null);
  const editRequest = useRef<{ turnId: string; content: string; key: string } | null>(null);
  const key = useRef(requestId());
  const searchByRequestKey = useRef(new Map<string, FrozenDiscussionSend>());
  const sending = useRef(false);
  const branching = useRef(false);
  const branchKeys = useRef(new Map<string, string>());
  const draftKey = useRef<string | null>(null);
  function saveDraft(patch: Partial<DiscussionDraft>, target = draftKey.current) {
    const saved = { text: '', ...readLocalDraft<DiscussionDraft>(target), ...patch };
    if (!writeLocalDraft(target, saved.text || saved.request ? saved : null)) setError('草稿暂时无法保存到本机，请先保留输入内容。');
  }
  function changeContent(text: string) { setContent(text); saveDraft({ text }); }
  const generation = useRef(0);
  useEffect(() => {
    let active = true;
    generation.current += 1;
    setEditingTurnId(null); editRequest.current = null; searchByRequestKey.current.clear(); setDiscussion(null); setContent(''); draftKey.current = null;  setMaterialVersions([]); setError(''); setPending(null); setBusy(false); setContinuingTurnId(null); setBranchBusy(false); branching.current = false; sending.current = false; key.current = requestId();
    getQuestionDiscussion(id).then(value => { if (active) {
      draftKey.current = deviceDraftKey(value.identity_id, 'discussion', id);
      const saved = readLocalDraft<DiscussionDraft>(draftKey.current);
      if (value.purged) {
        writeLocalDraft(draftKey.current, null);
        for (const turn of value.turns) writeLocalDraft(deviceDraftKey(value.identity_id, 'edit-discussion', turn.id), null);
      } else if (saved && typeof saved.text === 'string') {
        let text = saved.text;
        const request = saved.request;
        if (request?.key && request.snapshot?.content && request.snapshot.sourceScope && Array.isArray(request.snapshot.attachmentVersionIds)) {
          const accepted = value.turns.some(turn => turn.request_key === request.key);
          if (accepted) {
            if (!request.preserveDraft && text === request.snapshot.content) text = '';
            acceptDraftAttachments(value.identity_id, 'discussion', id, request.snapshot.attachmentVersionIds);
            if (request.snapshot.editTurnId) writeLocalDraft(deviceDraftKey(value.identity_id, 'edit-discussion', request.snapshot.editTurnId), null);
            saveDraft({ text, request: undefined });
          } else {
            searchByRequestKey.current.set(request.key, request.snapshot);
            key.current = request.key;
            if (request.snapshot.editTurnId) editRequest.current = { turnId: request.snapshot.editTurnId, content: request.snapshot.content, key: request.key };
            else if (!request.snapshot.regenerateTurnId) setPending({ ...request.snapshot, key: request.key, failed: true });
            setError('上次发送结果尚未确认，请先重试原消息。');
          }
        }
        setContent(text);
      }
      setDiscussion(value);
    } }).catch(reason => { if (active) setError(String(reason.message ?? reason)); });
    return () => { active = false; generation.current += 1; };
  }, [id]);
  useEffect(() => {
    const update = () => { const current = generation.current; void getQuestionDiscussion(id).then(value => { if (generation.current === current) setDiscussion(value); }).catch(() => {}); };
    window.addEventListener('nautilus:image-settings-changed', update);
    return () => window.removeEventListener('nautilus:image-settings-changed', update);
  }, [id]);
  useEffect(() => {
    if (discussion) clearUnavailableInteractiveDrafts(discussion.identity_id ?? null, 'discussion', id, discussion.turns);
  }, [discussion, id]);
  const runningTurn = discussion?.turns.find(turn => turn.status === 'running');
  useSyncRefresh(() => sharedState.reload(), !discussion || sharedState.busy || busy || branchBusy || !!runningTurn || !!editingTurnId);
  const resumedContinuation = !!discussion?.continuing && !continuingTurnId;
  const running = Boolean(runningTurn || resumedContinuation);
  useEffect(() => {
    if (!resumedContinuation) return;
    const controller = new AbortController();
    let timer: number;
    setConnectionLost(false);
    async function refresh() {
      try {
        const next = await getQuestionDiscussion(id, controller.signal);
        if (controller.signal.aborted) return;
        if (next.continuing) { timer = window.setTimeout(refresh, 2000); return; }
        setDiscussion(next); setError('');
        void sharedState.reload(false, id, { refreshContent: false });
      } catch {
        if (!controller.signal.aborted) { setConnectionLost(true); setError('暂时无法恢复续接结果，请重新连接。'); }
      }
    }
    timer = window.setTimeout(refresh, 1500);
    return () => { controller.abort(); clearTimeout(timer); };
  }, [id, resumedContinuation, reconnect]);
  const previousRun = useRef<string | null>(null);
  useEffect(() => {
    const completed = previousRun.current && !runningTurn;
    previousRun.current = runningTurn?.id ?? null;
    if (!completed) return;
    let active = true;
    getQuestionDiscussion(id).then(next => {
      if (active) setDiscussion(previous => previous?.id === id ? { ...previous, title: next.title } : previous);
    }).catch(() => { /* The saved title will also be read when reopening. */ });
    return () => { active = false; };
  }, [id, runningTurn?.id]);

  const replyHistory = useReplyHistory(`discussion:${id}`, (discussion?.turns ?? []).map(turn => ({id:turn.id, parentId:turn.parent_turn_id, groupId:turn.question_id})), runningTurn?.id, { leaf: sharedState.snapshot.leaf_id, paths: sharedState.snapshot.paths, ready: sharedState.ready, select: (leaf_id, paths) => sharedState.save({ leaf_id, paths }) });
  const visibleTurns = replyHistory.path.map(turnId => discussion!.turns.find(turn => turn.id === turnId)!);
  const lastAnswer = visibleTurns.at(-1);
  const nextSuggestion = useNextSuggestion('discussion', id, lastAnswer?.status === 'succeeded' ? lastAnswer.id : null,
    sharedState.ready && !sharedState.blocked && !busy && !branchBusy && !running && !pending && !editingTurnId && !discussion?.purged, JSON.stringify(sourceScope));
  const teachingPath = replyHistory.path.join(':');
  useEffect(() => { setSelectedTeachingMode(null); }, [id, teachingPath]);
  useEffect(() => {
    if (!mapLocation || discussion?.id !== mapLocation.id || !discussion.turns.some(turn => turn.id === mapLocation.source)) return;
    if (!sharedState.ready) return;
    if (replyHistory.leaf !== mapLocation.source) {
      const source = mapLocation.source; setMapLocation(null);
      void Promise.resolve(replyHistory.locate(source)).then(saved => { if (saved) requestAnimationFrame(() => document.getElementById(`turn-${source}`)?.scrollIntoView({ block: 'center' })); });
      return;
    }
    const frame = requestAnimationFrame(() => {
      document.getElementById(`turn-${mapLocation.source}`)?.scrollIntoView({ block: 'center' });
      setMapLocation(null);
    });
    return () => cancelAnimationFrame(frame);
  }, [mapLocation, discussion, replyHistory.leaf, sharedState.ready]);


  useEffect(() => {
    if (!runningTurn) return;
    const controller = new AbortController();
    const turnId = runningTurn.id;
    setConnectionLost(false);
    void (async () => {
      for (let attempt = 0; attempt < 3 && !controller.signal.aborted; attempt++) {
        try {
          await streamDiscussionTurn(id, turnId, update => {
            if (controller.signal.aborted) return;
            setError('');
            setDiscussion(previous => previous && (update.purged
              ? { ...previous, purged: true, source: null, turns: [] }
              : { ...previous, turns: previous.turns.map(turn => turn.id === update.turn.id ? { ...update.turn, search_trace: update.turn.search_trace === undefined ? turn.search_trace : update.turn.search_trace, generation_trace: update.turn.generation_trace === undefined ? turn.generation_trace : update.turn.generation_trace } : turn) }));
          }, controller.signal);
          return;
        } catch {
          if (controller.signal.aborted) return;
          setError('连接已中断，正在恢复回复…');
          // Reading the saved state never resends a prompt or starts another model call.
          try {
            const saved = await getQuestionDiscussion(id);
            if (controller.signal.aborted) return;
            setDiscussion(saved);
            if (!saved.turns.some(turn => turn.id === turnId && turn.status === 'running')) { setError(''); return; }
          } catch { /* Reconnect the existing run below. */ }
          await new Promise(resolve => window.setTimeout(resolve, 500 * (attempt + 1)));
        }
      }
      if (!controller.signal.aborted) { setConnectionLost(true); setError('暂时无法接收回复，已保存的消息仍保留。'); }
    })();
    return () => controller.abort();
  }, [id, runningTurn?.id, reconnect]);

  async function send(text = content, requestKey = key.current, retry = false, preserveDraft = false, regenerateTurnId?: string, editTurnId?: string, requestedHelp?: HelpRequestKind | null, requestedAction?: TeachingAction | null, interactiveAttempt?: InteractiveAttempt): Promise<boolean> {
    if (attachmentBusy || !text.trim() || sending.current || branching.current || running) return false;
    const unresolved = [...searchByRequestKey.current].find(([, saved]) => saved.content === text && saved.regenerateTurnId === regenerateTurnId && saved.editTurnId === editTurnId);
    if (unresolved) requestKey = unresolved[0];
    const savedRequest = readLocalDraft<DiscussionDraft>(draftKey.current)?.request;
    if (savedRequest?.key === requestKey) preserveDraft = savedRequest.preserveDraft;
    if (!searchChoice.ready && !sharedState.blocked) return false;
    if (sharedState.blocked) { setError("请先确认或修复当前学习状态，再发送消息。"); return false; }
    if (sourceScope.mode !== 'unspecified' && sourceScope.version_ids.length === 0 && !sourceScope.knowledge_base && !searchByRequestKey.current.has(requestKey)) { setError('请先选择至少一个资料版本或知识库，或改为未指定资料。'); return false; }
    if (searchByRequestKey.current.size && (!searchByRequestKey.current.has(requestKey) || searchByRequestKey.current.get(requestKey)?.content !== text)) {
      setError('上次发送结果尚未确认。请先重试原消息，或重新打开讨论核对已保存的内容。');
      return false;
    }
    if (!searchByRequestKey.current.has(requestKey) && (modelControl.busy || !modelEffective?.available)) { setError('当前模型配置不可用，请打开模型配置核对。'); return false; }
    const currentGeneration = generation.current;
    sending.current = true; setBusy(true); setError('');
    const frozenHelp = searchByRequestKey.current.has(requestKey) ? searchByRequestKey.current.get(requestKey)!.helpRequest : (requestedHelp !== undefined ? requestedHelp : regenerateTurnId ? discussion?.turns.find(turn => turn.id === regenerateTurnId)?.help_record?.request?.kind ?? null : null);
    const frozenTeachingMode = searchByRequestKey.current.has(requestKey) ? searchByRequestKey.current.get(requestKey)!.teachingMode : regenerateTurnId ? discussion?.turns.find(turn => turn.id === regenerateTurnId)?.teaching?.requested_mode ?? null : selectedTeachingMode;
    const frozenTeachingAction = searchByRequestKey.current.has(requestKey) ? searchByRequestKey.current.get(requestKey)!.teachingAction : regenerateTurnId ? discussion?.turns.find(turn => turn.id === regenerateTurnId)?.teaching?.requested_action ?? null : requestedAction ?? null;
    const interactiveAttemptJson = searchByRequestKey.current.get(requestKey)?.interactiveAttemptJson ?? (interactiveAttempt ? JSON.stringify(interactiveAttempt) : undefined);
    const frozenScope = searchByRequestKey.current.get(requestKey)?.sourceScope ?? sourceScope;
    const frozenAttachments = interactiveAttemptJson ? [] : searchByRequestKey.current.get(requestKey)?.attachmentVersionIds ?? (regenerateTurnId || editTurnId ? [] : attachmentDraftIds.filter(id => frozenScope.version_ids.includes(id)));
    const showsPending = !retry && !regenerateTurnId && !editTurnId;
    if (showsPending) {
      setPinTurnNonce(value => value + 1);
      setPending({ attachmentVersionIds: frozenAttachments, content: text, key: requestKey, failed: false, helpRequest: frozenHelp, teachingMode: frozenTeachingMode, teachingAction: frozenTeachingAction, sourceScope: frozenScope });
      if (!preserveDraft) setContent('');
    }
    try {
      const frozenSearch = searchByRequestKey.current.get(requestKey)?.search ?? freezeSearchSelection(searchSelection);
      const priorModel = searchByRequestKey.current.get(requestKey);
      const frozenModel = priorModel ? { model_override: priorModel.modelOverride, model_config_token: priorModel.modelConfigToken } : await modelControl.forSend();
      const frozen: FrozenDiscussionSend = { interactiveAttemptJson, modelOverride: frozenModel.model_override, modelConfigToken: frozenModel.model_config_token, attachmentVersionIds: frozenAttachments, search: frozenSearch, content: text, helpRequest: frozenHelp, teachingMode: frozenTeachingMode, teachingAction: frozenTeachingAction, sourceScope: frozenScope,
        parentTurnId: priorModel ? priorModel.parentTurnId : regenerateTurnId || editTurnId ? undefined : replyHistory.leaf ?? undefined,
        regenerateTurnId: priorModel?.regenerateTurnId ?? regenerateTurnId, editTurnId: priorModel?.editTurnId ?? editTurnId, retry: priorModel?.retry ?? retry };
      searchByRequestKey.current.set(requestKey, frozen);
      saveDraft({ text: preserveDraft ? content : text, request: { key: requestKey, snapshot: frozen, preserveDraft } });
      const saved = await sendDiscussionMessage(id, text, requestKey, frozen.retry, { ...frozenModel, ...(frozen.interactiveAttemptJson ? { interactive_attempt: JSON.parse(frozen.interactiveAttemptJson) as InteractiveAttempt } : {}), current_state_revision: sharedState.revisionFor(id), regenerate_turn_id: frozen.regenerateTurnId, edit_turn_id: frozen.editTurnId, parent_turn_id: frozen.parentTurnId, help_request: frozenHelp, teaching_mode: frozenTeachingMode, teaching_action: frozenTeachingAction, source_scope: frozenScope, attachment_version_ids: frozenAttachments, ...(frozenSearch.mode !== 'off' ? { search: frozenSearch } : {}) });
      if (generation.current !== currentGeneration) return false;
      if (!showsPending) setPinTurnNonce(value => value + 1);
      if (!regenerateTurnId && !editTurnId && !interactiveAttemptJson) setAttachmentClearSignal(value => value + 1);
      modelControl.clearOnce();
      searchByRequestKey.current.delete(requestKey);
      const stored = readLocalDraft<DiscussionDraft>(draftKey.current);
      if (stored?.request?.key === requestKey) saveDraft({ text: !preserveDraft && stored.text === text ? '' : stored.text, request: undefined });
      setDiscussion(previous => ({ ...saved, turns: saved.turns.map(turn => ({ ...turn, search_trace: turn.search_trace === undefined ? previous?.turns.find(old => old.id === turn.id)?.search_trace : turn.search_trace, generation_trace: turn.generation_trace === undefined ? previous?.turns.find(old => old.id === turn.id)?.generation_trace : turn.generation_trace })) })); setPending(null); key.current = requestId();
      void sharedState.reload(false, id, { refreshContent: false });
      return true;
    } catch (reason) {
      if (generation.current !== currentGeneration) return false;
      const stateRejected = isStateRejected(reason);
      if (stateRejected) await sharedState.reload(isStateConflict(reason));
      if (stateRejected || (reason instanceof ApiError && [400, 409, 422].includes(reason.status ?? 0))) {
        searchByRequestKey.current.delete(requestKey);
        saveDraft({ text: preserveDraft ? content : text, request: undefined });
        if (reason instanceof ApiError && reason.status === 409) void modelControl.reload().catch(() => {});
        if (editRequest.current?.key === requestKey) editRequest.current = null;
        if (key.current === requestKey) key.current = requestId();
        if (showsPending) { setPending(null); if (!preserveDraft) setContent(text); }
      } else if (!retry && !regenerateTurnId && !editTurnId) setPending({ attachmentVersionIds: frozenAttachments, content: text, key: requestKey, failed: true, helpRequest: frozenHelp, teachingMode: frozenTeachingMode, teachingAction: frozenTeachingAction, sourceScope: frozenScope });
      setError(stateRejected ? '消息未发送，请核对最新状态后重新发送。' : attachmentError(reason));
      return false;
    } finally {
      if (generation.current === currentGeneration) { sending.current = false; setBusy(false); }
    }
  }
  async function cancel() {
    if (!runningTurn || cancelling) return;
    const currentGeneration = generation.current;
    setCancelling(true);
    try {
      const saved = await cancelDiscussionTurn(id, runningTurn.id);
      if (generation.current === currentGeneration) { setDiscussion(saved); setError(''); }
    } catch { if (generation.current === currentGeneration) setError('取消未确认，请重试。'); }
    finally { if (generation.current === currentGeneration) setCancelling(false); }
  }
  async function branch(turnId: string) {
    if (!discussion || discussion.purged || !searchChoice.ready || branching.current || sending.current || busy || running || pending || editingTurnId) return;
    const sourceId = id;
    const branchKey = `${sourceId}:${turnId}`;
    const requestKey = branchKeys.current.get(branchKey) ?? requestId();
    branchKeys.current.set(branchKey, requestKey);
    const currentGeneration = generation.current;
    branching.current = true; setBranchBusy(true); setError('');
    try {
      const created = await branchQuestionDiscussion(sourceId, turnId, requestKey);
      if (generation.current !== currentGeneration) return;
      await sharedState.initializeNew(created.id, { leaf_id: created.turns.at(-1)?.id ?? null, source_scope: created.branch_source_scope ?? emptySourceScope(), search_override: searchSelection });
      saveDraft({ text: content }, deviceDraftKey(discussion.identity_id, 'discussion', created.id));
      branchKeys.current.delete(branchKey);
      onNavigate(created.id);
    } catch (reason) {
      if (generation.current === currentGeneration) setError(reason instanceof Error ? reason.message : '创建分支失败，请重试。');
    } finally {
      if (generation.current === currentGeneration) { branching.current = false; setBranchBusy(false); }
    }
  }
  async function continueTurn(turnId: string) {
    if (!discussion || discussion.purged || sending.current || branching.current || running || busy || !sharedState.ready || sharedState.blocked) return;
    const currentGeneration = generation.current;
    sending.current = true; setBusy(true); setContinuingTurnId(turnId); setError('');
    try {
      const next = await continueDiscussionTurn(id, turnId);
      if (generation.current !== currentGeneration) return;
      setDiscussion(next);
      try {
        await sharedState.reload();
      } catch {
        if (generation.current === currentGeneration) setError('新回答已保存，但当前版本位置未能更新。刷新讨论后即可查看。');
      }
      const answer = next.turns.find(turn => turn.retry_of === turnId && turn.status === 'succeeded');
      if (answer && generation.current === currentGeneration) {
        requestAnimationFrame(() => document.getElementById(`turn-${answer.id}`)?.scrollIntoView({ block: 'end' }));
      }
    } catch (reason) {
      if (generation.current === currentGeneration) setError(reason instanceof Error ? reason.message : '续接未完成，请稍后重试。');
    } finally {
      if (generation.current === currentGeneration) { sending.current = false; setBusy(false); setContinuingTurnId(null); }
    }
  }
  const origin=discussion?.branch_origin;
  const navigationBusy=branchBusy || busy || running || Boolean(pending) || Boolean(editingTurnId);
  function returnToParent() {
    if(!origin?.available || navigationBusy)return;
    saveDraft({text:content});setMapLocation({id:origin.discussion_id,source:origin.turn_id});onNavigate(origin.discussion_id);
  }
  const standaloneBack=useRoomNavigation({enabled:standaloneNavigation, parent:Boolean(origin?.available), blocked:navigationBusy,
    back:()=>{if(!navigationBusy){if(origin?.available)returnToParent();else onBack();}},exit:onBack});
  useEffect(()=>{
    if(standaloneNavigation || !origin?.available)return;
    const back=(event:Event)=>{
      if(document.documentElement.hasAttribute('data-branch-history'))return;
      event.preventDefault();
      returnToParent();
    };
    document.addEventListener('nautilus:study-back',back);
    return ()=>document.removeEventListener('nautilus:study-back',back);
  });
  const swipeOrigin=useRef<{x:number;y:number}|null>(null);
  const feedback = discussion?.source?.feedback;
  return <section className="ai-room question-discussion" aria-label="题目学习室"
    onTouchStart={e=>{swipeOrigin.current=null;if(origin?.available&&!navigationBusy&&e.touches.length===1&&
      !(e.target as Element).closest('button,input,textarea,summary,pre,[role="dialog"]'))swipeOrigin.current={x:e.touches[0].clientX,y:e.touches[0].clientY};}}
    onTouchCancel={()=>{swipeOrigin.current=null;}} onTouchEnd={e=>{const from=swipeOrigin.current;swipeOrigin.current=null;
      if(!from||e.touches.length||!e.changedTouches.length)return;
      const dx=e.changedTouches[0].clientX-from.x,dy=e.changedTouches[0].clientY-from.y;
      if(dx < -72 && -dx > Math.abs(dy)*1.6)returnToParent();}}>
    <header className="ai-room-header">
      <div className="ai-room-heading">
        <button className="button button--quiet button--compact button--with-icon" type="button" disabled={navigationBusy} onClick={standaloneBack.clickBack} data-room-back aria-label={origin?.available?"返回父讨论":"返回验证记录"}><ArrowLeft size={15} /><span>{origin?.available?"返回父讨论":"返回验证记录"}</span></button>
        <h1>AI 学习室</h1>
      </div>
      <span className="question-discussion-context">题目讨论</span>
    </header>
    {discussion?.id === id && !discussion.purged && <TeachingState key={id} kind="discussion" scopeId={id} pathKey={teachingPath}
      entries={discussionTeachingEntries(visibleTurns)} standalone
      defaultMode={sharedState.teachingDefault} selectedMode={pending ? pending.teachingMode : selectedTeachingMode} onModeChange={setSelectedTeachingMode}
      onAction={(action, label) => void send(label, key.current, false, true, undefined, undefined, undefined, action)}
      disabled={attachmentBusy || sharedState.blocked || busy || branchBusy || running || Boolean(pending) || Boolean(editingTurnId)}
      onUpdated={(answerId, record) => setDiscussion(previous => previous?.id === id
        ? { ...previous, turns: previous.turns.map(turn => turn.id === answerId ? { ...turn, teaching: record } : turn) } : previous)} />}
    <div className="ai-chat-with-map">
    <BranchMap kind="discussion" id={id} revision={`${discussion?.title}:${discussion?.turns.at(-1)?.status}:${discussion?.turns.length}`} disabled={!discussion || discussion.id !== id || busy || branchBusy || running || Boolean(pending) || Boolean(editingTurnId)}
      onNavigate={(nextId, source) => { saveDraft({ text: content }); if (source) setMapLocation({ id: nextId, source }); onNavigate(nextId); }}
      onRenamed={async () => { const version = generation.current; const next = await getQuestionDiscussion(id); if (generation.current === version) setDiscussion(next); }} />
    <details className="model-control-entry" ref={modelEntry}><summary>模型配置</summary><ModelControlEditor control={modelControl} allowOnce disabled={busy || Boolean(pending) || Boolean(editingTurnId)} /></details>
    <StudyImageRoom kind="discussion" id={id}><LearningChatPanel title={discussion?.title ?? "讨论这道题"} pinTurnNonce={pinTurnNonce} followSignal={pending ?? lastAnswer} scrollKey={id}
      notice={<><ModelControlNotice control={modelControl} onOpen={() => { if (modelEntry.current) modelEntry.current.open = true; }} /><ConversationStateNotice state={sharedState} onSelectPath={() => { void sharedState.save({ leaf_id: discussion?.turns.filter(turn => turn.status !== 'purged').at(-1)?.id ?? null, paths: {} }); }} /><OutboundApproval kind="discussion" scopeId={id} active={Boolean(continuingTurnId || resumedContinuation || runningTurn?.search_trace?.mode === 'external' && runningTurn.search_trace.status === 'running')} />{searchChoice.error && <p role="status">{searchChoice.error}</p>}{error && <p className="ai-room-error" role="alert">{error}</p>}{connectionLost && running && <button type="button" className="button button--quiet ai-retry-button" onClick={() => setReconnect(value => value + 1)}>重新连接回复</button>}</>}
      composer={discussion && !discussion.purged && <StudyQuestionDock kind="discussion" scopeId={id} active={running || !!continuingTurnId}><LearningComposer nextSuggestion={nextSuggestion}
        sendSettings={<ReasoningControl control={modelControl} contextKey={id} disabled={sharedState.blocked || busy || branchBusy || Boolean(pending) || Boolean(editingTurnId)} />}
        id="question-discussion-input" label="继续提问或回答拓展问题" value={content}
        onChange={value => { changeContent(value); key.current = requestId(); }}
        onSubmit={event => { event.preventDefault(); void send(content.trim() || nextSuggestion); }}
        placeholder={discussion.turns.some(turn => turn.branch_conclusion && turn.status !== 'purged') ? "基于合并内容，继续提问…" : "输入关于这道题的问题，或回答拓展问题"}
        disabled={sharedState.blocked || busy || branchBusy || running || Boolean(pending) || Boolean(editingTurnId)}
        attachments={<ComposerAttachments kind="discussion" id={id} identity={discussion.identity_id ?? discussion.verification_id} scope={sourceScope} versions={materialVersions} onChange={setSourceScope} onVersions={setMaterialVersions} supportsImages={modelEffective?.supports_image_input} onDraftChange={setAttachmentDraftIds} clearSignal={attachmentClearSignal} onBusyChange={setAttachmentBusy} disabled={!sharedState.ready || busy || branchBusy || running || Boolean(pending) || Boolean(editingTurnId)} />}
        sendDisabled={!searchChoice.ready || attachmentBusy || modelControl.busy || !modelEffective?.available}
        suggestions={<HelpControls disabled={attachmentBusy || sharedState.blocked || busy || branchBusy || running || Boolean(pending) || Boolean(editingTurnId)} onChoose={(kind, label) => void send(label, key.current, false, true, undefined, undefined, kind)} />} tools={<><SearchControls value={searchSelection} onChange={searchChoice.change} onReset={searchChoice.reset} overridden={searchChoice.overridden} disabled={busy || branchBusy || running || Boolean(pending) || Boolean(editingTurnId) || !searchChoice.ready} modelId={modelEffective?.model_id} modelDisplayName={modelEffective?.model_display_name} providerKind={modelEffective?.provider_kind ?? undefined} /><TaskMaterials kind="discussion" id={id} identity={discussion.identity_id ?? discussion.verification_id} scope={sourceScope} onChange={setSourceScope} onVersions={setMaterialVersions} evidenceVersionIds={discussion.turns.flatMap(turn => turn.source_scope?.version_ids ?? [])} disabled={!sharedState.ready || busy || branchBusy || running || Boolean(pending) || Boolean(editingTurnId)} onPurged={async () => { const current = generation.current; const next = await getQuestionDiscussion(id); if (generation.current === current) { setDiscussion(next); await sharedState.reload(); } }} candidates={webMaterialCandidates(discussion.turns.map(turn => ({ runId: turn.id, trace: turn.search_trace, complete: turn.status === 'succeeded' })))} /></>}
        actions={runningTurn && <button className="button button--danger button--with-icon" type="button" disabled={cancelling} onClick={() => void cancel()}><Square size={14} fill="currentColor" />取消生成</button>}
      /></StudyQuestionDock>}
    >
      {!discussion && !error && <p role="status">正在恢复题目讨论…</p>}
      {discussion?.purged ? <p>关联内容已彻底删除，讨论正文不可恢复。</p> : discussion && <>
        <details className="question-discussion-source" open={!discussion.turns.length && !pending}>
          <summary>题目、当时的回答与反馈</summary>
          <div className="question-discussion-source__body">
            <h3>题目</h3><div className="ai-markdown"><LearningMarkdown>{discussion.source?.question ?? ''}</LearningMarkdown></div>
            {discussion.source?.material && <details><summary>本次参考材料</summary><div className="ai-markdown"><LearningMarkdown>{discussion.source.material}</LearningMarkdown></div></details>}
            <h3>我当时的回答</h3><div className="ai-markdown review-answer"><LearningMarkdown>{discussion.source?.answer || '没有提交本人作答'}</LearningMarkdown></div>
            {feedback && 'question_id' in feedback ? <QuestionFeedbackContent key={`${id}:${discussion.evaluation_id}:${feedback.question_id}`} feedback={feedback} helpDisplay={discussion.help_displays?.[feedback.question_id]} onRecordDisplay={discussion.evaluation_id ? async () => {
              const value = await recordReferenceHelpDisplay(discussion.verification_id, discussion.evaluation_id!, feedback.question_id);
              setDiscussion(previous => previous?.id === id && previous.evaluation_id === discussion.evaluation_id ? { ...previous, help_displays: { ...previous.help_displays, [feedback.question_id]: value } } : previous);
              return value;
            } : undefined} /> : <>
              <p className="form-hint">这次记录未保存逐题反馈，可在讨论中请 AI 重新讲解。</p>
              {feedback?.feedback && <><h3>当时的整体验证总结</h3><div className="ai-markdown"><LearningMarkdown>{feedback.feedback}</LearningMarkdown>{'next_step' in feedback && <LearningMarkdown>{feedback.next_step}</LearningMarkdown>}</div></>}
            </>}
          </div>
        </details>
        {!discussion.turns.length && !pending && <div className="ai-empty-chat"><Bot size={24} /><h2>还有哪里没弄明白？</h2><p>可以追问反馈、比较解法，或回答拓展问题。原验证结果保持不变。</p></div>}
        {visibleTurns.map((turn, turnIndex) => {
          const questionVersions = [...new Map(discussion.turns.filter(item => (item.question_version_id ?? item.question_id) === (turn.question_version_id ?? turn.question_id)).map(item => [item.question_id, item])).values()];
          const questionIndex = questionVersions.findIndex(item => item.question_id === turn.question_id);
          const questionAttachments = discussion.turns.find(item => item.question_id === turn.question_id && item.attachment_version_ids?.length) ?? turn;
          return <div key={turn.id} className="discussion-turn" id={`turn-${turn.id}`}>
          {turn.status === 'purged' ? <p>这轮讨论内容已删除。</p> : turn.branch_conclusion ? <MergedConversationContext content={turn.assistant_content ?? ''} sources={turn.merge_sources ?? []} points={turn.merge_points} continued={visibleTurns.length > turnIndex + 1 || Boolean(pending)} onNavigate={(target, source) => { saveDraft({ text: content }); setMapLocation({ id: target, source }); onNavigate(target); }} disabled={busy || branchBusy || running || Boolean(pending) || Boolean(editingTurnId)} config={turn.model_config} /> : <>
            <LearningUserMessage draftKey={deviceDraftKey(discussion.identity_id, 'edit-discussion', turn.id)} content={turn.user_content ?? ''}
              attachments={<MessageAttachments kind="discussion" id={id} versionIds={questionAttachments.attachment_version_ids ?? []} scope={questionAttachments.source_scope} versions={materialVersions} />}
              editing={editingTurnId === turn.id} editDisabled={Boolean(turn.branch_conclusion) || busy || branchBusy || running || Boolean(pending) || (Boolean(editingTurnId) && editingTurnId !== turn.id)} sendDisabled={busy || branchBusy || running || Boolean(pending)}
              onStartEdit={() => setEditingTurnId(turn.id)}
              onCancelEdit={() => { setEditingTurnId(null); editRequest.current = null; setError(''); }}
              onSendEdit={text => {
                if (editRequest.current?.turnId !== turn.id || editRequest.current.content !== text) editRequest.current = {turnId: turn.id, content: text, key: requestId()};
                return send(text, editRequest.current.key, false, true, undefined, turn.id);
              }}
              version={{ disabled: busy || branchBusy || running || Boolean(pending) || Boolean(editingTurnId), index: questionIndex, count: questionVersions.length,
                onPrevious: () => { const target = questionVersions[questionIndex - 1]; replyHistory.switchVersion(replyHistory.preferredVersion(target.question_id, target.id)); },
                onNext: () => { const target = questionVersions[questionIndex + 1]; replyHistory.switchVersion(replyHistory.preferredVersion(target.question_id, target.id)); } }} />
            <LearningMessage role="assistant" state={turn.status === 'running' ? 'streaming' : turn.status === 'failed' ? (turn.reason === 'cancelled' ? 'canceled' : 'failed') : undefined} status={turn.status === 'running' ? '生成中' : turn.status === 'failed' ? (turn.reason === 'cancelled' ? '已取消' : '失败') : undefined}>
              <InteractiveContext.Provider value={!turn.source_scope?.purged && turn.status !== 'purged' ? {
                owner: discussion.identity_id ?? null, kind: 'discussion', id, answerId: turn.id, definitions: turn.interactive, attempts: visibleTurns.flatMap(t => t.interactive_attempt ? [t.interactive_attempt] : []), complete: turn.status === 'succeeded', streaming: turn.status === 'running',
                disabled: busy || branchBusy || running || Boolean(editingTurnId) || sharedState.blocked, pendingAttemptId: pending ? pendingInteractiveId(searchByRequestKey.current.get(pending.key)?.interactiveAttemptJson) : undefined,
                onSubmit: (text, attempt) => send(text, requestId(), false, true, undefined, undefined, undefined, undefined, attempt),
              } : null}><PythonContext.Provider value={turn.status === 'succeeded' && !turn.inherited_from && !turn.source_scope?.purged ? {kind:'discussion',id,answer_id:turn.id}:null}><AssistantResponse scene model={turn.model_config?.model_id} key={turn.id} trace={turn.generation_trace} content={turn.assistant_content ?? ''} reasoningContent={turn.reasoning_content} searchTrace={turn.search_trace} streaming={turn.status === 'running'} /></PythonContext.Provider></InteractiveContext.Provider>
              {turn.inherited_from ? turn.help_record && <div className="help-record"><details><summary>帮助记录（继承自原讨论）</summary><HelpRecordFacts record={turn.help_record} /></details></div> : <HelpRecord key={`help:${turn.id}`} record={turn.help_record} body={turn.assistant_content ?? ''} terminal={turn.status !== 'running'} onDisplay={characters => recordDiscussionHelpDisplay(id, turn.id, characters)} />}
              {turn.status === 'failed' && <div role="status"><p>{turn.reason === 'cancelled' ? '已取消生成，已收到的内容保留。' : '这次回复未完成，问题和已收到的内容已保存。'}</p>
                {turn.can_continue && <><p className="form-hint">原未完成版本会保留，继续结果将作为新的回答版本。</p><button className="button button--quiet ai-retry-button" type="button" disabled={busy || branchBusy || running || Boolean(pending) || Boolean(editingTurnId) || !sharedState.ready || sharedState.blocked} onClick={() => void continueTurn(turn.id)}>{continuingTurnId === turn.id ? '正在生成新回答版本…' : '继续并生成新回答版本'}</button></>}
              </div>}
              {!turn.branch_conclusion && turn.status === 'succeeded' && turn.sources.length === 0 && <p className="form-hint">{turn.history_searched ? '本轮检索没有找到匹配的历史记录。' : '本轮依据这道题和当前讨论回答，未检索其他历史。'}</p>}
              {turn.sources.length > 0 && <DiscussionSources sources={turn.sources} />}
              <AnswerMetrics trace={turn.generation_trace} />
              {turn.status !== 'running' && <LearningReplyActions info={<AnswerInfo config={turn.model_config} trace={turn.generation_trace}/>} more={<MaterialUse scope={turn.source_scope} versions={materialVersions} kind="discussion" scopeId={id} />} content={turn.assistant_content ?? ''} retryDisabled={Boolean(turn.branch_conclusion) || busy || branchBusy || running || Boolean(pending) || Boolean(editingTurnId) || !turn.user_content}
                onRetry={() => void send(turn.user_content ?? '', requestId(), false, true, turn.id)}
                onBranch={() => void branch(turn.id)} branchDisabled={!searchChoice.ready || busy || branchBusy || running || Boolean(pending) || Boolean(editingTurnId) || Boolean(turn.source_scope?.purged)}
                version={{ disabled: busy || branchBusy || running || Boolean(pending) || Boolean(editingTurnId), index: discussion.turns.filter(item => item.question_id === turn.question_id).findIndex(item => item.id === turn.id), count: discussion.turns.filter(item => item.question_id === turn.question_id).length,
                  onPrevious: () => { const versions = discussion.turns.filter(item => item.question_id === turn.question_id); replyHistory.switchVersion(versions[versions.findIndex(item => item.id === turn.id) - 1].id); },
                  onNext: () => { const versions = discussion.turns.filter(item => item.question_id === turn.question_id); replyHistory.switchVersion(versions[versions.findIndex(item => item.id === turn.id) + 1].id); } }} />}
            </LearningMessage>
          </>}
          {origin && turn.inherited_from?.turn_id===origin.turn_id && turn.inherited_from.discussion_id===origin.discussion_id &&
            <BranchSourceLink available={!!origin.available} title={origin.title??'来源讨论'} disabled={!origin.available||navigationBusy} onClick={returnToParent}/>}
        </div>; })}
        {pending && <>
          <LearningMessage role="user" state={pending.failed ? 'failed' : undefined} status={pending.failed ? '发送未确认' : '发送中'}><div className="ai-message-content">{pending.content}</div></LearningMessage>
          {pending.failed ? <button className="button button--quiet ai-retry-button" type="button" disabled={branchBusy} onClick={() => void send(pending.content, pending.key, false, true, undefined, undefined, pending.helpRequest, pending.teachingAction)}>重试发送</button> : <LearningMessage role="assistant" status="生成中"><div className="ai-message-content">…</div></LearningMessage>}
        </>}
      </>}
    </LearningChatPanel></StudyImageRoom>
    </div>
  </section>;
}
