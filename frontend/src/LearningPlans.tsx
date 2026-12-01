import { useSyncRefresh } from './SyncUpdates';
import { useEffect, useRef, useState } from 'react';
import { chooseReturnReview, getLearningRoom, getLearningState, getReturnReview, type LearningRoomBrief, type LearningState } from './api';
import { BookOpen, ChevronDown, ChevronRight, Plus } from 'lucide-react';
import ScopedModelControl from './ModelControl';
import GoalClosure, { goalIsClosed, goalStatusLabel } from './GoalClosure';
import LearningPlanOrganization, { PlanCreateDialog, PlanTaskDialog } from './LearningPlanOrganization';
import LearningPaths from './LearningPaths';
import LearningCommitments from './LearningCommitments';
import BackgroundCoach from './BackgroundCoach';

function ProgressTrack({ completed, total, compact = false }: { completed: number; total: number; compact?: boolean }) {
  const percent = total ? Math.round(completed * 100 / total) : 0;
  return <span className="learning-plan-progress">
    <span className="learning-plan-progress__track" role="progressbar" aria-label="任务完成进度"
      aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent} aria-valuetext={`${completed} / ${total} 项任务已完成`}>
      <span style={{ width: `${percent}%` }} />
    </span>
    {!compact && <b>{completed} / {total} · {percent}%</b>}
  </span>;
}

function PlanUtilities({ planId }: { planId: string }) {
  const [expanded, setExpanded] = useState<'model' | 'coach' | null>(null);
  const modelPanel = useRef<HTMLDivElement>(null);
  useEffect(() => {
    // Drive the shared editor's native disclosure from the plan toolbar.
    const entry = modelPanel.current?.querySelector('details');
    if (entry) entry.open = expanded === 'model';
  }, [expanded]);
  return <div className="learning-plan-utility">
    <button type="button" aria-controls="plan-model-panel" aria-expanded={expanded === 'model'}
      onClick={() => setExpanded(expanded === 'model' ? null : 'model')}>计划模型 <ChevronDown size={14} /></button>
    <button type="button" aria-controls="plan-coach-panel" aria-expanded={expanded === 'coach'}
      onClick={() => setExpanded(expanded === 'coach' ? null : 'coach')}>自动复盘 <ChevronDown size={14} /></button>
    <div id="plan-model-panel" ref={modelPanel} hidden={expanded !== 'model'}><ScopedModelControl key={planId} kind="plan" id={planId} /></div>
    <div id="plan-coach-panel" hidden={expanded !== 'coach'}><BackgroundCoach key={planId} scope="plan" planId={planId} /></div>
  </div>;
}

export default function LearningPlans({ onCreate, onOpenRecord, onLearning }: {
  onCreate: (planId?: string) => void; onOpenRecord: (delegationId: string) => void; onLearning: (brief: LearningRoomBrief) => void;
}) {
  const [state, setState] = useState<LearningState | null>(null);
  const [planId, setPlanId] = useState<string | null>(() => new URLSearchParams(window.location.search).get('plan'));
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [reviewGoalId, setReviewGoalId] = useState<string | null>(null);
  const [creatingPlan, setCreatingPlan] = useState(false);
  const [taskPlanId, setTaskPlanId] = useState<string | null>(null);
  const coachEntryOpened = useRef(false);
  const [planView, setPlanView] = useState<'tasks'|'path'|'commitments'>(() => {const value=new URLSearchParams(window.location.search).get('plan_view');return value==='path'||value==='commitments'?value:'tasks';});
  useSyncRefresh(() => refresh().catch(reason => setError(reason.message)), busy || creatingPlan || !!taskPlanId || !!reviewGoalId);
  useEffect(() => { getLearningState().then(setState).catch(reason => setError(reason.message)); }, []);
  const plans = state?.plans ?? [];
  const selected = plans.find(plan => plan.id === planId) ?? (planId ? null : plans[0]);
  const goal = state?.goals.find(item => item.id === selected?.goal_id);
  const closedGoal = goal ? goalIsClosed(goal.status) : false;
  const taskIds = new Set(state?.action_links.filter(link => link.plan_id === selected?.id).map(link => link.action_id));
  const tasks = state?.actions.filter(action => taskIds.has(action.id) && !action.deleted && action.status !== 'cancelled').sort((a, b) => a.created_at.localeCompare(b.created_at)) ?? [];
  const targetAction = new URLSearchParams(window.location.search).get('action');
  useEffect(() => {
    if (!state || !selected) return;
    const params = new URLSearchParams(window.location.search);
    if (!coachEntryOpened.current && params.get('new_task') === '1' && selected.id === params.get('plan') && selected.status === 'active' && !closedGoal) { coachEntryOpened.current = true; setTaskPlanId(selected.id); }
    if (!targetAction || planView !== 'tasks') return;
    let completed = false;
    const locate = () => { if (completed) return; const target = Array.from(document.querySelectorAll<HTMLElement>('[data-task-id]')).find(item => item.dataset.taskId === targetAction); if (target) { completed = true; target.scrollIntoView({ block: 'center' }); const card = target.querySelector<HTMLElement>('article'); if (card) { card.tabIndex = -1; card.focus({ preventScroll: true }); } } };
    const observer = new MutationObserver(locate); observer.observe(document.body, { childList: true, subtree: true }); locate();
    return () => observer.disconnect();
  }, [state, selected?.id, planView, targetAction]);
  async function refresh() { setState(await getLearningState()); }
  async function continueTask(delegationId: string) {
    if (busy || closedGoal) return;
    setBusy(true); setError('');
    try {
      const card = await getReturnReview();
      if (!card) throw new Error('任务状态已改变，请刷新页面。');
      const result = await chooseReturnReview(card.id, 'choose_other', `${card.id}:plan:${delegationId}`, delegationId);
      if (!result.session_id) throw new Error('暂时无法打开这项任务，请刷新后重试。');
      const room = await getLearningRoom(result.session_id);
      onLearning({ ...room.brief, continuity_review_id: card.id });
    } catch (reason) { setError(reason instanceof Error ? reason.message : '无法继续学习'); }
    finally { setBusy(false); }
  }
  function select(id: string) {
    setPlanId(id);
    const url = new URL(window.location.href); if (url.searchParams.get('plan') !== id) for (const name of ['coach_candidate', 'action', 'new_task']) url.searchParams.delete(name); url.searchParams.set('plan', id); url.searchParams.delete('path_version'); url.searchParams.delete('path_node'); window.history.replaceState(null, '', url); window.dispatchEvent(new Event('nautilus:coach-location-changed'));
  }
  function changePlanView(next:'tasks'|'path'|'commitments') {
    setPlanView(next);
    const url=new URL(window.location.href);url.searchParams.set('plan_view',next);window.history.replaceState(null,'',url);
  }
  function renderTask(id: string) {
    const task = tasks.find(item => item.id === id);
    if (!task || !state) return null;
    const delegations = state.delegations.filter(item => item.action_id === task.id);
    const running=state.sessions.some(item=>item.action_id===task.id&&item.status==='running');
    const hasSession=state.sessions.some(item=>item.action_id===task.id);
    const status = task.status === 'completed' ? '已完成' : closedGoal ? '未完成' : running ? '正在学习' : hasSession ? '待继续' : '已保存';
    return <article className={`learning-plan-task${targetAction === task.id ? ' is-coach-target' : ''}`} key={task.id}><div className="learning-plan-task__title"><h4>{task.title}</h4><span className="learning-state-label" data-state={status}>{status}</span></div>
      {delegations.map((delegation, index) => <div className="learning-plan-task__body" key={delegation.id}><p>{delegation.behavior}</p><div className="learning-action-row">{!closedGoal && task.status === 'open' && ['ready', 'active'].includes(delegation.status) && <button className="learning-task-start" disabled={busy} onClick={() => void continueTask(delegation.id)}>{delegation.status === 'ready' ? '开始学习' : '继续学习'}</button>}<button className="learning-task-record" onClick={() => onOpenRecord(delegation.id)}>查看记录</button>
        {index === delegations.length - 1 && <ScopedModelControl kind="task" id={task.id} />}
      </div></div>)}
      {!delegations.length && <ScopedModelControl kind="task" id={task.id} />}
    </article>;
  }
  return <section className="learning-plans learning-page" aria-label="学习计划">
    <header className="learning-plans__header"><h1>学习计划</h1>
      <button className="learning-plans__create" aria-label="创建学习计划" onClick={() => setCreatingPlan(true)}><Plus size={22} aria-hidden="true" /></button>
    </header>
    {error && <p className="workspace-alert" role="alert">{error}</p>}
    {!state && !error && <p role="status">正在加载计划…</p>}
    {state && !plans.length && <div className="learning-empty"><BookOpen size={32} aria-hidden="true" /><h2>从一个小计划开始</h2><button className="button button--accent" onClick={() => setCreatingPlan(true)}>创建学习计划</button></div>}
    {!!plans.length && <div className="learning-plans__layout">
      <nav className="learning-plans__list" aria-label="计划列表">{plans.map(plan => {
        const ids = new Set(state!.action_links.filter(link => link.plan_id === plan.id).map(link => link.action_id));
        const actions = state!.actions.filter(action => ids.has(action.id) && !action.deleted && action.status !== 'cancelled');
        const planGoal = state!.goals.find(item => item.id === plan.goal_id);
        const completed = actions.filter(action => action.status === 'completed').length;
        return <button key={plan.id} aria-pressed={selected?.id === plan.id} title={planGoal?.title} onClick={() => select(plan.id)}>
          <strong>{plan.title}</strong>
          <span className="learning-plans__meta">{goalStatusLabel(planGoal?.status ?? plan.status)} <span>{completed} / {actions.length}</span></span>
          <ProgressTrack completed={completed} total={actions.length} compact />
        </button>;
      })}</nav>
      {selected ? <section className="learning-plan-detail" aria-label="计划详情">
        <header className="learning-plan-hero">
          <div className="learning-plan-hero__top">
            <small>{goal ? '学习目标' : '学习计划'}</small>
            <span className="learning-state-label" data-state={goalStatusLabel(goal?.status ?? selected.status)}>{goalStatusLabel(goal?.status ?? selected.status)}</span>
          </div>
          <h2>{goal?.title || selected.title}</h2>
          {(goal?.description || (!goal && selected.description)) && <p>{goal?.description || selected.description}</p>}
          <ProgressTrack completed={tasks.filter(task => task.status === 'completed').length} total={tasks.length} />
          {goal && <footer><span>计划：{selected.title}</span><button onClick={() => setReviewGoalId(goal.id)}>调整目标状态 <ChevronRight size={14} aria-hidden="true" /></button></footer>}
        </header>
        <PlanUtilities key={selected.id} planId={selected.id} />
        <nav className="learning-plan-views" aria-label="计划视图">
          <button aria-pressed={planView === 'tasks'} onClick={() => changePlanView('tasks')}>任务 <small>{tasks.length}</small></button>
          <button aria-pressed={planView === 'path'} onClick={() => changePlanView('path')}>路径图</button>
          <button aria-pressed={planView === 'commitments'} onClick={() => changePlanView('commitments')}>近期安排</button>
        </nav>
        {planView==='commitments'?<LearningCommitments key={selected.id} planId={selected.id} state={state!} onLearning={onLearning} onOpenRecord={onOpenRecord} onRefresh={refresh} closed={closedGoal||selected.status!=='active'} />:planView === 'path' ? <LearningPaths key={selected.id} planId={selected.id} state={state!} onLearning={onLearning} onOpenRecord={onOpenRecord} onRefresh={refresh} closed={closedGoal || selected.status !== 'active'} onPlanCreated={id=>{select(id);void refresh().catch(reason=>setError(reason.message));}} /> : <section className="learning-plan-tasks" aria-label="学习任务">
        <div className="learning-plan-detail__heading"><h3>学习任务</h3>{selected.status === 'active' && !closedGoal && <button className="button button--accent" onClick={() => setTaskPlanId(selected.id)}><Plus size={13} aria-hidden="true" /> 添加任务</button>}</div>
        {targetAction && !tasks.some(item => item.id === targetAction) && <p role="alert">建议指向的任务当前不可查看。请核对原复盘的依据。</p>}
        {closedGoal && <p>目标{goalStatusLabel(goal!.status)}。已有任务和学习记录仍可查看；重新开启目标后可继续安排学习。</p>}
        <LearningPlanOrganization key={selected.id} taskRevision={tasks.map(task => task.id).join(',')} planId={selected.id} renderTask={renderTask} onRefresh={refresh} closed={closedGoal || selected.status !== 'active'} />
        {!tasks.length && <p>{closedGoal ? '这个目标尚无任务。' : '还没有任务，添加任务后选择从哪里开始。'}</p>}
        </section>}
      </section> : <p>这个计划不存在或当前不可查看，请从左侧重新选择。</p>}
    </div>}
    {reviewGoalId && <GoalClosure key={reviewGoalId} goalId={reviewGoalId} onClose={() => setReviewGoalId(null)} onChanged={async () => { setState(await getLearningState()); }} onOpenRecord={onOpenRecord} />}
    {creatingPlan && state && <PlanCreateDialog goals={state.goals} onClose={() => setCreatingPlan(false)} onCreated={id => { setCreatingPlan(false); select(id); void refresh().catch(reason => setError(reason.message)); }} onCreateGoal={() => { setCreatingPlan(false); onCreate(); }} />}
    {taskPlanId && <PlanTaskDialog planId={taskPlanId} onClose={() => setTaskPlanId(null)} onCreated={() => { setTaskPlanId(null); void refresh().catch(reason => setError(reason.message)); }} />}
  </section>;
}
