/* -------------------------------------------------------------------------- the card: one room, and where it is edited */
function kind(e){return e.t==2?(e.bc=='Surface'?tx('k.ceil'):e.bc=='Ground'?tx('k.roofGround'):tx('k.roof')):e.t==1?(e.bc=='Ground'?tx('k.slab'):e.bc=='Surface'?tx('k.floor'):tx('k.floorExt')):(e.bc=='Ground'?tx('k.wallGround'):e.bc=='Surface'?(e.air?tx('k.air'):tx('k.wallInt')):tx('k.wallExt'))}
const twin=e=>e.other==null?-1:(SP[e.other].els.find(j=>E[j].other===e.sp&&Math.abs(E[j].area-e.area)<1e-3&&(E[j].t==0)==(e.t==0)&&Math.hypot(...E[j].c.map((v,k)=>v-e.c[k]))<.05)??-1);
function showIn(s){parent.postMessage({bim2osm:'show',stage:s.stage,level:s.edit,name:s.name,at:s.at,size:Math.sqrt(s.area)},location.origin)}
/* -------------------------------------------------------------- the panel of the model check (check.js) */
const ways={};
PAGE.onEntry=x=>askWay(x&&x.group!='info'?x:null);
/* the way to improve it, looked for on a copy by the server when the entry is opened */
let asked=0;
async function askWay(x){const n=++asked;if(!x){fetch('/api/improve?id=-1&key='+D.key).catch(()=>{});return}
 while(!ways[x.id]&&n==asked){let j;try{j=await(await fetch(`/api/improve?id=${x.id}&key=${D.key}`)).json();if(j.error)throw new Error(j.error)}catch(err){if(n==asked){showFail(err,'/api/improve');ways[x.id]={moves:[]};if(cur===x.id&&sel==null)card()}return}
  if(j.state=='ready')ways[x.id]=j;else if(j.state=='old')return;else await new Promise(r=>setTimeout(r,250))}
 if(n==asked&&cur===x.id&&sel==null)card()}
function wayTx(x){const w=ways[x.id];let h='';if(!w)return`<p class="try">${tx('mc.trying')}</p>`;
 if(w.moves.length){const g={};w.moves.forEach(m=>{const k=[m.do,m.axis,m.from,m.to].join();(g[k]=g[k]||{...m,st:[],rooms:[]});g[k].st.push(m.level);g[k].rooms.push(...m.rooms)});
  h=(w.f21?`<p><b>${tx('mc.in21')}</b></p>`:'')+'<ul>'+Object.values(g).map(m=>`<li>${esc(tx('mc.do.'+m.do,{st:storeys(uniq(m.st)),axis:m.axis,from:m.from==null?'':nf(m.from,3),to:m.to==null?'':nf(m.to,3),rooms:some(uniq(m.rooms.map(shortN)))}))}</li>`).join('')+'</ul>';
  const ch=Object.entries(w.change||{});if(ch.length)h+=`<p class="m">${esc(tx('mc.change',{list:ch.map(([n,v])=>`${lvN(n)} ${v>0?'+':'−'}${nf(Math.abs(v)*100,1)} %`).join(', ')}))}</p>`;
  return h+`<p class="m">${tx('mc.tried')}</p>`}
 return`<p>${w.tried?tx('mc.look.tried',{n:w.tried,p:MC.limits.change*100}):tx('mc.look')}</p>`}
function entry(x){const i=SEQ.indexOf(x),on=x.id===cur;
 return`<div class="en${on?' on':''}" data-i="${i}"><i style="background:${dotOf(x)}"></i><div><b>${esc(title(x))}</b>${x.g7?` <span class="g7" title="${tx('mc.g7tip')}">G7</span>`:''}<div class="m">${size(x)}${x.box||x.at?' · '+esc(where(x)):''}</div>
 ${on?`<div class="ex"><p>${esc(tx('mc.w.'+x.kind))}</p>${x.f21?`<p class="f21">${tx('mc.f21')}</p>`:''}${x.group=='info'?'':`<h5>${tx('mc.how')}</h5><div class="way">${wayTx(x)}</div>`}<div class="btns2"><button class="main" data-plan="${i}">${tx('show')}</button><button data-back="1">${tx('leave')}</button></div></div>`:''}</div></div>`}
function panel(){if(!MC)return`<div class="warnbox" style="margin-top:12px">${tx('mc.failed')}</div>`;
 const g=k=>LEFT.filter(x=>x.group==k),i=at_(),grp=k=>`<div class="g mcg" title="${k=='fix'?tx('mc.fixTip'):tx('mc.betterTip')}"><span><i style="background:${MCOL[k]}"></i>${k=='fix'?tx('mc.fix'):tx('mc.better')}</span><span class="n">${g(k).length}</span></div>`+(g(k).map(entry).join('')||`<div class="no nil">${tx('mc.none')}</div>`);
 return`<div class="mch"><h3>${tx('mc.title')}</h3><label title="${tx('mc.markTip')}"><input type="checkbox" id="mk"${markOn?' checked':''}>${tx('mc.mark')}</label></div>
 ${SEQ.length?`<div class="mcn"><button id="pv" title="P">‹ ${tx('mc.prev')}</button><span>${i<0?SEQ.length:tx('mc.of',{i:i+1,n:SEQ.length})}</span><button id="nx" title="N">${tx('mc.next')} ›</button></div>`:''}
 ${grp('fix')}${grp('better')}${ACC.length?`<details class="acc"${ACC.some(x=>x.id===cur)?' open':''}><summary>${tx('mc.accepted')} · ${ACC.length}</summary>${ACC.map(entry).join('')}</details>`:''}
 ${INFO.length?`<div class="g mcg" id="info" title="${tx('mc.infoTip')}"><span><i style="background:${dotOf(INFO[0])}"></i>${tx('mc.info')}</span><span class="n">${INFO.length}</span></div>${INFO.map(entry).join('')}`:''}
 <div class="mcf"><p>${tx('mc.g7sum',{n:ni(MC.g7)})}</p><p>${tx('mc.limits',Object.fromEntries(Object.entries(MC.limits).map(([k,v])=>[k,nf(v,k=='area'?1:2)])))}</p><p>${tx('mc.informs')}</p></div>`}
function wire(c){const q=(s,f)=>{const b=$(s,c);if(b)b.onclick=f};q('#pv',()=>go_(-1));q('#nx',()=>go_(1));
 if($('#mk',c))$('#mk',c).onchange=ev=>{markOn=ev.target.checked;drawMarks();draw()};
 $$('.en',c).forEach(r=>r.onclick=ev=>{const b=ev.target.closest('button');if(b&&b.dataset.plan!=null)return planOf(SEQ[+b.dataset.plan]);if(b)return leave();if(ev.target.closest('.ex'))return;const i=+r.dataset.i;SEQ[i].id===cur?leave():showEntry(i)})}
function planOf(x){const g=x.go;parent.postMessage({bim2osm:'show',stage:g.stage,level:g.level,names:g.names,at:g.at,size:g.size,show:g.show,mark:true},location.origin)}
PAGE.onKey=ev=>{if(ev.key=='n'||ev.key=='N'){go_(1);return true}if(ev.key=='p'||ev.key=='P'){go_(-1);return true}
 if(ev.key=='Escape'&&cur!=null){if(sel!=null)toList();else leave();return true}return false};
PAGE.onRender=entryPin;
function toList(){hot.clear();const x=EN_.find(x=>x.id===cur);if(x)x.els.forEach(i=>hot.add(i));select(null,false)}
function card(){const c=$('#card'),n=E.filter(e=>e.small).length;
 if(sel==null){const top=c.scrollTop;c.innerHTML=`${D.unassigned?`<div class="warnbox" style="margin-top:10px">${tx('void',{n:D.unassigned})}</div>`:''}${ROOMS?'':`<div class="warnbox" style="margin-top:10px">${tx('noRooms')}</div>`}${panel()}
  <dl><dt>${tx(ROOMS?'spaces':'volumes')}</dt><dd>${ni(SP.length)}</dd><dt>${tx('floorArea')}</dt><dd>${nf(SP.reduce((a,s)=>a+s.area,0),1)} m²</dd><dt>${tx('pieces')}</dt><dd>${ni(E.length)}</dd><dt>${tx('smallN')}</dt><dd>${ni(n)} <small>${tx('smallDef')}</small></dd></dl><div class="empty">${tx('empty')}</div>`;
  wire(c);c.scrollTop=top;return}
 const e=E[sel],s=SP[e.sp],sm=s.els.filter(i=>E[i].small),sum=(f)=>s.els.filter(i=>f(E[i])).reduce((a,i)=>a+E[i].area,0);
 const row=(k,v)=>`<dt>${k}</dt><dd>${v}</dd>`,wall=(bc)=>sum(x=>x.t==0&&x.bc==bc);
 c.innerHTML=`<div class="ct"><div class="k"><i style="background:${css(catOf[e.cat].col)}"></i>${esc(s.void?tx('unassigned'):s.fixed?tx('vertical'):tx(ROOMS?'room':'storeyVolume'))}</div><h3>${esc(s.label||s.name)}</h3></div>
 <div class="btns"><button class="main" id="go">${tx('show')}</button><button id="one">${tx('isolate')}</button><button id="bk">${tx('backList')}</button></div>
 <dl>${row(tx('f.storey'),esc(D.stories[s.level][0]))}${row(tx('f.area'),nf(s.area)+' m²')}${row(tx('f.height'),nf(s.height)+' m')}${row(tx('f.type'),esc(typeName(typeOf(s))))}${s.stack!=null?row(tx('f.stack'),s.stack+1):''}
 ${['Outdoors','Ground','Surface'].map(b=>wall(b)>0?row(tx('walls')+' · '+tx('bc.'+b),nf(wall(b),1)+' m²'):'').join('')}${row(tx('pieces'),s.els.length)}${sm.length?row(tx('smallN'),sm.length):''}
 <div class="h">${tx('piece')}</div>${row(tx('f.kind'),kind(e))}${row(tx('f.area'),nf(e.area)+' m²')}${row(tx('f.width'),nf(e.w)+' m')}${e.other!=null?row(tx('f.other'),`<button class="lk" id="oth">${esc(SP[e.other].label||SP[e.other].name)}</button>`):''}</dl>${e.small?`<div class="warnbox">${tx('isSmall')}</div>`:''}${inEntry[e.i]||inEntry[twin(e)]?`<div class="warnbox">${tx('mc.finding')}: <button class="lk" id="fd">${esc(title(inEntry[e.i]||inEntry[twin(e)]))}</button></div>`:''}`;
 $('#bk').onclick=toList;if($('#fd'))$('#fd').onclick=()=>showEntry(SEQ.indexOf(inEntry[e.i]||inEntry[twin(e)]));
 $('#go').onclick=()=>showIn(s);$('#one').onclick=()=>{push();iso=iso?null:{k:'sp',i:e.sp};refresh();fly(fitView(iso?vis():main()))};
 if(e.other!=null)$('#oth').onclick=()=>{const i=SP[e.other].els.find(j=>E[j].other===e.sp)??SP[e.other].els[0];hot.clear();SP[e.other].els.forEach(j=>hot.add(j));if(stories&&!stories.has(SP[e.other].level)){stories=null;refresh()}select(i,false)}}

$('#mode').innerHTML=Object.entries(MODES).filter(([k])=>(k!='sk'||nStacks)&&(k!='ty'||ROOMS)).map(([k,m])=>`<option value="${k}">${m.label}</option>`).join('');$('#mode').onchange=ev=>{setMode(ev.target.value);card()};
setMode('bc');cuts();resize();card();setView(fitView(main(),150,34));curView=0;viewLabel();
window.PREVIEW={MC,SEQ,showEntry,leave,get cur(){return cur},get marks(){return MK.length},get L(){return L},CUT,E,SP,D,U,hot,pick,proj,inside,getView,onlyStory,setEx,render,get sel(){return sel},get shown(){return shown},get stories(){return stories},get mode(){return mode},get cats(){return cats},view:()=>{const v=getView();return{az:v.az,el:v.el,zoom:v.zoom,t:v.t.toArray()}},restore:o=>{setView({az:o.az,el:o.el,zoom:o.zoom,t:new T.Vector3(...o.t)});curView=-1;viewLabel()}};
showFail.ready=true;parent.postMessage({bim2osm:'ready'},location.origin);
