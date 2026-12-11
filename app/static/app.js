// Rotation: slideshow -> card -> slideshow -> next card in slideshow.cards ...
const S={photos:[],interval:15,events:[],byDay:{},today:null,tz:null,phase:0,meta:{},favs:[],otd:[],popt:{},legend:[],
 queue:[],qpos:0,known:null,favKey:'',hist:[],sinceMem:0,memIdx:0,lastShown:null,briefOn:false,weather:null,company:false,companyEnd:0,companyKnown:false,briefCard:false,cardIdx:0};
const WX={0:'☀',1:'🌤',2:'⛅',3:'☁',45:'🌫',48:'🌫',51:'🌦',61:'🌧',63:'🌧',65:'🌧',71:'🌨',73:'🌨',75:'❄',80:'🌦',95:'⛈'};
const wx=c=>WX[c]||WX[Math.floor(c/10)*10]||'';
const ago=t=>{if(!t)return 'never';const m=Math.round((Date.now()/1000-t)/60);return m<1?'just now':m<60?m+' min ago':Math.round(m/60)+' h ago'};
const $=id=>document.getElementById(id);
async function j(u){const r=await fetch(u);if(!r.ok)throw new Error(u+' '+r.status);return r.json()}
async function loadPhotos(){try{const d=await j('/api/photos');S.photos=d.photos;S.ver=d.versions||{};S.interval=d.interval;S.psync=d.last_sync;S.perr=d.offline;S.pwarn=(d.warnings||[]).length;
 S.meta=d.meta||{};S.favs=d.favorites||[];S.otd=d.on_this_day||[];S.popt=d.options||{};S.ptoday=d.today;syncQueue();showSync()}catch(e){}}
async function loadEvents(){try{const d=await j('/api/events');S.events=d.events;S.byDay=d.by_day;S.today=d.today;S.legend=d.legend||[];if(S.briefOn||S.briefCard)renderBrief();S.csync=d.last_fetch;S.cerr=d.offline;S.cwarn=(d.warnings||[]).length;showSync();renderAgenda(d.agenda||[]);$('err').textContent=[d.offline&&'Calendar offline (cached)',S.perr&&'Photos offline (cached)'].filter(Boolean).join(' · ')}catch(e){$('err').textContent='Server unreachable'}}
async function loadStatus(){try{const d=await j('/api/status');
 if(d.prefs_rev!==S.prefsRev){const first=S.prefsRev===undefined;S.prefsRev=d.prefs_rev;if(!first){await loadPhotos();dropHidden()}} // hide/favorite from the phone
 S.tz=d.timezone;setCompany(d.company);handleControl(d.control);$('night').classList.toggle('hidden',!d.night);
 const w=d.weather;S.weather=w;setBrief(d.briefing);$('weather').textContent=w?`${wx(w.code)} ${Math.round(w.temp)}° ${w.location||''}`:'';
 $('forecast').innerHTML=w&&w.forecast?w.forecast.map(f=>`<span>${D(f.date).toLocaleDateString([], {weekday:'short',timeZone:'UTC'})} ${wx(f.code)} ${Math.round(f.high)}°/${Math.round(f.low)}°</span>`).join(''):'';}catch(e){}}
function tick(){const n=new Date(),o={timeZone:S.tz||undefined};
 $('clock').textContent=n.toLocaleTimeString([], {...o,hour:'numeric',minute:'2-digit'});
 $('date').textContent=n.toLocaleDateString([], {...o,weekday:'long',month:'long',day:'numeric'});
 if(Company.expired(S.companyEnd,Date.now())){setCompany(null);loadStatus()} // local midnight passed: calendar rotation resumes without waiting for the poll
 if(S.briefOn||S.briefCard){const t=$('clock').textContent,m=t.match(/^(.*?)\s*([AaPp]\.?\s?[Mm]\.?)$/);
  $('bTime').textContent=m?m[1]:t;$('bAmpm').textContent=m?m[2]:'';$('bDate').textContent=$('date').textContent}}
// ---- slideshow: shuffled loops (playlist.js), portrait pairs, blurred fill, "On this day" ----
const memLabel=n=>Playlist.onThisDay((S.meta[n]||{}).taken,S.ptoday||S.today);
function rebuildQueue(){const o=S.popt;S.queue=Playlist.build(S.photos,{shuffle:o.shuffle!==false,favorites:S.favs,weight:o.favorite_weight||1,avoidFirst:S.lastShown});S.qpos=0}
function syncQueue(){ // photo list/favorites changed (sync, hide, restore): see Playlist.resync
 Playlist.resync(S,S.photos,S.favs,S.popt.shuffle!==false);const ok=new Set(S.photos);S.otd=S.otd.filter(n=>ok.has(n))}
function dropHidden(){ // a photo on screen was hidden from the phone: move on, but only if photos are what's showing
 if(S.showing&&S.showing.some(n=>!S.photos.includes(n))&&$('calendar').classList.contains('hidden')&&!S.briefOn&&!S.briefCard){photoCount=Math.min(photoCount,7);nextPhoto();photoCount++;sched(step,S.interval*1000)}}
function pickSlide(){if(!S.photos.length)return null;const o=S.popt,every=o.on_this_day_every||0,prev=new Set(S.hist.length?S.hist[S.hist.length-1]:[]);
 if(every>0&&S.otd.length&&S.sinceMem>=every-1){S.sinceMem=0;const m=S.otd[S.memIdx++%S.otd.length];if(!prev.has(m)||S.photos.length<2)return [m]}
 if(S.qpos>=S.queue.length||(S.queue.slice(S.qpos).every(n=>prev.has(n))&&S.photos.some(n=>!prev.has(n))))rebuildQueue(); // only repeats left: new loop
 for(let j=S.qpos;j<S.queue.length;j++)if(!prev.has(S.queue[j])){const t=S.queue[j];S.queue[j]=S.queue[S.qpos];S.queue[S.qpos]=t;break} // not again right away
 const n=S.queue[S.qpos++];S.sinceMem++;S.lastShown=n;
 if(o.pair_portraits!==false&&Playlist.portrait(S.meta[n])&&!memLabel(n)){
  const i=Playlist.partner(S.queue,S.qpos,n,S.meta,3,x=>memLabel(x)||prev.has(x));
  if(i>=0){const m=S.queue.splice(i,1)[0];S.lastShown=m;return [n,m]}}
 return [n]}
let cur='slA',loadTok=0;
const purl=n=>'/photos/'+encodeURIComponent(n)+'?v='+(S.ver[n]||'');
function loadImg(img,src){return new Promise(res=>{img.onload=()=>res(true);img.onerror=()=>res(false);img.src=src})}
function showSlide(names){const nxt=cur==='slA'?'slB':'slA',el=$(nxt),imgs=el.querySelectorAll('.pics img'),fill=el.querySelector('.fill'),mem=el.querySelector('.memory');
 const tok=++loadTok,jobs=[],m0=S.meta[names[0]]||{},useFill=S.popt.blur_fill!==false&&!!m0.fill;
 el.classList.toggle('pair',names.length>1);
 imgs.forEach((img,i)=>{const n=names[i];img.classList.toggle('hidden',!n);if(n)jobs.push(loadImg(img,purl(n)));else img.removeAttribute('src')});
 fill.classList.toggle('hidden',!useFill);if(useFill)jobs.push(loadImg(fill,'/photos/fill/'+encodeURIComponent(names[0])+'?v='+(S.ver[names[0]]||'')));else fill.removeAttribute('src');
 const label=names.length===1?memLabel(names[0]):'';mem.textContent=label;mem.classList.toggle('hidden',!label);
 Promise.all(jobs).then(r=>{if(tok!==loadTok||!r[0])return;const old=$(cur);el.classList.add('show');old.classList.remove('show');cur=nxt;S.showing=names;
  setTimeout(()=>{if(!old.classList.contains('show'))old.querySelectorAll('img').forEach(x=>x.removeAttribute('src'))},2000); // free decoded images
  fetch('/api/showing',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({names})}).catch(()=>{})})}
function nextPhoto(){const s=pickSlide();if(!s)return;S.hist.push(s);if(S.hist.length>30)S.hist.shift();showSlide(s)}
function prevPhoto(){const ok=new Set(S.photos);S.hist.pop();
 while(S.hist.length&&!S.hist[S.hist.length-1].every(n=>ok.has(n)))S.hist.pop();
 if(S.hist.length)showSlide(S.hist[S.hist.length-1]);else nextPhoto()}
function iso(d){return d.toISOString().slice(0,10)}
function D(s){const [y,m,dd]=s.split('-').map(Number);return new Date(Date.UTC(y,m-1,dd))}
function renderLegend(){const l=$('legend');l.innerHTML='';for(const c of S.legend){const x=document.createElement('span'),i=document.createElement('i');
 if(c.color)i.style.background=c.color;x.appendChild(i);x.appendChild(document.createTextNode(c.name||''));l.appendChild(x)}}
function fitMonth(){ // after the month grid is visible: days whose events overflow show "+N more" instead of cutting off
 const g=$('grid');if(g.className==='week')return;
 for(const c of g.children){const evs=[...c.querySelectorAll('.ev')];if(!evs.length||c.scrollHeight<=c.clientHeight+1)continue;
  const more=document.createElement('div');more.className='more';c.appendChild(more);let hid=0;
  for(let i=evs.length-1;i>=0&&(hid===0||c.scrollHeight>c.clientHeight+1);i--){evs[i].classList.add('hidden');hid++;more.textContent='+'+hid+' more'}}}
function render(mode){const t=D(S.today||iso(new Date()));let start,n,cols=7;renderLegend();
 if(mode==='week'){start=new Date(t);start.setUTCDate(t.getUTCDate()-t.getUTCDay());n=7;$('calTitle').textContent='This Week'}
 else{const f=new Date(Date.UTC(t.getUTCFullYear(),t.getUTCMonth(),1));start=new Date(f);start.setUTCDate(1-f.getUTCDay());n=42;
  $('calTitle').textContent=f.toLocaleDateString([], {month:'long',year:'numeric',timeZone:'UTC'})}
 if(mode==='week')return renderWeek(start);
 const byId=Object.fromEntries(S.events.map(e=>[e.id+e.calendar,e]));const g=$('grid');g.innerHTML='';g.className='';
 g.style.gridTemplateColumns=`repeat(${cols},1fr)`;g.style.gridTemplateRows=`repeat(${n/cols},minmax(0,1fr))`; // equal rows: busy days get "+N more", not a taller row
 for(let i=0;i<n;i++){const d=new Date(start);d.setUTCDate(start.getUTCDate()+i);const k=iso(d);
  const c=document.createElement('div');c.className='day'+(k===S.today?' today':'')+(mode==='month'&&d.getUTCMonth()!==t.getUTCMonth()?' other':'');
  c.innerHTML=`<b>${d.toLocaleDateString([], {weekday:'short',day:'numeric',timeZone:'UTC'})}</b>`;
  for(const e of S.events.filter(e=>(S.byDay[k]||[]).includes(e.id))){const x=document.createElement('div');
   x.className='ev'+(e.all_day?' allday':'');if(e.color)x.style.background=e.color;
   x.textContent=(e.all_day?'':new Date(e.start).toLocaleTimeString([], {hour:'numeric',minute:'2-digit',timeZone:S.tz||undefined})+' ')+e.title;c.appendChild(x)}
  g.appendChild(c)}}
// Week view: Google-Calendar-style hour grid (layout maths lives in layout.js). Rebuilt once per view switch.
const hrLabel=h=>(h%12||12)+(h%24<12?' AM':' PM');
const evTime=e=>new Date(e.start).toLocaleTimeString([], {hour:'numeric',minute:'2-digit',timeZone:S.tz||undefined});
const MAXAD=3; // all-day rows shown per day; extras collapse into "+N more"
function renderWeek(start){const g=$('grid'),days=[];g.innerHTML='';g.className='week';g.style.gridTemplateRows='';
 for(let i=0;i<7;i++){const d=new Date(start);d.setUTCDate(start.getUTCDate()+i);const k=iso(d),ids=S.byDay[k]||[];
  days.push({key:k,date:d,events:S.events.filter(e=>ids.includes(e.id))})}
 const L=Layout.week(days,{startHour:6,endHour:22,minMinutes:Math.ceil(2.4/70*960)}); // 2.4vh readable minimum
 const hrs=(L.endMin-L.startMin)/60,ad=Math.min(MAXAD,Math.max(0,...L.days.map(d=>d.allDay.length)));
 g.style.gridTemplateColumns='4vw repeat(7,1fr)';g.style.setProperty('--hrs',hrs);g.style.setProperty('--ad',ad*2.6+'vh');
 const col=(cls,label)=>{const c=document.createElement('div');c.className='day '+cls;
  const b=document.createElement('b');b.textContent=label;c.appendChild(b);
  const a=document.createElement('div');a.className='adrow';c.appendChild(a);
  const t=document.createElement('div');t.className='tbody';c.appendChild(t);return [c,a,t]};
 const [gc,,gt]=col('gut','\u00a0');
 for(let h=L.startMin/60;h<L.endMin/60;h++){const x=document.createElement('span');x.textContent=hrLabel(h);
  x.style.top=(h*60-L.startMin)/(L.endMin-L.startMin)*100+'%';gt.appendChild(x)}
 g.appendChild(gc);
 L.days.forEach((ld,i)=>{const k=ld.key,d=days[i].date;
  const [c,a,t]=col(k===S.today?'today':'',d.toLocaleDateString([], {weekday:'short',day:'numeric',timeZone:'UTC'}));t.dataset.key=k;
  const shown=ld.allDay.length>MAXAD?MAXAD-1:ld.allDay.length;
  for(let n=0;n<shown;n++){const e=ld.allDay[n],x=document.createElement('div');x.className='ev allday';if(e.color)x.style.background=e.color;x.textContent=e.title;a.appendChild(x)}
  if(ld.allDay.length>shown){const x=document.createElement('div');x.className='more';x.textContent='+'+(ld.allDay.length-shown)+' more';a.appendChild(x)}
  for(const it of ld.items){const e=it.ev,x=document.createElement('div'),st=x.style;
   x.className='ev tev'+(it.lanes>2?' narrow':'')+(it.height*0.7>=4.6?' wrap':'');
   if(e.color)st.background=e.color;
   st.top=it.top+'%';st.height=it.height+'%';st.left=it.lane/it.lanes*100+'%';st.width=it.span/it.lanes*100+'%';
   x.textContent=it.contin?'\u2191 until '+evTime({start:e.end})+' \u00b7 '+e.title:evTime(e)+' '+e.title;t.appendChild(x)}
  g.appendChild(c)});S.weekRange={startMin:L.startMin,endMin:L.endMin};updateNow()}
function nowParts(){const p=new Intl.DateTimeFormat('en-CA',{timeZone:S.tz||undefined,year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).formatToParts(new Date()),
 g=t=>(p.find(x=>x.type===t)||{}).value;return {key:`${g('year')}-${g('month')}-${g('day')}`,min:(+g('hour')%24)*60+(+g('minute'))}}
function updateNow(){const g=$('grid'),old=g.querySelector('.nowline');if(g.className!=='week'||!S.weekRange){if(old)old.remove();return}
 const n=nowParts(),t=g.querySelector('.tbody[data-key="'+n.key+'"]'),top=t?Layout.nowTop(n.min,S.weekRange.startMin,S.weekRange.endMin):null;
 if(top===null){if(old)old.remove();return}  // today not in this week, or now is outside the visible hours
 let el=old;if(!el||el.parentNode!==t){if(old)old.remove();el=document.createElement('div');el.className='nowline';t.appendChild(el)}
 el.style.top=top+'%'}
setInterval(updateNow,20000);
// ---- morning briefing (server decides when: see briefing_window in services.py) ----
const WXT={0:'Clear',1:'Mostly clear',2:'Partly cloudy',3:'Cloudy',45:'Fog',48:'Fog',51:'Drizzle',53:'Drizzle',55:'Drizzle',61:'Rain',63:'Rain',65:'Heavy rain',
 71:'Snow',73:'Snow',75:'Heavy snow',77:'Snow',80:'Showers',81:'Showers',82:'Heavy showers',85:'Snow showers',86:'Snow showers',95:'Thunderstorms',96:'Thunderstorms',99:'Thunderstorms'};
const wxt=c=>WXT[c]||WXT[Math.floor(c/10)*10]||'';
function setBrief(b){const on=!!(b&&b.active);if(on===S.briefOn)return;S.briefOn=on;$('brief').classList.toggle('hidden',!(on||S.briefCard));if(on){renderBrief();tick()}}
function renderBrief(){const w=S.weather,wx_=$('bWx');wx_.innerHTML='';
 if(w){wx_.textContent=`${wx(w.code)} ${Math.round(w.temp)}° ${wxt(w.code)}`;const sm=document.createElement('small');
  sm.textContent=`High ${Math.round(w.high)}° · Low ${Math.round(w.low)}°`+(w.location?` · ${w.location}`:'');wx_.appendChild(sm)}
 $('bFc').innerHTML=w&&w.forecast?w.forecast.slice(1).map(f=>`<span>${D(f.date).toLocaleDateString([], {weekday:'short',timeZone:'UTC'})} ${wx(f.code)} ${Math.round(f.high)}°/${Math.round(f.low)}°</span>`).join(''):'';
 const k=S.today,ids=S.byDay[k]||[],now=Date.now(),list=$('bEvents');list.innerHTML='';
 const evs=S.events.filter(e=>ids.includes(e.id)).sort((a,b)=>(b.all_day-a.all_day)||a.start.localeCompare(b.start));
 const MAX=7,shown=evs.length>MAX?MAX-1:evs.length;
 for(const e of evs.slice(0,shown)){const x=document.createElement('div'),t=document.createElement('b');if(e.color)x.style.borderColor=e.color;
  if(e.all_day)t.textContent='All day';
  else if(e.start.slice(0,10)<k)t.textContent='Until '+evTime({start:e.end});
  else t.textContent=evTime(e)+(e.end&&e.end>e.start?' – '+evTime({start:e.end}):'');
  if(!e.all_day&&e.end&&new Date(e.end).getTime()<=now)x.className='done';
  x.appendChild(t);x.appendChild(document.createTextNode(e.title));list.appendChild(x)}
 if(evs.length>shown){const x=document.createElement('div');x.className='more';x.textContent='+'+(evs.length-shown)+' more';list.appendChild(x)}
 if(!evs.length){const x=document.createElement('div');x.className='none';x.textContent='Nothing on the calendar today';list.appendChild(x)}}
// ---- company mode (server decides; see CompanyMode in services.py): photos only, no calendar content ----
function setCompany(c){const r=Company.fromStatus(c,Date.now());S.companyEnd=r.endsMs;const first=!S.companyKnown;S.companyKnown=true;document.body.classList.remove('status-pending');   // status is known: agenda/sync/err may show (unless body.company)
 if(r.on===S.company)return;S.company=r.on;document.body.classList.toggle('company',r.on);photoCount=0;
 // switched on from the phone: whatever is on screen (calendar view, even one hidden under a briefing) goes now and the rotation restarts on photos
 if(!first&&r.on){$('calendar').classList.add('hidden');hideBriefCard();if(!S.briefOn){nextPhoto();photoCount++}sched(step,S.interval*1000)}}
let photoCount=0,timer=null,paused=false,lastSeq=null;
function sched(fn,ms){clearTimeout(timer);if(!paused)timer=setTimeout(fn,ms)}
function showCal(v){render(v);$('calendar').classList.remove('hidden');if(v==='month')fitMonth()}
function step(){ // ~8 photos then a calendar view for 30s
 if(S.briefOn){sched(step,5000);return}   // the briefing covers the screen: don't spend the Pi on photos meanwhile
 if(Company.nextKind(photoCount,S.company)==='photo'||!cards().length){hideBriefCard();$('calendar').classList.add('hidden');nextPhoto();photoCount++;sched(step,S.interval*1000)}
 else{photoCount=0;showCard(nextCard());sched(step,30000)}}
function cards(){return Array.isArray(S.popt.cards)?S.popt.cards:['week','month','briefing']}
function nextCard(){const c=cards();return c.length?c[S.cardIdx++%c.length]:null} // cards in slideshow.cards order
function hideBriefCard(){if(!S.briefCard)return;S.briefCard=false;if(!S.briefOn)$('brief').classList.add('hidden')} // never hides a server-driven briefing
function showCard(c){ // add a new rotation card type here (and its name to CARD_NAMES in config.py)
 hideBriefCard();$('calendar').classList.add('hidden');
 if(c==='week'||c==='month')showCal(c);
 else if(c==='briefing'&&!S.company){S.briefCard=true;renderBrief();$('brief').classList.remove('hidden');tick()}}
function handleControl(c){if(!c)return;if(lastSeq===null){lastSeq=c.seq;paused=c.paused;return}
 if(c.seq===lastSeq)return;lastSeq=c.seq;paused=c.paused;const a=c.action;
 if(a==='pause'){clearTimeout(timer);return}
 if(a==='next'||a==='resume'||a==='photos'){photoCount=Math.min(photoCount,7);hideBriefCard();$('calendar').classList.add('hidden');nextPhoto();photoCount++;sched(step,S.interval*1000)}
 else if(a==='prev'){hideBriefCard();$('calendar').classList.add('hidden');prevPhoto();sched(step,S.interval*1000)}
 else if((a==='week'||a==='month')&&!Company.blocksControl(a,S.company)){hideBriefCard();showCal(a);photoCount=0;sched(step,60000)}}
(async()=>{await Promise.all([loadPhotos(),loadEvents(),loadStatus()]);tick();setInterval(tick,1000);
 setInterval(loadPhotos,60000);setInterval(loadEvents,120000);setInterval(loadStatus,5000);
 setTimeout(()=>location.reload(),6*3600*1000); // memory hygiene for long runs
 step();})();

function showSync(){const w=(S.pwarn||0)+(S.cwarn||0); // warnings are subtle, never an offline banner
 $('sync').textContent=`Photos synced ${ago(S.psync)} · Calendar ${ago(S.csync)}`+(w?` · ⚠${w}`:'');
 $('err').textContent=[S.cerr&&'Calendar offline (cached)',S.perr&&'Photos offline (cached)'].filter(Boolean).join(' · ')}
setInterval(showSync,30000);
function renderAgenda(a){const el=$('agenda');el.innerHTML='';for(const e of a){const x=document.createElement('div');
 if(e.color)x.style.borderColor=e.color;
 const when=e.all_day?D(e.start).toLocaleDateString([], {weekday:'short',timeZone:'UTC'})+' all day'
  :new Date(e.start).toLocaleString([], {weekday:'short',hour:'numeric',minute:'2-digit',timeZone:S.tz||undefined});
 x.textContent=when+' — '+e.title;el.appendChild(x)}}
