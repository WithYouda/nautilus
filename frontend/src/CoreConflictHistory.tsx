import type { ConflictHistory } from './sync-conflicts-api';

const events: Record<string, string> = {
  'setup.confirmed': '确认学习目标与计划', 'goal.status_changed': '调整目标状态', 'plan.step_added': '添加学习步骤',
  'action.created': '创建学习行动', 'action.removed': '移除学习行动', 'action.completed': '完成学习行动',
  'outcome.created': '创建学习成果', 'delegation.created': '确认学习要求', 'delegation.completed': '完成本次委托',
  'session.started': '开始学习', 'session.ended': '结束学习', 'artifact.created': '保存学习记录',
  'verification.artifact_recorded': '保存验证作答', 'artifact.corrected': '修订学习记录', 'artifact.soft_deleted': '移除学习记录',
  'artifact.restored': '恢复学习记录', 'artifact.withdrawn': '撤回证据用途', 'artifact.purged': '清除学习内容',
  'organization.initialized': '整理学习计划', 'organization.module_created': '添加模块', 'organization.module_revised': '修改模块',
  'organization.task_added': '添加任务', 'organization.task_placed': '移动任务', 'organization.task_removed': '移除任务',
  'organization.children_ordered': '调整顺序', 'organization.content_purged': '清除计划内容',
  'path.draft_saved': '保存路径草稿', 'path.decision_confirmed': '确认学习路径', 'path.position_selected': '调整学习位置',
  'path.content_purged': '清除路径内容', 'path.transfer_departed': '转到另一学习路径',
  'graph.relation_created': '添加成果关系', 'graph.relation_revised': '修改成果关系', 'graph.relation_revoked': '撤销成果关系',
  'graph.relation_purged': '清除关系内容', 'graph.run_started': '开始生成关系建议', 'graph.run_finished': '生成关系建议结束',
  'graph.run_canceled': '取消生成关系建议', 'graph.run_purged': '清除关系建议', 'graph.candidate_reviewed': '处理关系建议',
  'commitment.draft_saved': '保存学习安排草稿', 'commitment.confirmed': '确认学习安排', 'commitment.item_started': '开始学习安排',
  'commitment.item_changed': '调整学习安排', 'commitment.route_changed': '调整安排路径', 'commitment.availability_saved': '设置可用时间',
  'commitment.content_purged': '清除安排内容', 'commitment.run_started': '开始生成学习安排',
  'commitment.run_finished': '生成学习安排结束', 'commitment.run_canceled': '取消生成学习安排', 'commitment.run_purged': '清除安排建议',
  'feedback.recorded': '记录学习反馈', 'feedback.purged': '清除学习反馈', 'coach.settings_saved': '调整学习教练设置',
  'coach.signal_recorded': '记录学习情况', 'coach.signal_corrected': '修订学习情况', 'coach.run_claimed': '开始准备教练建议',
  'coach.run_sent': '开始生成教练建议', 'coach.run_finished': '生成教练建议结束', 'coach.run_canceled': '取消生成教练建议',
  'coach.run_purged': '清除教练建议', 'coach.candidate_decided': '处理教练建议',
};
const labels: Record<string, string> = {
  title: '标题', name: '名称', description: '说明', object_description: '成果', behavior: '预期表现', content: '内容', text: '内容',
  summary: '摘要', reason: '原因', rationale: '理由', note: '备注', notes: '备注', message: '内容', body: '内容',
  boundaries: '学习范围', stop_conditions: '停止条件', time_budget_minutes: '时间预算（分钟）', disposition: '结束方式',
  status: '状态', decision: '选择', intent: '调整方式', relation_type: '关系', label: '名称',
  future_due_at: '计划时间', due_at: '计划时间', timezone: '时区', estimate_min_minutes: '预计最少分钟', estimate_max_minutes: '预计最多分钟',
};
const meanings: Record<string, string> = {
  ended: '已结束', interrupted: '已中断', running: '进行中', active: '使用中', completed: '已完成',
  achieved: '已达成', paused: '已暂停', stopped: '停止追踪', canceled: '已取消', succeeded: '已完成', failed: '未完成',
  accepted: '已采纳', adopted: '已采纳', rejected: '未采纳', dismissed: '已忽略', confirmed: '已确认',
  purged: '内容已清除', draft: '草稿', visible: '可见', hidden: '已隐藏', open: '待完成',
};
type Detail = { label: string; text: string };
function details(value: unknown): Detail[] {
  if (!value || typeof value !== 'object') return [];
  if (Array.isArray(value)) return value.flatMap(details);
  return Object.entries(value).flatMap(([key, child]) => {
    if (labels[key] && (typeof child === 'string' || typeof child === 'number')) {
      if (child === '') return [];
      // Enum values without a user-facing name are omitted, while prose stays intact.
      if (['status', 'decision', 'intent', 'relation_type', 'disposition'].includes(key) && !meanings[String(child)]) return [];
      return [{ label: labels[key], text: meanings[String(child)] ?? String(child) }];
    }
    return typeof child === 'object' ? details(child) : [];
  });
}
function content(item: ConflictHistory): Detail[] {
  let payload: unknown = {};
  try { payload = JSON.parse(item.event.payload_json); } catch { /* The server validates event JSON. */ }
  const result = details(payload);
  for (const record of item.private_content) {
    if (record.source_table === 'learning_raw_artifact') {
      if (record.row.content) result.push({ label: '学习原文', text: record.row.content });
    } else if (record.row.content_json) {
      try { result.push(...details(JSON.parse(record.row.content_json))); } catch { /* Keep unavailable content absent. */ }
    }
  }
  return result.filter((row, index) => result.findIndex(other => other.label === row.label && other.text === row.text) === index);
}

export default function CoreConflictHistory({ history, shared, devices }: { history: ConflictHistory[]; shared: Set<string>; devices: string[] }) {
  const different = history.filter(item => !shared.has(item.event.event_id));
  const common = history.filter(item => shared.has(item.event.event_id));
  const render = (items: ConflictHistory[]) => <ol className="sync-history">{items.map(item => <li key={item.event.event_id}>
    <strong>{events[item.event.event_type] ?? '学习记录变更'}</strong>
    <p className="sync-history-time">设备 {devices.indexOf(item.source_device_id) + 1} · {new Date(item.event.occurred_at).toLocaleString('zh-CN')}</p>
    <dl>{content(item).map((row, index) => <div key={index}><dt>{row.label}</dt><dd>{row.text}</dd></div>)}</dl>
    {item.content_cleared && <p className="sync-history-cleared">相关内容已清除</p>}
  </li>)}</ol>;
  return <>{different.length ? render(different) : <p>此版本没有额外的学习记录。</p>}
    {common.length > 0 && <details><summary>共同历史 · {common.length} 条</summary>{render(common)}</details>}</>;
}
