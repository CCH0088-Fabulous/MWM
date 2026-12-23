'use strict';
const $ = id => document.getElementById(id);
const icons = {
  left:'M15 5l-7 7 7 7', right:'M9 5l7 7-7 7', plus:'M5 12h14M12 5v14', minus:'M5 12h14',
  crop:'M7 3v14h14M3 7h14v14', fit:'M4 9V4h5M15 4h5v5M4 15v5h5M15 20h5v-5',
  close:'M5 5l14 14M19 5L5 19', out:'M12 3v12m-5-5 5 5 5-5M4 15v5h16v-5',
  trash:'M3 6h18M9 5V3h6v2M6 6l1 15h10l1-15M10 10v7m4-7v7',
  hand:'M7 13V5a1.6 1.6 0 013.2 0v5-7a1.6 1.6 0 013.2 0v7-5a1.6 1.6 0 013.2 0v6-3a1.6 1.6 0 013.2 0v7a7 7 0 01-13 4L3 13a1.7 1.7 0 012-2z',
  undo:'M9 6L3 12l6 6M3 12h12q6 0 6 6',redo:'M15 6l6 6-6 6M21 12H9q-6 0-6 6',
  folder:'M3 5h7l2 2h9v12H3z',image:'M3 4h18v16H3zM3 18l7-7 5 5 3-3 3 3M15 8h1v1h-1z',
  restore:'M3 11a9 9 0 119 10M3 4v7h7M12 7v6l4 2',sheet:'M4 3h16v18H4zM4 9h16M4 15h16M10 9v12',
  file:'M5 3h10l4 4v14H5zM14 3v5h5M9 12h6M9 16h6'
};
for (const el of document.querySelectorAll('[data-ico]')) {
  el.insertAdjacentHTML('afterbegin', '<svg aria-hidden="true" class="ico" viewBox="0 0 24 24"><path d="'+icons[el.dataset.ico]+'"/></svg>');
}
const viewport=$('viewport'), plane=$('plane'), strip=$('strip'), reason=$('reason');
const clamp=(v,lo,hi)=>Math.max(lo,Math.min(v,hi));
const files=[];
let current=-1, selected=-1, photo=null, drag=null, mode='draw', space=false, notice;
let scale=1, offX=0, offY=0, fitScale=1, sessionId=0, unsaved=false;
const item=()=>files[current];
const active=()=>item()?.regions[selected];
const full=f=>[0,0,f.width,f.height];
const state=f=>({regions:f.regions,skipped:f.skipped,skipReason:f.skipReason});
const complete=f=>f.skipped || (f.regions.length>0 && f.regions.every(r=>r.reason.trim()));
const draftKey=f=>'mwm-v1:'+f.hash+':'+f.path;
const two=n=>String(n).padStart(2,'0');
function tell(message) {
  clearTimeout(notice); $('toast').textContent=message; $('toast').hidden=false;
  notice=setTimeout(()=>$('toast').hidden=true,4800);
}
function store(f) {
  try {
    localStorage.setItem(draftKey(f),JSON.stringify(state(f)));
    f.failed=false;
  } catch {f.failed=true}
  unsaved=true;
  const error=files.some(x=>x.failed);
  $('save').textContent=error?'草稿保存失败，请及时导出':'标注草稿已存于本机';
  $('save').classList.toggle('error',error);
}
function saveArtist() {
  try { localStorage.setItem('mwm-author',$('artist').value) } catch {}
}
try { $('artist').value=localStorage.getItem('mwm-author')||'' } catch {}
$('artist').oninput=saveArtist;
window.addEventListener('beforeunload',event=>{
  if(unsaved && files.some(f=>f.failed)){event.preventDefault();event.returnValue=true}
});
function busy(label,n,total){
  $('busyText').textContent=label;
  if(total){$('busyProgress').max=total;$('busyProgress').value=n}
  else $('busyProgress').removeAttribute('value');
  if(!$('busy').open)$('busy').showModal();
}
$('busy').oncancel=e=>e.preventDefault();
function validState(data,f){
  if(!Array.isArray(data.regions) || typeof data.skipped!=='boolean' || (data.skipped && data.regions.length))throw Error('状态异常');
  const regions=data.regions.map(r=>{
    const b=r.box;
    if(!Array.isArray(b)||b.length!==4||!b.every(Number.isSafeInteger)||b[0]<0||b[1]<0||b[2]<1||b[3]<1||
       b[0]+b[2]>f.width||b[1]+b[3]>f.height||typeof r.reason!=='string'||r.reason.length>2000)throw Error('选区数据无效');
    return {box:b,reason:r.reason};
  });
  if(typeof data.skipReason!=='string'||data.skipReason.length>2000)throw Error('原因无效');
  return {regions,skipped:data.skipped,skipReason:data.skipReason};
}
function canvasOf(img,box,edge){
  const [x,y,w,h]=box, k=edge?Math.min(1,edge/Math.max(w,h)):1;
  const c=document.createElement('canvas');
  c.width=Math.max(1,Math.round(w*k));c.height=Math.max(1,Math.round(h*k));
  const ctx=c.getContext('2d');
  ctx.imageSmoothingQuality='high';
  ctx.drawImage(img,x,y,w,h,0,0,c.width,c.height);
  return c;
}
async function loadImage(file){
  const url=URL.createObjectURL(file), img=new Image();
  img.src=url;
  try { await img.decode();return img } catch(e){URL.revokeObjectURL(url);throw e}
}
function release(img){if(img)URL.revokeObjectURL(img.src)}
async function fromEntry(entry){
  if(entry.isFile){
    const file=await new Promise((ok,fail)=>entry.file(ok,fail));
    return [{file,path:entry.fullPath.replace(/^\//,'')}];
  }
  const reader=entry.createReader(),list=[];
  while(true){
    const page=await new Promise((ok,fail)=>reader.readEntries(ok,fail));
    if(!page.length)break;
    for(const child of page)list.push(...await fromEntry(child));
  }
  return list;
}
function addThumb(f){
  const button=document.createElement('button'),img=new Image(),name=document.createElement('em'),tag=document.createElement('span');
  button.className='thumb';button.title=f.path;img.src=f.thumb;img.alt='';name.textContent=f.name;
  button.append(img,name,tag);f.button=button;f.tag=tag;
  button.onclick=()=>go(files.indexOf(f));strip.insertBefore(button,strip.lastElementChild);updateTag(f);
}
async function addFiles(entries){
  const list=entries.filter(({file})=>file && (file.type.startsWith('image/')||/\.(jpe?g|png|gif|bmp|webp|avif|heic|heif|tiff?)$/i.test(file.name)) && !file.name.startsWith('._'));
  list.sort((a,b)=>a.path.localeCompare(b.path,'zh-CN',{numeric:true}));
  const start=files.length,keys=new Set(files.map(draftKey)),bad=[];
  let repeats=0,restored=0;
  try {
    for(const [i,{file,path}] of list.entries()){
      busy('正在读取图片　'+(i+1)+' / '+list.length,i,list.length);
      let img;
      try {
        img=await loadImage(file);
        const hash=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',await file.arrayBuffer())),v=>v.toString(16).padStart(2,'0')).join('');
        const f={file,path,name:file.name,hash,width:img.naturalWidth,height:img.naturalHeight,regions:[],skipped:false,skipReason:'',undo:[],redo:[],sel:-1};
        if(keys.has(draftKey(f))){repeats++;continue}
        f.thumb=canvasOf(img,full(f),220).toDataURL('image/jpeg',.8);
        try{
          const saved=localStorage.getItem(draftKey(f));
          if(saved){Object.assign(f,validState(JSON.parse(saved),f));restored++}
        }catch{}
        keys.add(draftKey(f));files.push(f);addThumb(f);
      }catch{bad.push(file.name)}finally{release(img)}
    }
    if(files.length>start)await go(start);
    tell(!list.length?'没有找到图片文件':[
      '新增 '+(files.length-start)+' 张',restored&&'恢复 '+restored+' 份草稿',
      repeats&&'跳过 '+repeats+' 张重复图片',bad.length&&('无法读取 '+bad.length+' 张（'+bad.slice(0,2).join('、')+'），请转为 JPG 或 PNG')
    ].filter(Boolean).join(' · '));
  }finally{$('busy').close()}
}
for(const id of ['pictures','folder']){
  $(id).onchange=e=>{
    const list=Array.from(e.target.files,file=>({file,path:file.webkitRelativePath||file.name}));
    e.target.value='';addFiles(list);
  };
}
let dragDepth=0;
const fileDrag=e=>e.dataTransfer.types.includes('Files');
document.addEventListener('dragenter',e=>{
  if(!fileDrag(e))return;
  e.preventDefault();if(!document.querySelector('dialog[open]')&&++dragDepth>0)$('drop').hidden=false;
});
document.addEventListener('dragover',e=>{if(fileDrag(e)){e.preventDefault();e.dataTransfer.dropEffect='copy'}});
document.addEventListener('dragleave',e=>{if(fileDrag(e)&&--dragDepth<=0){dragDepth=0;$('drop').hidden=true}});
document.addEventListener('drop',async e=>{
  e.preventDefault();dragDepth=0;$('drop').hidden=true;
  if(document.querySelector('dialog[open]')||drag)return;
  const entries=Array.from(e.dataTransfer.items||[],i=>i.webkitGetAsEntry?.()).filter(Boolean);
  const fallback=Array.from(e.dataTransfer.files,file=>({file,path:file.name}));
  try{
    busy('正在扫描素材…');
    const list=entries.length?(await Promise.all(entries.map(fromEntry))).flat():fallback;
    await addFiles(list);
  }catch{$('busy').close();tell('无法读取该目录，请用“选择文件夹”导入。')}
});
function updateTag(f){
  f.tag.hidden=!f.skipped&&!f.regions.length;
  f.tag.textContent=f.skipped?'跳过':f.regions.length;
  f.tag.classList.toggle('pending',!complete(f));
}
function progress(){
  const done=files.filter(complete).length;
  $('stats').textContent='已完成 '+done+' / '+files.length;
  const p=document.querySelector('.progress progress');p.max=files.length||1;p.value=done;
  $('imageCount').textContent=files.length+' 张';
  if(item())updateTag(item());
}
function buttons(){
  const f=item();
  $('prev').disabled=current<=0;$('next').disabled=current>=files.length-1;
  $('jump').disabled=!f;$('jump').value=f?current+1:0;$('total').textContent='/ '+files.length;
  $('exportBtn').disabled=$('restore').disabled=$('clear').disabled=!f;
  document.querySelectorAll('.tools button').forEach(b=>b.disabled=!photo);
  $('undo').disabled=!f?.undo.length;$('redo').disabled=!f?.redo.length;
  $('skip').disabled=!photo||!!f.regions.length;
  $('skip').textContent=f?.skipped?'取消跳过':'本图无需采集';
  $('skip').title=f?.regions.length?'清除所有选区后可以跳过':'';
  $('remove').disabled=!active();$('newRegion').disabled=!photo||f.skipped;
}
function selectMode(name){
  mode=name;
  for(const id of ['pan','draw'])$(id).setAttribute('aria-pressed',id===name);
  viewport.classList.toggle('panning',name==='pan'||space);
}
async function go(i){
  if(drag||i<0||i>=files.length)return;
  const id=++sessionId;
  if(item()){item().sel=selected;item().button.classList.remove('current')}
  current=i;selected=-1;const f=item();
  f.button.classList.add('current');f.button.scrollIntoView({block:'nearest',inline:'nearest'});
  $('filename').textContent=f.name;$('filename').title=f.path;$('resolution').textContent=f.width+' × '+f.height;
  $('welcome').hidden=true;plane.hidden=true;release(photo);photo=null;
  refresh();selectMode('draw');
  let img;
  try{img=await loadImage(f.file)}catch{tell('原文件可能已移动或修改，请重新导入。');return}
  if(id!==sessionId){release(img);return}
  photo=img;img.id='photo';img.alt=f.name;img.draggable=false;$('photo').replaceWith(img);
  selected=f.regions[f.sel]?f.sel:(f.regions.length?0:-1);
  plane.hidden=false;fit();refresh();
}
$('prev').onclick=()=>go(current-1);$('next').onclick=()=>go(current+1);
$('jump').onchange=()=>{const n=Number($('jump').value);if(Number.isInteger(n)&&n>=1&&n<=files.length)go(n-1);else $('jump').value=current+1};
$('jump').onkeydown=e=>{if(e.key==='Enter')e.target.blur()};
$('back').onclick=()=>strip.scrollBy({left:-365,behavior:'smooth'});
$('forward').onclick=()=>strip.scrollBy({left:365,behavior:'smooth'});
strip.onwheel=e=>{if(e.deltaY && strip.scrollWidth>strip.clientWidth){e.preventDefault();strip.scrollLeft+=e.deltaY}};
function snapshot(){return JSON.stringify({...state(item()),selected})}
function commit(prev){
  const f=item();if(prev===snapshot())return;
  f.undo.push(prev);if(f.undo.length>50)f.undo.shift();f.redo.length=0;store(f);refresh();
}
function roll(src,dest){
  if(!item()?.[src].length||drag)return;
  const f=item();f[dest].push(snapshot());const data=JSON.parse(f[src].pop());
  selected=data.selected;delete data.selected;Object.assign(f,data);store(f);refresh();
}
$('undo').onclick=()=>roll('undo','redo');$('redo').onclick=()=>roll('redo','undo');
function choose(i){
  selected=i;refresh();
  if(i>=0){reason.focus({preventScroll:true});reason.setSelectionRange(reason.value.length,reason.value.length)}
}
$('remove').onclick=()=>{
  if(!active())return;
  const old=snapshot();item().regions.splice(selected,1);selected=Math.min(selected,item().regions.length-1);commit(old);
};
$('skip').onclick=()=>{
  const old=snapshot();item().skipped=!item().skipped;commit(old);
  if(item().skipped)reason.focus({preventScroll:true});
};
$('newRegion').onclick=()=>{selectMode('draw');choose(-1)};
function updateLabel(f,i){
  const r=f.regions[i],label=$('regions').children[i].querySelector('small');
  label.textContent=r.reason.trim()||'待填写理由';label.className=r.reason.trim()?'':'missing';
}
reason.oninput=()=>{
  const f=item();if(!f||drag)return;
  if(f.skipped)f.skipReason=reason.value;
  else if(active()){active().reason=reason.value;updateLabel(f,selected)}
  else return;
  f.redo.length=0;store(f);progress();$('redo').disabled=true;$('reasonCount').textContent=reason.value.length+' / 2000';
};
function refresh(){
  const f=item();buttons();progress();
  $('count').textContent=f?.regions.length||0;
  $('regions').replaceChildren();$('emptyRegions').hidden=!!f?.regions.length;
  $('emptyRegions').querySelector('p').innerText=f?.skipped?'已记录本图无需采集':'在图上拖出矩形\n为每个选区记录选择理由';
  if(photo)f.regions.forEach((r,i)=>{
    const b=document.createElement('button'),img=new Image(),line=document.createElement('span');
    b.className='region'+(i===selected?' active':'');
    img.src=canvasOf(photo,r.box,110).toDataURL('image/png');img.alt='';
    line.innerHTML='<strong>选区 '+two(i+1)+'</strong><small></small>';
    b.append(img,line);b.onclick=()=>choose(i);$('regions').append(b);updateLabel(f,i);
    b.title=r.box.join(', ');
  });
  const cur=$('regions').children[selected];
  if(cur)$('regions').scrollTop=Math.max(0,cur.offsetTop-$('regions').clientHeight/2+26);
  $('reasonLabel').textContent=f?.skipped?'跳过原因（选填）':(active()?'选区 '+two(selected+1)+' · 选择理由':'选择理由');
  reason.disabled=!photo||(!f.skipped&&!active());
  reason.value=f?.skipped?f.skipReason:active()?.reason||'';
  reason.placeholder=f?.skipped?'这张图为什么不适合本次创作？':'为什么选择这部分？可以描述线条、质感、色彩或图案的节奏…';
  $('reasonCount').textContent=reason.value.length+' / 2000';
  $('tip').textContent=!f?'拖放导入素材，原图保留在你的设备上':f.skipped?'本图已跳过，取消跳过后可继续框选':'拖动框选 · 拖角调整 · Shift 在框内新建 · 滚轮缩放 · 空格平移';
  renderBoxes();
}
function fit(){
  if(!photo)return;
  const f=item();
  fitScale=Math.min((viewport.clientWidth-36)/f.width,(viewport.clientHeight-36)/f.height,1);
  scale=Math.max(.0001,fitScale);
  offX=(viewport.clientWidth-f.width*scale)/2;offY=(viewport.clientHeight-f.height*scale)/2;
  position();
}
function position(){
  const w=item().width*scale,h=item().height*scale;
  offX=clamp(offX,Math.min(0,viewport.clientWidth-w),Math.max(0,viewport.clientWidth-w));
  offY=clamp(offY,Math.min(0,viewport.clientHeight-h),Math.max(0,viewport.clientHeight-h));
  Object.assign(plane.style,{left:offX+'px',top:offY+'px',width:w+'px',height:h+'px'});
  $('zoom').textContent=Math.round(scale*100)+'%';
}
function zoom(k,x=viewport.clientWidth/2,y=viewport.clientHeight/2){
  if(!photo||drag)return;
  const next=clamp(scale*k,fitScale,Math.max(6,fitScale*8));
  if(next===fitScale){fit();return}
  offX=x-(x-offX)*next/scale;offY=y-(y-offY)*next/scale;scale=next;position();
}
new ResizeObserver(()=>{if(!drag)fit()}).observe(viewport);
viewport.addEventListener('wheel',e=>{
  if(!photo)return;
  e.preventDefault();
  const rect=viewport.getBoundingClientRect();zoom(e.deltaY>0 ? 0.83 : 1.2,e.clientX-rect.left,e.clientY-rect.top);
},{passive:false});
$('minus').onclick=()=>zoom(.8);$('plus').onclick=()=>zoom(1.25);$('fit').onclick=$('zoom').onclick=fit;
$('draw').onclick=()=>selectMode('draw');$('pan').onclick=()=>selectMode('pan');
function renderBoxes(){
  $('boxes').replaceChildren();$('size').textContent='';
  if(!photo)return;
  const f=item();
  f.regions.forEach((r,i)=>{
    const [x,y,w,h]=r.box,b=document.createElement('div');
    b.dataset.i=i;b.className='box'+(i===selected?' active':'');
    Object.assign(b.style,{left:100*x/f.width+'%',top:100*y/f.height+'%',width:100*w/f.width+'%',height:100*h/f.height+'%'});
    b.innerHTML='<b>'+two(i+1)+'</b>';
    if(i===selected){
      $('size').textContent=w+' × '+h+' px';
      for(const side of ['nw','n','ne','e','se','s','sw','w']){
        const g=document.createElement('span');g.className='grip';g.dataset.side=side;
        Object.assign(g.style,{left:side.includes('w')?'0%':side.includes('e')?'100%':'50%',top:side.includes('n')?'0%':side.includes('s')?'100%':'50%',cursor:side+'-resize'});
        b.append(g);
      }
    }
    $('boxes').append(b);
  });
}
function point(e){
  const r=plane.getBoundingClientRect(), f=item();
  return [clamp(Math.round((e.clientX-r.left)*f.width/r.width),0,f.width),clamp(Math.round((e.clientY-r.top)*f.height/r.height),0,f.height)];
}
viewport.onpointerdown=e=>{
  if(!photo||drag||e.button>1)return;
  const pan=mode==='pan'||space||e.button===1;
  if(!pan&&(!plane.contains(e.target)||item().skipped))return;
  e.preventDefault();document.activeElement.blur();
  const box=e.target.closest('.box');
  const make=!box||e.shiftKey||selected<0;
  drag={id:e.pointerId,kind:pan?'pan':make?'new':e.target.dataset.side||'move',
    origin:point(e),x:e.clientX,y:e.clientY,offX,offY,prev:snapshot(),changed:false};
  if(box)drag.hit=Number(box.dataset.i);
  if(pan)viewport.classList.add('dragging');
  else if(!make){
    selected=Number(box.dataset.i);drag.box=[...active().box];renderBoxes();
  }
  viewport.setPointerCapture(e.pointerId);
};
viewport.onpointermove=e=>{
  if(!drag||e.pointerId!==drag.id)return;
  const d=drag,dx=e.clientX-d.x,dy=e.clientY-d.y;
  if(d.kind==='pan'){offX=d.offX+dx;offY=d.offY+dy;position();return}
  if(!d.changed&&Math.hypot(dx,dy)<3)return;
  const f=item(),[u,v]=point(e),[sx,sy]=d.origin;
  if(d.kind==='new'&&!d.changed){
    selected=f.regions.push({box:[sx,sy,0,0],reason:''})-1;
  }
  d.changed=true;
  if(d.kind==='new')active().box=[Math.min(sx,u),Math.min(sy,v),Math.abs(u-sx),Math.abs(v-sy)];
  else {
    let [x,y,w,h]=d.box,right=x+w,bottom=y+h;
    if(d.kind==='move')active().box=[clamp(x+u-sx,0,f.width-w),clamp(y+v-sy,0,f.height-h),w,h];
    else{
      if(d.kind.includes('w'))x=clamp(x+u-sx,0,right-1);
      if(d.kind.includes('e'))right=clamp(right+u-sx,x+1,f.width);
      if(d.kind.includes('n'))y=clamp(y+v-sy,0,bottom-1);
      if(d.kind.includes('s'))bottom=clamp(bottom+v-sy,y+1,f.height);
      active().box=[x,y,right-x,bottom-y];
    }
  }
  renderBoxes();$('floating').hidden=false;$('floating').textContent=$('size').textContent;
};
function finish(cancel){
  if(!drag)return;
  const d=drag;drag=null;
  viewport.classList.remove('dragging');$('floating').hidden=true;
  if(viewport.hasPointerCapture(d.id))viewport.releasePointerCapture(d.id);
  if(d.kind==='pan')return;
  if(cancel||(d.changed&&(!active().box[2]||!active().box[3]))){
    const old=JSON.parse(d.prev);selected=old.selected;delete old.selected;Object.assign(item(),old);refresh();return;
  }
  if(d.changed)commit(d.prev);
  if(d.kind==='new')choose(d.changed?selected:(d.hit??-1));
  else refresh();
}
viewport.onpointerup=e=>{if(drag?.id===e.pointerId)finish(false)};
viewport.onpointercancel=viewport.onlostpointercapture=e=>{if(drag?.id===e.pointerId)finish(true)};
document.addEventListener('keydown',e=>{
  if(document.querySelector('dialog[open]')||e.isComposing)return;
  if(e.key==='Escape'){if(drag)finish(true);else document.activeElement.blur();return}
  if(/INPUT|TEXTAREA/.test(e.target.tagName)||drag||!photo)return;
  const k=e.key.toLowerCase();
  if(k==='arrowleft')$('prev').click();
  else if(k==='arrowright')$('next').click();
  else if(k==='delete')$('remove').click();
  else if(k===' '){space=true;selectMode(mode)}
  else if((e.ctrlKey||e.metaKey)&&k==='z')$(e.shiftKey?'redo':'undo').click();
  else if((e.ctrlKey||e.metaKey)&&k==='y')$('redo').click();
  else if(k==='0')fit();
  else if(k==='r'&&!e.ctrlKey&&!e.metaKey)selectMode('draw');
  else return;
  e.preventDefault();
});
document.addEventListener('keyup',e=>{if(e.code==='Space'){space=false;selectMode(mode)}});
window.addEventListener('blur',()=>{space=false;selectMode(mode);finish(true)});
$('importBtn').onclick=()=>$('imports').showModal();
document.querySelectorAll('[data-close]').forEach(b=>b.onclick=()=>b.closest('dialog').close());
document.querySelectorAll('[data-open]').forEach(b=>b.onclick=()=>{b.closest('dialog')?.close();$(b.dataset.open).click()});
$('clear').onclick=()=>{
  if(!confirm('清空图片列表？原图不会更改，本机已保存的草稿仍会保留。建议先导出 JSON。'))return;
  location.reload();
};
$('exportBtn').onclick=()=>{
  const missing=files.reduce((n,f)=>n+f.regions.filter(r=>!r.reason.trim()).length,0);
  $('exportInfo').textContent=files.length+' 张图片 · '+files.reduce((n,f)=>n+f.regions.length,0)+' 个选区 · '+files.filter(f=>f.skipped).length+' 张跳过。'+
    (missing?'其中 '+missing+' 个选区尚未填写理由。':'')+(files.some(f=>!f.skipped&&!f.regions.length)?'未标注图片会单独标记。':'');
  $('exports').showModal();
};
for(const button of document.querySelectorAll('[data-export]'))button.onclick=async()=>{
  $('exports').close();busy('正在准备导出…');
  try {
    const format=button.dataset.export;
    await TextureExport.save(format,files,$('artist').value.trim(),{loadImage,release,canvasOf,busy});
    if(format!=='xlsx')unsaved=false;
    tell('已生成文件，请查看浏览器下载列表。');
  }catch(error){tell('导出失败：'+error.message)}
  finally{$('busy').close()}
};
$('jsonFile').onchange=async e=>{
  const file=e.target.files[0];e.target.value='';if(!file)return;
  try{
    const data=JSON.parse(await file.text());
    if(data.schema_version!=='mwm-texture/1'||!Array.isArray(data.images))throw Error('请选择本工具导出的 JSON');
    const updates=[];
    for(const f of files){
      const matches=data.images.filter(row=>row.sha256===f.hash&&row.width===f.width&&row.height===f.height);
      const row=matches.find(r=>r.path===f.path)||(matches.length===1?matches[0]:null);
      if(!row)continue;
      const proposal=validState({regions:row.regions.map(r=>({box:r.bbox_xywh_px,reason:r.reason})),skipped:row.status==='skipped',skipReason:row.skip_reason||''},f);
      updates.push([f,proposal]);
    }
    if(!updates.length)throw Error('没有找到匹配的原图');
    if(!confirm('即将恢复 '+updates.length+' 张图片的标注并替换其当前记录，是否继续？'))return;
    for(const [f,data] of updates){Object.assign(f,data);f.sel=-1;f.undo=[];f.redo=[];store(f);updateTag(f)}
    $('artist').value=String(data.artist||'').slice(0,80);saveArtist();
    if(item())item().sel=-1;selected=-1;await go(current);tell('已恢复 '+updates.length+' 张图片');
  }catch(err){tell('无法恢复：'+err.message)}
};
refresh();
