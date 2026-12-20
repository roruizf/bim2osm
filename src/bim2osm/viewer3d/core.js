'use strict';
const D=JSON.parse(document.getElementById('data').textContent);
const $=(q,e=document)=>e.querySelector(q),$$=(q,e=document)=>[...e.querySelectorAll(q)];
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
/* one strings table per language, embedded by the generator (missing keys fall back to English there) */
const STR=JSON.parse(document.getElementById('strings').textContent);
const tx=(key,p)=>(STR[key]??key).replace(/\{(\w+)\}/g,(m,n)=>p&&n in p?p[n]:m);
const nf=(x,d=2)=>Number(x).toLocaleString(STR._locale,{minimumFractionDigits:d,maximumFractionDigits:d,useGrouping:'always'});
const ni=x=>nf(x,0);
const T=THREE;T.ColorManagement.enabled=false;

/* state shared by the engine and the page: E = elements, nG = how many of the first ones are the drawn model */
const toRad=Math.PI/180;
const E=[];let nG=0;
let mode='',cats=[],catOf={},legIso=null,legOff=new Set(),stories=null,iso=null,explode=0,envOp=1,sel=null,stack=[],planMode=false;
const hot=new Set();/* elements highlighted besides the selected one */
const hex=h=>[1,3,5].map(i=>parseInt(h.substr(i,2),16)/255);
const hsl=(h,s,l)=>{h=((h%360)+360)%360;const a=s*Math.min(l,1-l),f=n=>{const k=(n+h/30)%12;return l-a*Math.max(-1,Math.min(k-3,9-k,1))};return[f(0),f(8),f(4)]};
const css=c=>'rgb('+c.map(x=>Math.round(x*255)).join(',')+')';
const mix=(a,b,t)=>a.map((x,i)=>x*(1-t)+b[i]*t);
/* repeatable hue by position (golden angle), lightness in three steps so neighbours differ */
const goldCol=i=>hsl(i*137.508,[.42,.5,.38][i%3],[.66,.76,.58][i%3]);
/* compass: internal values always N E S W; shown through the strings table */
const SEC=['N','E','S','W'],SEC8=['N','NE','E','SE','S','SW','W','NW'],cmp=s=>tx('compass.'+s);
const sec4=a=>SEC[Math.floor(((a+45)%360)/90)],sec8=a=>SEC8[Math.floor(((a+22.5)%360)/45)];
