const D=JSON.parse(document.getElementById('data').textContent),TX=JSON.parse(document.getElementById('strings').textContent);
const $=(q,e=document)=>e.querySelector(q),$$=(q,e=document)=>[...e.querySelectorAll(q)];
const tx=(k,v)=>String(TX[k]??k).replace(/\{(\w+)\}/g,(m,n)=>v&&n in v?v[n]:m);
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const KEY='bim2osm-review-'+D.project+'-'+D.gate+'-'+D.revision;
const load=(k,d)=>{try{return JSON.parse(localStorage.getItem(k))??d}catch(e){return d}},store=(k,v)=>{try{localStorage.setItem(k,JSON.stringify(v))}catch(e){}};
const IT={};(D.items||[]).forEach(i=>IT[i.id]=i);const XC={};(D.excluded||[]).forEach(x=>XC[x.id]=x);const FR=D.frames||{};
/* ---- marks of the form fields, kept across reloads; OPS = the decisions recorded on rooms (nothing is computed) */
let S=load(KEY,{}),OPS=load(KEY+'-ops',[]);OPS=Array.isArray(OPS)?OPS.filter(o=>o&&o.action):[];
function keep(){const o={};$$('[data-k]').forEach(i=>{if(i.type=='radio'){if(i.checked)o[i.dataset.k]=i.value}else if(i.value)o[i.dataset.k]=i.value});store(KEY,o);decs()}
$$('[data-k]').forEach(i=>{const v=S[i.dataset.k];if(v!==undefined){if(i.type=='radio')i.checked=(i.value==v);else i.value=v}i.addEventListener('input',keep);i.addEventListener('change',keep)});
function step(s){$$('section').forEach(x=>x.classList.toggle('on',x.id==s));$$('.st').forEach(b=>b.classList.toggle('on',b.dataset.s==s));if(s=='s1')marks();if(s=='s5')summ()}
$$('.st').forEach(b=>b.onclick=()=>step(b.dataset.s));$$('[data-go]').forEach(b=>b.onclick=()=>step(b.dataset.go));
/* ---- plan: storeys, zoom, pan */
const VB={};$$('.plan').forEach(s=>VB[s.dataset.l]=s.dataset.vb.split(' ').map(Number));let lvl=Object.keys(VB)[0],vb=lvl?[...VB[lvl]]:null;
function setvb(){$$('.plan').forEach(s=>s.setAttribute('viewBox',vb.join(' ')));marks()}
function storey(l){lvl=l;vb=[...VB[l]];setvb();clear();$$('.plan').forEach(s=>s.classList.toggle('on',s.dataset.l==l));$$('.lv').forEach(b=>b.classList.toggle('on',b.dataset.l==l));
 $$('.leg').forEach(g=>g.classList.toggle('on',g.dataset.l==l));const b=$('.lv[data-l="'+l+'"]');$('#lvh').textContent=l+' · '+b.querySelector('small').textContent;b.scrollIntoView({block:'nearest',inline:'nearest'});
 if($('#miss'))$('#miss').disabled=!FR[l];filt();excluded();marks()}
$$('.lv').forEach(b=>b.onclick=()=>storey(b.dataset.l));
function filt(){if(!$('#ft'))return;const t=$('#ft').value,r=$('#fr').checked;let n=0;$$('.it').forEach(it=>{const ok=it.dataset.l==lvl&&(!t||it.dataset.t==t)&&(!r||it.dataset.r=='needed');it.style.display=ok?'':'none';n+=ok});$('#cnt').textContent=tx('n_rooms',{n})}
if($('#ft')){$('#ft').onchange=filt;$('#fr').onchange=filt}
const geo=s=>{const r=s.getBoundingClientRect(),sc=Math.min(r.width/vb[2],r.height/vb[3])||1;return{r,sc,ox:(r.width-vb[2]*sc)/2,oy:(r.height-vb[3]*sc)/2}};
const at=(s,e)=>{const g=geo(s);return[vb[0]+(e.clientX-g.r.left-g.ox)/g.sc,vb[1]+(e.clientY-g.r.top-g.oy)/g.sc]};
/* model frame of a storey (m, the frame of the spaces.json polygons) <-> drawing points */
const r2=v=>Math.round(v*100)/100+0,toModel=(l,p)=>[r2(p[0]*FR[l].m_per_pt),r2((FR[l].y0_pt-p[1])*FR[l].m_per_pt)],toPt=(l,m)=>[m[0]/FR[l].m_per_pt,FR[l].y0_pt-m[1]/FR[l].m_per_pt];
let drag=null,moved=false,mdrag=null,placing=false;
const multi=e=>e.ctrlKey||e.metaKey||e.shiftKey;
$$('.plan').forEach(s=>{s.addEventListener('wheel',e=>{e.preventDefault();const[mx,my]=at(s,e),f=e.deltaY<0?1/1.2:1.2;
 vb=[mx-(mx-vb[0])*f,my-(my-vb[1])*f,vb[2]*f,vb[3]*f];setvb()},{passive:false});
 s.addEventListener('mousedown',e=>{if(e.button)return;moved=false;const m=e.target.closest('.mk');if(m){mdrag=OPS.find(o=>o.id==m.dataset.m);return}drag=[e.clientX,e.clientY,[...vb]];if(!placing)s.style.cursor='grabbing'});
 s.addEventListener('click',e=>{if(moved)return;if(placing){place(at(s,e));return}
  const m=e.target.closest('.mk'),x=e.target.closest('.ex'),p=e.target.closest('.rm');
  if(m)pickMark(m.dataset.m);else if(x)pickEx(x.dataset.x,true);else if(p){if(multi(e))toggle(p.dataset.id,true);else pick([p.dataset.id],true)}});
 s.addEventListener('dblclick',e=>{if(e.target.closest('.mk'))return;vb=[...VB[lvl]];setvb()})});
addEventListener('mousemove',e=>{if(mdrag){const s=$('.plan.on');moved=true;mdrag.at=toModel(mdrag.level,at(s,e));marks();return}
 if(!drag)return;const sc=geo($('.plan.on')).sc,dx=e.clientX-drag[0],dy=e.clientY-drag[1];if(Math.abs(dx)+Math.abs(dy)>3)moved=true;if(moved){vb=[drag[2][0]-dx/sc,drag[2][1]-dy/sc,drag[2][2],drag[2][3]];setvb()}});
addEventListener('mouseup',()=>{if(mdrag){if(moved)saveOps();mdrag=null}drag=null;$$('.plan').forEach(s=>s.style.cursor='')});
addEventListener('resize',()=>marks());
if($('#fit'))$('#fit').onclick=()=>{vb=[...VB[lvl]];setvb()};
/* ---- plan: opacity of the room fill (0 = only outlines and labels) */
const fill=$('#fill');if(fill){const set=()=>{document.documentElement.style.setProperty('--fo',fill.value/100);$('#fillv').textContent=fill.value+' %';$('.stage').classList.toggle('nofill',fill.value<20);store(KEY+'-view',{fill:fill.value})};const v=load(KEY+'-view',{}).fill;if(v!==undefined)fill.value=v;fill.oninput=set;set()}
/* ---- selection: one room (card), several rooms (Ctrl/Shift-click, checkboxes), an excluded space, a new marker */
let SEL=[],XSEL=null,MSEL=null,FORM='';
function clear(){SEL=[];XSEL=MSEL=null;FORM='';paint()}
function paint(){$$('.rm,.it').forEach(e=>e.classList.toggle('sel',SEL.includes(e.dataset.id)));$$('.it .pk').forEach(c=>c.checked=SEL.includes(c.dataset.p));
 $$('.ex,.xi').forEach(e=>e.classList.toggle('sel',e.dataset.x==XSEL));$$('.mk').forEach(e=>e.classList.toggle('sel',e.dataset.m==MSEL));card()}
function pick(ids,scroll){SEL=ids;XSEL=MSEL=null;FORM='';paint();if(scroll&&ids.length)reveal(ids[ids.length-1])}
function toggle(id,scroll){const on=SEL.includes(id);pick(on?SEL.filter(i=>i!=id):[...SEL,id],scroll&&!on)}
function reveal(id){tab('list');const it=$('.it[data-id="'+id+'"]');if(!it)return;if(it.style.display=='none'){$('#fr').checked=false;$('#ft').value='';filt()}it.scrollIntoView({block:'center',behavior:'smooth'})}
function pickEx(id,scroll){SEL=[];MSEL=null;XSEL=id;FORM='';if(scroll){tab('exc');const x=$('.xi[data-x="'+CSS.escape(id)+'"]');if(x)x.scrollIntoView({block:'center'})}paint()}
function pickMark(id){SEL=[];XSEL=null;MSEL=id;FORM='';paint()}
$$('.it').forEach(it=>{it.addEventListener('mousedown',e=>{if(multi(e)&&!e.target.matches('select,input'))e.preventDefault()});
 it.addEventListener('click',e=>{if(e.target.matches('.pk')){toggle(it.dataset.id,false);return}if(e.target.matches('select,input,option'))return;if(multi(e))toggle(it.dataset.id,false);else pick([it.dataset.id],false);
  it.scrollIntoView({block:'nearest'})})});
addEventListener('keydown',e=>{if(e.key!='Escape')return;if(placing)setPlacing(false);else if($('#s1.on'))clear()});
function tab(n){if(!$('.tabs'))return;$$('.tabs button').forEach(b=>b.classList.toggle('on',b.dataset.p==n));$$('.pane').forEach(p=>p.classList.toggle('on',p.dataset.p==n))}
$$('.tabs button').forEach(b=>b.onclick=()=>tab(b.dataset.p));
/* ---- the decisions */
const KT=new Set([...(D.types||[]).map(t=>t.type),...(D.items||[]).map(i=>i.type)]);
const typeNames=()=>[...new Set([...KT,...OPS.filter(o=>o.type).map(o=>o.type)])];
function saveOps(){store(KEY+'-ops',OPS);decs();marks();paint()}
function ungroup(id){OPS.forEach(o=>{if(o.rooms)o.rooms=o.rooms.filter(r=>r!=id)});OPS=OPS.filter(o=>!o.rooms||o.rooms.length>1)}
function setOp(o){ /* the last decision on a room replaces the one it contradicts */
 const drop=(id,...as)=>{OPS=OPS.filter(p=>!(p.id==id&&as.includes(p.action)))};
 if(o.action=='change_type')drop(o.id,'change_type','not_a_room');
 if(o.action=='not_a_room'){drop(o.id,'change_type','not_a_room');ungroup(o.id)}
 if(o.action=='is_a_room')drop(o.id,'is_a_room');
 if(o.action=='same_volume'){ /* groups that share a room are one volume */
  OPS.filter(p=>p.action=='same_volume'&&p.rooms.some(r=>o.rooms.includes(r))).forEach(p=>{o.rooms=[...new Set([...p.rooms,...o.rooms])];o.text=o.text||p.text});
  OPS=OPS.filter(p=>!(p.action=='same_volume'&&p.rooms.some(r=>o.rooms.includes(r))));o.rooms.sort();o.rooms.forEach(r=>drop(r,'not_a_room'))}
 OPS.push(o)}
const nm=id=>esc(id)+(IT[id]?' '+esc(IT[id].name):'');
function opText(o){const a='<b>'+tx('a.'+o.action)+'</b>: ';
 if(o.action=='change_type')return a+nm(o.id)+' → '+esc(o.type);
 if(o.action=='same_volume')return a+o.rooms.map(nm).join(' + ')+(o.text?' ('+esc(o.text)+')':'');
 if(o.action=='not_a_room')return a+nm(o.id)+' ('+esc(o.reason)+')';
 if(o.action=='is_a_room')return a+esc(XC[o.id]?XC[o.id].name:o.id)+' · '+esc(o.level)+' → '+esc([o.name,o.type].filter(Boolean).join(', '));
 return a+esc(o.id)+' ['+o.at.map(v=>v.toFixed(2)).join(', ')+'] '+esc([o.type,o.text].filter(Boolean).join(', '))}
/* ---- questions: no option is preselected; the modeller's choice or '' (then the recommended option applies) */
const choice=q=>{const r=$('input[name="'+q.id+'"]:checked');return r?r.value:''};
const unanswered=()=>(D.questions||[]).filter(q=>(q.options||[]).length&&!choice(q)).map(q=>q.id);
let DEC=[];
function decisions(){const out=[],v=(el,fn)=>{if(el){fn(el);el.dispatchEvent(new Event('change'))}};
 $$('select[data-room]').forEach(se=>{const id=se.dataset.room,c=$('input[data-c="'+id+'"]');if(se.value||c.value)out.push({room:1,html:'<b>'+tx('a.'+(se.value||'comment'))+'</b>: '+nm(id)+(c.value?' ('+esc(c.value)+')':''),go:()=>goRoom([id]),undo:()=>{c.value='';v(se,e=>e.value='')}})});
 OPS.forEach(o=>out.push({room:1,op:o,html:opText(o),go:()=>goOp(o),undo:()=>{OPS=OPS.filter(p=>p!==o);if(MSEL==o.id)MSEL=null;saveOps()}}));
 $$('input[data-type]').forEach(i=>{if(i.value)out.push({html:'<b>'+esc(i.dataset.type)+'</b>: '+esc(i.value),go:()=>step('s2'),undo:()=>v(i,e=>e.value='')})});
 (D.questions||[]).forEach(q=>{const c=$('input[data-q="'+q.id+'"]'),r=choice(q);if(r||c.value)out.push({html:'<b>'+esc(q.id)+'</b>: '+(r?esc(r)+(r==q.recommended?' '+esc(tx('recommended')):''):esc(tx('a.comment')))+(c.value?' ('+esc(c.value)+')':''),go:()=>step('s3'),
  undo:()=>{c.value='';$$('input[name="'+q.id+'"]').forEach(i=>i.checked=false);v(c,()=>0)}})});
 $$('input[data-h]').forEach(i=>{if(i.value)out.push({html:'<b>'+esc(i.dataset.n||i.dataset.h)+'</b>: '+esc(i.value),go:()=>step('s4'),undo:()=>v(i,e=>e.value='')})});
 return out}
function goRoom(ids){const r=IT[ids[0]];step('s1');if(!r)return;if(r.level!=lvl)storey(r.level);pick(ids,false);tab('dec')}
function goOp(o){if(o.rooms)return goRoom(o.rooms);if(IT[o.id])return goRoom([o.id]);step('s1');if(o.level!=lvl&&VB[o.level])storey(o.level);if(o.action=='is_a_room'){showEx(true);pickEx(o.id,false)}else pickMark(o.id)}
function decs(){DEC=decisions();const row=d=>'<div class="de go" data-i="'+DEC.indexOf(d)+'"><span>'+d.html+'</span><button class="un">'+tx('remove')+'</button></div>';
 const rm=DEC.filter(d=>d.room);if($('#dec'))$('#dec').innerHTML=rm.map(row).join('')||'<div class="none">'+tx('no_decisions')+'</div>';if($('#nd'))$('#nd').textContent=rm.length;$('#decs').innerHTML=DEC.map(row).join('');
 const tag={};OPS.forEach(o=>(o.rooms||[o.id]).forEach(id=>(tag[id]=tag[id]||[]).push(o.action=='change_type'?'→ '+o.type:tx('a.'+o.action))));
 $$('.it').forEach(it=>{const t=$('.tag',it),l=tag[it.dataset.id]||[];t.textContent=l.join(' · ');t.classList.toggle('on',!!l.length);it.classList.toggle('mark',!!$('select',it).value)});
 $$('.ex').forEach(e=>e.classList.toggle('dec',!!tag[e.dataset.x]));excluded();if($('#s5.on'))summ()}
document.addEventListener('click',e=>{const b=e.target.closest('.de');if(!b||b.dataset.i===undefined)return;const d=DEC[+b.dataset.i];if(!d)return;if(e.target.closest('.un')){d.undo();decs();paint()}else if(b.classList.contains('go'))d.go()});
/* ---- excluded IFC spaces: off by default */
function showEx(on){const st=$('.stage');if(!st||!$('#exb'))return;$('#exb').checked=on;st.classList.toggle('showex',on);$('.tabs [data-p="exc"]').hidden=!on}
if($('#exb'))$('#exb').onchange=e=>{showEx(e.target.checked);if(e.target.checked)tab('exc');else{if($('.pane[data-p="exc"].on'))tab('list');if(XSEL)clear()}};
function excluded(){const box=$('#exl');if(!box)return;const g={};(D.excluded||[]).forEach(x=>{if(x.level==lvl)(g[x.group]=g[x.group]||[]).push(x)});
 $('#nx').textContent=(D.excluded||[]).filter(x=>x.level==lvl).length;
 box.innerHTML=Object.keys(g).sort((a,b)=>g[b].length-g[a].length).map(k=>'<div class="grp">'+esc(k)+' ('+g[k].length+')</div>'+g[k].map(x=>{const o=OPS.find(o=>o.id==x.id);return'<div class="xi'+(x.id==XSEL?' sel':'')+'" data-x="'+esc(x.id)+'"><span>'+esc(x.name)+(o?'<small>→ '+esc(o.type)+'</small>':'')+'</span><span class="a">'+esc(x.area)+' m²</span></div>'}).join('')).join('')||'<div class="none">'+tx('no_excluded')+'</div>';
 $$('.xi',box).forEach(x=>x.onclick=()=>pickEx(x.dataset.x,false))}
/* ---- a room is missing here: numbered markers, coordinates in the model frame */
function setPlacing(on){placing=on;$('.stage').classList.toggle('placing',on);$('#miss').classList.toggle('on',on)}
if($('#miss'))$('#miss').onclick=()=>setPlacing(!placing);
function place(p){setPlacing(false);if(!FR[lvl])return;const n=Math.max(0,...OPS.filter(o=>o.action=='missing_room'&&o.level==lvl).map(o=>+o.id.split('-').pop()))+1;
 const o={id:'NEW-'+lvl+'-'+n,action:'missing_room',level:lvl,at:toModel(lvl,p)};OPS.push(o);saveOps();pickMark(o.id)}
function marks(){$$('.plan').forEach(s=>{let g=$('.mks',s);if(!g){g=document.createElementNS('http://www.w3.org/2000/svg','g');g.setAttribute('class','mks');s.appendChild(g)}
 const k=s.dataset.l==lvl?1/geo(s).sc:1;g.innerHTML=OPS.filter(o=>o.action=='missing_room'&&o.level==s.dataset.l&&FR[o.level]).map(o=>{const[x,y]=toPt(o.level,o.at);
  return'<g class="mk'+(o.id==MSEL?' sel':'')+'" data-m="'+esc(o.id)+'" transform="translate('+x+' '+y+') scale('+k+')"><title>'+esc([o.id,o.type,o.text].filter(Boolean).join(' · '))+'</title><circle r="11"/><text y="4">'+esc(o.id.split('-').pop())+'</text></g>'}).join('')})}
/* ---- the card: what is selected and what can be recorded on it */
const picker=(v,d)=>'<select class="tp"><option value="">'+tx('choose_type')+'</option>'+typeNames().map(t=>'<option'+(t==v?' selected':'')+'>'+esc(t)+'</option>').join('')+'<option value="+">'+tx('new_type')+'</option></select><div class="new"><input class="tn" placeholder="'+tx('new_type_name')+'"><input class="td" placeholder="'+tx('new_type_def')+'"></div>';
const defOf=t=>{const o=OPS.find(o=>o.type==t&&o.definition);return o?o.definition:''};
function typed(f){const s=$('.tp',f).value;if(s!='+')return s?{type:s,definition:defOf(s)}:null;const n=$('.tn',f).value.trim();if(!n)return null;return{type:n,definition:KT.has(n)?'':$('.td',f).value.trim()}}
const withType=(o,t)=>{if(t){o.type=t.type;if(t.definition)o.definition=t.definition}return o};
function card(){const c=$('#card');if(!c)return;const note=$('.note'),put=h=>{c.innerHTML='<button class="x" title="'+tx('close')+'">×</button>'+h;c.style.display='block';note.style.display='none';c.querySelector('.x').onclick=clear};
 const dec=ids=>{const l=DEC.map((d,i)=>[d,i]).filter(([d])=>d.op&&(d.op.rooms||[d.op.id]).some(r=>ids.includes(r)));return l.length?'<div class="done">'+l.map(([d,i])=>'<div class="de" data-i="'+i+'"><span>'+d.html+'</span><button class="un">'+tx('remove')+'</button></div>').join('')+'</div>':''};
 if(SEL.length){const r=IT[SEL[0]],one=SEL.length==1;if(!r){c.style.display='none';return}
  const b=(k,t)=>'<button data-f="'+k+'"'+(FORM==k?' class="on"':'')+'>'+tx(t)+'</button>';
  put((one?'<h3>'+esc(r.name)+'</h3><div class="sub">'+esc(r.id)+(r.unit?' · '+esc(r.unit):'')+'</div>'
   :'<h3>'+tx('n_selected',{n:SEL.length})+'</h3><div class="names">'+SEL.map(i=>nm(i)+' · '+esc(IT[i].type)).join('<br>')+'</div>')
   +dec(SEL)+'<div class="btns">'+b('type','b.type')+(one?'':b('same','b.same'))+b('not','b.not')+'</div>'
   +(FORM=='type'?'<div class="form">'+picker()+'<button class="go">'+tx('record')+'</button></div>':FORM=='same'?'<div class="form"><p>'+tx('same_help')+'</p><input class="tt" placeholder="'+tx('ph.note')+'"><button class="go">'+tx('record')+'</button></div>'
    :FORM=='not'?'<div class="form"><input class="tt" placeholder="'+tx('ph.reason')+'"><button class="go">'+tx('record')+'</button></div>':'')
   +(one?(FORM?'':(r.check?'<div class="ck"><b>'+tx('what_to_check')+'</b><p>'+esc(r.check)+'</p></div>':'<div class="sub">'+tx('nothing_to_check')+'</div>')
   +'<dl><dt>'+tx('room_type')+'</dt><dd><b>'+esc(r.type)+'</b></dd><dt>'+tx('net_area')+'</dt><dd>'+esc(r.area)+' m²</dd>'+(r.fields||[]).map(kv=>'<dt>'+esc(kv[0])+'</dt><dd>'+esc(kv[1])+'</dd>').join('')+'</dl>'):''));
  $$('[data-f]',c).forEach(x=>x.onclick=()=>{FORM=FORM==x.dataset.f?'':x.dataset.f;card();const f=$('.form',c);if(f)f.scrollIntoView({block:'nearest'})});
  const f=$('.form',c);if(f)form(f,()=>{const ids=[...SEL];if(FORM=='type'){const t=typed(f);ids.forEach(id=>setOp(withType({id,action:'change_type'},t)))}
   else if(FORM=='same'){const t=$('.tt',f).value.trim();setOp({action:'same_volume',level:r.level,rooms:ids,...(t?{text:t}:{})})}
   else ids.forEach(id=>setOp({id,action:'not_a_room',reason:$('.tt',f).value.trim()}));FORM='';saveOps()},()=>FORM=='type'?!!typed(f):FORM=='not'?!!$('.tt',f).value.trim():true);return}
 if(XSEL&&XC[XSEL]){const x=XC[XSEL],o=OPS.find(o=>o.id==XSEL);
  put('<h3>'+esc(x.name)+'</h3><div class="sub">'+tx('excluded_space')+' · '+esc(x.level)+' · '+esc(x.area)+' m²</div><div class="ck"><b>'+tx('reason')+'</b><p>'+esc(x.reason)+'</p></div><dl><dt>GUID</dt><dd>'+esc(x.id)+'</dd></dl>'+dec([XSEL])
   +'<div class="btns"><button data-f="is"'+(FORM=='is'?' class="on"':'')+'>'+tx('b.is')+'</button></div>'+(FORM=='is'?'<div class="form">'+picker(o&&o.type)+'<input class="tt" placeholder="'+tx('ph.name')+'"><button class="go">'+tx('record')+'</button></div>':''));
  $('[data-f]',c).onclick=()=>{FORM=FORM?'':'is';card();const f=$('.form',c);if(f)f.scrollIntoView({block:'nearest'})};const f=$('.form',c);
  if(f)form(f,()=>{const n=$('.tt',f).value.trim(),op={id:x.id,action:'is_a_room',level:x.level};withType(op,typed(f));if(n)op.name=n;setOp(op);FORM='';saveOps()},()=>!!typed(f));return}
 const m=MSEL&&OPS.find(o=>o.id==MSEL);if(m){put('<h3>'+esc(m.id)+'</h3><div class="sub">'+tx('missing_at',{l:esc(m.level),x:m.at[0].toFixed(2),y:m.at[1].toFixed(2)})+'</div><div class="form">'+picker(m.type)+'<input class="tt" placeholder="'+tx('ph.note')+'" value="'+esc(m.text||'')+'"></div><div class="btns"><button class="del">'+tx('remove')+'</button></div>');
  const f=$('.form',c),upd=()=>{const t=typed(f);delete m.type;delete m.definition;delete m.text;withType(m,t);const n=$('.tt',f).value.trim();if(n)m.text=n;store(KEY+'-ops',OPS);decs();marks()};form(f,null,null,upd);
  $('.del',c).onclick=()=>{OPS=OPS.filter(o=>o!==m);MSEL=null;saveOps()};return}
 c.style.display='none';note.style.display=''}
function form(f,done,valid,live){const go=$('.go',f),chk=()=>{const n=$('.new',f);if(n)n.classList.toggle('on',$('.tp',f).value=='+');if(go)go.disabled=!valid();if(live)live()};
 $$('input,select',f).forEach(i=>{i.addEventListener('input',chk);i.addEventListener('keydown',e=>{if(e.key=='Enter'&&go&&!go.disabled)go.click()})});if(go){go.onclick=done;go.disabled=!valid()}}
/* ---- feedback.yaml: the same keys and the same order for every page language */
const Y=s=>JSON.stringify(String(s));
function opYaml(o){const l=[];if(o.id)l.push('id: '+(o.action=='is_a_room'?Y(o.id):o.id));l.push('action: '+o.action);if(o.level)l.push('level: '+o.level);if(o.rooms)l.push('rooms: ['+o.rooms.join(', ')+']');if(o.at)l.push('at: ['+o.at.map(v=>v.toFixed(2)).join(', ')+']');
 ['type','definition','name','reason','text'].forEach(k=>{if(o[k])l.push(k+': '+Y(o[k]))});return'  - '+l.join('\n    ')+'\n'}
function yaml(){let s='# feedback of '+(D.phase||D.gate)+' · '+D.revision+' ('+D.project+'), exported from review.html\n'+(D.phase_number?'phase: '+D.phase_number:'gate: '+D.gate)+'\nrevision: '+D.revision+'\napprove_rest: true\n';
 const g=$('#general').value;if(g)s+='general: '+Y(g)+'\n';s+='items:\n';let n=0;
 $$('select[data-room]').forEach(se=>{const id=se.dataset.room,c=$('input[data-c="'+id+'"]').value;if(se.value||c){n++;s+='  - id: '+id+'\n    action: '+(se.value||'comment')+'\n'+(c?'    text: '+Y(c)+'\n':'')}});
 $$('input[data-type]').forEach(i=>{if(i.value){n++;s+='  - type: '+Y(i.dataset.type)+'\n    action: comment\n    text: '+Y(i.value)+'\n'}});
 (D.questions||[]).forEach(q=>{const ch=choice(q),c=$('input[data-q="'+q.id+'"]').value;if(!ch&&!c)return;n++;  // untouched: no item
  s+='  - id: '+q.id+'\n    action: '+(ch?'answer\n    choice: '+ch+(ch==q.recommended?'  # recommended':''):'comment')+'\n'+(c?'    text: '+Y(c)+'\n':'')});
 $$('input[data-h]').forEach(i=>{if(i.value){n++;s+='  - id: '+i.dataset.h+'\n    action: comment\n    text: '+Y(i.value)+'\n'}});
 OPS.forEach(o=>{n++;s+=opYaml(o)});
 if(!n)s+='  []\n';return s}
function summ(){const ids=new Set($$('select[data-room]').filter(s=>s.value||$('input[data-c="'+s.dataset.room+'"]').value).map(s=>s.dataset.room));OPS.forEach(o=>(o.rooms||[o.id]).forEach(i=>{if(IT[i])ids.add(i)}));const ch=ids.size;
 const qd=(D.questions||[]).filter(q=>choice(q)).map(q=>q.id+' '+choice(q)),qn=unanswered();
 const hc=$$('input[data-h]').filter(i=>i.value).length,tc=$$('input[data-type]').filter(i=>i.value).length,b=v=>'<b>'+v+'</b>';
 const parts=[];  // only what this page has: a phase 1 page has no rooms nor room types
 if((D.items||[]).length)parts.push(tx('summary_rooms',{ch:b(ch),rest:(D.items||[]).length-ch}));
 if($$('input[data-type]').length)parts.push(tx('summary_types',{tc:b(tc)}));
 if((D.questions||[]).length)parts.push(tx('summary_questions',{qd:b(qd.join(', ')||tx('none'))}));
 if($$('input[data-h]').length)parts.push(D.confirm&&!hc?tx('summary_confirmed'):tx('summary_comments',{hc:b(hc)}));
 $('#sum').innerHTML=(parts.length?parts.join(' · ')+'.':'')+(OPS.length?' '+tx('summary_ops',{n:b(OPS.length)}):'')+(qn.length?' '+tx('summary_unanswered',{ids:b(qn.join(', '))}):'');$('#pv').textContent=yaml()}
async function save(){const txt=yaml();
 if(window.showSaveFilePicker){try{const h=await showSaveFilePicker({suggestedName:'feedback.yaml',types:[{description:'YAML',accept:{'text/yaml':['.yaml']}}]});
  const w=await h.createWritable();await w.write(txt);await w.close();$('#saved').textContent=tx('saved',{folder:D.folder});return}catch(e){if(e.name=='AbortError')return}}
 const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([txt],{type:'text/yaml'}));a.download='feedback.yaml';a.click();
 $('#saved').textContent=tx('downloaded',{folder:D.folder})}
$$('.export').forEach(b=>b.onclick=save);$('#copy').onclick=()=>navigator.clipboard.writeText(yaml()).then(()=>{$('#saved').textContent=tx('copied')});
$('#general').addEventListener('input',()=>summ());
const v3=$('.v3d');if(v3&&!/\/revisions\/r(?:ev-)?\d+\/[^/]*$/.test(location.pathname))v3.href=v3.dataset.top;
decs();if(lvl)storey(lvl);step('s0');
document.addEventListener('click',e=>{const f=e.target.closest('.ctx figure');if(f)f.classList.toggle('big')});  // package image: full width and back
