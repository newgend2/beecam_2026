#!/usr/bin/env python3
"""Crop gallery for the BeeCam live view (served by beecam_vision.LivePreview).

  /gallery                     the page
  /api/days                    dates that have saved crops
  /api/crops?day=YYYY-MM-DD    that day's crops, newest first
  /crops/YYYY-MM-DD/<file>     one crop JPEG
"""

from __future__ import annotations

import os
import re

DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
# <host>_<date>_<HH-MM-SS>-<ms>_dNN_<label>_<conf>.jpg
NAME_RE = re.compile(r"^(?P<stem>.+_(?P<date>\d{4}-\d{2}-\d{2})_(?P<time>\d{2}-\d{2}-\d{2})-(?P<ms>\d{3}))_d(?P<idx>\d+)_(?P<label>.+)_(?P<conf>\d+)\.jpg$")
SAFE_FILE_RE = re.compile(r"^[A-Za-z0-9._-]+\.jpg$")


def list_days(save_root: str) -> list[str]:
    try:
        names = os.listdir(save_root)
    except OSError:
        return []
    days = [n for n in names if DAY_RE.match(n) and os.path.isdir(os.path.join(save_root, n, "crops"))]
    return sorted(days, reverse=True)


def list_crops(save_root: str, day: str) -> list[dict]:
    if not DAY_RE.match(day or ""):
        return []
    crops_dir = os.path.join(save_root, day, "crops")
    try:
        names = os.listdir(crops_dir)
    except OSError:
        return []
    out = []
    for name in names:
        if not SAFE_FILE_RE.match(name):
            continue
        m = NAME_RE.match(name)
        item = {"file": name, "time": "", "label": "", "conf": None}
        if m:
            item["time"] = m.group("time").replace("-", ":") + "." + m.group("ms")
            item["label"] = m.group("label")
            item["conf"] = int(m.group("conf")) / 100.0
        out.append(item)
    out.sort(key=lambda i: i["file"], reverse=True)
    return out


def crop_path(save_root: str, day: str, name: str) -> str | None:
    """Absolute path of a crop, or None if the request isn't a plain crop file."""
    if not DAY_RE.match(day or "") or not SAFE_FILE_RE.match(name or ""):
        return None
    path = os.path.join(save_root, day, "crops", name)
    return path if os.path.isfile(path) else None


GALLERY_HTML = r"""<!doctype html>
<html><head><meta charset="utf-8"><title>BeeCam crops: __HOST__</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
 html,body{margin:0;background:#111;color:#eee;font:14px system-ui,sans-serif}
 #bar{position:sticky;top:0;z-index:2;background:#1b1b1b;padding:8px 12px;display:flex;gap:14px;align-items:center;flex-wrap:wrap;border-bottom:1px solid #333}
 #bar b{font-size:16px} a{color:#7cc4ff}
 select,button,input{background:#2a2a2a;color:#eee;border:1px solid #444;border-radius:4px;padding:4px 8px;font:inherit}
 #grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(var(--tile,180px),1fr));gap:8px;padding:10px}
 .tile{background:#1c1c1c;border:1px solid #333;border-radius:6px;overflow:hidden;cursor:pointer}
 .tile:hover{border-color:#7cc4ff}
 .tile img{width:100%;aspect-ratio:1;object-fit:contain;display:block;background:#000}
 .cap{padding:4px 6px;display:flex;justify-content:space-between;font-size:12px;color:#bbb}
 .conf{color:#28e028;font-weight:600}
 #empty{padding:40px;text-align:center;color:#999}
 #viewer{position:fixed;inset:0;background:#000;z-index:10;display:none;user-select:none}
 #viewer.on{display:block}
 #stage{position:absolute;inset:0 0 34px 0;overflow:hidden;cursor:grab}
 #stage.drag{cursor:grabbing}
 #big{position:absolute;left:0;top:0;transform-origin:0 0;image-rendering:auto;max-width:none}
 #big.px{image-rendering:pixelated}
 #vbar{position:absolute;left:0;right:0;bottom:0;height:34px;background:#1b1b1b;display:flex;gap:10px;align-items:center;padding:0 10px;white-space:nowrap;overflow:hidden}
 #vinfo{flex:1;overflow:hidden;text-overflow:ellipsis}
 .nav{position:absolute;top:45%;font-size:34px;background:rgba(0,0,0,.45);border:none;color:#fff;padding:10px 14px;cursor:pointer;z-index:11}
 #prev{left:6px} #next{right:6px}
</style></head><body>
<div id="bar"><b>__HOST__ crops</b>
 <a href="/" target="beecam_live">live view</a>
 <label>Day <select id="day"></select></label>
 <label>Min confidence <input id="minc" type="number" min="0" max="1" step="0.05" value="0" style="width:64px"></label>
 <label>Size <input id="size" type="range" min="100" max="400" value="180"></label>
 <label><input id="auto" type="checkbox" checked> auto-refresh</label>
 <span id="count"></span></div>
<div id="grid"></div><div id="empty" hidden>No crops saved for this day yet.</div>

<div id="viewer">
 <div id="stage"><img id="big" alt=""></div>
 <button class="nav" id="prev" title="Newer (left arrow)">&#8249;</button>
 <button class="nav" id="next" title="Older (right arrow)">&#8250;</button>
 <div id="vbar"><span id="vinfo"></span>
  <button id="zout" title="Zoom out (-)">&minus;</button><span id="zpct"></span>
  <button id="zin" title="Zoom in (+)">+</button>
  <button id="fit" title="Fit (0)">fit</button><button id="one" title="Actual pixels (1)">1:1</button>
  <a id="dl" download>download</a><button id="close" title="Close (Esc)">close</button></div>
</div>
<script>
const $=id=>document.getElementById(id);
let items=[],shown=[],cur=-1,day=null;
let z=1,tx=0,ty=0,fitZ=1;
const big=$('big'),stage=$('stage');

async function loadDays(){
  const days=await (await fetch('/api/days')).json();
  const sel=$('day'),keep=sel.value;
  sel.innerHTML=days.map(d=>`<option>${d}</option>`).join('');
  if(keep&&days.includes(keep)) sel.value=keep;
  day=sel.value||null;
}
async function loadCrops(){
  if(!day){items=[];render();return;}
  items=await (await fetch('/api/crops?day='+day)).json();
  render();
}
function src(it){return `/crops/${day}/${encodeURIComponent(it.file)}`;}
function render(){
  const minc=parseFloat($('minc').value)||0;
  shown=items.filter(it=>it.conf===null||it.conf>=minc);
  const grid=$('grid'),have=new Map([...grid.children].map(el=>[el.dataset.file,el]));
  const frag=document.createDocumentFragment();
  shown.forEach((it,i)=>{
    let el=have.get(it.file);
    if(!el){
      el=document.createElement('div');el.className='tile';el.dataset.file=it.file;
      el.innerHTML=`<img loading="lazy" src="${src(it)}" alt=""><div class="cap"><span>${it.time}</span><span class="conf">${it.conf===null?'':it.conf.toFixed(2)}</span></div>`;
    }
    el.onclick=()=>openViewer(i);
    frag.appendChild(el);
  });
  grid.replaceChildren(frag);
  $('empty').hidden=shown.length>0;
  $('count').textContent=`${shown.length} crop${shown.length==1?'':'s'}`+(shown.length!=items.length?` of ${items.length}`:'');
}
function apply(){
  big.style.transform=`translate(${tx}px,${ty}px) scale(${z})`;
  big.classList.toggle('px',z>=3);
  $('zpct').textContent=Math.round(z*100)+'%';
}
function fit(){
  const sw=stage.clientWidth,sh=stage.clientHeight,w=big.naturalWidth||1,h=big.naturalHeight||1;
  fitZ=Math.min(sw/w,sh/h);z=fitZ;tx=(sw-w*z)/2;ty=(sh-h*z)/2;apply();
}
function zoomAt(f,cx,cy){
  const nz=Math.min(40,Math.max(fitZ*0.5,z*f));
  tx=cx-(cx-tx)*(nz/z);ty=cy-(cy-ty)*(nz/z);z=nz;apply();
}
function zoomCentre(f){zoomAt(f,stage.clientWidth/2,stage.clientHeight/2);}
function setOne(){const cx=stage.clientWidth/2,cy=stage.clientHeight/2;zoomAt(1/z,cx,cy);}
function show(i){
  if(i<0||i>=shown.length)return;
  cur=i;const it=shown[i];
  big.onload=fit;big.src=src(it);
  $('vinfo').textContent=`${i+1} / ${shown.length}   ${day} ${it.time}   ${it.label} ${it.conf===null?'':it.conf.toFixed(2)}   ${it.file}`;
  $('dl').href=src(it);
}
function openViewer(i){$('viewer').classList.add('on');show(i);}
function closeViewer(){$('viewer').classList.remove('on');cur=-1;}
$('prev').onclick=()=>show(cur-1);$('next').onclick=()=>show(cur+1);
$('close').onclick=closeViewer;$('fit').onclick=fit;$('one').onclick=setOne;
$('zin').onclick=()=>zoomCentre(1.4);$('zout').onclick=()=>zoomCentre(1/1.4);
stage.addEventListener('wheel',e=>{e.preventDefault();const r=stage.getBoundingClientRect();
  zoomAt(e.deltaY<0?1.2:1/1.2,e.clientX-r.left,e.clientY-r.top);},{passive:false});
let drag=null;
stage.addEventListener('pointerdown',e=>{drag={x:e.clientX,y:e.clientY,tx,ty};stage.setPointerCapture(e.pointerId);stage.classList.add('drag');});
stage.addEventListener('pointermove',e=>{if(!drag)return;tx=drag.tx+e.clientX-drag.x;ty=drag.ty+e.clientY-drag.y;apply();});
stage.addEventListener('pointerup',()=>{drag=null;stage.classList.remove('drag');});
stage.addEventListener('dblclick',e=>{const r=stage.getBoundingClientRect();
  if(z>fitZ*1.05)fit();else zoomAt(3,e.clientX-r.left,e.clientY-r.top);});
big.addEventListener('dragstart',e=>e.preventDefault());
document.addEventListener('keydown',e=>{
  if(cur<0)return;
  if(e.key==='Escape')closeViewer();
  else if(e.key==='ArrowLeft')show(cur-1);
  else if(e.key==='ArrowRight')show(cur+1);
  else if(e.key==='+'||e.key==='=')zoomCentre(1.4);
  else if(e.key==='-')zoomCentre(1/1.4);
  else if(e.key==='0')fit();
  else if(e.key==='1')setOne();
});
window.addEventListener('resize',()=>{if(cur>=0)fit();});
$('day').onchange=()=>{day=$('day').value;$('grid').replaceChildren();loadCrops();};
$('minc').oninput=render;
$('size').oninput=()=>$('grid').style.setProperty('--tile',$('size').value+'px');
async function tick(){
  try{ if($('auto').checked&&cur<0){const before=day;await loadDays();if(!before)day=$('day').value;await loadCrops();} }catch(e){}
  setTimeout(tick,3000);
}
(async()=>{await loadDays();await loadCrops();
  const open=new URLSearchParams(location.search).get('open');
  if(open!==null&&shown.length)openViewer(Math.min(shown.length-1,parseInt(open)||0));
  setTimeout(tick,3000);})();
</script></body></html>
"""
