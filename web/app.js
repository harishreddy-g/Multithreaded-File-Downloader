import {libraryView, dateOf} from './library.mjs';
const $ = selector => document.querySelector(selector);
const modal = $('#modal'), content = $('#content'), form = $('#analyze');
const icon = name => '<svg class="ico" aria-hidden="true"><use href="/icons.svg#' + name + '"/></svg>';
const esc = value => String(value).replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
const format = n => {
  if (n < 0) return 'Size unknown';
  const i = Math.min(4,Math.floor(Math.log(Math.max(1,n))/Math.log(1024)));
  return (n/1024**i).toFixed(i ? 1 : 0) + ' ' + ['B','KB','MB','GB','TB'][i];
};
const options = (pairs,selected) => pairs.map(([value,label]) =>
  `<option value="${value}" ${String(selected)===String(value)?'selected':''}>${label}</option>`).join('');
const threads = [[0,'Auto · adaptive'],[1,'1 connection'],...[2,4,6,8,12,16].map(n=>[n,n+' connections'])];
const rates = [96,128,192,256,320].map(n=>[n,n+' kbps']);
const pref = (key,fallback) => localStorage.getItem('uf-'+key) || fallback;
const dateLabel = new Intl.DateTimeFormat(undefined, {day:'numeric',month:'short',year:'numeric'});
const categories = new Map([['all','All files']]);
let category = 'all';
let libraryRoot = '';
let tab = 'all', jobs = [], media = false, youtube = false, local = true, limit = 0, toastTimer;
const metrics = new Map();
if (location.hash) {
  sessionStorage.setItem('uf-key',location.hash.slice(1));
  history.replaceState(null,'',location.pathname);
}
const key = sessionStorage.getItem('uf-key') || 'local';
document.querySelectorAll('[data-icon]').forEach(el=>el.insertAdjacentHTML('afterbegin',icon(el.dataset.icon)));

async function api(method, params={}, file=null) {
  const values = new URLSearchParams(params);
  const response = await fetch('/api/'+method+(file?'?'+values:''), {
    method:'POST', headers:{'X-UniFetch':key},body:file || values
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || 'Request failed.');
  return data;
}
function message(el,text='') { el.textContent=text; el.hidden=!text; }
function toast(text) {
  clearTimeout(toastTimer); message($('#toast'),text);
  toastTimer=setTimeout(()=>message($('#toast')),3400);
}
function openDialog(title,html) {
  $('#title').textContent=title;
  content.innerHTML=html;
  message($('#dialogError'));
  if (!modal.open) modal.showModal();
  modal.scrollTop=0;
}
$('#close').onclick=()=>modal.close();
modal.addEventListener('close',()=>{content.replaceChildren();});
$('#help').onclick=()=>openDialog('Using UniFetch',`
  <h3>Paste a link</h3><p>Use a direct HTTP or HTTPS file link, or a public page with links to files. Choose only material you have permission to save. Sign-in pages, protected streams and scripts are unsupported.</p>
  <h3>YouTube videos and Shorts</h3><p>Paste a single authorized watch, Shorts or youtu.be link. Select the output and quality. Playlists, live broadcasts and videos requiring sign-in are unsupported. Resuming restarts the YouTube transfer.</p>
  <h3>Import media</h3><p>Choose an image, audio or video file, including your own YouTube Studio or Takeout exports. ${media?'Select a format and optional clip times in seconds.':'Install FFmpeg and FFprobe on the host for video and audio conversion.'}</p>
  <h3>Save your file</h3><p>Completed files stay on the host until removed. Select Save to copy a result to this device. Closing the tab leaves jobs running while the host stays on.</p>
  <h3>Find a download</h3><p>Choose a category and combine it with a status or search. Sort by date, size, name or category. Completed files use the final size and completion date. Open File details to find the folder on the host.</p>
  <h3>Resume safely</h3><p>UniFetch can reuse ranges if the source supplies a matching validator. Otherwise a resumed job starts over. Compare the SHA-256 with a trusted source for stronger verification.</p>
  <small>Host file limit · ${format(limit)} per input</small>`);
$('#settings').onclick=()=>{
  openDialog('Download defaults',`<form id="prefs">
    <label>Parallel connections<select class="field" name="threads">${options(threads,pref('threads',0))}</select></label>
    <small>Auto adjusts the number of connections between batches.</small>
    <label>Audio bitrate<select class="field" name="bitrate">${options(rates,pref('bitrate',192))}</select></label>
    <p>These defaults apply to new jobs in this browser.</p>
    <div class="fileInfo">${icon('info')}<div>${media?'Media conversion ready':'Media conversion unavailable'}<small>${youtube?'YouTube tools installed':'YouTube tools unavailable'} · ${format(limit)} input limit</small></div></div>
    <button class="primary">Save settings</button></form>
    ${local?'<button class="stopHost danger" id="stopHost">Stop local server</button>':''}`);
  if(local) $('#stopHost').onclick=()=>{
    openDialog('Stop UniFetch?',`<p>Transfers will stop. Reopen UniFetch with the launcher to resume pending jobs.</p>
      <button class="primary" id="stop">Stop local server</button>`);
    $('#stop').onclick=async()=>{
      try {await api('shutdown');}
      catch(e) {message($('#dialogError'),e.message);return;}
      modal.close();
      $('#health').className='';
      $('#health').textContent='Stopped';
      message($('#notice'),'Server stopped. Start UniFetch again to reconnect.');
    };
  };
  $('#prefs').onsubmit=e=>{
    e.preventDefault();
    for(const [k,v] of new FormData(e.target)) localStorage.setItem('uf-'+k,v);
    modal.close(); toast('Settings saved');
  };
};
$('#paste').onclick=async()=>{
  try { $('#link').value=(await navigator.clipboard.readText()).trim(); message($('#notice')); }
  catch { message($('#notice'),'Use your device’s Paste command in the link field.'); }
  $('#link').focus();
};
$('#link').oninput=()=>message($('#notice'));
form.onsubmit=e=>{ e.preventDefault(); analyze($('#link').value.trim()); };
function fileIcon(kind) {
  return `<span class="fileicon ${kind}">${icon(kind)}</span>`;
}
async function analyze(url) {
  if ($('#analyzeBtn').disabled) return;
  const button=$('#analyzeBtn'), normal=button.innerHTML;
  message($('#notice'));
  button.disabled=true; button.textContent='Analyzing…';
  try {
    const info=await api('analyze',{url});
    if(info.kind==='page') {
      openDialog('Choose a file',`<p>${info.links.length} resource(s) found on ${esc(info.host)}. Select a file to check its availability.</p>`+
        info.links.map((item,i)=>`<button class="resource" data-index="${i}">${fileIcon(item.kind)}
          <div class="flex"><div class="filename">${esc(item.name)}</div><div class="metadata">${esc(item.host)}</div></div>${icon('chevron')}</button>`).join(''));
      content.querySelectorAll('.resource').forEach(b=>b.onclick=()=>{
        modal.close(); analyze(info.links[Number(b.dataset.index)].url);
      });
    } else configure(info,url);
  } catch(e) {message($('#notice'),e.message);}
  finally {button.disabled=false; button.innerHTML=normal;}
}
function configure(info,url,file=null) {
  const yt=info.provider==='youtube';
  const video=info.kind==='video', audio=info.kind==='audio', image=info.kind==='image';
  const modes=yt?[]:[['original','Original file']];
  if(video) modes.push(['mp4','Video + audio · MP4'],['silent','Video only · MP4']);
  if(image) modes.push(['jpg','JPEG image'],['png','PNG image']);
  else modes.push(['mp3','Audio only · MP3'],['m4a','Audio only · M4A'],['wav','Audio only · WAV']);
  const canConvert=yt || image || (media && (audio || video));
  const desc=file?'Local media':info.ranges?'Parallel transfer':'Single stream';
  const duration=info.duration?Math.floor(info.duration/60)+':'+String(info.duration%60).padStart(2,'0'):'';
  const heights=yt?info.heights.filter(h=>h>0&&h<=4320).reverse():[360,480,720,1080,1440,2160];
  openDialog(yt?'YouTube download':file?'Import media':'Download options',`
    <div class="fileInfo">${fileIcon(info.kind)}<div class="flex"><div class="filename">${esc(info.name)}</div>
      <div class="metadata">${yt?['YouTube',duration,heights.length?'Up to '+heights[0]+'p':''].filter(Boolean).join(' · '):format(info.size)+' · '+desc}</div></div></div>
    <form id="create">
      <label>File name<input class="field" name="name" maxlength="150" required value="${esc(info.name)}"></label>
      ${canConvert?`<label>Output format<select class="field" name="mode" id="mode">${options(modes,yt?'mp4':file&&!image?(video?'mp4':'mp3'):'original')}</select></label>
        <div id="convert">
          <div class="cols">
          <label id="height">${yt?'Resolution':'Max. height'}<select name="height" class="field">${options([[0,yt?'Best available':'Original'],...heights.map(h=>[h,h+'p'])],0)}</select></label>
          <label id="bitrate">Audio bitrate<select name="bitrate" class="field">${options(rates,pref('bitrate',192))}</select></label>
          </div>
          <div class="cols" ${image?'hidden':''}>
          <label>Start (seconds)<input class="field" type="number" step="0.01" min="0" name="start" placeholder="0"></label>
          <label>End (seconds)<input class="field" type="number" step="0.01" min="0" name="end" placeholder="Full length"></label>
          </div><small>${image?'JPEG, PNG, BMP or GIF input up to 24 MP. Exports the first frame.':'Optional clip times. Conversion uses the tracks available in the source.'}</small>
        </div>`:(video||audio?'<small>FFmpeg is unavailable. Only the original can be saved.</small>':'')}
      ${!file && info.ranges?`<label>Parallel connections<select class="field" name="threads">${options(threads,pref('threads',0))}</select></label>`:''}
      ${yt?'<small>Choose a maximum resolution. File size depends on the available tracks. Resuming starts a fresh transfer.</small>':!file&&!info.resume?'<small>Resuming this link may restart the transfer.</small>':''}
      <details><summary>Verify source checksum</summary><label>Expected SHA-256<input class="field" name="sha256" spellcheck="false" pattern="[a-fA-F0-9]{64}" placeholder="64 hexadecimal characters"></label></details>
      <small>${yt?'Only download when permitted by YouTube and the rights holder.':'Only process files you have permission to use.'}</small>
      <button class="primary" id="submit">${icon(file?'upload':'download')}${file?'Start import':'Start download'}</button>
    </form>`);
  if (canConvert) {
    const mode=$('#mode');
    mode.onchange=()=>{
      if(yt) $('#create [name="name"]').value=$('#create [name="name"]').value.replace(/\.(mp4|mp3|m4a|wav)$/i,'')+'.'+(mode.value==='silent'?'mp4':mode.value);
      $('#convert').hidden=mode.value==='original';
      $('#height').hidden=!['mp4','silent','jpg','png'].includes(mode.value);
      $('#bitrate').hidden=image || ['silent','wav'].includes(mode.value);
      $('#convert').querySelectorAll('input,select').forEach(el=>el.disabled=!!el.closest('[hidden]'));
    };
    mode.onchange();
  }
  $('#create').onsubmit=async e=>{
    e.preventDefault();
    const params=Object.fromEntries(new FormData(e.target));
    if(url) params.url=url;
    const button=$('#submit'), normal=button.innerHTML;
    button.disabled=true; button.textContent=file?'Importing…':'Starting…';
    try {
      await api(file?'import':'start',params,file);
      if(button.isConnected) modal.close();
      $('#link').value=''; message($('#notice')); clearFilters();
      await refresh(); toast(file?'Media added':'Download added');
    } catch(e) {message(button.isConnected?$('#dialogError'):$('#notice'),e.message);}
    finally {button.disabled=false;button.innerHTML=normal;}
  };
}
$('#import').onclick=()=>$('#pick').click();
$('#pick').onchange=e=>{
  const file=e.target.files[0]; if(!file) return; e.target.value='';
  const kind=file.type.startsWith('image')?'image':file.type.startsWith('audio') || /\.(mp3|wav|flac|m4a|aac|ogg|opus)$/i.test(file.name)?'audio':'video';
  configure({kind,name:file.name,size:file.size},'',file);
};
// Generate a small, original WAV locally for an offline conversion demo.
$('#sample').onclick=()=>{
  const rate=44100, length=rate*4, bytes=new ArrayBuffer(44+2*length), v=new DataView(bytes);
  function str(p,s){for(let i=0;i<s.length;i++)v.setUint8(p+i,s.charCodeAt(i));}
  str(0,'RIFF'); v.setUint32(4,bytes.byteLength-8,true); str(8,'WAVEfmt '); v.setUint32(16,16,true);
  v.setUint16(20,1,true);v.setUint16(22,1,true);v.setUint32(24,rate,true);v.setUint32(28,2*rate,true);
  v.setUint16(32,2,true);v.setUint16(34,16,true);str(36,'data');v.setUint32(40,2*length,true);
  for(let i=0;i<length;i++) {
    const t=i/rate, x=t%.5, f=[392,494,587,784,659,587,494,392][Math.floor(t*2)];
    v.setInt16(44+2*i,10000*Math.sin(2*Math.PI*f*x)*Math.min(x*80,1)*Math.exp(-10*x),true);
  }
  const demo=new File([bytes],'Bluebell.wav',{type:'audio/wav'});
  configure({kind:'audio',name:demo.name,size:demo.size},'',demo);
};
const active = job=>['queued','active','stopping'].includes(job.state);
function setTab(id){
  tab=id;
  document.querySelectorAll('[data-tab]').forEach(btn=>btn.setAttribute('aria-pressed',String(btn.dataset.tab===tab)));
  render();
}
$('#tabs').onclick=e=>{if(e.target.dataset.tab)setTab(e.target.dataset.tab);};
$('#search').oninput=()=>render();
const sort = $('#sort');
sort.value = pref('sort','newest');
if (!sort.value) sort.value='newest';
sort.onchange=()=>{
  localStorage.setItem('uf-sort',sort.value);
  render();
};
function clearFilters(){
  category='all';
  $('#search').value='';
  setTab('all');
}
$('#clearFilters').onclick=clearFilters;
$('#categories').onclick=e=>{
  const button=e.target.closest('[data-category]');
  if(!button)return;
  category=button.dataset.category;
  render();
};
function showCategories(counts) {
  const group=$('#categories');
  if(group.childElementCount!==categories.size){
    group.innerHTML=Array.from(categories,([key,label])=>
      `<button data-category="${key}" class="${key}" aria-pressed="false">${icon(key)}
        <span>${esc(label)}</span><small></small></button>`).join('');
  }
  for(const button of group.children){
    const key=button.dataset.category;
    const count=counts[key] || 0;
    button.setAttribute('aria-pressed',String(key===category));
    button.querySelector('small').textContent=count;
    button.setAttribute('aria-label',categories.get(key)+', '+count+(count===1?' file':' files'));
  }
}
function describe(job) {
  if (job.state==='complete') return 'Completed';
  if (job.state==='active') return job.stage;
  return job.state[0].toUpperCase()+job.state.slice(1);
}
function action(name,symbol,label) {
  return `<button type="button" data-action="${name}" class="icon" title="${label}" aria-label="${label}">${icon(symbol)}</button>`;
}
function row(job){
  const finished=job.state==='complete';
  const running=job.state==='active';
  const kind=job.category;
  const measuring=job.size>0 && job.workers>0;
  const percent=job.size>0?Math.min(100,Math.floor(100*job.done/job.size)):0;
  const speed=metrics.get(job.id)?.speed;
  const lines=[finished?format(job.outputSize):running?format(job.done)+' / '+format(job.size):format(job.size),
    esc(categories.get(kind)),esc(job.host),dateLabel.format(dateOf(job))];
  if(running&&job.workers&&job.provider!=='youtube')lines.push(job.workers+' worker'+(job.workers>1?'s':''));
  if(running&&speed>0&&job.workers){
    lines.push(format(speed)+'/s');
    if(job.size>job.done)lines.push(Math.ceil((job.size-job.done)/speed)+'s left');
  }
  let controls=action('info','info','File details');
  if(finished)controls=`<a class="primary" download href="/file/${job.id}">${icon('download')}Save</a>`+controls;
  if(running||job.state==='queued')controls=action('pause','pause','Pause')+action('cancel','stop','Cancel')+controls;
  if(job.state==='paused')controls=action('resume','play','Resume')+controls;
  if(job.state==='failed')controls=action('resume','retry','Retry')+controls;
  if(!active(job))controls+=action('remove','trash','Remove from library');
  return `<article class="row" data-job="${job.id}">${fileIcon(kind)}
    <div class="flex"><div class="filename" title="${esc(job.name)}">${esc(job.name)}</div>
    ${running?`<progress aria-label="Download progress" max="100" ${measuring?'value="'+percent+'"':''}></progress>`:''}
    <div class="metadata"><span class="status ${job.state}">${esc(describe(job))}${running&&measuring?' '+percent+'%':''}</span> · ${lines.join(' · ')}</div>
    ${job.error?'<div class="metadata failed">'+esc(job.error)+'</div>':''}</div><div class="actions">${controls}</div></article>`;
}
function render(){
  const query=$('#search').value.trim();
  const {counts,results}=libraryView(jobs,{tab,category,query,order:sort.value});
  showCategories(counts);
  const count=results.length===jobs.length?String(jobs.length):results.length+' of '+jobs.length;
  if($('#count').textContent!==count) $('#count').textContent=count;
  const markup=results.map(row).join('');
  const list=$('#list');
  if(list.lastRender!==markup){
    const focus=document.activeElement, id=focus.closest('[data-job]')?.dataset.job;
    list.innerHTML=markup;list.lastRender=markup;
    if(id&&focus.dataset.action) list.querySelector(`[data-job="${id}"] [data-action="${focus.dataset.action}"]`)?.focus({preventScroll:true});
  }
  $('#empty').hidden=results.length>0;
  const initial=!query&&tab==='all'&&category==='all';
  $('#clearFilters').hidden=initial;
  $('#empty h3').textContent=initial?'No downloads yet':'No matching downloads';
  $('#empty p').textContent=initial?'Paste a link above or import a media file to get started.':'Try another search or filter.';
}
async function perform(job,action) {
  try {
    await api('action',{id:job.id,action});
    if(modal.open)modal.close();
    await refresh();
  } catch(e) {if(modal.open)message($('#dialogError'),e.message);else toast(e.message);}
}
$('#list').onclick=e=>{
  const b=e.target.closest('[data-action]'); if(!b)return;
  const job=jobs.find(j=>j.id===b.closest('[data-job]').dataset.job);
  if(!job)return;
  const a=b.dataset.action;
  if(a==='info'){
    openDialog('File details',`<dl><dt>File</dt><dd>${esc(job.name)}</dd><dt>Source</dt><dd>${esc(job.host)} · ${format(job.size)}</dd>
      <dt>Category</dt><dd>${esc(categories.get(job.category))}</dd>
      ${job.location?`<dt>Location on host</dt><dd>${esc(libraryRoot + job.location)}</dd>`:''}
      <dt>Status</dt><dd>${esc(describe(job))} ${esc(job.error)}</dd><dt>Added</dt><dd>${new Date(job.created).toLocaleString()}</dd>
      ${job.completed?`<dt>Completed</dt><dd>${new Date(job.completed).toLocaleString()}</dd>`:''}
      <dt>Output</dt><dd>${esc(job.mode==='silent'?'Video only':job.mode)}${job.hash?' · '+format(job.outputSize):''}</dd>
      ${job.hash?`<dt>Output SHA-256</dt><dd><code>${esc(job.hash)}</code></dd>${job.expected?'<dd class="good">Source checksum matched</dd>':''}`:''}</dl>`);
  } else if(a==='remove'||a==='cancel'){
    openDialog(a==='remove'?'Remove this job?':'Cancel transfer?',`<p>${esc(job.name)}</p><p>This will delete its stored copy and partial data from UniFetch. Files already saved to your device are unaffected.</p><button id="confirm" class="primary">${a==='remove'?'Remove from library':'Cancel transfer'}</button>`);
    $('#confirm').onclick=()=>perform(job,a);
  } else perform(job,a);
};
let sequence=0;
async function refresh(){
  const call=++sequence;
  try {
    const data=await api('status');
    if(call!==sequence)return;
    jobs=data.jobs;media=data.media;youtube=data.youtube;local=data.local;limit=data.limit;
    libraryRoot=data.libraryRoot ? data.libraryRoot+'/' : '';
    for(const {id,label} of data.categories) categories.set(id,label);
    if(!$('#health').classList.contains('up')) message($('#notice'));
    $('#health').className='up';$('#health').textContent=local?'Local server':'Connected';
    $('#foot').textContent=local?'Your library stays on this computer.':'Your library stays on the connected host.';
    const time=performance.now();
    for(const j of jobs){
      if(j.state!=='active'){metrics.delete(j.id);continue;}
      const old=metrics.get(j.id);
      const speed=old&&time>old.time?Math.max(0,1000*(j.done-old.bytes)/(time-old.time)):0;
      metrics.set(j.id,{bytes:j.done,time,speed});
    }
    render();
  } catch(e) {
    if(call!==sequence)return;
    if($('#health').textContent==='Stopped')return;
    $('#health').className='';$('#health').textContent='Disconnected';
    message($('#notice'),e.message==='Failed to fetch'?'Cannot reach UniFetch. Check that the host is running.':e.message);
  }
}
(async function poll(){
  await refresh();
  setTimeout(poll,jobs.some(active)?850:3200);
})();
