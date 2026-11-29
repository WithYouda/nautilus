import { GitBranch } from 'lucide-react';
import './styles/merged-conversation.css';

export function BranchJump() {
  return (
    <svg className="br-jump" width="14" height="14" viewBox="0 0 24 24" fill="none" aria-hidden="true">
      <path d="M6.5 3.5 20 12 6.5 20.5Z" stroke="#000" strokeWidth="1.8" strokeLinejoin="round" />
    </svg>
  );
}

export default function BranchSourceLink({
  title,
  disabled,
  available,
  onClick,
}: {
  title: string;
  disabled?: boolean;
  available: boolean;
  onClick: () => void;
}) {
  return (
    <button className="room-branch-origin" type="button" disabled={disabled} onClick={onClick}>
      <GitBranch size={14} />
      <span>{available ? `分支自「${title}」` : '来源对话已删除'}</span>
    </button>
  );
}
