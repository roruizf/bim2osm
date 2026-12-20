/* ---------------------------------------------------------------- elements of the preview (bim2osm.preview3d) */
const newell=p=>{let x=0,y=0,z=0;for(let i=0;i<p.length;i++){const a=p[i],b=p[(i+1)%p.length];x+=(a[1]-b[1])*(a[2]+b[2]);y+=(a[2]-b[2])*(a[0]+b[0]);z+=(a[0]-b[0])*(a[1]+b[1])}const l=Math.hypot(x,y,z)||1;return[x/l,y/l,z/l]};
const SP=D.spaces.map((s,i)=>({...s,i,st:s.level,els:[]}));
D.surfaces.forEach(f=>{const e={k:'S',name:SP[f.space].name,t:['Wall','Floor','RoofCeiling'].indexOf(f.type),bc:f.bc,air:f.air,sp:f.space,other:f.other,area:f.area,net:f.area,az:f.az,small:f.small,w:f.width,ring:f.ring};
 if(f.holes){e.polys=[[f.ring,...f.holes]];e.edges=[f.ring,...f.holes].flatMap(r=>r.map((p,i)=>[p,r[(i+1)%r.length]]))}
 e.i=E.length;e.st=SP[f.space].level;e.n=newell(e.ring);e.c=[0,1,2].map(k=>e.ring.reduce((s,p)=>s+p[k],0)/e.ring.length);e.grp2=e.bc=='Surface'?'INT':'ENV';SP[f.space].els.push(e.i);E.push(e)});
nG=E.length;
const ROOMS=D.kind=='rooms';
const typeOf=s=>s.void?'!':s.type||(s.fixed?'^':ROOMS?'?':'o');
const typeName=k=>({'!':tx('unassigned'),'^':tx('vertical'),'?':tx('noType'),'o':tx('storeyVolume')}[k]||k);

/* -------------------------------------------------------------- colour modes */
const tallySp=(o,f)=>{for(const s of SP){const k=f(s);if(o[k]){o[k].n++;o[k].a+=s.area}}};
const types=[...new Set(SP.map(typeOf))].sort((a,b)=>typeName(a)<typeName(b)?-1:1),nStacks=1+Math.max(-1,...SP.map(s=>s.stack??-1));
const MODES={
 bc:{label:tx('mode.bc'),cols:['n','m²'],cats:()=>[['Outdoors',tx('bc.Outdoors'),hex('#6b9ac4')],['Ground',tx('bc.Ground'),hex('#8a6a3f')],['Surface',tx('bc.Surface'),hex('#cdd7b4')],['Air',tx('bc.Air'),hex('#f0b429')]],of:e=>e.air?'Air':e.bc},
 fl:{label:tx('mode.fl'),cols:[tx('col.spaces'),tx('col.floor')],space:1,tally:o=>tallySp(o,s=>String(s.level)),cats:()=>D.stories.map((s,i)=>[String(i),s[0]+' · z '+nf(s[1])+' m',hex(['#46327e','#365c8d','#277f8e','#1fa187','#7dc65a','#f2d33c'][Math.round(i*5/Math.max(1,D.stories.length-1))])]).reverse(),of:e=>String(SP[e.sp].level)},
 ty:{label:tx('mode.ty'),cols:[tx('col.spaces'),tx('col.floor')],space:1,search:types.length>14,tally:o=>tallySp(o,typeOf),cats:()=>types.map((t,i)=>[t,typeName(t),t=='!'?hex('#c4161c'):t=='^'?hex('#8c8c8c'):D.colors[t]?D.colors[t].map(x=>x/255):goldCol(i)]),of:e=>typeOf(SP[e.sp])},
 sk:{label:tx('mode.sk'),cols:[tx('col.spaces'),tx('col.floor')],space:1,tally:o=>tallySp(o,s=>String(s.stack??'-')),cats:()=>[...Array(nStacks).keys()].map(i=>[String(i),tx('stack',{n:i+1,names:[...new Set(SP.filter(s=>s.stack===i).map(s=>D.stories[s.level][0]))].join(' ')}),goldCol(i)]).concat([['-',tx('noStack'),hex('#dfe3e3')]]),of:e=>String(SP[e.sp].stack??'-')},
 sm:{label:tx('mode.sm'),cols:['n','m²'],cats:()=>[['s',tx('small'),hex('#d4006a')],['x',tx('notSmall'),hex('#dfe3e3')]],of:e=>e.small?'s':'x'}};

/* ------------------------------------------------------------------ view state */
const L={env:true,int:true,roof:true,edg:true};
const isRoof=e=>e.t==2;
function visible(e){if(e.cat==null)return false;
 if(iso&&e.sp!=iso.i)return false;
 if(isRoof(e)?!L.roof:!(e.bc=='Surface'?L.int:L.env))return false;
 if(stories&&!stories.has(e.st))return false;
 return legIso!=null?e.cat==legIso:!legOff.has(e.cat)}
const FAC={};E.forEach(e=>{if(e.t==0&&e.bc=='Outdoors'&&e.az!=null){const k=sec4(e.az),f=FAC[k]=FAC[k]||{},a=Math.round(e.az*100)/100;f[a]=(f[a]||0)+e.area}});
const facAz=k=>{const f=FAC[k];return f?+Object.entries(f).sort((a,b)=>b[1]-a[1])[0][0]:SEC.indexOf(k)*90};
const VIEWS_=[[tx('view.iso'),()=>[150,34],tx('view.isoTip')],[tx('view.plan'),()=>[180,89.9],tx('view.planTip')],...SEC.map(k=>[cmp(k),()=>[(facAz(k)-D.north+360)%360,0],tx('view.facade',{s:cmp(k),az:nf(facAz(k)),s8:cmp(sec8(facAz(k)))}),k=='N'])];
function clearFilters(){stories=null;iso=null;legIso=null;legOff.clear();Object.keys(L).forEach(k=>L[k]=true)}

/* ------------------------------------------------------------------------ page hooks of the engine */
const PAGE={groups:{INT:{side:'back',order:0},ENV:{side:'both',order:1,soft:1},OPN:{side:'both',order:2}},
 lines:[['iw','INT',e=>e.t==0,.5,''],['if','INT',e=>e.t==1,.5,'up'],['ic','INT',e=>e.t==2,.5,'down'],['en','ENV',()=>1,.75,''],['op','OPN',()=>1,.75,'']],
 flip:'INT',ghost:'INT',views:VIEWS_,main:v=>v.length?v:E,
 layers:[['env',tx('lay.env')],['int',tx('lay.int')],['roof',tx('lay.roof')],['edg',tx('lay.edg')]],
 storyRow:i=>`z ${nf(D.stories[i][1])} m · ${SP.filter(s=>s.level==i).length} sp.`,
 storyMode:on=>{L.roof=on?false:explode==0;if(on&&stories&&stories.size==1)L.int=true},
 clear:()=>clearFilters(),card:()=>card(),lists:()=>{},
 onPick:hit=>{if(!hit&&cur!=null){toList();return true}hot.clear();if(hit)SP[hit.sp].els.forEach(i=>hot.add(i));select(hit?hit.i:null,false);return true},
 onRefresh:()=>{drawMarks();$('#cnt').textContent=tx('count',{a:ni(shown),b:ni(nG)});$$('#lay input').forEach(x=>x.checked=L[x.dataset.l])}};
