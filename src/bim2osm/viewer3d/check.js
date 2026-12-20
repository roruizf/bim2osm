/* check.js: the list of the model check (bim2osm.model_check), one entry per cause, and its marks in the scene; shared by the
   third tab of the editor and the final viewer. The page gives D.check and, if it wants, PAGE.onEntry(x) (an entry is opened; null:
   left) and PAGE.marksOn() (whether the marks may show now). Elements need `sp`, `other` (space index) and SP `name`, `level`. */
const MC=D.check&&D.check.entries?D.check:null,EN_=MC?MC.entries:[],INFO=EN_.filter(x=>x.group=='info'),LEFT=EN_.filter(x=>!x.acc&&x.group!='info'),ACC=EN_.filter(x=>x.acc),SEQ=[...LEFT,...ACC,...INFO];
/* LEFT: what is marked and counted; INFO: only good to know, marked while its entry is open */
const MCOL={fix:'#c4161c',better:'#e08600'},dotOf=x=>x.acc?'#b4bfc4':MCOL[x.group]||'#8b979e';
let cur=null,markOn=true,before=null;
const inEntry={};EN_.forEach(x=>{if(x.kind!='cuts')x.els.forEach(i=>inEntry[i]=x)});
const lvOfName=n=>{const i=D.stories.findIndex(s=>s[0]==n);return i>=0?i:(SP.find(s=>s.edit==n)||{level:0}).level};
const shortN=n=>(D.labels&&D.labels[n])||(n.includes('_')?n.slice(n.indexOf('_')+1):n);  /* after an integration: the final code */
const lvN=n=>D.labels&&D.labels[n]?n.split('_')[0]+' '+D.labels[n]:n.replace('_',' ');  /* storey and room */
const list=a=>a.length<2?a.join(''):tx('mc.and',{a:a.slice(0,-1).join(', '),b:a[a.length-1]});
const some=(a,k=6)=>list(a.length>k?[...a.slice(0,k),tx('mc.more',{n:a.length-k})]:a);
const uniq=a=>[...new Set(a)];
/* storeys: three or more in a row as first–last */
function storeys(st){const ix=st.map(n=>D.stories.findIndex(s=>s[0]==n));return st.length>2&&ix.every((v,k)=>v>=0&&(!k||v==ix[k-1]+1))?st[0]+'–'+st[st.length-1]:list(st)}
const range=(a,b)=>Math.abs(a-b)<.005?nf(a):nf(a)+'–'+nf(b);
const pairTx=x=>{const p=x.pairs[0];return p?`${p.axis} = ${nf(p.c[0],3)} / ${nf(p.c[1],3)}`:''};
function title(x){const k=x.kind=='slant'&&!x.rooms.length?'slant0':x.kind,names=uniq(x.rooms.map(shortN));
 return tx('mc.t.'+k,{st:storeys(x.st),rooms:some(names),d:x.kind=='narrow'?nf(x.d):x.d==null?'':range(x.d,['stack','corner'].includes(x.kind)?x.dmax:x.d),mm:x.d==null?'':nf(x.d*1000,x.d<.001?1:0),pair:pairTx(x),n:x.n,a:x.count?x.count[0]:'',b:x.count?x.count[1]:'',m2:nf(x.m2),msg:x.msg||''})}
function where(x){const out=[];if(x.rooms.length&&!['narrow','cuts','note','overlap','stack','corner'].includes(x.kind))out.push(some(uniq(x.rooms.map(n=>x.st.length==2?lvN(n):shortN(n)))));
 if(x.box)out.push(`x ${range(x.box[0],x.box[2])}, y ${range(x.box[1],x.box[3])}`);else if(x.at)out.push(`x ${nf(x.at[0])}, y ${nf(x.at[1])}`);
 if(x.z.length)out.push('z '+range(x.z[0],x.z[x.z.length-1]));return out.join(' · ')}
const size=x=>x.n?x.n==1?tx('mc.piece1',{m2:nf(x.m2)}):tx('mc.pieces',{n:x.n,m2:nf(x.m2,x.m2>=100?0:2)}):x.m2?tx('mc.area',{m2:nf(x.m2)}):tx('mc.noPieces');
const inIso=s=>iso.k=='z'?SP[s].z==iso.i:s==iso.i;
/* the marks of all the entries, seen through the model */
let MK=[];const MM={},MF={};for(const g in MCOL){MM[g]=fatMat(MCOL[g],1.5);MF[g]=mat({side:T.DoubleSide,transparent:true,depthWrite:false,depthTest:false},.13,MCOL[g],1)}
function drawMarks(){MK.forEach(o=>{scene.remove(o);o.geometry.dispose()});MK=[];if(!markOn||PAGE.marksOn&&!PAGE.marksOn())return;
 for(const g in MCOL){const segs=[],lv=[],pos=[],pl=[];
  for(const x of LEFT)if(x.group==g&&x.id!==cur)for(const i of x.els){const e=E[i];if(iso&&!inIso(e.sp)&&!(e.other!=null&&inIso(e.other)))continue;if(stories&&!stories.has(e.st)&&!(e.other!=null&&stories.has(SP[e.other].level)))continue;
   edgesOf(e).forEach(s=>{segs.push(s);lv.push(lvOf(e))});tris(e).forEach(p=>{pos.push(...p);pl.push(lvOf(e))})}
  if(segs.length){MK.push(add(fatLines(segs,lv,MM[g]),7));MK.push(add(new T.Mesh(G.INT.mk(pos,pl),MF[g]),6))}}}
/* one entry: the storeys around it, cut if useful, its pieces marked */
function showEntry(i){if(i==null)return leave();const x=SEQ[i];if(!x)return;
 if(!before)before={stories:stories&&new Set(stories),iso,L:{...L},ex:explode,op:envOp,cut:$('#cz').value,view:getView()};
 cur=x.id;iso=null;hot.clear();stack.length=0;
 const els=x.els.length?x.els:E.filter(e=>x.rooms.includes(SP[e.sp].name)&&e.t==1).map(e=>e.i),lvs=uniq(x.st.map(lvOfName)),es=els.map(i=>E[i]);
 els.forEach(i=>hot.add(i));sel=null;setEx(0);setOp(1);['x','y'].forEach(c=>{$('#c'+c).value=0});let cut=0,az=x.kind=='cuts'?180:150,el=55,m=14;
 const flat=es.filter(e=>e.t!=0),inner=es.filter(e=>e.t==0&&e.bc=='Surface'),ex=es.filter(e=>e.t==0&&e.bc!='Surface');
 L.env=L.int=L.roof=true;
 if(x.kind=='narrow'||x.kind=='cuts'||!es.length){stories=new Set(x.kind=='cuts'?[Math.max(...lvs)]:lvs.length?[Math.max(...lvs)]:null);PAGE.storyMode(true)}
 else if(flat.length&&x.between){stories=new Set(lvs);const z=Math.max(...flat.map(e=>e.ring[0][2]));cut=BB[2][1]-(z+.9)}
 else if(flat.length)stories=new Set(flat.map(e=>e.st));
 else if(ex.length&&!inner.length){stories=new Set(es.map(e=>e.st));el=24;az=ex[0].az==null?az:(ex[0].az-D.north+28+360)%360}
 else{stories=new Set([Math.min(...es.map(e=>e.st))]);PAGE.storyMode(true);el=58}
 $('#cz').value=Math.max(0,cut);CUT.z.lo=false;cuts();refresh();
 const fitEls=es.filter(e=>stories.has(e.st)||e.other!=null&&stories.has(SP[e.other].level));
 select(null,false);
 if(x.kind=='cuts')fly(fitView(main(),az,60));
 else if(ex.length&&!flat.length&&!inner.length)fly(bestView(ex[0],az,el,m,.6,fitEls));
 else if(fitEls.length)fly(fitView(fitEls,az,el,m,.55));
 else if(x.at){const v=fitView(main(),az,el);v.t=new T.Vector3(x.at[0],x.at[1],D.stories[Math.max(...lvs,0)][1]);v.zoom=Math.max(v.zoom,stage.clientWidth/30);fly(v)}
 if(PAGE.onEntry)PAGE.onEntry(x);const r=$(`.en[data-i="${i}"]`);if(r)r.scrollIntoView({block:'nearest'})}
function leave(){cur=null;hot.clear();if(PAGE.onEntry)PAGE.onEntry(null);if(before){const b=before;before=null;stories=b.stories;iso=b.iso;Object.assign(L,b.L);$('#cz').value=b.cut;cuts();setOp(b.op);setEx(b.ex);refresh();fly(b.view)}select(null,false)}
const at_=()=>SEQ.findIndex(x=>x.id===cur);
function go_(d){if(!SEQ.length)return;const i=at_();showEntry(i<0?(d>0?0:SEQ.length-1):(i+d+SEQ.length)%SEQ.length)}
/* where a small entry is: a ring on it */
function entryPin(){if(cur==null||sel!=null||!hot.size)return;const q=[...hot].flatMap(i=>E[i].vis!==undefined?E[i].ring.map(p=>proj(p[0],p[1],p[2]+lvOf(E[i])*U.uExp.value)):[]),xs=q.map(a=>a[0]),ys=q.map(a=>a[1]),x0=Math.min(...xs),x1=Math.max(...xs),y0=Math.min(...ys),y1=Math.max(...ys);
 if(Math.max(x1-x0,y1-y0)<26){const p=$('#pin');p.style.display='block';p.style.left=(x0+x1)/2+'px';p.style.top=(y0+y1)/2+'px'}}
