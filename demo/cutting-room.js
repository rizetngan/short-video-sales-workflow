const zh = document.documentElement.lang === 'zh-CN';
const t = (zhText, enText) => zh ? zhText : enText;
const byId = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const clamp = (x, min, max) => Math.max(min, Math.min(max, x));
const round = x => Number(x.toFixed(2));
const tc = s => {
  const d = Math.max(0, Math.round(s * 10));
  return `${String(Math.floor(d / 600)).padStart(2, '0')}:${String(Math.floor(d / 10) % 60).padStart(2, '0')}.${d % 10}`;
};
const source = (id, track, dur, name, subtitle) => ({
  id, track, dur, name, subtitle,
  file: track === 'bridge' ? null : `clips/${id}.mp4`,
  poster: track === 'bridge' ? null : `posters/${id}.webp`,
});
const LIBRARY = [
  source('hook-commute', 'hook', 4, t('早高峰通勤随手拿取', 'Morning Carry Hook'), t('早高峰塞进包里的水杯，最怕沉甸甸占地方。', 'A daily commuter cup should never feel bulky in your bag.')),
  source('hook-desk', 'hook', 4, t('桌面杂乱痛点切入', 'Desk Clutter Hook'), t('书桌不大，签字笔和随身杯堆成一团怎么收拾？', 'Small desk overflowing with pens, clips, and loose gear?')),
  source('product-detail', 'product', 5, t('500 mL 不锈钢与旋拧结构', '500 mL Vessel Spec'), t('不锈钢杯身配 500 mL 容量与旋拧杯盖，放桌面装包里都利落。', 'Stainless steel body, 500 mL nominal capacity, simple screw-on lid.')),
  source('cta-closing', 'cta', 4, t('行动引导与边界收尾', 'Calm CTA Slate'), t('看看这几个基础规格，是否刚好贴合你的日常通勤节奏。', 'Check whether these verifiable specs fit your daily carry.')),
  source('bridge-card', 'bridge', 2.2, t('桥接过场字幕卡', 'Bridge Intertitle'), t('说回大家最关心的三个实际细节：容量、材质与杯盖结构。', 'Three concrete details first: capacity, body, and lid.')),
];
const sources = new Map(LIBRARY.map(item => [item.id, item]));
let seqUid = 1;
function makeClip(id, inSec = 0, outSec) {
  const item = sources.get(id);
  return {...item, uid:seqUid++, inSec, outSec:outSec ?? item.dur};
}
const timeline = [
  makeClip('hook-commute', 0, 3.2),
  makeClip('bridge-card', 0, 2),
  makeClip('product-detail', 0.4, 4.4),
  makeClip('cta-closing', 0, 3.4),
];
const state = {timeline, selectedUid:timeline[0].uid, playing:false, playhead:0, preview:null, previewTime:0};
const clipDur = clip => round(clip.outSec - clip.inSec);
const totalDur = () => round(state.timeline.reduce((sum, clip) => sum + clipDur(clip), 0));
const clipLane = clip => clip.track === 'bridge' ? 'product' : clip.track;
const rangeFor = uid => ranges().find(r => r.clip.uid === uid);
function ranges() {
  let start = 0;
  return state.timeline.map(clip => {
    const dur = clipDur(clip);
    const range = {clip, start, end:round(start + dur), dur};
    start = range.end;
    return range;
  });
}
const chart = byId('tlTracks');
const scrollport = byId('timelineScroll');
const lanes = new Map([...chart.querySelectorAll('[data-lane]')].map(el => [el.dataset.lane,el]));
const video = byId('previewVideo');
let loadedFile;
let mediaPosition = 0;
function updateVideo() {
  if (video.readyState < 1) return;
  const target = clamp(mediaPosition, 0, Math.max(0, video.duration - 0.015));
  if (Math.abs(video.currentTime - target) > 0.025) video.currentTime = target;
}
video.addEventListener('loadedmetadata', updateVideo);
video.addEventListener('canplay', () => {
  if (state.playing && byId('bridgeSlate').hidden) video.play().catch(() => {});
});
video.addEventListener('error', () => {
  if (byId('bridgeSlate').hidden) {
    byId('subtitleBox').textContent = t('无法加载视频素材。请尝试切换片段。','Video could not load. Try switching clips.');
  }
});
function setPlaying(playing) {
  state.playing = playing;
  byId('playLabel').textContent = playing ? t('暂停','Pause') : t('播放','Play');
  byId('btnPlay').classList.toggle('is-playing',playing);
  if (!playing) video.pause();
}
let activeUid;
function syncMonitor(seekVideo = false, follow = false) {
  const seqDuration = totalDur();
  state.playhead = clamp(state.playhead, 0, seqDuration);
  const rr = ranges();
  const current = rr.find(r => state.playhead < r.end) || rr.at(-1);
  const clip = state.preview || current.clip;
  const clock = state.preview ? state.previewTime : state.playhead;
  const clockTotal = state.preview ? clip.dur : seqDuration;
  byId('hudClipName').textContent = `${state.preview ? t('源片','SOURCE') : clip.track.toUpperCase()} · ${clip.name}`;
  byId('hudClock').textContent = `${tc(clock)} / ${tc(clockTotal)}`;
  byId('tcRead').textContent = tc(clock);
  byId('playScrub').value = String(Math.round((clock / clockTotal) * 1000));
  byId('playScrub').setAttribute('aria-valuetext', `${tc(clock)} / ${tc(clockTotal)}`);
  const line = (state.playhead / seqDuration) * chart.clientWidth;
  byId('tlPlayhead').style.left = `${Math.min(100, state.playhead / seqDuration * 100)}%`;
  if (follow && !state.preview) {
    const visible = scrollport.clientWidth;
    if (line < scrollport.scrollLeft || line > scrollport.scrollLeft + visible - 20) {
      scrollport.scrollLeft = Math.max(0,line - visible * 0.27);
    }
  }
  byId('btnBackToSequence').hidden = !state.preview;
  const active = state.preview ? null : clip.uid;
  if (activeUid !== active) {
    chart.querySelector('.is-playing')?.classList.remove('is-playing');
    chart.querySelector(`[data-uid="${active}"]`)?.classList.add('is-playing');
    activeUid = active;
  }
  byId('bridgeSlate').hidden = Boolean(clip.file);
  byId('subtitleBox').textContent = clip.file ? clip.subtitle : '';
  if (!clip.file) {
    byId('bridgeText').textContent = clip.subtitle;
    video.pause();
    return;
  }
  mediaPosition = state.preview ? clock : clip.inSec + clamp(clock - current.start, 0, current.dur);
  if (loadedFile !== clip.file) {
    loadedFile = clip.file;
    video.poster = clip.poster;
    video.src = clip.file;
  } else if (seekVideo || Math.abs(video.currentTime - mediaPosition) > 0.28) {
    updateVideo();
  }
  if (state.playing && video.paused && video.readyState >= 2) video.play().catch(() => {});
}
function positionClip(el, r, full) {
  el.style.left = `${r.start / full * 100}%`;
  el.style.width = `max(4px,calc(${r.dur / full * 100}% - 2px))`;
  el.querySelector('.clip-duration').textContent = `${r.dur.toFixed(1)}s`;
}
function updateTimelineGeometry() {
  const full = totalDur();
  const rr = ranges();
  chart.style.width = `${Math.max(470, full * 52)}px`;
  byId('tlSummary').textContent = `${rr.length} ${t('段','CLIPS')} · ${full.toFixed(1)}s`;
  const step = full > 45 ? 5 : full > 20 ? 2 : 1;
  const ticks = [];
  for (let s = 0; s < full; s += step) {
    ticks.push(`<span class="tick" style="left:${s / full * 100}%">${s % (step * 2) === 0 && full - s > 0.8 ? `<b>${tc(s)}</b>` : ''}</span>`);
  }
  byId('timelineRuler').innerHTML = ticks.join('');
  for (const r of rr) positionClip(chart.querySelector(`[data-uid="${r.clip.uid}"]`),r,full);
}
function renderTimeline(preserveFocus = false) {
  const focused = preserveFocus ? document.activeElement?.closest('.tl-clip') : null;
  const focusedUid = focused?.dataset.uid;
  for (const lane of lanes.values()) lane.replaceChildren();
  for (const {clip} of ranges()) {
    const el = document.createElement('div');
    el.className = `tl-clip ${clip.track}${clip.uid === state.selectedUid ? ' is-selected' : ''}`;
    el.dataset.uid = clip.uid;
    const thumb = clip.poster
      ? `<img class="clip-icon" src="${clip.poster}" alt="" draggable="false">`
      : '<span class="clip-icon" aria-hidden="true">T</span>';
    el.innerHTML = `<button type="button" class="clip-select" title="${esc(clip.name)}" aria-pressed="${clip.uid === state.selectedUid}">${thumb}<span class="clip-name">${esc(clip.name)}</span><span class="clip-duration"></span></button><span class="trim-edge" data-edge="in" aria-hidden="true" title="${t('拖动调整入点','Drag to trim in')}"></span><span class="trim-edge" data-edge="out" aria-hidden="true" title="${t('拖动调整出点','Drag to trim out')}"></span>`;
    lanes.get(clipLane(clip)).append(el);
  }
  activeUid = undefined;
  updateTimelineGeometry();
  if (focusedUid) chart.querySelector(`[data-uid="${focusedUid}"] .clip-select`)?.focus({preventScroll:true});
}
function previewSource(id) {
  state.preview = sources.get(id);
  state.previewTime = 0;
  byId('sourceBin').querySelectorAll('[data-preview]').forEach(el => {
    const current = el.dataset.preview === id;
    el.closest('.bin-card').classList.toggle('is-current',current);
    el.setAttribute('aria-pressed',String(current));
  });
  closeDrawer(false);
  setPlaying(true);
  syncMonitor(true);
}
function exitSourcePreview() {
  if (!state.preview) return;
  state.preview = null;
  byId('sourceBin').querySelector('.is-current')?.classList.remove('is-current');
  byId('sourceBin').querySelector('[aria-pressed="true"]')?.setAttribute('aria-pressed','false');
}
function renderBin() {
  byId('sourceBin').innerHTML = LIBRARY.map(clip => `
    <article class="bin-card ${clip.track}" draggable="true" data-file="${clip.id}">
      <button type="button" class="bin-thumb" data-preview="${clip.id}" aria-pressed="false" aria-label="${t('试听源片','Preview source')}: ${esc(clip.name)}">
        ${clip.poster ? `<img src="${clip.poster}" alt="" draggable="false">` : ''}
        <span class="preview-symbol${clip.file ? ' is-video' : ''}" aria-hidden="true">${clip.file ? '' : 'T'}</span>
      </button>
      <div class="bin-info">
        <div class="bin-top"><span class="track-pill">${clip.track.toUpperCase()}</span><span class="bin-duration">${clip.dur.toFixed(1)}s</span></div>
        <span class="bin-name" title="${esc(clip.subtitle)}">${esc(clip.name)}</span>
        <div class="bin-foot"><button type="button" class="btn add-btn" data-add="${clip.id}" aria-label="${t('加入轨道','Add to timeline')}: ${esc(clip.name)}">${t('＋ 加入轨道','+ Add to timeline')}</button></div>
      </div>
    </article>`).join('');
}
function renderManifest() {
  byId('manifestPre').textContent = JSON.stringify({
    workflow:'short-video-sales-workflow',
    output_resolution:'1080x1920',
    total_duration_sec:totalDur(),
    segments:ranges().map(({clip,start,end}, i) => ({
      order:i + 1, track:clip.track, source:clip.file || 'generated-bridge-slate',
      trim_in:round(clip.inSec), trim_out:round(clip.outSec),
      timeline_start:round(start), timeline_end:round(end), subtitle:clip.subtitle,
    })),
  }, null, 2);
}
function updateTrimControls(clip) {
  const inRange = byId('inRange');
  const outRange = byId('outRange');
  inRange.max = round(clip.outSec - .5);
  outRange.min = round(clip.inSec + .5);
  inRange.value = clip.inSec;
  outRange.value = clip.outSec;
  byId('inVal').textContent = `${clip.inSec.toFixed(1)}s`;
  byId('outVal').textContent = `${clip.outSec.toFixed(1)}s`;
  byId('trimDuration').textContent = `${clipDur(clip).toFixed(1)}s`;
}
function trimClip(clip, edge, value) {
  if (edge === 'in') clip.inSec = round(clamp(value,0,clip.outSec - .5));
  else clip.outSec = round(clamp(value,clip.inSec + .5,clip.dur));
  const r = rangeFor(clip.uid);
  state.playhead = edge === 'in' ? r.start : Math.max(r.start,r.end - .02);
  updateTrimControls(clip);
  updateTimelineGeometry();
  renderManifest();
  syncMonitor(true,true);
}
function renderInspector() {
  const box = byId('inspectorBox');
  const idx = state.timeline.findIndex(clip => clip.uid === state.selectedUid);
  const clip = state.timeline[idx];
  box.innerHTML = `
    <div class="insp-row"><span class="eyebrow">${t('选中片段','SELECTED CLIP')} / ${String(idx + 1).padStart(2,'0')}</span><span class="track-pill ${clip.track}">${clip.track.toUpperCase()}</span></div>
    <h3 class="inspector-name">${esc(clip.name)}</h3>
    <div class="trim-controls">
      <div class="insp-row"><span class="eyebrow">${t('裁切','TRIM')}</span><span id="trimDuration" class="trim-values"></span></div>
      <div class="trim-line"><label for="inRange">${t('入点','In point')}</label><span id="inVal" class="trim-values"></span><input id="inRange" type="range" min="0" step="0.1"></div>
      <div class="trim-line"><label for="outRange">${t('出点','Out point')}</label><span id="outVal" class="trim-values"></span><input id="outRange" type="range" max="${clip.dur}" step="0.1"></div>
    </div>
    <label for="subEdit" class="sub-label">${t('同步字幕 / 口播词','Subtitle / spoken copy')}</label>
    <textarea id="subEdit" class="insp-textarea">${esc(clip.subtitle)}</textarea>
    <div class="insp-actions">
      <button type="button" id="btnMoveL" class="btn" ${idx === 0 ? 'disabled' : ''}>${t('← 前移','← Earlier')}</button>
      <button type="button" id="btnMoveR" class="btn" ${idx === state.timeline.length - 1 ? 'disabled' : ''}>${t('后移 →','Later →')}</button>
      <button type="button" id="btnRemoveClip" class="btn remove-btn" ${state.timeline.length <= 1 ? 'disabled' : ''}>${t('移出轨道','Remove')}</button>
    </div>`;
  updateTrimControls(clip);
  for (const [id,edge] of [['inRange','in'],['outRange','out']]) {
    byId(id).addEventListener('input', e => {
      exitSourcePreview();
      setPlaying(false);
      trimClip(clip,edge,Number(e.target.value));
    });
  }
  byId('subEdit').addEventListener('input', e => {
    clip.subtitle = e.target.value;
    renderManifest();
    syncMonitor();
  });
  function move(delta, id) {
    const to = idx + delta;
    if (to < 0 || to >= state.timeline.length) return;
    [state.timeline[idx],state.timeline[to]] = [state.timeline[to],state.timeline[idx]];
    selectClip(clip.uid, {redraw:true,follow:true});
    const trigger = byId(id);
    (trigger.disabled ? byId(delta > 0 ? 'btnMoveL' : 'btnMoveR') : trigger).focus();
  }
  byId('btnMoveL').addEventListener('click', () => move(-1,'btnMoveL'));
  byId('btnMoveR').addEventListener('click', () => move(1,'btnMoveR'));
  byId('btnRemoveClip').addEventListener('click', () => {
    if (state.timeline.length <= 1) return;
    state.timeline.splice(idx,1);
    selectClip(state.timeline[Math.min(idx,state.timeline.length - 1)].uid, {redraw:true,follow:true});
    byId('inRange').focus();
  });
}
function selectClip(uid, {redraw=false, follow=false} = {}) {
  const selected = rangeFor(uid);
  if (!selected) return;
  setPlaying(false);
  exitSourcePreview();
  state.selectedUid = uid;
  state.playhead = selected.start;
  if (redraw) renderTimeline(true);
  else for (const el of chart.querySelectorAll('.tl-clip')) {
    const here = Number(el.dataset.uid) === uid;
    el.classList.toggle('is-selected',here);
    el.querySelector('.clip-select').setAttribute('aria-pressed',String(here));
  }
  renderInspector();
  renderManifest();
  syncMonitor(true,follow);
}
function addClip(id, position = state.timeline.length) {
  if (!sources.has(id)) return;
  const clip = makeClip(id);
  state.timeline.splice(position,0,clip);
  selectClip(clip.uid,{redraw:true,follow:true});
  byId('status').textContent = `${t('已加入','Added')} · ${clip.name}`;
}

const bin = byId('sourceBin');
bin.addEventListener('click', e => {
  const add = e.target.closest('[data-add]');
  const preview = e.target.closest('[data-preview]');
  if (add) {
    addClip(add.dataset.add);
    closeDrawer();
  }
  if (preview) previewSource(preview.dataset.preview);
});
const dragType = 'application/x-cutting-room-source';
let draggingId;
function clearDrop() {
  for (const lane of lanes.values()) lane.classList.remove('drop-ready');
}
bin.addEventListener('dragstart', e => {
  const card = e.target.closest('[data-file]');
  if (!card || !e.dataTransfer) return;
  draggingId = card.dataset.file;
  e.dataTransfer.effectAllowed = 'copy';
  e.dataTransfer.setData(dragType,draggingId);
  lanes.get(clipLane(sources.get(draggingId))).classList.add('drop-ready');
});
bin.addEventListener('dragend', () => {
  draggingId = null;
  clearDrop();
});
function chartTime(x) {
  const rect = chart.getBoundingClientRect();
  return clamp((x - rect.left) / rect.width,0,1) * totalDur();
}
chart.addEventListener('dragover', e => {
  const target = e.target.closest('[data-lane]');
  if (draggingId && target?.dataset.lane === clipLane(sources.get(draggingId))) {
    e.preventDefault();
    e.dataTransfer.dropEffect = 'copy';
  }
});
chart.addEventListener('drop', e => {
  const id = e.dataTransfer?.getData(dragType);
  const target = e.target.closest('[data-lane]');
  if (!id || id !== draggingId || target?.dataset.lane !== clipLane(sources.get(id))) return;
  e.preventDefault();
  const at = chartTime(e.clientX);
  const i = ranges().findIndex(r => at < r.start + r.dur / 2);
  addClip(id,i < 0 ? state.timeline.length : i);
  draggingId = null;
  clearDrop();
});
function seekChart(clientX) {
  exitSourcePreview();
  state.playhead = chartTime(clientX);
  syncMonitor(true);
}
chart.addEventListener('click', e => {
  const selected = e.target.closest('.clip-select');
  if (selected) selectClip(Number(selected.closest('.tl-clip').dataset.uid));
  else if (e.target.closest('.ruler') || e.target.matches('.tl-lane')) {
    seekChart(e.clientX);
  }
});
byId('timelineRuler').addEventListener('pointerdown', e => {
  if (e.pointerType !== 'mouse' || e.button !== 0) return;
  const ruler = e.currentTarget;
  setPlaying(false);
  seekChart(e.clientX);
  ruler.setPointerCapture(e.pointerId);
  const scrub = move => seekChart(move.clientX);
  ruler.addEventListener('pointermove',scrub);
  ruler.addEventListener('lostpointercapture',() => ruler.removeEventListener('pointermove',scrub),{once:true});
});
chart.addEventListener('pointerdown', e => {
  const handle = e.target.closest('[data-edge]');
  if (!handle || e.button !== 0 || !e.isPrimary) return;
  e.preventDefault();
  const uid = Number(handle.closest('.tl-clip').dataset.uid);
  const {clip} = rangeFor(uid);
  const edge = handle.dataset.edge;
  const origin = e.clientX;
  const originalScroll = scrollport.scrollLeft;
  const initial = edge === 'in' ? clip.inSec : clip.outSec;
  const secPerPixel = totalDur() / chart.clientWidth;
  exitSourcePreview();
  setPlaying(false);
  handle.setPointerCapture(e.pointerId);
  const controller = new AbortController();
  const opts = {signal:controller.signal};
  handle.addEventListener('pointermove', m => {
    if (m.pointerId !== e.pointerId) return;
    const dx = m.clientX - origin + scrollport.scrollLeft - originalScroll;
    trimClip(clip,edge,Math.round((initial + dx * secPerPixel) * 10) / 10);
  },opts);
  handle.addEventListener('lostpointercapture', () => controller.abort(), {once:true});
});

byId('btnPlay').addEventListener('click', () => {
  const playing = !state.playing;
  if (playing && state.preview && state.previewTime >= state.preview.dur - .05) state.previewTime = 0;
  if (playing && !state.preview && state.playhead >= totalDur() - .05) state.playhead = 0;
  setPlaying(playing);
  syncMonitor(true,playing);
});
byId('btnBackToSequence').addEventListener('click', () => {
  setPlaying(false);
  exitSourcePreview();
  syncMonitor(true,true);
  byId('btnPlay').focus();
});
byId('playScrub').addEventListener('input', e => {
  const progress = Number(e.target.value) / 1000;
  if (state.preview) state.previewTime = progress * state.preview.dur;
  else state.playhead = progress * totalDur();
  syncMonitor(true,true);
});
byId('btnExportManifest').addEventListener('click', () => {
  const url = URL.createObjectURL(new Blob([byId('manifestPre').textContent],{type:'application/json'}));
  const a = document.createElement('a');
  a.download = 'short-video-manifest.json';
  a.href = url;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url),500);
});
let drawer = null;
let drawerTrigger = null;
const appRegions = [document.querySelector('.masthead'),document.querySelector('.monitor-bay'),byId('timelineDeck'),document.querySelector('.mobile-dock')];
function closeDrawer(restore = true) {
  if (!drawer) return;
  drawer.classList.remove('is-open');
  drawer.removeAttribute('role');
  drawer.removeAttribute('aria-modal');
  drawerTrigger?.setAttribute('aria-expanded','false');
  for (const el of appRegions) el.inert = false;
  byId('drawerBackdrop').hidden = true;
  if (restore) drawerTrigger?.focus();
  else byId('btnPlay').focus();
  drawer = null;
  drawerTrigger = null;
}
function openDrawer(trigger) {
  closeDrawer(false);
  drawer = byId(trigger.dataset.open);
  drawerTrigger = trigger;
  drawer.classList.add('is-open');
  drawer.setAttribute('role','dialog');
  drawer.setAttribute('aria-modal','true');
  trigger.setAttribute('aria-expanded','true');
  for (const el of appRegions) el.inert = true;
  byId('drawerBackdrop').hidden = false;
  drawer.querySelector('.close-drawer').focus();
}
document.querySelectorAll('[data-open]').forEach(btn => btn.addEventListener('click', () => openDrawer(btn)));
document.querySelectorAll('.close-drawer').forEach(btn => btn.addEventListener('click', () => closeDrawer()));
byId('drawerBackdrop').addEventListener('click', () => closeDrawer());
document.querySelector('[data-timeline]').addEventListener('click', () => {
  byId('timelineDeck').scrollIntoView({block:'nearest'});
  chart.querySelector('.is-selected .clip-select')?.focus({preventScroll:true});
});
matchMedia('(max-width: 850px)').addEventListener('change',e => { if (!e.matches) closeDrawer(false); });
window.addEventListener('keydown', e => {
  if (e.key === 'Escape') {
    if (drawer) {
      e.preventDefault();
      closeDrawer();
    } else if (window.parent !== window) {
      window.parent.postMessage({type:'rizet-demo-close'},'*');
    }
  } else if (e.key === 'Tab' && drawer) {
    const focusable = [...drawer.querySelectorAll('button:not(:disabled), input, textarea, summary')];
    if (document.activeElement === focusable[e.shiftKey ? 0 : focusable.length - 1]) {
      e.preventDefault();
      focusable[e.shiftKey ? focusable.length - 1 : 0].focus();
    }
  }
});
let lastFrame = performance.now();
function tick(now) {
  requestAnimationFrame(tick);
  const dt = Math.min(.07,(now - lastFrame) / 1000);
  lastFrame = now;
  if (!state.playing || document.hidden) return;
  if (state.preview) {
    state.previewTime = Math.min(state.preview.dur,state.previewTime + dt);
    if (state.previewTime >= state.preview.dur) setPlaying(false);
  } else {
    state.playhead += dt;
    if (state.playhead >= totalDur()) state.playhead = 0;
  }
  syncMonitor(false,true);
}
renderBin();
renderTimeline();
renderInspector();
renderManifest();
syncMonitor(true);
requestAnimationFrame(tick);
