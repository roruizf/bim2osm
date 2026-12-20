/* ---------------------------------------------------------------- elements of the final viewer (bim2osm.viewer) */
const V=i=>[D.v[3*i]/1000,D.v[3*i+1]/1000,D.v[3*i+2]/1000];
const newell=p=>{let x=0,y=0,z=0;for(let i=0;i<p.length;i++){const a=p[i],b=p[(i+1)%p.length];x+=(a[1]-b[1])*(a[2]+b[2]);y+=(a[2]-b[2])*(a[0]+b[0]);z+=(a[0]-b[0])*(a[1]+b[1])}const l=Math.hypot(x,y,z)||1;return[x/l,y/l,z/l]};
const SUBT=['FixedWindow','OperableWindow','GlassDoor','Door','Skylight'],subt=t=>SUBT.includes(t)?tx('sub.'+t):t;
D.S.forEach(a=>E.push({k:'S',name:a[0],t:a[1],bc:a[2],sp:a[3],con:a[4],partner:a[5],area:a[6],net:a[7],az:a[8],ring:a[9].map(V),polys:a[10]?a[10].map(p=>p.map(r=>r.map(V))):0,air:a[11],notes:a[12]||[],tilt:a[13],src:a[14],why:a[15],subs:[]}));
E.forEach(e=>{e.other=e.partner>=0?E[e.partner].sp:null});
const nS=E.length;
D.O.forEach((a,i)=>{const h=E[a[2]];h.subs.push(nS+i);E.push({k:'O',name:a[0],sub:a[1],host:a[2],sp:h.sp,bc:'Outdoors',con:a[3],area:a[4],net:a[4],az:a[5],ring:a[6].map(V),src:a[7],why:a[8],notes:[]})});
D.H.forEach(a=>E.push({k:'H',name:a[0],st:a[1],area:a[2],net:a[2],az:a[3],ring:a[4].map(V),src:a[5],tr:a[6],grp:a[7],why:a[8],notes:[]}));
nG=E.length;
D.U.forEach(a=>E.push({k:'U',name:a[3],id:a[1],ids:a[0],cls:a[2],why:STR['why.'+a[4]]||a[4],roof:a[5],box:a[6]?a[6].map(V):null,sto:a[7],notes:[],ring:[]}));
/* elements of the previous revision that are gone: drawn only in the colour mode "changes" */
if(D.chg){for(const k of 'SOH'){const l=E.filter(e=>e.k==k);D.chg[k].forEach((c,i)=>{l[i].chg=c||['same']})}D.chg.ghost.forEach(a=>E.push({k:'X',was:a[0],name:a[1],area:a[2],net:a[2],st:a[3],ring:a[4].map(V),notes:[],chg:['gone']}))}
const SP=D.spaces.map((a,i)=>({i,name:a[0],st:a[1],level:a[1],ifc:a[7],ty:a[2],z:a[3],area:a[4],vol:a[5],prog:a[6],els:[]}));
E.forEach((e,i)=>{e.i=i;if(e.k=='U'){e.st=e.roof>=0?SP[E[e.roof].sp].st:-1;return}
 if(e.k!='H'&&e.k!='X'){e.st=SP[e.sp].st;SP[e.sp].els.push(i)}
 e.n=newell(e.ring);e.c=[0,1,2].map(k=>e.ring.reduce((s,p)=>s+p[k],0)/e.ring.length);e.gid=e.src>=0?D.src[e.src]:null;
 e.grp2=e.k=='X'?'GHO':e.k=='S'?(e.bc=='Surface'?'INT':'ENV'):e.k=='O'?'OPN':'SHD'});
const MID=(()=>{const p=E.filter(e=>e.k=='S').flatMap(e=>e.ring);return[0,1].map(k=>(Math.min(...p.map(q=>q[k]))+Math.max(...p.map(q=>q[k])))/2)})();
const marksId=e=>e.k=='U'?e.id:e.k=='X'?D.chg.rev+':'+e.name:e.name;
const byKey={};E.forEach(e=>byKey[marksId(e)]=e);

/* ------------------------------------------------------- audit and coverage */
const todo=[];
const noteText=n=>n[0]=='G7'?tx('note.g7',{a:nf(n[1],3),w:nf(n[2],2)}):tx(n[4]=='partial'?'note.covPartial':'note.cov',{id:n[1],name:n[2],a:nf(n[3])});
E.forEach(e=>{if(e.k=='S')e.notes.forEach(n=>{if(n[0]=='G7')todo.push({g:'G7',e,why:noteText(n)})})});
D.src.forEach((s,i)=>{if(s[7]=='partial'||s[7]=='missing')E.forEach(e=>{if(e.src===i&&e.k!='U'){e.rev=true;if(!todo.some(t=>t.src===i))todo.push({g:'COB',e,src:i,why:`IFC ${s[0].join(' ')} · ${s[3]}: ${tx('cov.partialPct',{p:nf(100*s[6],1)})}`})}})});
E.filter(e=>e.k=='U').forEach(e=>todo.push({g:'IFC',e,why:e.why}));
function audit(e){if(e.k=='S')return e.notes.some(n=>n[0]=='G7')?'g7':e.notes.some(n=>n[0]=='COB')?'cob':'ok';
 const s=e.gid&&e.gid[7];if(!s)return'none';return s=='ok'||s=='covered'?'okc':'cob'}

/* -------------------------------------------------------------- colour modes */
const C={shade:hex('#9a93ab'),glass:hex('#c4e7f1')};
const tallySp=(o,k)=>{for(const s of SP){o[s[k]].n++;o[s[k]].a+=s.area}};
const MODES={
 bc:{label:tx('mode.bc'),cols:['n','m²'],cats:()=>[['Outdoors',tx('bc.Outdoors'),hex('#6b9ac4')],['Ground',tx('bc.Ground'),hex('#8a6a3f')],['Surface',tx('bc.Surface'),hex('#cdd7b4')],['Adiabatic',tx('bc.Adiabatic'),hex('#c77fb0')],['Air',tx('bc.Air'),hex('#f0b429')],['O',tx('bc.O'),C.glass],['H',tx('shades'),C.shade]],
  of:e=>e.k=='O'?'O':e.k=='H'?'H':e.air?'Air':e.bc},
 ty:{label:tx('mode.ty'),cols:['n','m²'],cats:()=>[['0',tx('wall'),hex('#d8bd85')],['1',tx('floor'),hex('#8d979c')],['2',tx('roof'),hex('#b4685c')],['FixedWindow',tx('sub.FixedWindow'),C.glass],['GlassDoor',tx('sub.GlassDoor'),hex('#3f93b8')],['Door',tx('sub.Door'),hex('#4d3524')],['H',tx('shade'),C.shade]],
  of:e=>e.k=='O'?e.sub:e.k=='H'?'H':String(e.t)},
 st:{label:tx('mode.st'),cols:[tx('col.spaces'),tx('col.floor')],space:1,tally:o=>tallySp(o,'ty'),cats:()=>D.types.map((t,i)=>[String(i),t[0],t[1].map(x=>x/255)]).concat([['H',tx('shadesN'),hex('#c9c7c0')]]),of:e=>e.k=='H'?'H':String(SP[e.sp].ty)},
 zo:{label:tx('mode.zo'),cols:[tx('col.spaces'),tx('col.floor')],space:1,tally:o=>tallySp(o,'z'),search:1,cats:()=>D.zones.map((z,i)=>[String(i),z,goldCol(i)]).concat([['H',tx('shadesN'),hex('#c9c7c0')]]),of:e=>e.k=='H'?'H':String(SP[e.sp].z)},
 fl:{label:tx('mode.fl'),cols:[tx('col.spaces'),tx('col.floor')],space:1,tally:o=>tallySp(o,'st'),cats:()=>D.stories.map((s,i)=>[String(i),s[0]+' · z '+nf(s[1])+' m',hex(['#46327e','#365c8d','#277f8e','#1fa187','#7dc65a','#f2d33c'][Math.round(i*5/Math.max(1,D.stories.length-1))])]).reverse().concat([['H',tx('shadesN'),hex('#c9c7c0')]]),of:e=>e.k=='H'?'H':String(SP[e.sp].st)},
 au:{label:tx('mode.au'),cols:['n','m²'],cats:()=>[['g7',tx('au.g7'),hex('#d55e00')],['cob',tx('au.cob'),hex('#7b1fa2')],['ok',tx('au.ok'),hex('#d3dade')],['okc',tx('au.okc'),hex('#8fb8cf')],['none',tx('au.none'),hex('#e9dfc3')]],of:audit},
 or:{label:tx('mode.or'),cols:['n','m²'],cats:()=>[['O',tx('or.O'),hex('#2f8fb3')],['H',tx('or.H'),hex('#7f6fb0')],['S',tx('or.S'),hex('#a3b18a')],['x',tx('or.x'),hex('#dcdcd4')]],of:e=>e.gid?e.k:'x'}};
/* a removed element belongs to no other colour mode */
for(const M of Object.values(MODES)){const of=M.of;M.of=e=>e.k=='X'?null:of(e)}
if(D.chg)MODES.ch={label:tx('mode.ch',{r:D.chg.rev}),cols:['n','m²'],cats:()=>[['new',tx('ch.new'),hex('#1b7f5c')],['mod',tx('ch.mod'),hex('#e08a1e')],['gone',tx('ch.gone'),hex('#c2255c')],['same',tx('ch.same'),hex('#dfe3e3')]],of:e=>e.chg[0]};
/* ------------------------------------------------------------------ view state */
const L={env:true,int:true,roof:true,opn:true,shd:true,edg:true};
const isRoof=e=>e.k=='S'&&e.t==2;
function visible(e){if(e.k=='U'||e.cat==null)return false;
 if(e.k=='X'){if(iso||(e.was=='H'&&!L.shd))return false}else if(e.k=='H'){if(!L.shd||iso)return false}else{
  if(iso&&(iso.k=='sp'?e.sp!=iso.i:SP[e.sp].z!=iso.i))return false;
  if(e.k=='O'&&!L.opn)return false;
  const h=e.k=='O'?E[e.host]:e;
  if(isRoof(h)&&!L.roof)return false;
  if(e.k=='S'&&!isRoof(e)&&!(e.bc=='Surface'?L.int:L.env))return false;
  if(e.k=='O'&&!L.env)return false}
 if(stories&&!stories.has(e.st))return false;
 if(legIso!=null?e.cat!=legIso:legOff.has(e.cat))return false;
 return true}

/* facade azimuth of each compass sector: the dominant exterior wall direction (true azimuth) */
const FAC={};E.forEach(e=>{if(e.k=='S'&&e.t==0&&e.bc=='Outdoors'&&e.az!=null){const k=sec4(e.az),f=FAC[k]=FAC[k]||{},a=Math.round(e.az*100)/100;f[a]=(f[a]||0)+e.area}});
const facAz=k=>{const f=FAC[k];return f?+Object.entries(f).sort((a,b)=>b[1]-a[1])[0][0]:SEC.indexOf(k)*90};
const VIEWS_=[[tx('view.iso'),()=>[150,34],tx('view.isoTip')],[tx('view.plan'),()=>[180,89.9],tx('view.planTip')],...SEC.map(k=>[cmp(k),()=>[(facAz(k)-D.north+360)%360,0],tx('view.facade',{s:cmp(k),az:nf(facAz(k)),s8:cmp(sec8(facAz(k)))}),k=='N'])];

/* ------------------------------------------------------------------------ page hooks of the engine */
const PAGE={groups:{INT:{side:'back',order:0},ENV:{side:'both',order:1,soft:1},OPN:{side:'both',order:2,near:1},SHD:{side:'both',order:6,op:.5},GHO:{side:'both',order:7,op:.35,nopick:0}},
 lines:[['iw','INT',e=>e.t==0,.5,''],['if','INT',e=>e.t==1,.5,'up'],['ic','INT',e=>e.t==2,.5,'down'],['en','ENV',()=>1,.75,''],['op','OPN',()=>1,.75,''],['sh','SHD',()=>1,.32,''],['gh','GHO',()=>1,.6,'']],
 flip:'INT',ghost:'INT',views:VIEWS_,
 tint:(e,k)=>e.k=='O'&&MODES[mode].space?mix(k,[1,1,1],.6):k,
 main:v=>{const s=v.filter(e=>e.k!='H'&&e.k!='X');return s.length?s:v},
 layers:[['env',tx('lay.env')],['int',tx('lay.int')],['roof',tx('lay.roof')],['opn',tx('lay.opn')],['shd',tx('lay.shd')],['edg',tx('lay.edg')]],
 storyRow:i=>`z ${nf(D.stories[i][1])} m · ${SP.filter(s=>s.st==i).length} sp.`,
 storyMode:on=>{L.roof=on?false:explode==0;if(on&&stories&&stories.size==1)L.int=true},
 saveAs:'feedback-3d.yaml',marksOn:()=>tabNow=='todo'&&mode!='ch',onTab:()=>{drawMarks();draw()},
 onRender:()=>entryPin(),clear:()=>clearFilters(),card:()=>card(),lists:()=>lists(),
 onRefresh:()=>{drawMarks();$('#cnt').textContent=tx('count',{a:ni(shown),b:ni(nG+(mode=='ch'?D.chg.ghost.length:0))});
  $('#banner').classList.toggle('on',!!iso);$('#banner span').innerHTML=iso?tx('isolated')+' <b>'+esc((iso.k=='sp'?tx('space')+' '+SP[iso.i].name:tx('zone')+' '+D.zones[iso.i]))+'</b>':''}};
