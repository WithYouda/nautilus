const $ = id => document.getElementById(id);
const paths = {
  back:'M19 12H5m7-7-7 7 7 7', down:'m6 9 6 6 6-6', out:'M7 17 17 7M7 7h10v10',
  play:'m9 5 10 7-10 7Z', replay:'M3 11a9 9 0 1 1 2 7M3 4v7h7',
  clock:'M12 8v5l3 2', spark:'m12 3 2.5 6.5L21 12l-6.5 2.5L12 21l-2.5-6.5L3 12l6.5-2.5Z',
  stop:'M7 7h10v10H7Z', send:'M12 19V5m-6 6 6-6 6 6', check:'m5 12 4 4L19 6',
  copy:'M9 9h11v11H9ZM15 5V3H3v12h2', info:'M12 11v6m0-10h.01',
  dial:'M5 19a9 9 0 1 1 14 0M12 12l5-5',
};
const icon = name => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${['clock','info'].includes(name)?'<circle cx="12" cy="12" r="9"/>':''}<path d="${paths[name] || paths.spark}"${name==='stop'?' fill="currentColor" stroke="none"':''}/></svg>`;
document.querySelectorAll('[data-icon]').forEach(node => node.innerHTML = icon(node.dataset.icon));

// Synthetic task-planning text for the interaction preview, never a model transcript.
const opening = '先准备一个可以操作的象棋棋盘。红方在下、黑方在上，使用标准的九路十行布局，中间留出楚河汉界。\n\n棋子需要有清楚的选中状态。手机上用两次点击完成落子：先选棋子，再选目标位置，避免拖动时挡住棋盘。\n\n';
const continuation = '在棋盘下方保留当前执棋方和最近一步，棋盘本身尽量占满可用宽度。红黑双方通过字色和棋子名称区分，不只依赖颜色。\n\n接下来补齐基础规则：车沿横竖直线移动，炮吃子时需要隔一子，马需要检查蹩腿的位置，兵过河前后允许的方向不同。将帅不能离开九宫，也不能直接照面。\n\n对无效落点给出简短提示，并保持原来的棋局。每次有效落子后更新执棋方，避免出现连续走同一方棋子的情况。\n\n把棋局写入本地状态，刷新页面后读回。这样暂时离开对话再回来时，可以继续刚才的棋局。\n\n最后提交棋盘内容，检查页面能打开、棋子操作有反馈，以及刷新后能够保留棋局。';
const fullText = opening + continuation;
const scroll = $('reasoning-scroll');
const conversation = $('conversation');
const process = $('process');
const substeps = [$('thinking-step'), $('tool-step'), $('closing-step')];
let phase = 'thinking', timer = 0, started = 0, following = true, outerFollowing = true;
let caretOffset = 0, tick = 0, userScrolledAt = 0, updateFrame = 0;
const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');

function nearBottom(node) { return node.scrollHeight - node.clientHeight - node.scrollTop < 24; }
function followNow() {
  cancelAnimationFrame(updateFrame);
  updateFrame = requestAnimationFrame(() => {
    if (following && phase === 'thinking') scroll.scrollTop = scroll.scrollHeight;
    if (outerFollowing) conversation.scrollTop = conversation.scrollHeight;
  });
}
function pauseFollow() {
  following = false;
  userScrolledAt = performance.now();
  if (phase === 'thinking' && scroll.scrollHeight > scroll.clientHeight + 24) $('latest').hidden = false;
}
scroll.addEventListener('wheel', event => { if (event.deltaY < 0) pauseFollow(); }, {passive:true});
let touchY = null;
scroll.addEventListener('touchstart', event => { touchY = event.touches[0]?.clientY ?? null; }, {passive:true});
scroll.addEventListener('touchmove', event => {
  const y = event.touches[0]?.clientY;
  if (touchY !== null && y > touchY + 3) pauseFollow();
  touchY = y ?? null;
}, {passive:true});
scroll.addEventListener('keydown', event => { if (['ArrowUp','PageUp','Home'].includes(event.key)) pauseFollow(); });
scroll.addEventListener('scroll', () => {
  if (phase !== 'thinking') return;
  if (!nearBottom(scroll)) pauseFollow();
  else if (performance.now() - userScrolledAt > 150) { following = true; $('latest').hidden = true; }
}, {passive:true});
conversation.addEventListener('scroll', () => { outerFollowing = nearBottom(conversation); }, {passive:true});
$('latest').onclick = () => {
  following = true;
  $('latest').hidden = true;
  scroll.scrollTop = scroll.scrollHeight;
};

function setChecks(count) {
  document.querySelectorAll('[data-check]').forEach((row, index) => {
    const passed = index < count;
    row.classList.toggle('passed',passed);
    row.firstElementChild.innerHTML = icon(passed ? 'check' : 'clock');
    row.querySelector('small').textContent = passed ? '通过' : index === count ? '检查中' : '等待';
  });
}
function reset() {
  clearInterval(timer); cancelAnimationFrame(updateFrame);
  phase = 'thinking'; following = true; outerFollowing = true; userScrolledAt = 0;
  tick = 0; caretOffset = 0; started = performance.now();
  $('answer').hidden = true; $('indicator').hidden = false; $('latest').hidden = true;
  $('stream-caret').hidden = false; $('tool-step').hidden = true; $('closing-step').hidden = true;
  substeps.forEach(step => step.open = false); $('thinking-step').open = true; process.open = true;
  $('reasoning-text').textContent = opening;
  $('process-label').textContent = '正在思考'; $('process-meta').textContent = '0 秒';
  $('thinking-label').textContent = '思考中'; $('thinking-time').textContent = '0 秒';
  $('tool-state').textContent = '进行中';
  $('process-mark').classList.add('is-live');
  $('play').setAttribute('aria-pressed','true'); $('finish').setAttribute('aria-pressed','false');
  $('review-state').textContent = '正在演示生成';
  $('stop').disabled = false; $('stop').setAttribute('aria-label','结束生成演示'); $('stop').innerHTML = icon('stop');
  setChecks(0); followNow();
  timer = window.setInterval(advance,80);
}
function advance() {
  tick++;
  const elapsed = Math.floor((performance.now() - started) / 1000);
  $('process-meta').textContent = `${elapsed} 秒`;
  if (phase === 'thinking') {
    $('thinking-time').textContent = `${elapsed} 秒`;
    caretOffset = Math.min(continuation.length,caretOffset + 3);
    $('reasoning-text').textContent = opening + continuation.slice(0,caretOffset);
    followNow();
    if (caretOffset === continuation.length) {
      phase = 'tool'; tick = 0;
      $('thinking-label').textContent = '已思考'; $('thinking-step').open = false;
      $('stream-caret').hidden = true; $('latest').hidden = true;
      $('tool-step').hidden = false; $('tool-step').open = true;
      $('process-label').textContent = '正在制作棋盘'; followNow();
    }
  } else if (phase === 'tool') {
    setChecks(Math.min(3,Math.floor(tick / 18)));
    if (tick >= 65) {
      phase = 'closing'; tick = 0;
      $('tool-state').textContent = '完成 · 5 秒'; $('tool-step').open = false;
      $('closing-step').hidden = false; $('closing-step').open = true;
      $('process-label').textContent = '正在整理回复'; followNow();
    }
  } else if (phase === 'closing' && tick >= 25) finish(elapsed);
}
function finish(seconds = 24) {
  clearInterval(timer); cancelAnimationFrame(updateFrame);
  phase = 'done'; following = false;
  $('process-label').textContent = '思考与工具'; $('process-meta').textContent = `3 个步骤 · ${seconds} 秒`;
  $('thinking-label').textContent = '已思考';
  if ($('thinking-time').textContent === '0 秒') $('thinking-time').textContent = '17 秒';
  $('tool-state').textContent = '完成 · 5 秒';
  $('reasoning-text').textContent = fullText;
  $('stream-caret').hidden = true; $('latest').hidden = true;
  $('tool-step').hidden = false; $('closing-step').hidden = false;
  substeps.forEach(step => step.open = false);
  // A completed answer closes the entire process once. Manual reopening stays open.
  process.open = false;
  $('indicator').hidden = true; $('answer').hidden = false;
  $('process-mark').classList.remove('is-live');
  $('play').setAttribute('aria-pressed','false'); $('finish').setAttribute('aria-pressed','true');
  $('review-state').textContent = '已完成 · 过程已收起';
  $('stop').disabled = true; $('stop').setAttribute('aria-label','发送'); $('stop').innerHTML = icon('send');
  setChecks(3);
  if (outerFollowing) conversation.scrollTop = conversation.scrollHeight;
}
$('play').onclick = reset; $('replay').onclick = reset; $('finish').onclick = () => finish();
$('stop').onclick = () => finish(Math.floor((performance.now() - started) / 1000));
$('show-process').onclick = () => { process.open = !process.open; if(process.open)process.scrollIntoView({block:'nearest',behavior:reducedMotion.matches?'instant':'smooth'}); };
process.addEventListener('toggle', () => {
  if (process.open && phase === 'thinking') followNow();
});
document.querySelectorAll('[data-width]').forEach(button => {
  if(button.tagName !== 'BUTTON')return;
  button.onclick = () => {
    document.querySelector('.app-frame').dataset.width = button.dataset.width;
    document.querySelectorAll('button[data-width]').forEach(item => item.setAttribute('aria-pressed',String(item === button)));
    followNow();
  };
});
$('board-toggle').onclick = () => {
  const open = $('board').hidden;
  $('board').hidden = !open;
  $('board-toggle').setAttribute('aria-expanded',String(open));
  $('board-toggle').innerHTML = (open ? '收起棋盘' : '查看棋盘') + icon(open ? 'down' : 'out');
};
$('copy-answer').onclick = async () => {
  try { await navigator.clipboard.writeText('棋盘准备好了。你执红先行，我们开始吧。'); $('copy-feedback').textContent = '已复制'; }
  catch { $('copy-feedback').textContent = '请选中正文复制'; }
};

function board() {
  const lines = [];
  for(let row=0;row<10;row++)lines.push(`<path d="M20 ${22+row*40}H340"/>`);
  for(let col=0;col<9;col++)lines.push(`<path d="M${20+col*40} 22V182 M${20+col*40} 222V382"/>`);
  lines.push('<path d="M140 22l80 80m0-80-80 80m0 200 80 80m0-80-80 80"/>');
  const pieces = [];
  const add = (row,col,label,red) => pieces.push(`<g transform="translate(${20+col*40} ${22+row*40})"><circle r="16" fill="#fff" stroke="${red?'#d7a5a0':'#a6b8c5'}"/><text y="6.5" text-anchor="middle" fill="${red?'#bc3425':'#344d60'}" font-size="19" font-family="serif">${label}</text></g>`);
  ['車','馬','象','士','將','士','象','馬','車'].forEach((label,col)=>add(0,col,label,false));
  ['俥','傌','相','仕','帥','仕','相','傌','俥'].forEach((label,col)=>add(9,col,label,true));
  [1,7].forEach(col=>{add(2,col,'砲',false);add(7,col,'炮',true);});
  [0,2,4,6,8].forEach(col=>{add(3,col,'卒',false);add(6,col,'兵',true);});
  $('board-svg').innerHTML = `<g fill="none" stroke="#bac9d4" stroke-width="1">${lines.join('')}</g><text x="180" y="208" text-anchor="middle" fill="#9aabb8" font-size="15" letter-spacing="14">楚河　汉界</text>${pieces.join('')}`;
}
board();
if(new URLSearchParams(location.search).get('state') === 'done')finish(); else reset();
window.addEventListener('pagehide',()=>{clearInterval(timer);cancelAnimationFrame(updateFrame);});
