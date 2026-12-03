'use strict';
const {clips,versions:recipes,poster,time,activeIndex,buildManifest} = window.remixData;
const l = document.documentElement.lang === 'zh-CN' ? 0 : 1;
const t = (zh,en)=>l ? en : zh;
const roles = [t('开头','Hook'),t('商品讲解','Product'),t('行动引导','CTA')];
const $ = id=>document.getElementById(id);
const html = (s)=>String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const stages=['input','sources','script','results'];
const st={view:'input',limit:0,v:0,c:0,row:0,scriptRow:0,pending:null,filter:'all',busy:false,error:'',mobile:'script'};
let versions=[], pieces=[], outputs=new Map();
const icon={
  play:'<path d="M6 4.8v14.4a.8.8 0 0 0 1.24.67l11-7.2a.8.8 0 0 0 0-1.34l-11-7.2A.8.8 0 0 0 6 4.8Z" fill="currentColor"/>',
  pause:'<path d="M8 5v14m8-14v14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>',
  full:'<path d="M4 9V4h5m6 0h5v5m0 6v5h-5m-6 0H4v-5" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>'
};
const svg = key=>'<svg viewBox="0 0 24 24" aria-hidden="true">'+icon[key]+'</svg>';
const two=n=>String(n).padStart(2,'0');
const num=(n)=>two(n);
const ver=()=>versions[st.v];
const original=()=>clips[st.c];
const selected=()=>st.view==='script' ? ver().rows[st.row] : {...original().segments[st.row],source:original()};
const startAt=i=>st.view==='input'?0:st.view==='script'?ver().rows[i].cutStart:original().segments[i].start;
const endAt=i=>st.view==='script' ? ver().rows[i].cutEnd : original().segments[i].end;
const duration=()=>st.view==='script'?ver().duration:original().segments.at(-1).end;
const isPending=()=>st.view==='script'&&!outputs.has(ver().id);
const mediaFile=()=>st.view==='script'?outputs.get(ver().id):original().file;
// The fMP4 preview may show the preceding frame when seeking exactly on a cut.
// The bundled H.264 has a two-frame presentation delay at each edit.
// For a jump, seek to the first visible frame and keep the script's nominal
// timecode while paused. During playback the clock follows the media.
const previewTime=(sec)=>st.view==='script'&&sec>0&&ver().rows.some(r=>Math.abs(r.cutStart-sec)<.002)?sec+.09:sec;
const labelFor=(v)=>v.name[l]+'.mp4';
const sourceName=(v)=>t('视频 ','Film ')+num(v.num)+' · '+html(v.name[l]);
const actualDuration=(v)=>v.segments.at(-1).end;
const sourceDetails=[
 [t('通勤携带、开头引入','Commuting and opening')],
 [t('杯身大小、桌面使用','Size and desk use')],
 [t('轻装出门、行动引导','Travel light and closing')]
];
let video, seek, clock, play, dialogFocus, boundedStop=null, now=0;
function transcriptRows(){
  if(st.view==='script') return ver().rows;
  return original().segments.map(x=>({...x,source:original()}));
}
function sourceCards(target){
  return clips.map((v,i)=>{
    const thumb=poster(v.segments[0].shot);
    const title=sourceName(v);
    const body='<span class="thumb"><img src="'+thumb+'" alt=""><i class="thumb-play">'+svg('play')+'</i><small>'+time(actualDuration(v))+'</small></span><span class="film-details"><strong>'+title+'</strong><span>'+sourceDetails[i][0]+'</span><small>'+t('时长 ','Duration ')+time(actualDuration(v))+'</small></span>';
    if(target==='script')return '<button class="asset-card" type="button" data-film="'+i+'">'+body+'</button>';
    return '<button type="button" class="asset-card" data-pick="'+i+'" aria-pressed="'+(i===st.c)+'">'+body+'</button>';
  }).join('');
}
function renderRail(){
  $('rail').innerHTML='<h2>'+t('素材来源','Source footage')+' <span>'+t('同一产品的 3 条成片','3 films of the same product')+'</span></h2><div class="rail-list">'+sourceCards(st.view)+'</div>';
}
function renderWork(){
  if(st.view==='input'){
    $('content').innerHTML='<header class="work-head"><div class="kicker">'+t('同一产品 · 三条样片','ONE PRODUCT · THREE FILMS')+'</div><h1>'+t('从现有成片开始','Start with existing films')+'</h1><p>'+t('先看同一款随行杯的三条视频，再拆出每条视频的结构和文案。','Preview the three films about the same mug, then break down their structure and copy.')+'</p></header>'+
    '<div class="raw-cards">'+sourceCards('input')+'</div><p class="data-note">'+t('样片无口播，演示使用随片提供的文案与时码。','The sample films are silent and use the copy and timecodes supplied with them.')+'</p>';
    return;
  }
  const rows=transcriptRows(), script=st.view==='script';
  const selector=script?'<div class="version-selector" aria-label="'+t('重组方案','Script variants')+'">'+versions.map((v,i)=>'<button type="button" data-pick="'+i+'" aria-pressed="'+(i===st.v)+'">'+t('方案 ','Cut ')+'ABC'[i]+' <span>'+html(v.title[l])+'</span></button>').join('')+'</div>':'';
  $('content').innerHTML='<header class="work-head"><h1>'+t(script?'重组脚本':'结构拆解',script?'Recombined script':'Breakdown')+'</h1><p>'+(
    script ? t('从原片选句，按开头、商品讲解和行动引导重组。','Combine original lines into a hook, product explanation and call to action.') : sourceName(original())+' · '+t('3 个结构段','3 sections')
  )+'</p></header>'+selector+'<div class="rows">'+rows.map((x,i)=>'<article class="row" data-role="'+x.role+'"><button type="button" class="line-button" data-line="'+i+'" aria-pressed="'+(i===st.row)+'"><span class="line-meta"><span class="position">'+num(i+1)+'</span><span class="role">'+roles[x.role]+'</span></span><span class="line-text">'+html(x.line[l])+'</span><span class="row-detail">'+(script?t('原片 ','Source ')+num(x.source.num)+' · ':'')+time(x.start)+'–'+time(x.end)+'</span></button><div class="row-source" data-for="'+i+'"></div></article>').join('')+'</div>';
  if(script)$('content').insertAdjacentHTML('beforeend','<footer class="match-summary"><span>'+t('成片脚本时长','Script duration')+' <b>'+time(ver().duration)+'</b></span><span class="matched">'+t('已匹配 '+rows.length+' / '+rows.length+' 句','Matched '+rows.length+' / '+rows.length+' lines')+' <i aria-hidden="true">✓</i></span></footer>');
  else $('content').insertAdjacentHTML('beforeend','<p class="data-note">'+t('这一批共 '+pieces.length+' 段。点一句定位原片；播放到该段结尾停下。','This batch has '+pieces.length+' segments. Select a line. Playback stops at the end of that segment.')+'</p>');
  updateSelection();
}
function renderInspect(){
  $('inspect').classList.toggle('pending-inspect',isPending());
  if(isPending()){renderPending();return;}
  const script=st.view==='script';
  $('inspect').innerHTML='<div class="panel-heading"><h2>'+t(script?'成片预览':'原片预览',script?'Preview':'Source preview')+'</h2><small>9:16</small></div>'+
   '<div class="film"><video id="film-video" playsinline preload="auto" disablepictureinpicture aria-label="'+t('当前视频','Current video')+'"></video><div class="film-caption" id="film-caption" hidden></div></div>'+
   '<div class="transport"><button class="icon" id="play" type="button" aria-label="'+t('播放','Play')+'">'+svg('play')+'</button><output class="clock" id="clock"></output>'+
   '<input class="seek" id="seek" type="range" min="0" step=".1" aria-label="'+t('播放位置','Playback position')+'"><button class="icon" id="fullscreen" type="button" aria-label="'+t('全屏播放','Fullscreen')+'">'+svg('full')+'</button></div>'+
   '<p class="media-error" id="media-error" hidden>'+t('视频无法加载，可以重试或下载查看。','The video could not load. Try again or download it.')+'</p>'+
   '<div id="evidence" class="source-evidence"></div>';
  video=$('film-video');seek=$('seek');clock=$('clock');play=$('play');
  const film=video;
  film.poster=poster(selected().shot);
  film.addEventListener('loadedmetadata',()=>{
    if(video!==film)return;
    if(st.pending!==null){film.currentTime=Math.min(previewTime(st.pending),Math.max(0,film.duration-.03));st.pending=null;}
    else if(now>0)film.currentTime=Math.min(previewTime(now),Math.max(0,film.duration-.03));
  });
  film.addEventListener('timeupdate',()=>{if(video===film)timeUpdate()});
  film.addEventListener('play',()=>{if(video===film)paintPlay(true)});
  film.addEventListener('pause',()=>{if(video===film)paintPlay(false)});
  film.addEventListener('ended',()=>{if(video===film)paintPlay(false)});
  film.addEventListener('error',()=>{if(video===film)$('media-error').hidden=false;});
  play.addEventListener('click',togglePlayback);
  video.addEventListener('click',togglePlayback);
  seek.addEventListener('input',()=>{boundedStop=null;mediaSeek(Number(seek.value)); rowFromTime(now);});
  $('fullscreen').addEventListener('click',()=>{
    const el=video;
    if(el.requestFullscreen) el.requestFullscreen().catch(()=>{if(el.webkitEnterFullscreen)el.webkitEnterFullscreen();});
    else if(el.webkitEnterFullscreen)el.webkitEnterFullscreen();
  });
  video.src=mediaFile();
  seek.max=duration();
  paintClock();
  updateSelection();
}
function paintPlay(playing){
  if(!play)return;
  play.innerHTML=svg(playing?'pause':'play');
  play.setAttribute('aria-label',playing?t('暂停','Pause'):t('播放','Play'));
}
function paintClock(){
  if(!clock)return;
  const mark=st.view==='script'?ver().rows[st.row]?.cutStart:null;
  const display=video?.paused&&mark!=null&&now>=mark&&now-mark<.095?mark:now;
  clock.textContent=time(display)+' / '+time(duration());
  seek.value=String(now);
  seek.setAttribute('aria-valuetext',time(display));
}
function mediaSeek(sec){
  now=sec;
  if(video.readyState>=1){
    st.pending=null;video.currentTime=Math.min(previewTime(sec),Math.max(0,video.duration-.02));
  }else st.pending=sec;
  paintClock();
}
function togglePlayback(){
  if(video.paused){
    if(video.ended || now>=duration()-.04 || (boundedStop!==null&&now>=boundedStop-.04)){
      const target=st.view==='sources'?startAt(st.row):0;
      if(st.view==='sources') boundedStop=endAt(st.row);
      mediaSeek(target);
    }
    video.play().catch(()=>{$('media-error').hidden=false});
  }else video.pause();
}
function rowFromTime(secs){
  if(st.view==='input')return;
  const rr=st.view==='script'?ver().rows:original().segments.map(r=>({cutStart:r.start}));
  const row=activeIndex(secs,rr);
  if(row!==st.row){st.row=row;updateSelection();}
}
function timeUpdate(){
  if(!video||st.pending!==null)return;
  now=video.currentTime;
  if(boundedStop!==null && now>=boundedStop-.03 && !video.paused){
    video.pause();
    const end=boundedStop;
    mediaSeek(Math.max(0,end-.04));
  }
  rowFromTime(now);
  paintClock();
}
function updateSelection(){
  const buttons=[...$('content').querySelectorAll('[data-line]')];
  for(const b of buttons){
    const current=Number(b.dataset.line)===st.row;
    b.setAttribute('aria-pressed',String(current));
    b.closest('.row')?.classList.toggle('selected',current);
  }
  const r=selected();
  $('content').querySelectorAll('.clip-key[data-line]').forEach(b=>b.setAttribute('aria-pressed',String(Number(b.dataset.line)===st.row)));
  if(st.view==='script'){
    const slot=$('content').querySelector('[data-for="'+st.row+'"]');
    if(slot && !slot.firstChild){
      $('content').querySelectorAll('.row-source').forEach(node=>node.replaceChildren());
      slot.innerHTML='<span class="time-chip">'+t('成片 ','Cut ')+time(r.cutStart)+'</span><button type="button" class="source-line time-chip" data-original="yes">'+t('原片 ','Source ')+num(r.source.num)+' · '+time(r.start)+'–'+time(r.end)+' <span aria-hidden="true">↗</span></button>';
    }
  }
  const evidence=$('evidence');
  if(!evidence)return;
  if(st.view==='script'){
    const caption=$('film-caption');
    if(caption){caption.textContent=r.line[l];caption.hidden=false;}
    evidence.innerHTML=sourceCard(r);
  } else if(st.view==='input')evidence.replaceChildren();
  else evidence.innerHTML='<h3>'+roles[r.role]+'</h3><span class="filetime">'+time(r.start)+'–'+time(r.end)+'</span><p class="small-note">'+t('预制视频与配套文案，用于演示结构和出处。','Prepared video and matching copy, for demonstrating structure and provenance.')+'</p>';
}
function selectLine(idx){
  if(isPending()){
     st.row=idx;
     updateSelection();
     renderPending();
     $('announcement').textContent=t('原片段已就绪：','Source segment ready: ')+time(selected().start);
     return;
  }
  const wasPlaying=!video.paused;
  st.row=idx;
  boundedStop=st.view==='sources'?endAt(idx):null;
  mediaSeek(startAt(idx));
  updateSelection();
  $('announcement').textContent=t('已定位至 ','Jumped to ')+time(startAt(idx))+' · '+roles[selected().role];
  if(wasPlaying)video.play().catch(()=>{});
}
function openOriginal(trigger){
  const complete=trigger.dataset.film!==undefined;
 const r=complete ? {source:clips[Number(trigger.dataset.film)],start:0,end:actualDuration(clips[Number(trigger.dataset.film)]),shot:clips[Number(trigger.dataset.film)].segments[0].shot,line:['','']} : selected(), dialog=$('original');
  video?.pause();
  $('inspect').querySelector('.pending-video')?.pause();
  dialogFocus=trigger;
  dialog.innerHTML='<header class="dialog-head"><h2>'+(complete?t('完整原片','Complete source film'):t('原片出处','Original source'))+'</h2><button form="original-exit" class="button" autofocus>'+t('返回工作区','Back to workspace')+'</button></header><form method="dialog" id="original-exit"></form>'+
   '<p class="meta">'+num(r.source.num)+' · '+html(labelFor(r.source))+' · '+time(r.start)+'–'+time(r.end)+'</p>'+
   '<video class="dialog-film" controls playsinline preload="auto" poster="'+poster(r.shot)+'" src="'+r.source.file+'"></video><p class="dialog-note">'+html(r.line[l])+'</p>';
  const p=dialog.querySelector('video');
  p.addEventListener('loadedmetadata',()=>{p.currentTime=r.start});
  p.addEventListener('seeking',()=>{if(p.currentTime<r.start-.03)p.currentTime=r.start;else if(p.currentTime>r.end+.03)p.currentTime=Math.max(r.start,r.end-.05);});
  p.addEventListener('play',()=>{if(p.currentTime>=r.end-.08)p.currentTime=r.start;});
  p.addEventListener('timeupdate',()=>{if(p.currentTime>=r.end-.03)p.pause();});
  dialog.showModal();
}
$('original').addEventListener('close',()=>{
 const p=$('original').querySelector('video');
 if(p){p.pause();p.removeAttribute('src');p.load();}
 $('original').replaceChildren();
 if(dialogFocus?.isConnected)dialogFocus.focus();
 dialogFocus=null;
});

function ribbon(rows,interactive){
 return '<div class="provenance" aria-label="'+t('按成片播放顺序排列的原片段','Original pieces in playback order')+'">'+rows.map((r,i)=>{
   const content='<img src="'+poster(r.shot)+'" alt=""><span><b>'+roles[r.role]+'</b><small>'+t('原片 ','Source ')+num(r.source.num)+' · '+time(r.start)+'</small></span>';
   return interactive?'<button type="button" class="clip-key" data-line="'+i+'" aria-pressed="'+(i===st.row)+'">'+content+'</button>':'<div class="clip-key">'+content+'</div>';
 }).join('')+'</div>';
}
function sourceCard(r){
 return '<h3>'+t('对应来源：原片 ','Original source: Film ')+num(r.source.num)+'</h3><button type="button" class="source-body" data-original="yes"><span class="thumb"><img alt="" src="'+poster(r.shot)+'"><i class="thumb-play">'+svg('play')+'</i></span><span><span class="file">'+html(r.source.name[l])+'</span><strong class="filetime">'+time(r.start)+'–'+time(r.end)+'</strong><small>'+t('回看该段 ↗','Play source range ↗')+'</small></span></button>';
}
function renderPending(){
 const r=selected(), panel=$('inspect');
 panel.querySelector('video')?.pause();
 panel.innerHTML='<div class="panel-heading"><h2>'+t('原片对照','Source preview')+'</h2><small>'+t('尚未生成成片','Awaiting assembly')+'</small></div>'+
 '<div class="film pending-film"><video class="pending-video" controls playsinline preload="auto" poster="'+poster(r.shot)+'" src="'+r.source.file+'"></video></div>'+
 '<div class="source-evidence">'+sourceCard(r)+'</div>';
 const p=panel.querySelector('video');
 const locate=()=>{p.currentTime=r.start};
 p.addEventListener('loadedmetadata',locate);
 p.addEventListener('seeking',()=>{if(p.currentTime<r.start-.05||p.currentTime>r.end+.05)locate();});
 p.addEventListener('play',()=>{if(p.currentTime>=r.end-.07||p.currentTime<r.start-.03)locate();});
 p.addEventListener('timeupdate',()=>{if(p.currentTime>=r.end-.03)p.pause();});
}
function renderResults(){
 const v=ver(), href=outputs.get(v.id);
 if(!href)throw Error('No assembled movie');
 $('results').innerHTML='<section class="output-demo"><div class="output-film"><video controls playsinline preload="auto" src="'+href+'" poster="'+poster(v.rows[0].shot)+'" aria-label="'+t('混剪成片','Assembled cut')+'"></video></div>'+
 '<div class="output-info"><p class="kicker">'+html(v.title[l])+' · '+time(v.duration)+'</p><h1><i aria-hidden="true">✓</i> '+t('混剪已完成','Cut assembled')+'</h1><ul><li>'+t('基于 3 条现有成片','Built from three existing films')+'</li><li>'+t(v.rows.length+' 句文案，均有原片出处',v.rows.length+' lines with original sources')+'</li><li>'+t('已按脚本顺序拼成一条 MP4','Assembled as an MP4 in script order')+'</li></ul>'+ribbon(v.rows,false)+
 '<div class="download-line"><a class="button solid" href="'+href+'" download="remix-'+v.id+'.mp4">'+t('下载 MP4','Download MP4')+' <span>'+time(v.duration)+'</span></a><button type="button" class="button" data-manifest="'+st.v+'">'+t('下载来源清单','Download source map')+'</button><button type="button" class="flow-reset" data-back-script>'+t('回看脚本','Review script')+'</button></div></div></section>';
}
function updateExport(){
 const href=versions.length?outputs.get(ver().id):null;
 $('export').hidden=!href;
 if(href){$('export').href=href;$('export').download='remix-'+ver().id+'.mp4';}
}
function renderFlow(){
 const v=st.view;
 const assembled=v==='script'&&outputs.has(ver().id);
 const info={
  input:[t('01 / 现有成片','01 / Source films'),t('随行杯 · 3 条样片','Travel mug · 3 sample films'),t('拆解并提取文案 →','Break down and extract copy →')],
  sources:[t('02 / 拆出 9 个文案段','02 / Nine extracted lines'),t('按开头、商品讲解、行动引导拆分。点任意一句，可核对原片和起止时间。','Each source is organized into hook, product and CTA. Select any line to check its footage and exact time.'),t('用这些文案重组脚本 →','Recombine this copy →')],
  script:[t('03 / 用原片里的话重组','03 / Recombine what was actually said'),t('每个方案串起三条不同原片的句段。点一句看出处；确认方案后再按脚本混剪。','Each script draws one line from each of the three source films. Inspect sources, then assemble the selected script.'),(assembled?t('查看混剪结果 →','View assembled cut →'):t('按这个脚本混剪 →','Assemble this cut →'))],
  results:[t('04 / 混剪成片','04 / Finished cut'),t('这条 MP4 由浏览器从原片段刚刚拼接。可以播放、下载，也可以回去换一版脚本。','This MP4 was just assembled from its source segments. Play, download, or return to select another script.'),t('选另一份脚本','Choose a different script')]
 }[v];
 const error=st.error?'<p class="media-error" role="alert">'+html(st.error)+'</p>':'';
 $('flowdeck').innerHTML='<div class="flow-label"><span>'+info[0]+'</span>'+error+'</div><div class="flow-actions">'+
 '<button type="button" class="button solid" data-next '+(st.busy?'disabled':'')+'>'+html(st.busy?t('正在拼接片段…','Assembling the cut…'):info[2])+'</button>'+
 (st.limit?'<button type="button" class="flow-reset" data-reset>'+t('从头体验','Start over')+'</button>':'')+'</div>';
}
function mobileNavigation(){
 const i=stages.indexOf(st.view);
 const labels=[t('现有成片','Source films'),t('结构拆解','Breakdown'),t('脚本重组','Script assembly'),t('混剪生成','Finished cut')];
 $('mobile-step').innerHTML='<button type="button" class="mobile-back" aria-label="'+t('上一步','Previous step')+'" '+(i===0?'disabled':'')+'><span aria-hidden="true">‹</span></button><strong>'+labels[i]+'</strong><span>'+two(i+1)+' / 04</span>';
 $('mobile-step').querySelector('button').onclick=()=>{if(i>0&&!st.busy)navigate(stages[i-1]);};
 $('mobile-tabs').hidden=st.view!=='script';
 $('matrix').dataset.view=st.view;
 $('matrix').dataset.mobile=st.mobile;
 $('mobile-tabs').innerHTML=st.view==='script'?'<button type="button" data-mobile="script" aria-pressed="'+(st.mobile==='script')+'">'+t('脚本','Script')+'</button><button type="button" data-mobile="source" aria-pressed="'+(st.mobile==='source')+'">'+t('来源片段','Source segment')+'</button>':'';
}
function render(){
 if(video)video.pause();
 $('inspect').querySelectorAll('video').forEach(p=>p.pause());
 $('results').querySelectorAll('video').forEach(p=>p.pause());
 video=null;seek=null;clock=null;play=null;boundedStop=null;st.pending=null;
 $('matrix').hidden=st.view==='results';
 $('results').hidden=st.view!=='results';
 document.querySelectorAll('[data-view]').forEach(a=>{
   const target=a.dataset.view, locked=stages.indexOf(target)>st.limit||target==='results'&&!outputs.has(versions.length?ver().id:null);
   if(target===st.view)a.setAttribute('aria-current','step');else a.removeAttribute('aria-current');
   if(locked){a.setAttribute('aria-disabled','true');a.tabIndex=-1;}else{a.removeAttribute('aria-disabled');a.removeAttribute('tabindex');}
 });
 mobileNavigation();renderFlow();updateExport();
 if(st.view==='results'){renderResults();return;}
 now=startAt(st.row);
 if(st.view==='sources')boundedStop=endAt(st.row);
 renderRail();renderWork();renderInspect();
}
function navigate(target, moveFocus=true){
 st.error='';
 if(st.view==='script')st.scriptRow=st.row;
 if(st.view!==target){st.view=target;st.row=target==='script'&&outputs.has(ver()?.id)?Math.min(st.scriptRow,ver().rows.length-1):0;st.mobile='script';}
 if(location.hash!=='#'+target)history.pushState(null,'','#'+target);
 render();
 if(moveFocus){$('workspace').focus({preventScroll:true});window.scrollTo(0,0);}
}
function go(){
 const key=location.hash.slice(1);
 let next=stages.includes(key)&&stages.indexOf(key)<=st.limit?key:'input';
 if(next==='results'&&(!versions.length||!outputs.has(ver().id)))next='script';
 if(next!==key&&key)history.replaceState(null,'','#'+next);
 if(st.view!==next){st.view=next;st.row=0;}
 render();
}
function collect(){
 return clips.flatMap(source=>source.segments.map(seg=>({...seg,source})));
}
function combine(){
 // Curated compatibility for this batch. Assemble new scripts by taking one actual
 // extracted line per role, in order, from different originals.
 const follow={a:'b',b:'c',c:'a'};
 return [pieces[0].source.id,'c','b'].map((id,idx)=>{
   const base=recipes[idx], eligible=[id,follow[id],follow[follow[id]]];
   let offset=0;
   const rows=eligible.map((key,role)=>{
     const seg=pieces.find(x=>x.source.id===key&&x.role===role);
     if(!seg)throw Error('No matching source segment');
     const row={...seg,cutStart:offset,cutEnd:offset+seg.end-seg.start};offset=row.cutEnd;return row;
   });
   return {...base,rows,duration:offset};
 });
}
async function next(){
 if(st.busy)return;
 if(st.view==='input'){pieces=collect();st.limit=Math.max(st.limit,1);navigate('sources');return;}
 if(st.view==='sources'){versions=combine();st.v=0;st.limit=Math.max(st.limit,2);navigate('script');return;}
 if(st.view==='results'){navigate('script');return;}
 if(outputs.has(ver().id)){navigate('results');return;}
 st.busy=true;renderFlow();
 const v=ver();
 try{
   // Give the browser a chance to paint its real work state, not a timed imitation.
   await new Promise(requestAnimationFrame);
   if(!outputs.has(v.id)){
     const file=new Blob(window.remixAssembly.assemble(v.rows,window.remixInputMedia),{type:'video/mp4'});
     outputs.set(v.id,URL.createObjectURL(file));
   }
   st.limit=3;st.busy=false;navigate('results');
 }catch(e){st.busy=false;st.error=t('片段未能拼接。请重新打开验收页后重试。','Could not assemble the clips. Reopen the demo and try again.');renderFlow();}
}
function reset(){
 for(const url of outputs.values())URL.revokeObjectURL(url);
 outputs.clear();versions=[];pieces=[];st.limit=0;st.v=0;st.c=0;st.row=0;st.scriptRow=0;navigate('input');
}
document.querySelectorAll('[data-view]').forEach(a=>a.addEventListener('click',e=>{
 if(a.getAttribute('aria-disabled')==='true'||st.busy){e.preventDefault();return;}
 e.preventDefault();navigate(a.dataset.view);
}));
$('workspace').addEventListener('click',e=>{
 const b=e.target.closest('button');
 if(!b||st.busy)return;
 if(b.hasAttribute('data-next')){next();return;}
 if(b.hasAttribute('data-reset')){reset();return;}
 if(b.hasAttribute('data-back-script')){navigate('script');return;}
 if(b.dataset.mobile){st.mobile=b.dataset.mobile;mobileNavigation();$('mobile-tabs').querySelector('[data-mobile="'+st.mobile+'"]')?.focus({preventScroll:true});return;}
 if(b.dataset.film!==undefined){openOriginal(b);return;}
 if(b.dataset.pick!==undefined){
   const i=Number(b.dataset.pick);
   if(st.view==='script')st.v=i;else st.c=i;
   st.row=0;render();
   const place=b.closest('#content')?'content':'rail';
   $(place).querySelector('[data-pick="'+i+'"]')?.focus({preventScroll:true});
 } else if(b.dataset.line!==undefined)selectLine(Number(b.dataset.line));
 else if(b.dataset.original)openOriginal(b);
 else if(b.dataset.manifest!==undefined){
   const v=versions[Number(b.dataset.manifest)];
   const manifest=buildManifest(v,l);
   manifest.kind='browser-assembled-demo';manifest.movie='remix-'+v.id+'.mp4';
   const src=URL.createObjectURL(new Blob([JSON.stringify(manifest,null,2)],{type:'application/json'}));
   const a=document.createElement('a');a.href=src;a.download='remix-'+v.id+'-sources.json';a.click();
   window.setTimeout(()=>URL.revokeObjectURL(src),1000);
 }
});
window.addEventListener('hashchange',go);
window.addEventListener('popstate',go);
go();
