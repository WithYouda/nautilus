import { useState } from 'react';
import { ChevronRight } from 'lucide-react';
import type { ProcessPart } from './AssistantResponse';

export type EditArgs = {base_digest: string; checks?: Record<string, unknown>[]; edits: {field: string; old_string: string; new_string: string}[]};
export type EditRow = {kind: 'context' | 'add' | 'del' | 'gap'; number?: number; text: string};

export default function ArtifactEditDetails({part}: {part: ProcessPart}) {
  const [showCommand, setShowCommand] = useState(false);
  const [showFile, setShowFile] = useState(false);
  const args = part.edit_args;
  if (!args) return <small>{part.summary?.match(/局部替换 (\d+) 处/)?.[0] || '未记录调用参数'}</small>;
  const rows = part.edit_rows;
  const preview = `artifact_edit({base_digest: "${args.base_digest.slice(0, 8)}…", edits: [{field: "${args.edits[0]?.field}", …}]${args.checks ? ", checks: […]" : ""}})`;
  return <div className="artifact-edit-detail">
    <button className="artifact-edit-command" type="button" aria-expanded={showCommand} onClick={() => setShowCommand(!showCommand)}>
      <code>{showCommand ? '完整命令' : preview}</code><ChevronRight size={14}/>
    </button>
    {showCommand && <pre aria-label="完整修改命令">{'artifact_edit(' + JSON.stringify(args, null, 2) + ')'}</pre>}
    <button className="artifact-edit-file" type="button" aria-expanded={showFile} disabled={!rows} onClick={() => setShowFile(!showFile)}>
      <span>{part.edit_file}</span>{rows && <small><b>+{rows.filter(r => r.kind === 'add').length}</b> −{rows.filter(r => r.kind === 'del').length}</small>}<ChevronRight size={14}/>
    </button>
    {showFile && rows && <div className="artifact-edit-diff" tabIndex={0} aria-label="文件差异，新版行号">
      <div>{rows.map((row, index) => <div key={index} data-kind={row.kind}><span>{row.number}</span><span>{({add: '+', del: '−', gap: '⋯', context: ' '})[row.kind]}</span><code>{row.text}</code></div>)}</div>
    </div>}
  </div>;
}
