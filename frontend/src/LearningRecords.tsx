import { useEffect, useState, type ReactNode } from 'react';
import { ChevronRight } from 'lucide-react';
import { getLearningRecord, listLearningRecords, listLearningVerifications, type LearningRecord, type LearningRecordDetail, type LearningRoomBrief } from './api';
import VerificationReview from './VerificationReview';
import OutcomeReview from './OutcomeReview';
import OutcomeGraph from './OutcomeGraph';
import QuestionDiscussion from './QuestionDiscussion';
import LearningCompletion from './LearningCompletion';
import LearningPageHeader from './LearningPageHeader';
import { useSyncRefresh } from './SyncUpdates';
import SessionFeedback from './SessionFeedback';

const labels: Record<string, string> = { ready: '待开始', active: '进行中', paused: '已暂停', completed: '已完成', cancelled: '已取消', passed: '已确认完成', submitted: '已评估', failed: '待补强' };
const clearVerification = { verification: null, submission: null, evaluation: null };
const clearGraph = { graph: null, graph_plan: null, graph_node: null };
type ReviewNavigation = (changes: Record<string, string | null>) => void;

export function setReviewLocation(key: string, value: string | null) {
  const url = new URL(window.location.href);
  if (value) url.searchParams.set(key, value); else url.searchParams.delete(key);
  window.history.replaceState(window.history.state, '', url);
}

function Badge({ status, prefix, label }: { status: string; prefix?: string; label?: string }) {
  return <span className="lib-badge" data-status={status}>{prefix && <span className="lib-sr-only">{prefix}</span>}{label ?? labels[status] ?? '已记录'}</span>;
}

type Props = {
  onLearning?: (brief: LearningRoomBrief) => void;
  query: URLSearchParams;
  navigate: ReviewNavigation;
  items: LearningRecord[] | null;
  listError: string;
  revision: number;
  onRefresh: () => void;
};

type LibraryFrame = Pick<Props, 'query' | 'navigate' | 'items'> & { subview: boolean; openGraph: () => void; records: ReactNode };
export default function LearningRecords({ onClose, onLearning, renderLibrary }: {
  onClose: () => void;
  onLearning?: Props['onLearning'];
  renderLibrary?: (frame: LibraryFrame) => ReactNode;
}) {
  const [query, setQuery] = useState(() => new URLSearchParams(window.location.search));
  const [items, setItems] = useState<LearningRecord[] | null>(null);
  const [listError, setListError] = useState('');
  const [revision, setRevision] = useState(0);
  function refresh() { setRevision(n => n + 1); }
  useSyncRefresh(refresh);
  useEffect(() => {
    let active = true;
    setListError('');
    listLearningRecords().then(value => { if (active) setItems(value); }).catch(e => { if (active) setListError(e.message); });
    return () => { active = false; };
  }, [revision]);
  const navigate: ReviewNavigation = changes => {
    const url = new URL(window.location.href);
    url.searchParams.set('view', 'records');
    for (const [key, value] of Object.entries(changes)) {
      if (value) url.searchParams.set(key, value); else url.searchParams.delete(key);
    }
    window.history.replaceState(window.history.state, '', url);
    setQuery(url.searchParams);
  };
  const subview = query.get('graph') === '1' || query.has('outcome') || query.has('discussion') || (query.has('verification') && !query.has('record'));
  const openGraph = () => navigate({ graph: '1', library: null, record: null, outcome: null, ...clearVerification });
  const records = <RecordViews {...{ query, navigate, items, listError, revision, onLearning }} onRefresh={refresh}/>;
  if (renderLibrary) return renderLibrary({ query, navigate, items, subview, openGraph, records });
  return <div className="workspace-library">
    {!subview && <LearningPageHeader title="学习记录" description="查看学习对话、历次作答和 AI 反馈。记录会自动保存。">
      <button className="button" onClick={openGraph}>成果图</button>
      <button className="button button--quiet" onClick={() => { navigate({ record: null, outcome: null, discussion: null, ...clearGraph, ...clearVerification }); onClose(); }}>返回首页</button>
    </LearningPageHeader>}{records}
  </div>;
}

function RecordViews({ query, navigate, items, listError, revision, onRefresh, onLearning }: Props) {
  const recordId = query.get('record'), outcomeId = query.get('outcome'), verificationId = query.get('verification');
  const discussionId = query.get('discussion'), graph = query.get('graph') === '1';
  const [detail, setDetail] = useState<LearningRecordDetail | null>(null);
  const [detailError, setDetailError] = useState('');
  const [filter, setFilter] = useState('全部');
  const [failedIds, setFailedIds] = useState<Set<string> | null>(null);
  const [filterError, setFilterError] = useState('');
  const record = detail?.record.id === recordId ? detail : null;
  useEffect(() => {
    let active = true;
    setDetailError('');
    if (recordId) getLearningRecord(recordId).then(value => { if (active) setDetail(value); }).catch(e => {
      if (active) { setDetail(null); setDetailError(e.message); }
    });
    return () => { active = false; };
  }, [recordId, revision]);
  useEffect(() => {
    if (!items) return;
    let active = true;
    setFilterError('');
    if (!items.some(item => item.verification_count > 0)) {
      setFailedIds(new Set());
      return;
    }
    // The verification collection is newest first. Only an actual assessment can indicate difficulty.
    listLearningVerifications().then(attempts => {
      if (!active) return;
      const assessed = new Set<string>(), failed = new Set<string>();
      for (const attempt of attempts) {
        if (assessed.has(attempt.delegation_id) || !attempt.result || attempt.content_purged || attempt.verification_purged) continue;
        assessed.add(attempt.delegation_id);
        if (!attempt.result.passed) failed.add(attempt.delegation_id);
      }
      setFailedIds(failed);
    }).catch(e => { if (active) { setFailedIds(null); setFilterError(e.message); } });
    return () => { active = false; };
  }, [items]);
  function displayStatus(item: LearningRecord) {
    return item.status === 'active' && failedIds?.has(item.id) ? 'failed' : item.status;
  }
  function selectRecord(id: string | null) {
    navigate({ record: id, outcome: null, library: null, ...clearGraph, ...clearVerification });
  }
  const backFromGraph = () => navigate(clearGraph);
  if (discussionId) return <QuestionDiscussion standaloneNavigation id={discussionId} onNavigate={id => navigate({ discussion: id })} onBack={() => navigate({ discussion: null })}/>;
  if (graph && !outcomeId && !verificationId) return <OutcomeGraph onBack={backFromGraph} onEvidence={id => navigate({ outcome: id })}/>;
  if (outcomeId && !verificationId) return <OutcomeReview id={outcomeId} refreshKey={revision}
    backLabel={graph ? '返回成果图' : recordId ? '返回记录详情' : '返回记录列表'} onBack={() => navigate({ outcome: null })}
    onOpenRecord={selectRecord} onOpenVerification={a => navigate({ verification: a.verification_id, submission: a.submission_id, evaluation: a.evaluation_id })}/>;

  const verification = verificationId && <div className="lib-review">
    <button className="lib-back" onClick={() => navigate(clearVerification)}>{outcomeId ? '返回成果依据' : recordId ? '收起验证回看' : '返回记录列表'}</button>
    <VerificationReview key={verificationId} id={verificationId} initialSubmissionId={query.get('submission')} initialEvaluationId={query.get('evaluation')}
      onSelectionChange={(submission, evaluation) => navigate({ submission, evaluation })} onPurged={onRefresh} onDiscuss={id => navigate({ discussion: id })}/>
  </div>;
  const visible = items?.filter(item => {
    if (filter === '进行中') return displayStatus(item) === 'active';
    if (filter === '已完成') return ['completed', 'passed'].includes(item.status);
    if (filter === '待补强') return displayStatus(item) === 'failed';
    return true;
  });
  const readingFilter = filter === '待补强' && failedIds === null;
  return <section className="learning-records" aria-label="学习记录">
    {outcomeId || (!recordId && verificationId) ? verification : <div className="lib-record-layout" data-detail={!!recordId}>
      <div className="lib-master">
        <div className="lib-filters" role="group" aria-label="记录状态">{['全部', '进行中', '已完成', '待补强'].map(label =>
          <button key={label} aria-pressed={filter === label} onClick={() => setFilter(label)}>{label}</button>)}</div>
        {(listError || (filter === '待补强' && filterError)) ? <p role="alert">{listError || filterError} <button className="button" onClick={onRefresh}>重试</button></p>
          : !items || readingFilter ? <p role="status">正在读取记录…</p> : !visible?.length && <p className="lib-empty">{items.length ? '这个状态下还没有记录。' : '还没有学习记录。创建计划并开始学习后，记录会出现在这里。'}</p>}
        <div className="learning-records-list">{visible?.map(item => <button className="lib-record" key={item.id} aria-pressed={recordId === item.id} onClick={() => selectRecord(item.id)}>
          <span className="lib-row"><strong>{item.title}</strong><Badge status={displayStatus(item)}/></span>
          <span className="lib-row lib-meta"><small>{item.goal_title || '独立学习'}{item.plan_title && ' · ' + item.plan_title}</small><small>{item.verification_count} 次 AI 验证 <ChevronRight size={13}/></small></span>
        </button>)}</div>
      </div>
      <div className="lib-detail">
        {!recordId ? <p className="lib-empty">选择一条记录，查看学习对话和验证结果。</p> : <>
          <button className="lib-back lib-detail-back" onClick={() => selectRecord(null)}>← 返回记录列表</button>
          {detailError && <p role="alert">{detailError} <button className="button" onClick={onRefresh}>重试</button></p>}
          {!record && !detailError && <p role="status">正在读取记录…</p>}
          {record && <section className="lib-detail-content" aria-label="委托历史">
            <div className="lib-panel"><div className="lib-row"><h2>{record.record.title}</h2><Badge status={displayStatus(record.record)} prefix="任务状态："/></div>
              <div className="lib-actions">
                {record.brief && onLearning && <button className="button lib-primary" onClick={() => {
                  navigate({ record: null, outcome: null, discussion: null, ...clearVerification });
                  onLearning({ ...record.brief!, history_only: true });
                }}>查看原学习对话</button>}
                <button className="button button--quiet" onClick={() => navigate({ outcome: record.record.outcome_id, ...clearVerification })}>查看这个成果的依据</button>
              </div>
              <section className="lib-verifications"><h3>AI 验证记录</h3>
                {record.verifications.map((v, i) => <button className="lib-attempt" key={v.id} aria-pressed={verificationId === v.id} onClick={() => navigate({ ...clearVerification, verification: v.id })}>
                  <span>验证 {record.verifications.length - i} · {v.mode === 'ai_challenge' ? 'AI 出题' : '提交材料'}</span>
                  <Badge status={v.purged_at ? 'removed' : v.status} label={v.purged_at ? '内容已删除' : labels[v.status] ?? '已保存'}/><ChevronRight size={14}/>
                </button>)}
                {!record.verifications.length && <p>尚未发起 AI 验证。</p>}
              </section>
            </div>
            {verification}
            <LearningCompletion key={record.record.id} delegationId={record.record.id} allowCreate={!['completed', 'cancelled'].includes(record.record.status)} onCompleted={onRefresh} onPurged={onRefresh}/>
            {!!record.sessions?.length && <details className="lib-sessions"><summary>各次学习的本人体验</summary>{record.sessions.map(session => <section key={session.id}>
              <p>{new Date(session.started_at).toLocaleString()}</p><SessionFeedback sessionId={session.id} onSaved={onRefresh}/>
            </section>)}</details>}
          </section>}
        </>}
      </div>
    </div>}
  </section>;
}
