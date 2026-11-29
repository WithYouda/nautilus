import type { ShownQuestionHelp } from './api';
import LearningMarkdown from './LearningMarkdown';

const names = { hint: '提示', reference_answer: '参考解法' };
export default function ShownHelp({ items }: { items?: ShownQuestionHelp[] }) {
  return items?.map((item, index) => <details className="question-shown-help" key={index}>
    <summary>提交前查看过{names[item.kind]}</summary>
    {item.text ? <div className="ai-markdown"><LearningMarkdown>{item.text}</LearningMarkdown></div> : <p>这次记录未保存当时展示的文字范围。</p>}
  </details>);
}
