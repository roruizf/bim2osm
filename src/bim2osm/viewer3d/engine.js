/* engine.js: the 3D scene shared by the viewer and the reviewers (three.js r160). A page defines, before this file:
   E, nG (elements: k, i, st, grp2, and either ring+n[+polys] or faces [{n, polys}] + edges [[a, b]]), MODES, visible(e), L (layers),
   and PAGE = {groups: {key: {side, order, op, depth}}, lines: [[key, group, filter, opacity, 'up'|'down'|'']], layers: [[key, label]],
   flip: group whose faces are seen from behind, main(), card(), lists(), onRender(v), onRefresh(), clear(), storyRow(i)}. */
/* ------------------------------------------------------------------ colour modes and legend */
function setMode(m){mode=m;legIso=null;legOff=new Set();const M=MODES[m];cats=M.cats().map(c=>({key:c[0],label:c[1],col:c[2],n:0,a:0}));catOf=Object.fromEntries(cats.map(c=>[c.key,c]));
 for(const e of E){if(!e.grp2)continue;const k=M.of(e);if(k==null){e.cat=null;continue}if(!catOf[k])cats.push(catOf[k]={key:k,label:k,col:hex('#bbbbbb'),n:0,a:0});e.cat=k;if(M.counts?M.counts(e):!M.tally||e.k=='H'){catOf[k].n++;catOf[k].a+=e.area}}
 if(M.tally)M.tally(catOf)
 $('#lq').style.display=M.search?'block':'none';$('#lq').value='';$('#lh1').textContent=M.cols[0];$('#lh2').textContent=M.cols[1];paint();legend();refresh()}
const EYE='<svg viewBox="0 0 16 16"><path d="M1.5 8S4 3.5 8 3.5 14.5 8 14.5 8 12 12.5 8 12.5 1.5 8 1.5 8Z"/><circle class="p" cx="8" cy="8" r="1.9"/></svg>';
function legend(){const f=$('#lq').value.trim().toLowerCase();
 $('#leg').innerHTML=cats.filter(c=>!f||c.label.toLowerCase().includes(f)).map(c=>`<div class="lr${legIso==c.key?' iso':''}${legOff.has(c.key)||(legIso!=null&&legIso!=c.key)?' off':''}${c.n?'':' zero'}" data-c="${esc(c.key)}" title="${tx('legend.isolate')}"><i style="background:${css(c.col)}"></i><span class="n">${esc(c.label)}</span><span class="c">${ni(c.n)}</span><span class="a">${nf(c.a,c.a>=1000?0:1)}</span><button class="eye" title="${tx('legend.hide')}">${EYE}</button></div>`).join('')||`<p class="msg">${tx('legend.none')}</p>`;
 $('#legall').disabled=legIso==null&&!legOff.size}
$('#leg').onclick=ev=>{const r=ev.target.closest('.lr');if(!r||r.classList.contains('zero'))return;const k=r.dataset.c;
 if(ev.target.closest('.eye')){if(legIso!=null){cats.forEach(c=>{if(c.key!=legIso)legOff.add(c.key)});legIso=null}legOff.has(k)?legOff.delete(k):legOff.add(k)}
 else{legIso=legIso==k?null:k;legOff.clear()}legend();refresh()};
$('#legall').onclick=()=>{legIso=null;legOff.clear();legend();refresh()};
$('#lq').oninput=legend;

/* ----------------------------------------------------------------------- scene */
const stage=$('#stage');let R;
try{R=new T.WebGLRenderer({antialias:true,powerPreference:'high-performance'})}catch(err){stage.insertAdjacentHTML('beforeend',`<p class="empty">${tx('webgl')}</p>`);throw err}
R.outputColorSpace=T.LinearSRGBColorSpace;R.setClearColor('#f6f7f5');R.setPixelRatio(Math.min(devicePixelRatio,2));stage.prepend(R.domElement);
const scene=new T.Scene(),cam=new T.OrthographicCamera(-1,1,1,-1,1,1400);cam.up.set(0,0,1);cam.position.set(0,-500,300);
const RAD=600,ctl=new OrbitControls(cam,R.domElement);ctl.zoomToCursor=true;ctl.enableDamping=false;ctl.mouseButtons={LEFT:T.MOUSE.ROTATE,MIDDLE:T.MOUSE.ROTATE,RIGHT:T.MOUSE.PAN};ctl.minZoom=1;ctl.maxZoom=4000;
const U={uExp:{value:0},uLo:{value:new T.Vector3(-1e5,-1e5,-1e5)},uHi:{value:new T.Vector3(1e5,1e5,1e5)}};
const VS='attribute vec3 col;attribute float lvl;uniform float uExp;varying vec3 vC;varying vec3 vP;void main(){vP=position;vC=col;gl_Position=projectionMatrix*modelViewMatrix*vec4(position+vec3(0.,0.,lvl*uExp),1.);}';
const FS='uniform float uOp;uniform vec3 uLo;uniform vec3 uHi;uniform vec3 uTint;uniform float uMix;varying vec3 vC;varying vec3 vP;void main(){if(any(lessThan(vP,uLo))||any(greaterThan(vP,uHi)))discard;gl_FragColor=vec4(mix(vC,uTint,uMix),uOp);}';
function mat(o={},op=1,tint='#1f2b32',mixv=0){return new T.ShaderMaterial({vertexShader:VS,fragmentShader:FS,uniforms:{...U,uOp:{value:op},uTint:{value:new T.Vector3(...hex(tint))},uMix:{value:mixv}},...o})}
const fill={polygonOffset:true,polygonOffsetFactor:1,polygonOffsetUnits:2};
const cr3=(a,b)=>[a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0]],dt3=(a,b)=>a[0]*b[0]+a[1]*b[1]+a[2]*b[2];
function trisOf(polys,n,out){const ref=Math.abs(n[2])<.9?[0,0,1]:[1,0,0],u0=cr3(ref,n),l=Math.hypot(...u0),u=u0.map(x=>x/l),v=cr3(n,u),o=polys[0][0][0];
 for(const poly of polys){const rs=poly.map(r=>r.map(p=>{const d=[p[0]-o[0],p[1]-o[1],p[2]-o[2]];return new T.Vector2(dt3(d,u),dt3(d,v))})),pts=poly.flat();
  for(const f of T.ShapeUtils.triangulateShape(rs[0],rs.slice(1))){const [a,b,c]=f.map(i=>pts[i]);const w=cr3([b[0]-a[0],b[1]-a[1],b[2]-a[2]],[c[0]-a[0],c[1]-a[1],c[2]-a[2]]);
   dt3(w,n)>=0?out.push(a,b,c):out.push(a,c,b);out.nor.push(n)}}}
/* triangles of an element (list of points; .nor = one normal per triangle) */
function tris(e){const out=[];out.nor=[];if(e.faces)e.faces.forEach(f=>trisOf(f.polys,f.n,out));else trisOf(e.polys||[[e.ring]],e.n,out);return out}
const edgesOf=e=>e.edges||e.ring.map((p,i)=>[p,e.ring[(i+1)%e.ring.length]]);
/* storey used for the vertical separation: -1 counts as the lowest */
const lvOf=e=>e.st>=0?e.st:0;
const G={};
for(const g of Object.keys(PAGE.groups)){const els=E.filter(e=>e.grp2==g),pos=[],lv=[],own=[],ep=[],el=[],nor=[];
 els.forEach(e=>{const t=tris(e);e.t0=pos.length/3;e.tn=t.length;t.forEach(p=>{pos.push(...p);lv.push(lvOf(e));own.push(e.i)});nor.push(...t.nor);
  const ed=edgesOf(e);e.e0=ep.length/3;ed.forEach(([a,b])=>{ep.push(...a,...b);el.push(lvOf(e),lvOf(e))});e.en=ed.length*2});
 const mk=(p,l)=>{const b=new T.BufferGeometry();b.setAttribute('position',new T.Float32BufferAttribute(p,3));b.setAttribute('lvl',new T.Float32BufferAttribute(l,1));b.setAttribute('col',new T.Float32BufferAttribute(new Float32Array(p.length),3));return b};
 G[g]={els,geo:mk(pos,lv),own,pos,ep,el,mk,nor}}
const add=(m,o)=>{m.frustumCulled=false;m.renderOrder=o;scene.add(m);return m};
const SIDE={back:T.BackSide,front:T.FrontSide,both:T.DoubleSide},M={};
for(const [g,o] of Object.entries(PAGE.groups)){M[g]=mat({side:SIDE[o.side],...(o.op<1?{transparent:true,depthWrite:false}:{}),...fill},o.op??1);G[g].mesh=add(new T.Mesh(G[g].geo,M[g]),o.order)}
/* near faces of an isolated group, faint */
let ghost=null;if(PAGE.ghost){M.IGH=mat({side:T.FrontSide,transparent:true,depthWrite:false},.1);ghost=add(new T.Mesh(G[PAGE.ghost].geo,M.IGH),5);ghost.visible=false}
/* edges: own objects where they are drawn only from the side their face is seen from ('up' = camera above) */
const LN={};for(const [k,g,f,op,when] of PAGE.lines){
 const geo=G[g].mk(G[g].ep,G[g].el);LN[k]={g,f,op,when,m:mat({transparent:true,depthWrite:false},op,'#1c272d',1),geo};LN[k].o=add(new T.LineSegments(geo,LN[k].m),4)}
const SUN=(()=>{const a=[.45,-.5,.74],l=Math.hypot(...a);return a.map(x=>x/l)})();
function paint(){for(const g in G){const c=G[g].geo.attributes.col,nr=G[g].nor;for(const e of G[g].els){if(e.cat==null)continue;let k=catOf[e.cat].col;if(PAGE.tint)k=PAGE.tint(e,k);
  const s=g==PAGE.flip?-1:1;for(let i=e.t0;i<e.t0+e.tn;i+=3){const n=nr[i/3],f=.89+.11*dt3(n,SUN)*s;for(let q=i;q<i+3;q++)c.setXYZ(q,Math.min(1,k[0]*f),Math.min(1,k[1]*f),Math.min(1,k[2]*f))}}c.needsUpdate=true}}
let shown=0;
function refresh(){shown=0;for(const g in G){const ix=[];for(const e of G[g].els){e.vis=visible(e);if(e.vis){shown++;for(let i=0;i<e.tn;i++)ix.push(e.t0+i)}}G[g].geo.setIndex(ix)}
 for(const k in LN){const l=LN[k],ix=[];for(const e of G[l.g].els)if(e.vis&&l.f(e))for(let i=0;i<e.en;i++)ix.push(e.e0+i);l.geo.setIndex(ix)}
 if(ghost)ghost.visible=!!iso;
 $$('#sts .st').forEach(x=>{const on=stories&&stories.has(+x.dataset.s);x.classList.toggle('on',!!on);$('input',x).checked=!stories||on});
 $('#stall').classList.toggle('on',!stories);$$('#lay input').forEach(x=>x.checked=L[x.dataset.l]);
 PAGE.onRefresh();
 highlight();draw()}

/* -------------------------------------------------------------------- selection */
const SM=mat({side:T.DoubleSide,transparent:true,depthWrite:false,polygonOffset:true,polygonOffsetFactor:-1,polygonOffsetUnits:-2},.55,'#e8107c',1),SX=mat({side:T.DoubleSide,transparent:true,depthWrite:false,depthTest:false},.14,'#e8107c',1);
const FL=new T.ShaderMaterial({transparent:true,depthTest:false,depthWrite:false,side:T.DoubleSide,uniforms:{uExp:U.uExp,uRes:{value:new T.Vector2(1,1)},uW:{value:3},uCol:{value:new T.Vector3(.83,0,.42)}},
 vertexShader:'attribute vec3 other;attribute float side;attribute float lvl;uniform float uExp;uniform vec2 uRes;uniform float uW;void main(){vec3 d=vec3(0.,0.,lvl*uExp);mat4 m=projectionMatrix*modelViewMatrix;vec4 a=m*vec4(position+d,1.),b=m*vec4(other+d,1.);vec2 t=(b.xy-a.xy)*uRes;float l=length(t);t=l>0.?t/l:vec2(1.,0.);vec2 o=vec2(-t.y,t.x)*side*uW-t*uW*.5;a.xy+=o/uRes;gl_Position=a;}',
 fragmentShader:'uniform vec3 uCol;void main(){gl_FragColor=vec4(uCol,1.);}'});
const fatMat=(c,w)=>{const m=FL.clone();m.uniforms={...FL.uniforms,uW:{value:w},uCol:{value:new T.Vector3(...hex(c))}};return m};
/* thick lines seen through everything: segs [[a, b]], one storey index per segment for the vertical separation */
function fatLines(segs,lvs,material){const p=[],o=[],s=[],l=[],ix=[];segs.forEach(([a,b],i)=>{const lv=lvs[i];p.push(...a,...a,...b,...b);o.push(...b,...b,...a,...a);s.push(1,-1,-1,1);l.push(lv,lv,lv,lv);const k=4*i;ix.push(k,k+1,k+2,k+1,k+3,k+2)});
 const g=new T.BufferGeometry();g.setAttribute('position',new T.Float32BufferAttribute(p,3));g.setAttribute('other',new T.Float32BufferAttribute(o,3));g.setAttribute('side',new T.Float32BufferAttribute(s,1));g.setAttribute('lvl',new T.Float32BufferAttribute(l,1));g.setIndex(ix);return new T.Mesh(g,material)}
let hl=[];const FM=fatMat('#d4006a',3);
function highlight(){hl.forEach(o=>{scene.remove(o);o.geometry.dispose()});hl=[];const list=[...(sel!=null?[sel]:[]),...[...hot].filter(i=>i!==sel)],pos=[],lv=[],segs=[],sl=[];
 SM.uniforms.uOp.value=planMode?.22:sel!=null?.55:.36;
 for(const i of list){const e=E[i],v=lvOf(e);if(planMode&&stories&&!stories.has(e.st))continue;if(e.box){const [a,b]=e.box,c=i=>[i&1?b[0]:a[0],i&2?b[1]:a[1],i&4?b[2]:a[2]];for(let i=0;i<8;i++)for(const j of [1,2,4])if(!(i&j)){segs.push([c(i),c(i|j)]);sl.push(v)}}
  else if(e.grp2){tris(e).forEach(p=>{pos.push(...p);lv.push(v)});edgesOf(e).forEach(s=>{segs.push(s);sl.push(v)})}}
 if(pos.length){const g=G[Object.keys(G)[0]].mk(pos,lv);hl.push(add(new T.Mesh(g,SM),8),add(new T.Mesh(g.clone(),SX),9))}
 if(segs.length)hl.push(add(fatLines(segs,sl,FM),10))}
const pts=e=>e.box||e.pts||e.ring||[];
function select(i,tab=true){sel=i;highlight();PAGE.card();PAGE.lists();if(tab)showTab('card');draw()}

/* ------------------------------------------------------------------------ camera */
function getView(){const d=cam.position.clone().sub(ctl.target);const el=Math.asin(Math.max(-1,Math.min(1,d.z/d.length())))/toRad;return{az:(Math.atan2(d.x,d.y)/toRad+360)%360,el,t:ctl.target.clone(),zoom:cam.zoom}}
function setView(v){const el=Math.max(-89.9,Math.min(89.9,v.el))*toRad,az=v.az*toRad;ctl.target.copy(v.t);cam.position.set(Math.sin(az)*Math.cos(el),Math.cos(az)*Math.cos(el),Math.sin(el)).multiplyScalar(RAD).add(v.t);cam.zoom=v.zoom;cam.up.set(0,0,1);cam.updateProjectionMatrix();ctl.update();cam.updateMatrixWorld();draw()}
let anim=null;const still=matchMedia('(prefers-reduced-motion:reduce)').matches;
function fly(v,ms=420){curView=-1;viewLabel();const a=getView();cancelAnimationFrame(anim);if(still||ms==0){setView(v);return}
 const da=((v.az-a.az+540)%360)-180,t0=performance.now();const step=now=>{const k=Math.min(1,(now-t0)/ms),s=k*k*(3-2*k);setView({az:a.az+da*s,el:a.el+(v.el-a.el)*s,t:a.t.clone().lerp(v.t,s),zoom:a.zoom*Math.pow(v.zoom/a.zoom,s)});if(k<1)anim=requestAnimationFrame(step);else anim=null};anim=requestAnimationFrame(step)}
ctl.addEventListener('start',()=>{cancelAnimationFrame(anim);anim=null});
function fitView(list,az,el,minSize=0,pad=.9){const v=getView();az=az??v.az;el=el??v.el;const A=az*toRad,B=el*toRad,dir=new T.Vector3(Math.sin(A)*Math.cos(B),Math.cos(A)*Math.cos(B),Math.sin(B)),r=new T.Vector3(-Math.cos(A),Math.sin(A),0),u=new T.Vector3().crossVectors(dir,r);
 const lo=[1e9,1e9,1e9],hi=[-1e9,-1e9,-1e9],p=new T.Vector3();let any=false;
 for(const e of list)for(const q of pts(e)){any=true;p.set(q[0],q[1],q[2]+lvOf(e)*U.uExp.value);[p.dot(r),p.dot(u),p.dot(dir)].forEach((x,k)=>{lo[k]=Math.min(lo[k],x);hi[k]=Math.max(hi[k],x)})}
 if(!any)return v;const m=lo.map((x,k)=>(x+hi[k])/2),w=Math.max(hi[0]-lo[0],minSize),h=Math.max(hi[1]-lo[1],minSize*.7);
 const W=stage.clientWidth-40,Hh=stage.clientHeight-110;
 const t=new T.Vector3().addScaledVector(r,m[0]).addScaledVector(u,m[1]).addScaledVector(dir,m[2]);
 const zoom=Math.min(W/w,Hh/h)*pad;t.addScaledVector(u,14/zoom);return{az,el,t,zoom}}
const vis=()=>E.filter(e=>e.vis),main=()=>PAGE.main(vis());
const VIEWS=PAGE.views;
$('#views').innerHTML=VIEWS.map((v,i)=>`${v[3]?'<span class="gap"></span>':''}<button data-v="${i}" title="${esc(v[2])}">${v[0]}</button>`).join('')+`<span class="gap"></span><button id="fit" title="${tx('fit.tip')}">${tx('fit')}</button>`;
let curView=-1;
$$('#views [data-v]').forEach(b=>b.onclick=()=>{if(planMode)setPlan(false,false);const [az,el]=VIEWS[b.dataset.v][1]();fly(fitView(main(),az,el));curView=+b.dataset.v;viewLabel()});
function viewLabel(){$$('#views [data-v]').forEach((b,i)=>b.classList.toggle('on',i==curView))}
ctl.addEventListener('start',()=>{curView=-1;viewLabel()});
/* plan: one storey seen from above, no rotation (left button pans); the page may react in PAGE.onPlan */
function setPlan(on,go=true){planMode=on;ctl.enableRotate=!on;ctl.mouseButtons.LEFT=on?T.MOUSE.PAN:T.MOUSE.ROTATE;if(PAGE.onPlan)PAGE.onPlan(on);refresh();if(go)fly(on?fitView(main(),180,89.9):fitView(main(),150,50))}
function fit(){const s=[...(sel!=null?[sel]:[]),...hot].map(i=>E[i]).filter(e=>pts(e).length);fly(s.length?fitView(s,null,null,6,.55):fitView(main()))}
$('#fit').onclick=fit;

/* the first angle near (az, el) from which nothing hides the element */
function bestView(e,az,el,m,pad=.6,extra=[e]){let best=fitView(extra,(az+360)%360,el,m,pad);const now=getView(),q=inside(e),lv=lvOf(e)*U.uExp.value;
 for(const [da,de] of [[0,0],[0,15],[40,5],[-40,5],[65,5],[-65,5],[0,32],[40,28],[-40,28],[180,0],[140,0],[-140,0],[110,8],[-110,8]]){const E2=Math.max(-85,Math.min(85,el+(el<0?-de:de))),v2=fitView(extra,(az+da+720)%360,E2,m,pad);setView(v2);if(pick(...proj(q[0],q[1],q[2]+lv))===e){best=v2;break}}setView(now);return best}
/* a point inside the polygon (centre of its largest triangle: the centroid of a wall may be a window) */
function inside(e){const P=G[e.grp2].pos;let b=-1,c=e.c;for(let k=e.t0*3;k<(e.t0+e.tn)*3;k+=9){const u=[0,1,2].map(j=>P[k+3+j]-P[k+j]),w=[0,1,2].map(j=>P[k+6+j]-P[k+j]),A=Math.hypot(u[1]*w[2]-u[2]*w[1],u[2]*w[0]-u[0]*w[2],u[0]*w[1]-u[1]*w[0]);if(A>b){b=A;c=[0,1,2].map(j=>(P[k+j]+P[k+3+j]+P[k+6+j])/3)}}return c}

/* ---------------------------------------------------------------- draw on demand */
let dirty=false;function draw(){if(dirty)return;dirty=true;requestAnimationFrame(()=>{dirty=false;render()})}
function render(){const v=getView(),up=v.el>=0;for(const k in LN)LN[k].o.visible=L.edg!==false&&(LN[k].when=='up'?up:LN[k].when=='down'?!up:true);
 R.render(scene,cam);rose(v);labels(v);PAGE.onRender(v)}
const proj=(x,y,z)=>{const p=new T.Vector3(x,y,z).project(cam);return[(p.x+1)/2*stage.clientWidth,(1-p.y)/2*stage.clientHeight]};
function rose(v){const k=Math.max(.3,Math.abs(Math.sin(v.el*toRad))),s=v.el>=0?1:-1;/* screen direction of a true azimuth */
 const at=(a,r)=>{const m=(a-D.north)*toRad,A=v.az*toRad;const x=Math.sin(m),y=Math.cos(m);const sx=-x*Math.cos(A)+y*Math.sin(A),sy=-(x*Math.sin(A)+y*Math.cos(A))*s;return[sx*r,-sy*k*r]};
 const P=(a,r)=>at(a,r).map(q=>q.toFixed(1)).join(',');let h=`<circle r="51" fill="#fffffff0" stroke="#dde2e4"/><ellipse rx="34" ry="${(34*k).toFixed(1)}" fill="#ffffffd0" stroke="#b9c3c8"/>`;
 for(let a=0;a<360;a+=30)h+=`<path d="M${P(a,31)}L${P(a,34)}" stroke="#b9c3c8"/>`;
 h+=`<path d="M${P(0,32)}L${P(90,7)}L${P(180,0)}Z" fill="#1d282e"/><path d="M${P(0,32)}L${P(270,7)}L${P(180,0)}Z" fill="#8b979e"/>`;
 SEC.map(cmp).forEach((c,i)=>{const q=at(i*90,44);h+=`<text x="${q[0].toFixed(1)}" y="${(q[1]+4).toFixed(1)}" text-anchor="middle" font-size="${i?11:14}" font-weight="${i?400:700}" fill="${i?'#5c6a72':'#1d282e'}">${c}</text>`});
 $('#rose').innerHTML=h}
const LB=D.stories.map((s,i)=>{const d=document.createElement('div');d.className='lab';d.textContent=s[0];stage.append(d);const es=E.filter(e=>e.grp2&&e.k!='H'&&e.k!='X'&&e.st==i).flatMap(pts);return{d,es}});
function labels(v){LB.forEach((l,i)=>{const on=explode>0&&(!stories||stories.has(i))&&!iso;l.d.style.display=on?'block':'none';if(!on)return;let best=[1e9,0];const z=i*U.uExp.value;for(const p of l.es){const q=proj(p[0],p[1],p[2]+z);if(q[0]<best[0])best=q}
  l.d.style.left=Math.max(44,best[0]-8)+'px';l.d.style.top=best[1]+'px'});
 const pin=$('#pin');pin.style.display='none';if(sel!=null){const e=E[sel],ps=pts(e);if(ps.length){const q=ps.map(p=>proj(p[0],p[1],p[2]+lvOf(e)*U.uExp.value)),xs=q.map(a=>a[0]),ys=q.map(a=>a[1]),w=Math.max(...xs)-Math.min(...xs),h=Math.max(...ys)-Math.min(...ys);
  if(Math.max(w,h)<26){pin.style.display='block';pin.style.left=(Math.max(...xs)+Math.min(...xs))/2+'px';pin.style.top=(Math.max(...ys)+Math.min(...ys))/2+'px'}}}}
ctl.addEventListener('change',draw);
function resize(){const w=stage.clientWidth,h=stage.clientHeight;R.setSize(w,h);cam.left=-w/2;cam.right=w/2;cam.top=h/2;cam.bottom=-h/2;cam.updateProjectionMatrix();FL.uniforms.uRes.value.set(w,h);render()}
new ResizeObserver(resize).observe(stage);

/* ----------------------------------------------------------------------- picking */
let lastHit=null;/* model point of the last pick */
function pick(x,y){const w=stage.clientWidth,h=stage.clientHeight,nx=x/w*2-1,ny=1-y/h*2,o=new T.Vector3(nx,ny,-1).unproject(cam),f=new T.Vector3(nx,ny,1).unproject(cam),d=f.sub(o).normalize();
 const lo=U.uLo.value,hi=U.uHi.value,hits=[];
 for(const g in G){const o2=PAGE.groups[g];if(o2.nopick||(o2.soft&&envOp<.02))continue;const P=G[g].pos,nr=G[g].nor;for(const e of G[g].els){if(!e.vis||e.nopick)continue;const dz=lvOf(e)*U.uExp.value;
  for(let k=e.t0*3;k<(e.t0+e.tn)*3;k+=9){const n=nr[k/9],nd=n[0]*d.x+n[1]*d.y+n[2]*d.z;if(o2.side=='back'?nd<=0:o2.side=='front'&&nd>=0)continue;const ax=P[k],ay=P[k+1],az=P[k+2]+dz,e1x=P[k+3]-ax,e1y=P[k+4]-ay,e1z=P[k+5]+dz-az,e2x=P[k+6]-ax,e2y=P[k+7]-ay,e2z=P[k+8]+dz-az;
   const px=d.y*e2z-d.z*e2y,py=d.z*e2x-d.x*e2z,pz=d.x*e2y-d.y*e2x,det=e1x*px+e1y*py+e1z*pz;if(Math.abs(det)<1e-12)continue;const inv=1/det,tx=o.x-ax,ty=o.y-ay,tz=o.z-az,u=(tx*px+ty*py+tz*pz)*inv;if(u<0||u>1)continue;
   const qx=ty*e1z-tz*e1y,qy=tz*e1x-tx*e1z,qz=tx*e1y-ty*e1x,v=(d.x*qx+d.y*qy+d.z*qz)*inv;if(v<0||u+v>1)continue;const t=(e2x*qx+e2y*qy+e2z*qz)*inv;
   const X=o.x+d.x*t,Y=o.y+d.y*t,Z=o.z+d.z*t-dz;if(X<lo.x||Y<lo.y||Z<lo.z||X>hi.x||Y>hi.y||Z>hi.z)continue;
   hits.push({t:t-(o2.near?1e-3:0),e,p:[X,Y,Z],soft:(o2.soft&&envOp<=.5)});break}}}
 hits.sort((a,b)=>a.t-b.t);const b=hits.find(x=>!x.soft)||hits[0];lastHit=b?b.p:null;return b?b.e:null}
let down=null;R.domElement.addEventListener('pointerdown',e=>{down=[e.clientX,e.clientY,e.button]});
R.domElement.addEventListener('pointerup',e=>{if(!down||down[2]!=0||Math.hypot(e.clientX-down[0],e.clientY-down[1])>4)return;const r=R.domElement.getBoundingClientRect(),hit=pick(e.clientX-r.left,e.clientY-r.top);if(PAGE.onPick&&PAGE.onPick(hit,lastHit,e.clientX-r.left,e.clientY-r.top))return;select(hit?hit.i:null)});

/* -------------------------------------------------------------- history and focus */
const snap=()=>({stories:stories&&new Set(stories),iso,L:{...L},legIso,legOff:new Set(legOff),sel,view:getView(),mode,hot:[...hot]});
function push(){stack.push(snap());if(stack.length>40)stack.shift()}
function back(){const s=stack.pop();if(!s)return;if(s.mode!=mode){$('#mode').value=s.mode;setMode(s.mode)}stories=s.stories;iso=s.iso;Object.assign(L,s.L);legIso=s.legIso;legOff=s.legOff;hot.clear();s.hot.forEach(i=>hot.add(i));legend();refresh();select(s.sel);fly(s.view)}

/* --------------------------------------------------------------- storeys, layers */
$('#sts').innerHTML=D.stories.map((s,i)=>i).reverse().map(i=>`<div class="st" data-s="${i}" title="${tx('storey.tip')}"><input type="checkbox" aria-label="${D.stories[i][0]}"><b>${esc(D.stories[i][0])}</b><span>${PAGE.storyRow(i)}</span><kbd>${i+1}</kbd></div>`).join('');
function onlyStory(i){iso=null;stories=new Set([i]);PAGE.storyMode(true);refresh();const v=getView();fly(planMode?fitView(main(),180,89.9):fitView(main(),v.az,Math.abs(v.el)<10?v.el:Math.max(55,v.el)));curView=-1;viewLabel()}
function allStories(){if(planMode)setPlan(false,false);stories=null;PAGE.storyMode(false);refresh();fly(fitView(main(),null,getView().el>=54&&getView().el<60?34:null))}
$$('#sts .st').forEach(r=>{r.onclick=ev=>{const i=+r.dataset.s;if(ev.target.closest('.ap'))return;if(ev.target.tagName=='INPUT'||ev.ctrlKey||ev.shiftKey){if(!stories)stories=new Set(D.stories.map((_,j)=>j));stories.has(i)?stories.delete(i):stories.add(i);if(stories.size==D.stories.length){stories=null;PAGE.storyMode(false)}else PAGE.storyMode(true);if(stories&&!stories.size)stories=null;setTimeout(refresh)}else if(!planMode&&stories&&stories.size==1&&stories.has(i))allStories();else onlyStory(i)}});
$('#stall').onclick=allStories;
$('#lay').innerHTML=PAGE.layers.map(a=>`<label><input type="checkbox" data-l="${a[0]}">${a[1]}</label>`).join('');
$$('#lay input').forEach(x=>x.onchange=()=>{L[x.dataset.l]=x.checked;refresh()});

/* ---------------------------------------------------------- explode, cuts, opacity */
const BB=[0,1,2].map(k=>{const a=E.filter(e=>e.grp2).flatMap(e=>pts(e).map(p=>p[k]));return[Math.floor(Math.min(...a)*10)/10-.1,Math.ceil(Math.max(...a)*10)/10+.1]});
const FLIP='<svg viewBox="0 0 16 16"><path d="M2 5.5h11M10 2.5l3 3-3 3M14 10.5H3M6 7.5l-3 3 3 3"/></svg>';
/* every slider is off at its left end; a cut removes material from the side that faces the viewer (horizontal: from above) */
const CUT=PAGE.cuts===false?{}:{z:{k:2,l:tx('cut.z'),lo:false,on:false},x:{k:0,l:tx('cut.x'),lo:false,on:false},y:{k:1,l:tx('cut.y'),lo:false,on:false}};
$('#cuts').insertAdjacentHTML('beforeend',`<div class="sl"><label for="ex">${tx('explode')}</label><input id="ex" type="range" min="0" max="20" step="0.5" value="0"><output id="exo">0 m</output><span></span></div>`
 +Object.entries(CUT).map(([c,o])=>`<div class="sl"><label for="c${c}">${o.l}</label><input id="c${c}" type="range" min="0" max="${(BB[o.k][1]-BB[o.k][0]).toFixed(1)}" step="0.1" value="0"><output id="c${c}o">${tx('cut.none')}</output><button id="c${c}f" title="${tx('cut.flipTip')}" aria-label="${tx('cut.flip')}">${FLIP}</button></div>`).join('')
 +(PAGE.cuts===false?'':`<div class="sl"><label for="op">${tx('cut.opacity')}</label><input id="op" type="range" min="0" max="100" step="5" value="0" title="${tx('cut.opacityTip')}"><output id="opo">${tx('opaque')}</output><span></span></div>`));
function cuts(){for(const c in CUT){const o=CUT[c],v=+$('#c'+c).value,ax='xyz'[o.k],[a,b]=BB[o.k];
 if(v>0&&!o.on&&c!='z'){const w=getView(),d=c=='x'?Math.sin(w.az*toRad):Math.cos(w.az*toRad);o.lo=d<0}o.on=v>0;
 const at=o.lo?a+v:b-v;U.uLo.value[ax]=o.on&&o.lo?at:-1e5;U.uHi.value[ax]=o.on&&!o.lo?at:1e5;$('#c'+c+'o').textContent=o.on?(o.lo?'≥ ':'≤ ')+nf(at,1)+' m':tx('cut.none');$('#c'+c+'f').disabled=!o.on}draw()}
for(const c in CUT){$('#c'+c).oninput=cuts;$('#c'+c+'f').onclick=()=>{const o=CUT[c],e=$('#c'+c);o.lo=!o.lo;e.value=BB[o.k][1]-BB[o.k][0]-e.value;cuts()}}
function cutReset(all=true){for(const c in CUT){CUT[c].lo=false;CUT[c].on=false;$('#c'+c).value=0}cuts();if(all){setOp(1);setEx(0);PAGE.storyMode(!!stories);refresh();fly(fitView(main()))}}
$('#cutreset').onclick=()=>cutReset();
function setEx(v){const was=explode;explode=v;U.uExp.value=v;$('#ex').value=v;$('#exo').textContent=nf(v,1)+' m';if((was>0)!=(v>0)&&!stories){PAGE.storyMode(false);refresh()}draw()}
$('#ex').oninput=ev=>setEx(+ev.target.value);$('#ex').onchange=()=>{const v=getView();fly(fitView(main(),null,explode>0&&v.el<20?30:null))};
function setOp(v){if(PAGE.cuts===false)return;envOp=v;$('#op').value=Math.round(100-v*100);$('#opo').textContent=v>=1?tx('opaque'):v<=0?tx('hidden'):ni(100*(1-v))+' %';for(const [m,f] of [['ENV',1],['OPN',1]]){const t=v<1;M[m].transparent=t;M[m].depthWrite=!t;M[m].uniforms.uOp.value=m=='OPN'?v*.9+(v>0?.05:0)+(v>=1?.05:0):v;M[m].needsUpdate=true}LN.en.m.uniforms.uOp.value=.2+.55*v;LN.op.m.uniforms.uOp.value=.2+.55*v;draw()}
if($('#op'))$('#op').oninput=ev=>setOp(1-ev.target.value/100);

/* ----------------------------------------------------------------------- keyboard */
addEventListener('keydown',ev=>{if(/INPUT|TEXTAREA|SELECT/.test(ev.target.tagName)&&ev.target.type!='range'&&ev.target.type!='checkbox'){if(ev.key=='Escape')ev.target.blur();return}if(ev.ctrlKey||ev.metaKey||ev.altKey)return;
 if(PAGE.onKey&&PAGE.onKey(ev)){ev.preventDefault();return}
 if(ev.key=='Escape'){if(sel!=null||hot.size){hot.clear();select(null)}else if(iso||stories||legIso!=null||legOff.size){PAGE.clear();legend();refresh()}}
 else if(ev.key=='f'||ev.key=='F')fit();else if(ev.key=='0')allStories();else if(ev.key>='1'&&ev.key<='9'&&D.stories[+ev.key-1])onlyStory(+ev.key-1);else return;ev.preventDefault()});

/* ------------------------------------------------------------------------- panels and export */
let tabNow='card';function showTab(t){tabNow=t;$$('.tabs button').forEach(b=>b.classList.toggle('on',b.dataset.t==t));$$('.tab').forEach(x=>x.classList.toggle('on',x.id==t));if(PAGE.onTab)PAGE.onTab(t)}
$$('.tabs button').forEach(b=>b.onclick=()=>showTab(b.dataset.t));
const Y=s=>JSON.stringify(String(s));
const SAVE_AS=PAGE.saveAs||'feedback.yaml';
async function saveText(txt,say){
 if(window.showSaveFilePicker){try{const h=await showSaveFilePicker({suggestedName:SAVE_AS,types:[{description:'YAML',accept:{'text/yaml':['.yaml']}}]}),w=await h.createWritable();await w.write(txt);await w.close();say(tx('saved',{folder:D.folder}));return}catch(err){if(err.name=='AbortError')return}}
 const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([txt],{type:'text/yaml'}));a.download=SAVE_AS;a.click();say(tx('downloaded',{folder:D.folder}))}
/* ------------------------------------------------------------------------- search (the page defines IDX and PAGE.searchGroups) */
let hitsNow=[],hi=0;
function search(){const q=$('#q').value.trim(),l=q.toLowerCase(),box=$('#res');if(l.length<2){box.classList.remove('on');hitsNow=[];return}
 const exact=IDX.filter(x=>x.ids&&x.ids.includes(q));const list=exact.length?exact:IDX.filter(x=>x.h.includes(l));
 hitsNow=[];let h='';for(const g of PAGE.searchGroups){const it=list.filter(x=>x.g==g);if(!it.length)continue;h+=`<h5>${tx('search.'+g)} (${it.length})</h5>`;it.slice(0,12).forEach(x=>{h+=`<a data-h="${hitsNow.length}">${esc(x.t)}<small>${esc(x.s)}</small></a>`;hitsNow.push(x)});if(it.length>12)h+=`<h5>${tx('search.more',{n:it.length-12})}</h5>`}
 box.innerHTML=h||`<h5>${tx('legend.none')}</h5>`;hi=0;$('a',box)?.classList.add('on');box.classList.add('on')}
$('#q').oninput=search;$('#q').onfocus=search;
$('#q').onkeydown=ev=>{if(ev.key=='Enter'&&hitsNow[hi]){go(hitsNow[hi])}else if(ev.key=='ArrowDown'||ev.key=='ArrowUp'){ev.preventDefault();hi=Math.max(0,Math.min(hitsNow.length-1,hi+(ev.key=='ArrowDown'?1:-1)));$$('#res a').forEach((a,i)=>{a.classList.toggle('on',i==hi);if(i==hi)a.scrollIntoView({block:'nearest'})})}else if(ev.key=='Escape'){$('#res').classList.remove('on');$('#q').blur();ev.stopPropagation()}};
function go(x){$('#res').classList.remove('on');$('#q').blur();x.go()}
$('#res').onmousedown=ev=>{const a=ev.target.closest('a');if(a){ev.preventDefault();go(hitsNow[+a.dataset.h])}};
$('#q').onblur=()=>setTimeout(()=>$('#res').classList.remove('on'),120);

