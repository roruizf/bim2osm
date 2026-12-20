/* ------------------------------------------------------------------------ focus and isolation */
function clearFilters(){stories=null;iso=null;legIso=null;legOff.clear();Object.keys(L).forEach(k=>L[k]=true)}
function isolate(k,i){dropEntry();push();clearFilters();iso={k,i};legend();refresh();const list=vis();
 /* corner view with the least envelope towards the viewer, so that the inside is seen */
 const face=az=>list.reduce((t,x)=>x.grp2=='ENV'&&x.t==0?t+x.area*Math.max(0,x.n[0]*Math.sin(az*toRad)+x.n[1]*Math.cos(az*toRad)):t,0);
 const az=[150,240,330,60].sort((a,b)=>face(a)-face(b))[0];fly(fitView(list,az,36,4,.75));card()}
/* make an element visible, look at it from the side it is seen from, frame it with some context */
function dropEntry(i=null){if(cur!=null&&!(i!=null&&SEQ[at_()].els.includes(i))){cur=null;before=null}}
function focus(i,hist=true){const e=E[i];dropEntry(i);if(hist)push();iso=null;hot.clear();if(legIso!=null||legOff.size){legIso=null;legOff.clear();legend()}
 cutReset(false);let az=150,el=34;const v=e.n;
 if(e.k=='U'){L.env=L.int=true;L.roof=true;stories=null;L.shd=true;setEx(0);el=40;if(e.roof>=0){el=55}}
 else if(e.k=='X'||e.k=='H'){stories=null;L.shd=true;if(e.k=='X'&&mode!='ch'){$('#mode').value='ch';setMode('ch')}if(Math.abs(v[2])<.9){const f=v[0]*(e.c[0]-MID[0])+v[1]*(e.c[1]-MID[1])<0?-1:1;az=Math.atan2(v[0]*f,v[1]*f)/toRad;el=14}else el=40}
 else{const s=e.k=='O'?E[e.host]:e,inn=s.bc=='Surface',f=inn?-1:1;L[inn?'int':'env']=true;if(e.k=='O')L.opn=true;
  if(inn){stories=new Set([e.st]);L.roof=isRoof(s)}else{if(!stories||!stories.has(e.st))stories=null;if(isRoof(s))L.roof=true;else if(!stories)L.roof=true;if(envOp<.3)setOp(1)}
  if(s.t==0){az=Math.atan2(v[0]*f,v[1]*f)/toRad+25;el=inn?50:20}else el=inn?78:v[2]>0?55:-40}
 refresh();select(i);if(!pts(e).length)return;const m=e.k=='H'?10:14;az=(az+360)%360;
 fly(e.k=='U'||e.k=='X'||(e.k=='S'&&isRoof(e)&&e.bc=='Surface')?fitView([e],az,el,m,.6):bestView(e,az,el,m))}

/* -------------------------------------------------------------------------- card */
const bcName=e=>e.air?tx('bc.airShort'):STR['bc.'+e.bc]||e.bc;
const orient=a=>a==null?'':`${cmp(sec4(a))} <small>· ${tx('azimuth')} ${nf(a)}° (${cmp(sec8(a))})</small>`;
const whyTx=i=>STR[D.why[i]]||D.why[i];
function kind(e){return e.k=='S'?(e.t==2?(e.bc=='Surface'?tx('k.ceil'):tx('k.roof')):e.t==1?(e.bc=='Ground'?tx('k.slab'):e.bc=='Surface'?tx('k.floor'):tx('k.floorExt')):(e.bc=='Ground'?tx('k.wallGround'):e.bc=='Surface'?(e.air?tx('k.air'):tx('k.wallInt')):tx('k.wallExt'))):e.k=='O'?subt(e.sub):e.k=='H'?tx('shade'):e.k=='X'?tx('k.gone'):tx('k.ifc')}
const lk=(i,t)=>`<button class="lk" data-go="${i}">${esc(t??E[i].name)}</button>`;
const wwr=s=>s.subs.reduce((a,i)=>a+E[i].area,0)/s.area;
const guidList=s=>{const g=s[1];return g.length?g.slice(0,3).map(esc).join('<br>')+(g.length>3?`<br><small>${tx('more',{n:g.length-3})}</small>`:''):`<span class="no">${tx('notRecorded')}</span>`};
function card(){const c=$('#card');if(sel==null){c.innerHTML=`<div class="empty">${tx('empty.0')}<ul><li>${tx('empty.1')}</li><li>${tx('empty.2')}</li><li>${tx('empty.3')}</li></ul>${tx('empty.4')}</div>`;return}
 const e=E[sel],M_=marks[marksId(e)]||{},rows=[],r=(k,v)=>{if(v!==''&&v!=null)rows.push(`<dt>${k}</dt><dd>${v}</dd>`)},H=t=>rows.push(`<div class="h">${t}</div>`);let notes='';
 const no=`<span class="no">${tx('noSource')}</span>`;
 if(e.k=='U'){r(tx('f.reason'),esc(e.why));r(tx('f.ifcClass'),esc(e.cls));r(tx('f.ifcName'),esc(e.name));r('GUID',esc(e.id));r('Id',esc(e.ids));r(tx('f.ifcStorey'),esc(e.sto));if(e.roof>=0)r(tx('f.surface'),lk(e.roof));if(e.box){const m=[0,1,2].map(k=>e.box[1][k]-e.box[0][k]);r(tx('f.ifcBox'),m.map(x=>nf(x)).join(' × ')+' m')}}
 else if(e.k=='X'){r(tx('f.change'),tx('ch.goneIn',{a:D.revision,b:D.chg.rev}));r(tx('f.kind'),tx('was.'+e.was));r(tx('f.area'),nf(e.area)+' m²');r(tx('f.storey'),esc(D.stories[e.st][0])+` <small>(${tx('byHeight')})</small>`)}
 else{
  if(e.k=='H'){r(tx('f.group'),tx('grp.'+e.grp));r(tx('f.area'),nf(e.area)+' m²');r(tx('f.orient'),e.az==null?tx('horizontal'):orient(e.az));r(tx('f.trans'),e.tr==null?nf(0)+` <small>(${tx('opaqueNoSched')})</small>`:nf(e.tr));r(tx('f.storey'),esc(D.stories[e.st][0])+` <small>(${tx('byHeight')})</small>`)}
  else{const s=SP[e.sp];
   if(e.k=='O')r(tx('f.wall'),lk(e.host));
   r(tx('f.boundary'),bcName(e.k=='O'?E[e.host]:e));if(e.partner>=0)r(tx('f.partner'),lk(e.partner));
   r(tx('f.constr'),esc(D.constr[e.con]||tx('noConstr')));
   if(e.k=='S'){r(tx('f.gross'),nf(e.area)+' m²');r(tx('f.net'),nf(e.net)+' m²')}else r(tx('f.area'),nf(e.area)+' m²');
   const h=e.k=='O'?E[e.host]:e;if(e.az!=null&&(e.k=='O'||e.t==0))r(tx('f.orient'),orient(e.az));else if(e.k=='S')r(tx('f.orient'),e.n[2]>0?tx('horUp'):tx('horDown'));
   if(h.t==0&&h.bc=='Outdoors'){r(e.k=='O'?tx('f.wwrWall'):'WWR',nf(100*wwr(h),1)+' %'+(h.subs.length?` <small>· ${tx(h.subs.length>1?'nOpenings':'nOpening',{n:h.subs.length})}</small>`:''))}
   if(e.k=='S'&&e.subs.length)r(tx('lay.opn'),e.subs.slice(0,8).map(i=>lk(i,E[i].name.replace(e.name+'_',''))).join('<br>')+(e.subs.length>8?`<br><small>${tx('more',{n:e.subs.length-8})}</small>`:''));
   H(tx('f.space'));r(tx('f.space'),`<b>${esc(s.name)}</b>`);r(tx('mode.st'),esc(D.types[s.ty][0]));r(tx('f.zone'),esc(D.zones[s.z]));r(tx('f.storey'),esc(D.stories[s.st][0]));r(tx('f.floorVol'),`${nf(s.area)} m² · ${nf(s.vol)} m³`);
   if(s.ifc>=0)r('IfcSpace',`${esc(D.src[s.ifc][3])} <small>· ${guidList(D.src[s.ifc])}</small>`);
   if(s.prog)r(tx('f.prog'),`${esc(s.prog[1])} <small>· ${esc(s.prog[2])}${s.prog[3]!=null?' · '+nf(s.prog[3])+' '+tx('netM2'):''}</small>`)}
  H(tx('f.source'));const g=e.gid;
  if(!g){r(tx('mode.or'),no);if(e.why>=0)r(tx('f.reason'),esc(whyTx(e.why)))}else{r(tx('f.class'),esc(g[2])||`<span class="no">${tx('notRecorded')}</span>`);r(tx('f.name'),esc(g[3]));if(g[9])r(tx('f.type'),esc(g[9]));r('GUID',guidList(g));if(g[0].length)r('Id',esc(g[0].slice(0,6).join(' '))+(g[0].length>6?' …':''));
   if(g[10])r(tx('f.link'),esc(tx(...g[10]))+(g[11]?` <small>· ${esc(g[11])} %</small>`:''));
   if(g[4]!=null)r(tx('f.ifcArea'),`${nf(g[4])} m² <small>· ${tx('inModel')} ${nf(g[5])} m²</small>`);
   if(e.k!='S')r(tx('f.cover'),g[6]!=null?`${nf(100*g[6],1)} % · ${STR['cov.'+g[7]]||esc(g[7])}`:`<span class="no">${tx('covUnchecked')}</span>`);if(g[8])r(tx('f.note'),esc(g[8]))}
  notes=e.notes.map(n=>`<div class="nt"><b>${tx(n[0]=='G7'?'auditG7':'ifcCoverage')}</b> · ${esc(noteText(n))}</div>`).join('')+(e.rev?`<div class="nt"><b>${tx('ifcCoverage')}</b> · ${tx('partialSrc')}</div>`:'');
  if(e.k=='S')r(tx('audit'),e.notes.some(n=>n[0]=='G7')?tx('seeNote'):tx('noRemark'))}
 if(e.chg&&e.chg[1]=='recut')r(tx('f.change'),tx('ch.recut',{b:D.chg.rev}));
 if(e.chg&&e.chg[0]!='same'&&e.k!='X')r(tx('f.change'),tx('ch.'+e.chg[0]+'In',{b:D.chg.rev})+(e.chg[1]?' <small>· '+e.chg[1].split(',').map(x=>tx('chr.'+x)).join(', ')+'</small>':''));
 const col=e.k=='U'||e.cat==null?'#fff':css(catOf[e.cat].col);
 c.innerHTML=`<div class="ct"><div class="k"><i style="background:${col}"></i>${kind(e)}</div><h3>${esc(e.name)}</h3></div>${notes}
 <div class="btns">${e.k=='S'||e.k=='O'?`<button data-iso="sp">${tx('isoSpace')}</button><button data-iso="z">${tx('isoZone')}</button>`:''}<button data-x="fit">${tx('fit')}</button><button data-x="back" ${stack.length?'':'disabled'}>${tx('back')}</button></div>
 <div class="rv"><h4>${tx('review')}</h4><div class="seg">${['approve','change','exclude'].map(a=>`<button data-act="${a}" class="${M_.action==a?'on':''}">${tx('do.'+a)}</button>`).join('')}</div><textarea id="txt" placeholder="${tx('commentPh')}">${esc(M_.text||'')}</textarea></div>
 <dl>${rows.join('')}</dl>`;
 $$('[data-go]',c).forEach(b=>b.onclick=()=>focus(+b.dataset.go));$$('[data-iso]',c).forEach(b=>b.onclick=()=>b.dataset.iso=='sp'?isolate('sp',e.sp):isolate('z',SP[e.sp].z));
 $('[data-x=fit]',c).onclick=fit;$('[data-x=back]',c).onclick=back;
 $$('[data-act]',c).forEach(b=>b.onclick=()=>{setMark(e,{action:(marks[marksId(e)]||{}).action==b.dataset.act?'':b.dataset.act});$$('[data-act]',c).forEach(x=>x.classList.toggle('on',(marks[marksId(e)]||{}).action==x.dataset.act))});
 $('#txt').oninput=ev=>setMark(e,{text:ev.target.value})}
$('#banner [data-b=back]').onclick=back;$('#banner [data-b=all]').onclick=()=>{clearFilters();legend();refresh();fly(fitView(main()))};

/* ------------------------------------------------------------------------- review */
const KEY='bim2osm-viewer-'+D.project+'-'+D.gate+'-'+D.revision;let marks={},general='',stored=true;
try{const s=JSON.parse(localStorage.getItem(KEY)||'{}');marks=s.marks||{};general=s.general||''}catch(err){stored=false}
function keep(){try{localStorage.setItem(KEY,JSON.stringify({marks,general}));stored=true}catch(err){stored=false}}
function setMark(e,o){const k=marksId(e),m={...marks[k],...o};if(!m.action&&!(m.text||'').trim())delete marks[k];else marks[k]=m;keep();lists()}
const tag=k=>{const m=marks[k];if(!m)return'';const a=m.action||'comment';return`<span class="tag ${a}">${tx('act.'+a)}</span>`};
function yaml(){let s='# feedback of '+(D.phase||D.gate)+' · '+D.revision+' ('+D.project+'), exported from viewer.html\n'+(D.phase_number?'phase: '+D.phase_number:'gate: '+D.gate)+'\nrevision: '+D.revision+'\napprove_rest: true\n';if(general.trim())s+='general: '+Y(general.trim())+'\n';s+='items:\n';const ks=Object.keys(marks);
 for(const k of ks){const m=marks[k],e=byKey[k],t=(m.text||'').trim();s+='  - id: '+Y(k)+'\n    action: '+(m.action||'comment')+'\n'+(t?'    text: '+Y(t)+'\n':'');
  if(e){s+='    kind: '+({S:'surface',O:'opening',H:'shade',U:'ifc',X:'removed'}[e.k])+'\n';const g=e.k=='U'?[e.id]:e.gid?e.gid[1]:[];if(g.length)s+='    ifc_guid: ['+g.map(Y).join(', ')+']\n'}}
 if(!ks.length)s+='  []\n';return s}
const save=()=>saveText(yaml(),t=>{showTab('marks');$('#saved').textContent=t});
$('#export').onclick=save;
const GRP=['G7','COB','IFC'].map(g=>[g,tx('todo.'+g),tx('todo.'+g+'.s')]);
/* changes since the previous revision: one row per surface or opening, one per IFC element for the shades */
const CHG=[];if(D.chg){const by={};for(const e of E)if(e.chg&&e.chg[0]!='same'){const h=(e.k=='X'?e.was:e.k)=='H',g=h?(e.name.match(/^IFC-\d+/)||[e.name])[0]:e.name,key=e.chg[0]+g;(by[key]=by[key]||{st:e.chg[0],h,g,els:[]}).els.push(e.i)}
 CHG.push(...['new','mod','gone'].flatMap(s=>Object.values(by).filter(x=>x.st==s).sort((a,b)=>a.h-b.h||(a.g<b.g?-1:1))))}
const RECUT=D.chg?E.filter(e=>e.chg&&e.chg[1]=='recut').length:0;
function chgList(){if(!D.chg)return'';const n=CHG.reduce((a,x)=>a+x.els.length,0);return `<div><div class="g">${tx('mode.ch',{r:D.chg.rev})} · ${n}<small>${tx('ch.sub')}</small></div>`+(RECUT?`<p class="msg rc">${tx('ch.recutN',{n:RECUT})}</p>`:'')+CHG.map((x,i)=>`<div class="ci" data-ch="${i}"><b>${esc(x.g)}</b><span class="tag ch-${x.st}">${tx('ch.'+x.st)}</span><span class="m">${x.h?tx('ch.nShades',{n:x.els.length}):esc(kind(E[x.els[0]]))}${E[x.els[0]].chg[1]?' · '+E[x.els[0]].chg[1].split(',').map(y=>tx('chr.'+y)).join(', '):''}</span></div>`).join('')+'</div>'}
function goChange(x){if(mode!='ch'){$('#mode').value='ch';setMode('ch')}if(x.els.length==1)return focus(x.els[0]);dropEntry();push();stories=null;iso=null;L.shd=true;hot.clear();x.els.forEach(i=>hot.add(i));refresh();select(null,false);const e=E[x.els[0]],c=e.n;fly(fitView(x.els.map(i=>E[i]),Math.abs(c[2])<.9?Math.atan2(e.c[0]-MID[0],e.c[1]-MID[1])/toRad:150,24,10,.6))}
/* what the audit fails and what could be better (check.js): one entry per cause, its pieces marked in the scene */
let openBetter=false,openInfo=false;
function entry(x){const i=SEQ.indexOf(x),on=x.id===cur;
 return`<div class="en${on?' on':''}" data-i="${i}"><i style="background:${dotOf(x)}"></i><div><b>${esc(title(x))}</b>${x.g7?` <span class="g7" title="${tx('mc.g7tip')}">G7</span>`:''}<div class="m">${size(x)}${x.box||x.at?' · '+esc(where(x)):''}</div>
 ${on?`<div class="ex"><p>${esc(tx('mc.w.'+x.kind))}</p>${x.els.length?`<p>${x.els.slice(0,8).map(j=>lk(j)).join('<br>')}${x.els.length>8?`<br><small>${tx('more',{n:x.els.length-8})}</small>`:''}</p>`:''}<div class="btns2"><button data-back="1">${tx('entry.leave')}</button></div></div>`:''}</div></div>`}
const markSwitch=()=>`<label class="mk" title="${tx('mc.markTip')}"><input type="checkbox" data-mk${markOn?' checked':''}>${tx('mc.mark')}</label>`;
function entries(g){const l=LEFT.filter(x=>x.group==g);if(!l.length)return'';const head=`${tx(g=='fix'?'mc.fix':'mc.better')} · ${l.length}`;
 if(g=='fix')return`<div><div class="g">${head}<small>${tx('fix.s')}</small></div>${l.map(entry).join('')}</div>`;
 return`<details id="better"${openBetter?' open':''}><summary>${head}</summary><div class="mcf"><p>${tx('mc.limits',Object.fromEntries(Object.entries(MC.limits).map(([k,v])=>[k,nf(v,k=='area'?1:2)])))}</p><p>${tx('better.g7',{n:ni(MC.g7)})}</p><p>${tx(MC.verticals?'better.how':'better.howNoVert')}</p></div>${l.map(entry).join('')}</details>`}
const info=()=>INFO.length?`<details id="info"${openInfo?' open':''}><summary>${tx('mc.info')} · ${INFO.length}</summary><div class="mcf"><p>${tx('mc.infoTip')}</p></div>${INFO.map(entry).join('')}</details>`:'';
/* above the lists: what could be better is below them, and its marks are in the scene */
const betterBar=()=>{const n=LEFT.filter(x=>x.group=='better').length;return LEFT.length?`<div class="gm">${n?`<button class="lk" data-better>${tx('mc.better')} · ${n}</button>`:'<span></span>'}${markSwitch()}</div>`:''};
function wireEntries(c){$$('[data-mk]',c).forEach(b=>b.onchange=()=>{markOn=b.checked;$$('[data-mk]',c).forEach(x=>x.checked=markOn);drawMarks();draw()});
 const o=$('#info',c);if(o)o.ontoggle=()=>{openInfo=o.open};
 const d=$('#better',c),b=$('[data-better]',c);if(d)d.ontoggle=()=>{openBetter=d.open};if(b)b.onclick=()=>{openBetter=d.open=true;c.scrollTop=d.offsetTop-c.offsetTop};
 $$('.en',c).forEach(r=>r.onclick=ev=>{const b=ev.target.closest('button');if(b&&b.dataset.go){focus(+b.dataset.go);return}if(b){leave();return}if(ev.target.closest('.ex'))return;const i=+r.dataset.i;
  if(SEQ[i].id===cur){leave();return}if(legIso!=null||legOff.size){legIso=null;legOff.clear();legend()}if(mode=='ch'){$('#mode').value='bc';setMode('bc')}showEntry(i)})}
PAGE.onKey=ev=>{if(ev.key=='Escape'&&cur!=null&&sel==null){leave();return true}return false};
/* the sources this page does not have */
const absent=()=>D.missing.length?`<div class="g st_" id="missing">${tx('missing')}<small>${D.missing.map(([k,v])=>esc(tx('missing.'+k,v))).join('<br>')}</small></div>`:'';
function lists(){const tab=$('#todo'),st=tab.scrollTop;
 tab.innerHTML=betterBar()+entries('fix')+GRP.map(g=>{const it=todo.filter(t=>t.g==g[0]);return it.length?`<div><div class="g">${g[1]} · ${it.length}<small>${g[2]}</small></div>`+it.map(t=>`<div class="it${sel==t.e.i?' sel':''}" data-i="${t.e.i}"><b>${esc(t.e.name)}</b>${tag(marksId(t.e))}<span class="m">${esc(t.why)}${t.e.k=='U'&&t.e.sto?' · '+esc(t.e.sto):''}</span></div>`).join('')+'</div>':''}).join('')
  +entries('better')+info()+`<div class="g st_">${tx('audit')}<small>${D.checks.map(c=>esc(c[0])+' '+(c[2]=='PASS'?'ok':c[2]=='WARN'?tx('warn'):esc(c[2]))).join(' · ')}</small></div>`+absent()+chgList();tab.scrollTop=st;wireEntries(tab);
 const ks=Object.keys(marks);$('[data-t=todo]').textContent=tx('tab.todo')+` (${todo.length+LEFT.filter(x=>x.group=='fix').length})`;$('[data-t=marks]').textContent=tx('tab.marks')+` (${ks.length})`;
 const mt=$('#marks'),old=$('#saved')?.textContent||'',foc=document.activeElement?.id=='general';if(foc)return pre();
 mt.innerHTML=(ks.length?ks.map(k=>{const e=byKey[k];return`<div class="it${e&&sel==e.i?' sel':''}" data-i="${e?e.i:''}"><b>${esc(e?e.name:k)}</b><span>${tag(k)}<button class="x" data-del="${esc(k)}" title="${tx('unmark')}">×</button></span><span class="m">${esc(marks[k].text||(e?kind(e):''))}</span></div>`}).join(''):`<div class="empty">${tx('noMarks')}</div>`)
 +`<div class="send"><h4>${tx('general')}</h4><textarea id="general" placeholder="${tx('optional')}">${esc(general)}</textarea><p class="msg">${tx('restApproved',{folder:D.folder})}${stored?'':' '+tx('notStored')}</p><p style="display:flex;gap:6px;margin:8px 0 0"><button class="main" id="exp2">${tx('exportYaml')}</button><button id="copy">${tx('copy')}</button></p><p class="msg" id="saved">${esc(old)}</p><pre id="pv"></pre></div>`;
 pre();$('#general').oninput=ev=>{general=ev.target.value;keep();pre()};$('#exp2').onclick=save;$('#copy').onclick=()=>navigator.clipboard.writeText(yaml()).then(()=>$('#saved').textContent=tx('copied'),()=>$('#saved').textContent=tx('copyFail'))}
function pre(){const p=$('#pv');if(p)p.textContent=yaml()}
for(const id of ['#todo','#marks'])$(id).addEventListener('click',ev=>{const ch=ev.target.closest('[data-ch]');if(ch){goChange(CHG[+ch.dataset.ch]);return}const d=ev.target.closest('[data-del]');if(d){delete marks[d.dataset.del];keep();lists();card();return}const it=ev.target.closest('.it');if(it&&it.dataset.i!=='')focus(+it.dataset.i)});

/* ------------------------------------------------------------------------- search index */
const IDX=[...SP.map(s=>({g:'spaces',t:s.name,s:D.types[s.ty][0]+' · '+D.zones[s.z],go:()=>isolate('sp',s.i),h:s.name.toLowerCase()})),...D.zones.map((z,i)=>({g:'zones',t:z,s:'',go:()=>isolate('z',i),h:z.toLowerCase()})),
 ...E.map(e=>{const g=e.k=='U'?[[e.ids],[e.id],0,e.name]:e.gid||null;return{g:g?'ifc':'surf',t:e.name,s:kind(e)+(g?' · IFC '+g[0][0]:''),ids:g?[...g[0],...g[1]]:[],go:()=>focus(e.i),h:(e.name+' '+(g?g[3]+' '+g[0].join(' ')+' '+g[1].join(' '):'')).toLowerCase(),c:g?g[1].join(' '):''}})];
PAGE.searchGroups=['spaces','zones','ifc','surf'];

/* -------------------------------------------------------------------------- start */
$('#ttl').textContent=(D.phase||D.gate)+' · '+D.revision+' · '+tx('model3d');document.title=$('#ttl').textContent+' · '+D.project;
$('#sub').textContent=tx('sub',{p:D.project,s:ni(SP.length),z:ni(D.zones.length),n:nf(D.north)});$('#sub').title=$('#sub').textContent;
$('#mode').innerHTML=Object.entries(MODES).map(([k,m])=>`<option value="${k}">${m.label}</option>`).join('');$('#mode').onchange=ev=>{setMode(ev.target.value);if(sel!=null)card()};
$('#kN').textContent=Math.min(9,D.stories.length);setMode('bc');cuts();resize();card();lists();showTab('card');setView(fitView(main(),150,34));curView=0;viewLabel();
window.VIEWER={MC,SEQ,showEntry,leave,get cur(){return cur},get marked(){return MK.length},E,hot,inside,D,SP,G,U,nG,proj,getView,fitView,setView,pick,focus,select,visible,yaml,render,onlyStory,get sel(){return sel},get shown(){return shown},get cats(){return cats},get iso(){return iso},get stories(){return stories}};
