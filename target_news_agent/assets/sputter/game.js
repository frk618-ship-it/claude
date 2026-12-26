// 鍍膜工坊 3D: game rules + three.js view. Models (models.glb) come from blender/build.py.
const $=i=>document.getElementById(i),calm=matchMedia('(prefers-reduced-motion:reduce)').matches;
// base colour, light tint, Chinese name
const M={Ti:['#7f9fc8','#c9d9ec','鈦'],Cu:['#dd5a1c','#ffb98a','銅'],Ag:['#eef2f5','#ffffff','銀'],Au:['#ffcf1f','#ffe98a','金'],Ta:['#6470ff','#b3baff','鉭'],Ni:['#b2c94f','#e2ecaa','鎳'],ITO:['#3fd9bf','#b0fff2','氧化銦錫']};
const ORD=[['晶片銅導線',['Ta',5],['Cu',8]],['隔熱 Low-E 玻璃',['Ti',5],['Ag',8],['Ti',5]],['功率元件背面金屬',['Ti',6],['Ni',7],['Ag',9]],['太陽能電池電極',['ITO',9],['Ag',10]],['封裝凸塊底層',['Ti',7],['Cu',9],['Ni',8]],['高頻元件金電極',['Ti',7],['Au',14]]];
const GUN=[[-3.9,7.3,-1.9],[0,7.7,-3.6],[3.9,7.3,-1.9]],WY=.8,CATCH=1.35,ROOM=4.75;
let s,run=false,aim=null,keys={},mag=false,ac,mute=false,best=0,view=null;
try{best=+localStorage.sputter3dBest||0;mute=localStorage.sputterMute==='1'}catch{}

// ---------- rules ----------
const fresh=()=>({score:0,lv:0,li:0,got:0,pure:100,en:100,combo:0,over:false});
const ord=()=>ORD[s.lv%ORD.length],need=()=>ord()[s.li+1];
function setup(d){s?.at.forEach(a=>view?.drop(a));s={...fresh(),...d,x:0,z:1.5,vx:0,at:[],tg:[],sp:0,t:0,hurt:0};aim=null;targets()}
function targets(){const a=[...new Set(ord().slice(1).map(l=>l[0]))];for(const m of ['Au','Cu','Ag','Ti'])if(a.length<3&&!a.includes(m))a.push(m);s.tg=a.sort(()=>Math.random()-.5);view?.targets()}
function beep(f,d=.09,ty='sine',v=.12){if(mute||!ac)return;const o=ac.createOscillator(),g=ac.createGain(),t=ac.currentTime;o.type=ty;o.frequency.value=f;g.gain.setValueAtTime(v,t);g.gain.exponentialRampToValueAtTime(.001,t+d);o.connect(g).connect(ac.destination);o.start(t);o.stop(t+d)}
function hud(){$('score').textContent=s.score.toLocaleString();$('best').textContent='最高分 '+best.toLocaleString();
 $('on').textContent=`訂單 ${s.lv+1}:${ord()[0]}`;
 $('lay').innerHTML=ord().slice(1).map(([m,n],i)=>{const g=i<s.li?n:i==s.li?s.got:0;return `<div class="l ${i<s.li?'ok':i==s.li?'on':''}"><i style="width:${g/n*100}%;background:${M[m][0]}"></i><span>${M[m][2]} ${m}</span><span>${g}/${n}</span></div>`}).join('');
 $('pt').textContent=`純度 ${Math.round(s.pure)}%`;$('pb').style.width=s.pure+'%';$('pm').classList.toggle('low',s.pure<35);$('mu').textContent=mute?'開聲音':'靜音';
 $('cb').textContent=s.combo>=5?`連接 ${s.combo} ×${Math.min(5,1+(s.combo/5|0))}`:''}
function show(t,m,b){run=false;mag=false;$('ot').textContent=t;$('om').textContent=m;$('go').textContent=b;$('ov').hidden=false;$('go').focus({preventScroll:true})}
function start(){if(!view)return;try{ac??=new AudioContext();ac.resume()}catch{}if(s.over)setup();run=true;$('ov').hidden=true;$('go').blur();hud()}
const pause=()=>run&&show('暫停中','腔體保持真空,隨時可以繼續。','繼續');
function hit(a){
 if(a.m==='dust'){s.pure-=18;s.combo=0;s.hurt=.35;beep(90,.25,'sawtooth');view?.say('灰塵!',a,'#ff9dbb');view?.burst(a,'#6a5560')}
 else if(a.m!==need()[0]){s.pure-=9;s.combo=0;s.hurt=.22;beep(150,.18,'square',.07);view?.say('污染',a,'#ff9dbb');view?.burst(a,M[a.m][0])}
 else{s.combo++;s.got++;const p=10*Math.min(5,1+(s.combo/5|0));s.score+=p;beep(420+s.combo%16*35);view?.say('+'+p,a,M[a.m][1]);view?.burst(a,M[a.m][0]);
  if(s.got>=need()[1]){s.got=0;s.li++;beep(880,.3);
   if(s.li>=ord().length-1){const b=Math.round(s.pure)*2;s.score+=b;view?.say(`出貨!純度獎金 +${b}`,null,'#ffe27a');s.lv++;s.li=0;s.pure=Math.min(100,s.pure+20);s.en=100;s.at.forEach(q=>view?.drop(q));s.at=[];s.sp=1.2;targets();[660,880,1175].forEach((f,i)=>setTimeout(()=>beep(f,.25),i*110))}
   else view?.say(`換鍍 ${M[need()[0]][2]}`,null,M[need()[0]][1])}}
 if(s.pure<=0){s.pure=0;s.over=true;const n=s.score>best;if(n){best=s.score;try{localStorage.sputter3dBest=best}catch{}}
  show(n?'新紀錄!':'晶圓報廢',`完成 ${s.lv} 張訂單,得 ${s.score.toLocaleString()} 分。`,'再鍍一片')}
 hud()}
function clampR(o,r){const q=Math.hypot(o.x,o.z);if(q>r){o.x*=r/q;o.z*=r/q}}
function step(d){
 s.t+=d;s.hurt-=d;const v=Math.min(1+s.lv*.09,2),px=s.x;
 let kx=(keys.ArrowRight||keys.d?1:0)-(keys.ArrowLeft||keys.a?1:0),kz=(keys.ArrowDown||keys.s?1:0)-(keys.ArrowUp||keys.w?1:0);
 if(kx||kz){const n=Math.hypot(kx,kz);aim=null;s.x+=kx/n*9*d;s.z+=kz/n*9*d}else if(aim){const q=Math.min(1,d*16);s.x+=(aim.x-s.x)*q;s.z+=(aim.z-s.z)*q}
 clampR(s,ROOM);s.vx+=((s.x-px)/d-s.vx)*Math.min(1,d*12);
 const on=s.on=mag&&s.en>0;s.en=Math.max(0,Math.min(100,s.en+(on?-42:11)*d));if(s.en<=0)mag=false;$('mb').style.width=s.en+'%';
 s.sp-=d;if(s.sp<=0){s.sp=(.62+Math.random()*.22)/v;const r=Math.random();let m=s.tg[Math.random()*3|0];if(r<.5)m=need()[0];if(r>.9-Math.min(.1,s.lv*.015))m='dust';
  const g=m==='dust'?[(Math.random()-.5)*6,8.4,-2]:GUN[s.tg.indexOf(m)],q=Math.random()*7,R=Math.sqrt(Math.random())*4.4,a={m,sx:g[0],sy:g[1]-.6,sz:g[2]+.8,lx:Math.cos(q)*R,lz:Math.sin(q)*R,vy:(2.1+Math.random()*.7)*v,r:Math.random()*6};
  a.x=a.sx;a.y=a.sy;a.z=a.sz;s.at.push(a);view?.add(a)}
 const hy=WY+.55;
 for(const a of [...s.at]){if(!run)break;const y0=a.y;a.y-=a.vy*d;
  if(on&&a.m===need()[0]){const q=Math.min(1,d*4.5);a.lx+=(s.x-a.lx)*q;a.lz+=(s.z-a.lz)*q}
  const u=Math.min(1,(a.sy-a.y)/(a.sy-hy)),e=1-(1-u)**2;a.x=a.sx+(a.lx-a.sx)*e;a.z=a.sz+(a.lz-a.sz)*e;
  if(y0>hy-.7&&a.y<=hy&&Math.hypot(a.x-s.x,a.z-s.z)<CATCH){a.done=1;hit(a)}else if(a.y<.35){a.done=1;if(a.m!=='dust')view?.burst(a,M[a.m][0],4)}
  if(a.done)view?.drop(a)}
 s.at=s.at.filter(a=>!a.done)}

// ---------- view ----------
// Khronos PBR Neutral tone mapping keeps metal colours true; three r160 (the site's copy) doesn't ship it yet.
const NEUTRAL=`vec3 CustomToneMapping(vec3 c){c*=toneMappingExposure;float x=min(c.r,min(c.g,c.b));c-=x<.08?x-6.25*x*x:.04;float p=max(c.r,max(c.g,c.b));if(p<.76)return c;
 float q=1.-.0576/(p+.24-.76);c*=q/p;return mix(c,vec3(q),1.-1./(.15*(p-q)+1.));}`;
async function build(){
 const T=await import('../vendor/three.module.min.js'),{GLTFLoader}=await import('../vendor/GLTFLoader.js'),{RoomEnvironment}=await import('../vendor/RoomEnvironment.js');
 T.ShaderChunk.tonemapping_pars_fragment=T.ShaderChunk.tonemapping_pars_fragment.replace('vec3 CustomToneMapping( vec3 color ) { return color; }',NEUTRAL);
 const cv=$('c'),R=new T.WebGLRenderer({canvas:cv,antialias:true,alpha:true});R.setPixelRatio(Math.min(2,devicePixelRatio||1));R.shadowMap.enabled=true;R.shadowMap.type=T.PCFSoftShadowMap;R.toneMapping=T.CustomToneMapping;R.toneMappingExposure=1;
 const res=await fetch('models.glb');if(!res.ok)throw Error('models '+res.status);const rd=res.body.getReader(),ch=[];let n=0;for(;;){const {done,value}=await rd.read();if(done)break;ch.push(value);n+=value.length;$('go').textContent=`載入模型 ${n>>10} KB`}
 const bin=await new Blob(ch).arrayBuffer();
 const P=Object.fromEntries((await new GLTFLoader().parseAsync(bin,'')).scene.children.map(o=>[o.name,o]));
 const sc=new T.Scene(),cam=new T.PerspectiveCamera(32,1,1,120),pm=new T.PMREMGenerator(R);sc.environment=pm.fromScene(new RoomEnvironment(),.04).texture;
 const sun=new T.DirectionalLight('#fff0dc',2.3);sun.position.set(-5,14,8);sun.castShadow=true;sun.shadow.mapSize.set(1024,1024);Object.assign(sun.shadow.camera,{left:-7,right:7,top:9,bottom:-7,near:2,far:30});sun.shadow.bias=-.0006;sun.shadow.normalBias=.03;
 const pl=new T.PointLight('#ff58b8',38,16,1.6);pl.position.set(0,5.6,0);sc.add(sun,pl);
 const all=(o,f)=>{o.traverse(q=>q.isMesh&&f(q));return o},cast=o=>all(o,q=>{q.castShadow=true});
 sc.add(all(P.chamber,q=>{q.receiveShadow=true}));
 for(const o of Object.values(P))all(o,q=>{q.material.envMapIntensity=.55});
 const paint={};for(const m in M)paint[m]=new T.MeshStandardMaterial({color:M[m][0],metalness:.25,roughness:.3,envMapIntensity:.72});
 const tint=(o,m)=>all(o,q=>{q.material=paint[m]});
 const white=new T.MeshBasicMaterial({color:'#fff'}),ink=new T.MeshBasicMaterial({color:'#230a1c'});for(const m in M)all(P['T_'+m],q=>{q.material=ink});all(P.racetrack,q=>{q.material=ink});
 // guns, turned to face the player, each with a plasma plume
 const plumeG=new T.CylinderGeometry(1.0,1.9,4.2,40,1,true);plumeG.translate(0,-2.2,0);
 const guns=GUN.map(([x,y,z])=>{const g=new T.Group();g.position.set(x,y,z);g.rotation.set(-.95,0,-x*.07,'ZXY');g.add(P.gun.clone());
  const pm=new T.ShaderMaterial({transparent:true,depthWrite:false,side:T.DoubleSide,blending:T.AdditiveBlending,uniforms:{a:{value:.3}},vertexShader:'varying float h;void main(){h=uv.y;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}',fragmentShader:'varying float h;uniform float a;void main(){gl_FragColor=vec4(vec3(1.,.45,.8)*h*h*a,0.);}'});
  const pf=new T.Mesh(plumeG,pm);pf.rotation.x=.45;g.add(pf);const f=new T.Group();g.add(f);sc.add(g);return{f,pm}});
 // wafer mascot
 const W=new T.Group(),body=new T.Group(),films=[0,1,2].map(()=>{const f=P.film.clone();f.visible=false;cast(f);body.add(f);return f});body.add(P.wafer,P.face,P.holder);cast(body);all(P.wafer,q=>q.receiveShadow=true);W.add(body);sc.add(W);
 const mags=[0,1,2].map(()=>{const r=new T.Mesh(new T.TorusGeometry(1,.035,8,64),new T.MeshBasicMaterial({color:'#fff',transparent:true}));r.rotation.x=Math.PI/2;W.add(r);return r});
 const ringG=new T.RingGeometry(.8,1,48).rotateX(-Math.PI/2),discG=new T.CircleGeometry(.8,40).rotateX(-Math.PI/2),haloG=new T.TorusGeometry(.56,.045,8,40),bitG=new T.IcosahedronGeometry(.1,0),bits=[];
 const v3=new T.Vector3(),ray=new T.Raycaster(),plane=new T.Plane(new T.Vector3(0,1,0),-WY),dir=new T.Vector3(),look=new T.Vector3(0,3.45,0);let cx=0,cd=30;
 const V={
  targets(){guns.forEach(({f},i)=>{const m=s.tg[i];f.clear();f.add(tint(P.target.clone(),m),P.racetrack.clone());const l=P['T_'+m].clone();l.rotation.x=Math.PI/2;l.position.y=-.1;l.scale.setScalar(1.6);f.add(l)})},
  add(a){const g=a.g=new T.Group();a.b=new T.Group();g.add(a.b);
   if(a.m==='dust')a.b.add(cast(P.dust.clone()));else{const l=P['T_'+a.m].clone();l.position.z=.44;a.b.add(cast(tint(P.atom.clone(),a.m)),l);a.h=new T.Mesh(haloG,white);a.b.add(a.h)}
   const c=a.m==='dust'?'#ff2d6b':M[a.m][0];a.k=new T.Mesh(ringG,new T.MeshBasicMaterial({color:c,transparent:true,depthWrite:false}));a.k2=new T.Mesh(discG,new T.MeshBasicMaterial({color:c,transparent:true,depthWrite:false}));a.k.position.y=.07;a.k2.position.y=.06;sc.add(g,a.k,a.k2)},
  drop(a){if(a.g){sc.remove(a.g,a.k,a.k2);a.k.material.dispose();a.k2.material.dispose();a.g=null}},
  burst(a,c,n=9){if(calm)return;for(let i=0;i<n;i++){const b=new T.Mesh(bitG,new T.MeshBasicMaterial({color:c}));b.position.set(a.x,a.y,a.z);b.v=[(Math.random()-.5)*7,2+Math.random()*4,(Math.random()-.5)*7];b.l=1;sc.add(b);bits.push(b)}},
  say(t,a,c){const e=document.createElement('span');e.textContent=t;e.style.color=c;if(a){v3.set(a.x,a.y+.6,a.z).project(cam);e.style.left=Math.max(12,Math.min(88,(v3.x+1)*50))+'%';e.style.top=(1-v3.y)*50+'%'}else{e.className='big';e.style.left='50%';e.style.top='42%'}e.onanimationend=()=>e.remove();$('fl').append(e);setTimeout(()=>e.remove(),2500)},
  at(e){const b=cv.getBoundingClientRect();ray.setFromCamera(new T.Vector2((e.clientX-b.left)/b.width*2-1,1-(e.clientY-b.top)/b.height*2),cam);return ray.ray.intersectPlane(plane,new T.Vector3())},
  size(){const b=cv.getBoundingClientRect();if(!b.height)return;R.setSize(b.width,b.height,false);const a=cam.aspect=b.width/b.height,t=Math.tan(cam.fov*Math.PI/360),tall=Math.max(0,Math.min(1,(1.05-a)/.5));
   dir.set(0,.6+tall*.3,1).normalize();cd=Math.max(7.6/t,6.5/(t*a)+3.2);look.y=3.35-tall*.25;cam.updateProjectionMatrix();V.draw(0)},
  draw(d){const t=s.t;if(!calm)cx+=(s.x*.35-cx)*Math.min(1,d*4);cam.position.copy(dir).multiplyScalar(cd).add(look);cam.position.x+=cx;if(s.hurt>0&&!calm)cam.position.x+=Math.sin(s.hurt*80)*.15;cam.lookAt(look);
   W.position.set(s.x,WY+(calm?0:Math.sin(t*3)*.04),s.z);body.rotation.z=calm?0:Math.max(-.3,Math.min(.3,-s.vx*.03));body.rotation.x=s.hurt>0?.18:0;const q=s.hurt>0?.88:1;body.scale.set(2-q,q,2-q);
   let y=.17;ord().slice(1).forEach(([m,n],i)=>{const f=films[i],g=i<s.li?1:i===s.li?s.got/n:0;f.visible=g>0;if(g){f.position.y=y;f.scale.y=.17*g;y+=.17*g;tint(f,m)}});for(let i=ord().length-1;i<3;i++)films[i].visible=false;
   mags.forEach((r,i)=>{r.visible=!!s.on;const u=1-((t*1.3+i/3)%1);r.scale.setScalar(1.2+u*3);r.position.y=u*1.6;r.material.opacity=1-u*.85});
   guns.forEach((g,i)=>{g.pm.uniforms.a.value=(s.tg[i]===need()[0]?.75:.2)*(calm?1:.9+Math.sin(t*9+i*2)*.1)});
   for(const a of s.at){if(!a.g)continue;const ok=a.m===need()[0];a.g.position.set(a.x,a.y,a.z);a.b.quaternion.copy(cam.quaternion);if(a.h)a.h.visible=ok;else a.b.rotateZ(Math.sin(t*4+a.r)*.4);
    const u=Math.min(1,(a.sy-a.y)/(a.sy-1));a.k.position.x=a.k2.position.x=a.lx;a.k.position.z=a.k2.position.z=a.lz;a.k.scale.setScalar(1.55-u*.7);a.k2.scale.setScalar((1.55-u*.7)*u);a.k.material.opacity=ok?1:a.m==='dust'?.75:.3;a.k2.material.opacity=ok?.55:a.m==='dust'?.4:.12}
   for(const b of [...bits]){b.l-=d*1.8;b.v[1]-=14*d;b.position.x+=b.v[0]*d;b.position.y+=b.v[1]*d;b.position.z+=b.v[2]*d;b.scale.setScalar(Math.max(.01,b.l));if(b.l<=0){sc.remove(b);b.material.dispose();bits.splice(bits.indexOf(b),1)}}
   R.render(sc,cam)}};
 return V}

// ---------- input ----------
const cv=$('c');let drag=null;
cv.addEventListener('pointerdown',e=>{if(!view)return;try{cv.setPointerCapture(e.pointerId)}catch{}if(e.pointerType==='mouse')aim=view.at(e);else drag={id:e.pointerId,p:view.at(e),x:s.x,z:s.z}});
cv.addEventListener('pointermove',e=>{if(!view||!run)return;const p=view.at(e);if(!p)return;if(e.pointerType==='mouse'){aim=p}else if(drag?.id===e.pointerId&&drag.p){aim={x:drag.x+(p.x-drag.p.x)*1.25,z:drag.z+(p.z-drag.p.z)*1.25};clampR(aim,ROOM)}});
for(const n of['pointerup','pointercancel'])cv.addEventListener(n,e=>{if(drag?.id===e.pointerId)drag=null});
$('go').onclick=start;$('ps').onclick=()=>run?pause():start();$('mu').onclick=()=>{mute=!mute;try{localStorage.sputterMute=mute?'1':'0'}catch{}hud()};
$('mag').addEventListener('pointerdown',e=>{e.preventDefault();try{$('mag').setPointerCapture(e.pointerId)}catch{}mag=true});for(const n of['pointerup','pointercancel'])$('mag').addEventListener(n,()=>mag=false);$('mag').oncontextmenu=e=>e.preventDefault();
const key=e=>e.key.length===1?e.key.toLowerCase():e.key;
addEventListener('keydown',e=>{const q=key(e);keys[q]=true;if(run&&(q===' '||q.startsWith('Arrow'))){e.preventDefault();if(q===' '&&!e.repeat)mag=true}if((q==='p'||q==='Escape')&&!e.repeat)run?pause():q==='p'&&start()});
addEventListener('keyup',e=>{const q=key(e);keys[q]=false;if(q===' '){mag=false;if(run)e.preventDefault()}});
addEventListener('blur',()=>{keys={};pause()});document.addEventListener('visibilitychange',()=>document.hidden&&pause());

// ---------- boot ----------
async function boot(){
 setup();hud();
 try{view=await build()}catch(e){console.error(e);$('ot').textContent='3D 畫面無法載入';$('om').textContent='請確認瀏覽器支援 WebGL、網路正常,然後重新整理頁面。';$('go').hidden=true;return}
 view.targets();view.size();const ro=new ResizeObserver(view.size);ro.observe(cv);
 $('go').disabled=false;$('go').textContent='開始鍍膜';
 let last=performance.now();const loop=t=>{const q=Math.min(.05,Math.max(.001,(t-last)/1000));last=t;if(run)step(q);view.draw(q);requestAnimationFrame(loop)};requestAnimationFrame(loop)}
boot();
// Used by the page's tabs (pause) and by automated play tests.
window.game={pause,get s(){return s},get run(){return run},step,need,aim:p=>{aim=p}};
