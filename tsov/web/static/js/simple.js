/* simple.js —— 一键成曲向导：选曲风 / 情绪 / 时长 / 主旋律来源 → 后台生成 → 试听 → 导出
   - 当前工程是空的就写进当前工程；否则自动新建一个，绝不覆盖已有内容
   - 进度走轮询（目标工程可能还没在界面里打开，收不到它的事件流）
   - 关掉弹窗不会中断生成；再点「一键成曲」回到进度
   - 写好后可以「说一句」只改一处、「换一版」重写、「退回上一步」；都是一次撤销就能复原
   - 简易模式（body[data-mode=simple]）：同一个面板铺满主区域，专业界面全部隐藏 */
import { t } from './i18n.js';
import { api } from './api.js';
import { bus } from './events.js';
import { store, toast, setError } from './state.js';
import { stopAll } from './playback.js';

const POLL_MS = 500;
const $ = (id) => document.getElementById(id);
const MODE_KEY = 'tsov.mode';
let hooks = { openProject: async () => {}, loadProjects: async () => {}, canLeavePro: async () => true, onMode: () => {} };
let options = null;
let view = 'form';                 // form | running | done
let song = null;                   // 最近一次成品 {project, …result}
let unopened = '';                 // 在后台写好、界面还没切过去的工程
const EXAMPLES = ['副歌更热闹', '整体慢一点', '主旋律大声一点', '主旋律换成钢琴'];
const pick = { style: '', mood: 'standard', duration: 120, source: 'ai' };

export function isSimpleMode() { return document.body.dataset.mode === 'simple'; }

function show(next) {
  view = next;
  const simple = isSimpleMode();
  $('sp-form').hidden = next !== 'form';
  $('sp-run').hidden = next !== 'running';
  $('sp-done').hidden = next !== 'done';
  $('sp-start').hidden = next !== 'form';
  $('sp-export').hidden = next !== 'done';
  $('sp-again').hidden = next !== 'done';
  $('sp-variant').hidden = next !== 'done' || !!(song && song.locked);
  /* 简易模式没有「后面的界面」可关：只在选风格时给一条回到当前这首歌的路 */
  $('sp-close').hidden = simple && !(next === 'form' && hasContent());
  $('sp-close').textContent = simple ? t('返回这首歌') : (next === 'running' ? t('放到后台') : t('关闭'));
  $('project-select').disabled = simple && next === 'running';
}

function fail(msg) {
  const el = $('sp-error');
  el.textContent = msg || '';
  el.hidden = !msg;
}

/* 一组单选卡片 */
function renderChoices(boxId, items, key) {
  const box = $(boxId);
  box.textContent = '';
  for (const it of items) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'sp-card';
    b.setAttribute('aria-pressed', String(pick[key] === it.value));
    const name = document.createElement('b');
    name.textContent = t(it.label);
    b.appendChild(name);
    if (it.hint) {
      const hint = document.createElement('span');
      hint.textContent = t(it.hint);
      b.appendChild(hint);
    }
    b.addEventListener('click', () => {
      pick[key] = it.value;
      for (const x of box.children) x.setAttribute('aria-pressed', String(x === b));
      syncForm();
    });
    box.appendChild(b);
  }
}

function syncForm() {
  const own = pick.source === 'file';
  $('sp-file-row').hidden = !own;
  $('sp-duration-row').hidden = own;      // 自带乐谱：长度跟乐谱走
}

function renderSteps(steps, current, finished) {
  const box = $('sp-steps');
  box.textContent = '';
  const at = steps.findIndex((s) => s.id === current);
  steps.forEach((s, i) => {
    const li = document.createElement('li');
    const done = finished || i < at;
    li.className = done ? 'done' : (i === at ? 'now' : '');
    li.textContent = (done ? '✓ ' : '') + t(s.label) + (i === at && !finished ? '…' : '');
    box.appendChild(li);
  });
}

function stopPreview() { $('sp-audio').pause(); }

function renderDone(project, r) {
  song = { project, ...r };
  const mins = Math.floor(r.duration / 60);
  const secs = Math.round(r.duration % 60);
  $('sp-title').textContent = (r.locked ? '' : t('写好了：')) + project;
  $('sp-change').hidden = !!r.locked;
  $('sp-summary').textContent = [r.style ? t(r.style) : '', mins + t(' 分 ') + secs + t(' 秒'),
    r.tracks.length + t(' 种声音：') + r.tracks.join('、')].filter(Boolean).join(' · ');
  const notes = $('sp-notes');
  notes.textContent = '';
  for (const n of r.notes || []) {
    const li = document.createElement('li');
    li.textContent = n;
    notes.appendChild(li);
  }
  const audio = $('sp-audio');
  audio.hidden = !r.preview_url;
  if (r.preview_url) audio.src = r.preview_url; else audio.removeAttribute('src');
  $('sp-saved').hidden = true;
  $('sp-text').value = '';
  syncUndo();
  show('done');
}

/* 只退在这里改过的步数：第一版写好时不给退，免得把整首歌退没了 */
function syncUndo() { $('sp-undo').hidden = !(song && song.steps > 0 && store.history.can_undo); }

/* 撤销、调音量之后旧试听就过期了：重新生成一份，不拿旧声音冒充 */
async function ensurePreview() {
  const now = song;
  if (!now || now.preview_url) return;
  $('sp-title').textContent = t('正在准备试听…');
  let url = null;
  try {
    url = (await api.rebuildPreviewSnapshot(now.project)).url;
  } catch (e) {
    if (song === now) fail(t('试听没有生成：') + e.message);
  }
  if (song !== now) return;
  song.preview_url = url;
  $('sp-title').textContent = now.project;
  $('sp-audio').hidden = !url;
  if (url) $('sp-audio').src = url;
}

function hasContent() {
  return !!store.project && !!store.score && (store.score.tracks || [])
    .some((tr) => (tr.notes || []).length || tr.kind === 'audio');
}

function songIsEmpty() { return !!store.project && !!store.score && !hasContent(); }

/* 工程名自动取：曲风 + 月日时分秒，用户不用想名字 */
async function targetProject() {
  if (songIsEmpty()) return store.project;
  const d = new Date();
  const p = (n) => String(n).padStart(2, '0');
  const style = options.styles.find((s) => s.id === pick.style);
  const name = style.label + ' ' + p(d.getMonth() + 1) + p(d.getDate()) + '-'
    + p(d.getHours()) + p(d.getMinutes()) + p(d.getSeconds());
  await api.createProject(name);
  return name;
}

async function waitJob(project, steps) {
  let misses = 0;
  for (;;) {
    let r = null;
    try {
      r = await api.simpleProgress(project);
      misses = 0;
    } catch (e) {
      misses += 1;
      if (misses >= 10) throw new Error(t('和后台失去联系：') + e.message);
    }
    if (r && r.state === 'done') return r.result;
    if (r && r.state === 'failed') throw new Error(r.error);
    if (r && r.state === 'idle') throw new Error(t('后台重启过，这次生成中断了，请重新开始'));
    if (r) renderSteps(steps, r.step, false);
    await new Promise((ok) => setTimeout(ok, POLL_MS));
  }
}

async function enter(project) {
  unopened = '';
  await hooks.loadProjects(true);
  if (store.project !== project) await hooks.openProject(project);
}

async function start() {
  if (!options && !(await loadOptions())) return;
  const file = pick.source === 'file' ? $('sp-file').files[0] : null;
  if (pick.source === 'file' && !file) { fail(t('请先选择乐谱文件')); return; }
  fail('');
  stopPreview();
  renderSteps(options.steps, options.steps[0].id, false);
  show('running');
  let project = '';
  try {
    project = await targetProject();
    await api.simpleCompose(project, { style: pick.style, mood: pick.mood, duration: pick.duration, file });
    const result = await waitJob(project, options.steps);
    // 先切到新工程再说「写好了」：否则手快点撤销会撤到上一个工程
    // 在后台时不切，免得打断用户手上的事；等打开面板时再切
    if ($('dlg-simple').hidden) unopened = project; else await enter(project);
    renderDone(project, result);
    if ($('dlg-simple').hidden) toast(t('曲子写好了，点「一键成曲」试听'));
  } catch (e) {
    show('form');
    fail(t('没有做成：') + e.message);
    if ($('dlg-simple').hidden) setError(t('一键成曲没有做成：') + e.message);
    await hooks.loadProjects(true);
  }
}

/* 说一句 / 换一版：在当前这首歌上改；没改成就留在原来的歌上 */
async function change(steps, begin) {
  const { project } = song;
  fail('');
  stopPreview();
  renderSteps(steps, steps[0].id, false);
  show('running');
  try {
    await begin(project);
    const result = await waitJob(project, steps);
    if (store.project === project) await hooks.openProject(project);
    renderDone(project, { ...result, steps: (song.steps || 0) + (result.changed ? 1 : 0) });
    if ($('dlg-simple').hidden) toast(t('改好了，点「一键成曲」试听'));
    else await ensurePreview();
  } catch (e) {
    show('done');
    fail(e.message);
    if ($('dlg-simple').hidden) setError(t('一键成曲没有改成：') + e.message);
  }
}

function refine() {
  const text = $('sp-text').value.trim();
  if (!text) { fail(t('先说一句想怎么改')); $('sp-text').focus(); return; }
  change(options.refine_steps, (project) => api.simpleRefine(project, text));
}

async function goBack() {
  const { project, steps } = song;
  const btn = $('sp-undo');
  btn.disabled = true;
  fail('');
  stopPreview();
  try {
    await api.undo(project);
    await hooks.openProject(project);
    await showCurrent(steps - 1);
    toast(t('已退回上一步'));
  } catch (e) {
    fail(t('退不回去：') + e.message);
  } finally {
    btn.disabled = false;
  }
}

/* 不是一键成曲做的、或手动改过音符的歌：简易模式里照样能听、能导出，只是不能在这里改 */
async function otherSong(project) {
  let snap = null;
  try { snap = await api.previewSnapshotStatus(project); } catch (e) { snap = null; }
  return {
    locked: true, style: '', duration: store.duration || 0, tracks: store.score.tracks.map((tr) => tr.name),
    preview_url: snap && snap.state === 'fresh' ? snap.url : null,
    notes: [t('这首歌不是一键成曲做的，或者音符被手动改过。这里可以听和导出；想改请切到专业模式')],
  };
}

/* 当前工程是一首能接着改的歌 → 直接显示它；不是 → 回到选风格 */
async function showCurrent(steps) {
  const project = store.project;
  let r = null;
  if (project) {
    try { r = (await api.simpleSong(project)).song; } catch (e) { r = null; }
    if (!r && isSimpleMode() && hasContent()) r = await otherSong(project);
  }
  if (store.project !== project || view === 'running') return;      // 等待期间又换了歌 / 开始生成了
  if (!r) { stopPreview(); show('form'); return; }
  const same = song && song.project === project;
  const notes = r.locked ? r.notes : (same && r.preview_url && r.preview_url === song.preview_url ? song.notes : []);
  renderDone(project, { ...r, notes, steps: steps === undefined ? (same ? song.steps : 0) : steps });
  await ensurePreview();
}

/* 简易模式下换了工程（下拉选择 / 启动恢复）→ 面板跟着换 */
export function projectOpened() {
  if (!isSimpleMode() || view === 'running' || (song && song.project === store.project && view === 'done')) return;
  fail('');
  showCurrent();
}

async function exportSong() {
  const btn = $('sp-export');
  btn.disabled = true;
  btn.textContent = t('导出中…');
  fail('');
  try {
    const r = await api.exportProject(song.project, { mix: true, stems: false, midi: false });
    $('sp-path').textContent = (r.files || [])[0] || r.out_dir;
    $('sp-saved').hidden = false;
  } catch (e) {
    fail(t('导出失败：') + e.message);
  } finally {
    btn.disabled = false;
    btn.textContent = t('满意，导出');
  }
}

export function isOpen() { return !$('dlg-simple').hidden; }

/* 返回是否真的关了（简易模式下面板就是主界面，关不掉） */
export function close() {
  if (isSimpleMode()) return false;
  stopPreview();
  $('dlg-simple').hidden = true;
  return true;
}

async function loadOptions() {
  try {
    options = await api.simpleOptions();
  } catch (e) {
    setError(t('打不开一键成曲：') + e.message);
    return false;
  }
  pick.style = options.styles[0].id;
  const card = (x) => ({ value: x.id, label: x.label, hint: x.hint });
  renderChoices('sp-styles', options.styles.map(card), 'style');
  renderChoices('sp-moods', options.moods.map(card), 'mood');
  renderChoices('sp-durations', options.durations.map((x) => ({ value: x.sec, label: x.label })), 'duration');
  renderChoices('sp-sources', [
    { value: 'ai', label: '没有，帮我写' },
    { value: 'file', label: '我有乐谱文件' },
  ], 'source');
  syncForm();
  return true;
}

export async function open() {
  if (!options && !(await loadOptions()) && !isSimpleMode()) return;
  $('dlg-simple').hidden = false;
  if (unopened) { await enter(unopened); syncUndo(); } else if (view !== 'running') await showCurrent();
}

/* ---------------- 简易 / 专业模式 ---------------- */

function applyMode(mode) {
  const simple = mode === 'simple';
  document.body.dataset.mode = mode;
  $('btn-mode').textContent = simple ? t('切到专业模式') : t('简易模式');
  const panel = $('sp-panel');
  panel.setAttribute('role', simple ? 'region' : 'dialog');
  if (simple) panel.removeAttribute('aria-modal'); else panel.setAttribute('aria-modal', 'true');
  show(view);
  hooks.onMode(simple);
}

async function toggleMode() {
  const next = isSimpleMode() ? 'pro' : 'simple';
  if (next === 'simple') {
    if (!(await hooks.canLeavePro())) return;      // 正在录音等：先处理完再切
    await stopAll().catch(() => {});
  }
  try { localStorage.setItem(MODE_KEY, next); } catch (e) { /* 隐私模式忽略 */ }
  applyMode(next);
  fail('');
  if (next === 'simple') await open(); else close();
}

export function init(opts) {
  hooks = opts;
  $('btn-simple').addEventListener('click', open);
  $('hero-simple').addEventListener('click', open);
  $('sp-start').addEventListener('click', start);
  $('sp-close').addEventListener('click', () => { if (!close()) { fail(''); showCurrent(); } });
  $('sp-again').addEventListener('click', () => { stopPreview(); fail(''); show('form'); });
  $('btn-mode').addEventListener('click', toggleMode);
  $('sp-export').addEventListener('click', exportSong);
  $('sp-refine').addEventListener('click', refine);
  $('sp-text').addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.isComposing) refine(); });
  $('sp-variant').addEventListener('click', () => change(options.steps, (project) => api.simpleAgain(project)));
  $('sp-undo').addEventListener('click', goBack);
  for (const line of EXAMPLES) {
    const b = document.createElement('button');
    b.type = 'button';
    b.textContent = t(line);
    b.addEventListener('click', () => { $('sp-text').value = t(line); refine(); });
    $('sp-examples').appendChild(b);
  }
  $('sp-open-dir').addEventListener('click', () => {
    api.openLocation(song.project, 'exports').catch((e) => fail(t('打不开文件夹：') + e.message));
  });
  $('sp-audio').addEventListener('play', () => {
    if (store.playing) stopAll().catch(() => {});
    bus.dispatch('audio_started', { owner: 'simple' });
  });
  bus.on('audio_started', (ev) => { if (!ev || ev.owner !== 'simple') stopPreview(); });
  let mode = new URLSearchParams(location.search).get('mode');
  if (mode !== 'pro' && mode !== 'simple') {
    try { mode = localStorage.getItem(MODE_KEY); } catch (e) { mode = null; }
  }
  applyMode(mode === 'pro' ? 'pro' : 'simple');      // 没选过 = 简易
  if (isSimpleMode()) { $('dlg-simple').hidden = false; loadOptions(); }
}
