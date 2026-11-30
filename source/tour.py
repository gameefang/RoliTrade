"""The tour: a first-run walk across the app's pages, and afterwards the ? button in the top bar, which tours the
page you're on or starts the whole tour again. Everything is drawn in the page (CSS + JS), no images.

Tour steps name the page they're on, a CSS selector to point at (None = the card sits in the middle of the screen),
optionally a second selector highlighted along with it ("also"), and optionally the Settings page to switch to
first. A step whose element isn't on screen is skipped, so the tour works before any account is added. A "roam"
step lets them click through to other pages while it stays up."""
import json

STEPS = [
    {"page": "/", "sel": None, "title": "Welcome to RoliTrade!",
     "text": "Here's a quick look around. It takes about a minute, and you can skip whenever you like."},
    {"page": "/", "sel": ".tabs-main", "title": "Getting around", "roam": True,
     "text": "These tabs are the whole app: your Dashboard, Stats, Settings and Accounts. Click around to have a look, "
             "then hit Next when you're ready."},
    {"page": "/accounts", "sel": 'form[action="/accounts/browser"] button', "title": "Add your Roblox account",
     "text": "Click this to add your account: log in to Roblox in the window it opens. The login stays encrypted on "
             "this PC and is never sent anywhere but Roblox. Go ahead, the tour waits!"},
    {"page": "/accounts", "sel": ".acct", "title": "Your accounts",
     "text": "Each account shows its 2-step and Rolimons status. You can save your authenticator secret or "
             "connect Rolimons right here, so RoliTrade never has to ask you for codes."},
    {"page": "/settings", "chip": "trading", "sel": ".snav", "title": "Settings pages",
     "text": "Settings are split into pages. Trade rules is the big one; the rest you can tweak later."},
    {"page": "/settings", "chip": "trading", "sel": ".spage.on .card", "title": "How good each trade must be",
     "text": "These bands decide how much each trade has to gain. Hover any little ? to see what a setting does."},
    {"page": "/settings", "sel": "#q", "title": "Can't find something?",
     "text": "Type here to filter every setting on every page."},
    {"page": "/settings", "sel": ".savebar", "title": "Don't forget to save",
     "text": "Changes only count once you save. A running bot picks them up at the start of its next cycle."},
    {"page": "/", "sel": "#tiles", "title": "Your numbers",
     "text": "Trades sent, counters, accepts and value gained, updated live while the bot runs."},
    {"page": "/", "sel": "#log", "title": "The live log",
     "text": "Everything the bot does shows up here: who it checked, what it sent, and why it skipped someone."},
    {"page": "/", "sel": ".run", "title": "Ready? Start here",
     "text": "Start trading sends trades and handles inbounds. Background only just handles the trades people send you (and your trade ads)."},
    {"page": "/stats", "sel": ".ranges", "title": "Watch the profit",
     "text": "Stats shows how much value you've made. Pick a time range up here."},
    {"page": "/stats", "sel": None, "title": "That's it!",
     "text": "Click the ? in the top bar any time for a tour of the page you're on. Happy trading!"},
]

CSS = """
html{background:var(--bg)}
.topbar,main{transition:opacity .22s ease}
html.t-enter .topbar,html.t-enter main{opacity:0}
html.t-lock{overflow:hidden}
#tour-spot{position:fixed;z-index:55;pointer-events:none;display:none;border-radius:14px;border:2px solid var(--accent);
box-shadow:0 0 0 200vmax rgba(3,8,12,.58),0 0 24px color-mix(in srgb,var(--accent) 55%,transparent);
transition:left .45s cubic-bezier(.3,.9,.3,1),top .45s cubic-bezier(.3,.9,.3,1),width .45s cubic-bezier(.3,.9,.3,1),
height .45s cubic-bezier(.3,.9,.3,1),border-color .3s,opacity .25s}
#tour-spot.center{border-color:transparent;box-shadow:0 0 0 200vmax rgba(3,8,12,.58)}
#tour-spot.fadein{animation:t-fade .3s ease}#tour-spot.fadeout{opacity:0}
@keyframes t-fade{from{opacity:0}}
#tour-bubble{position:fixed;z-index:61;left:0;top:0;width:340px;max-width:calc(100vw - 24px);background:var(--panel);
border:1px solid var(--line2);border-radius:18px;box-shadow:0 18px 50px rgba(0,0,0,.4);padding:16px 18px 14px;display:none;
transition:left .42s cubic-bezier(.3,.9,.3,1),top .42s cubic-bezier(.3,.9,.3,1),opacity .2s}
#tour-bubble.pop{animation:tb-pop .32s cubic-bezier(.3,1.4,.5,1)}
#tour-bubble.out{opacity:0;pointer-events:none}
#tour-bubble.nudge{animation:tb-nudge .4s}
@keyframes tb-pop{from{opacity:0;transform:translateY(6px) scale(.96)}}
@keyframes tb-nudge{20%,60%{transform:translateX(-6px)}40%,80%{transform:translateX(6px)}}
#tour-bubble .tb-prog{height:4px;border-radius:99px;background:var(--panel2);margin:0 0 12px;overflow:hidden}
#tour-bubble .tb-prog i{display:block;height:100%;border-radius:99px;background:linear-gradient(90deg,var(--accent),var(--accent2))}
#tour-bubble h4{margin:0 0 6px;font:700 17.5px/1.25 var(--head)}
#tour-bubble p{margin:0 0 14px;color:var(--fg2);font-size:14.5px;line-height:1.5}
#tour-bubble .tb-foot{display:flex;align-items:center;gap:8px}
#tour-bubble .tb-count{color:var(--muted);font-size:13px;margin-right:auto}
#tour-bubble .tb-menu{display:flex;flex-direction:column;gap:8px}
#tour-bubble button{padding:9px 14px;font-size:14px}
.helpbtn{width:38px;height:38px;padding:0;border-radius:50%;font-size:17px}
"""

# Runs in <head>: a page opened mid-tour starts with its content hidden, so it can fade in under the tour.
HEAD = "<script>if(/[?&]tour=/.test(location.search))document.documentElement.classList.add('t-enter')</script>"

JS = r"""
(()=>{
const T=window.TOUR,bubble=document.getElementById('tour-bubble'),spot=document.getElementById('tour-spot'),
 help=document.getElementById('tour-help'),here=location.pathname,doc=document.documentElement,
 ALL=T.steps.map((_,i)=>i),PAD=8,GAP=16;
let list=null,at=0,full=false,el=null,also=null,gen=0,raf=0,menu=false;const last={};
const clamp=(v,lo,hi)=>Math.max(lo,Math.min(v,hi));
function store(k,v){try{if(v===undefined)return sessionStorage.getItem(k);if(v===null)sessionStorage.removeItem(k);else sessionStorage.setItem(k,v);}catch(_){}return null;}
// while touring the page can't be scrolled by hand, and only the highlighted part (plus the tour card) can be clicked or focused
function lock(on){doc.classList.toggle('t-lock',on);}
function allowed(t){return bubble.contains(t)||(!!el&&el.contains(t))||(!!also&&also.contains(t));}
function nudge(){bubble.classList.remove('nudge');void bubble.offsetWidth;bubble.classList.add('nudge');}
for(const type of ['pointerdown','mousedown','mouseup','click','dblclick','auxclick','contextmenu'])
 document.addEventListener(type,ev=>{if(!list||allowed(ev.target))return;ev.preventDefault();ev.stopPropagation();
  if(type==='click')nudge();},true);
document.addEventListener('focusin',ev=>{if(!list||allowed(ev.target))return;
 const b=bubble.querySelector('[data-a=next]');if(b)b.focus({preventScroll:true});},true);
function instant(n,f){n.style.transition='none';f();void n.offsetWidth;n.style.transition='';}
function setSpot(r,now){const p=last.s;if(!now&&p&&['x','y','w','h'].every(k=>Math.abs(p[k]-r[k])<1))return;last.s=r;
 const f=()=>{spot.style.left=r.x+'px';spot.style.top=r.y+'px';spot.style.width=r.w+'px';spot.style.height=r.h+'px';};now?instant(spot,f):f();}
function setBubble(x,y,now){const p=last.b;if(!now&&p&&Math.abs(p.x-x)<1&&Math.abs(p.y-y)<1)return;last.b={x,y};
 const f=()=>{bubble.style.left=x+'px';bubble.style.top=y+'px';};now?instant(bubble,f):f();}
// spotlight on the element, the card where it fits (below, above, right, left)
function layout(o){o=o||{};const W=innerWidth,H=innerHeight,bw=bubble.offsetWidth,bh=bubble.offsetHeight;let bx,by;
 if(!el){setSpot({x:W/2,y:H/2,w:0,h:0},o.s);bx=(W-bw)/2;by=(H-bh)/2;}
 else{const r=bounds(),tx=r.left+r.width/2,ty=r.top+r.height/2;
  setSpot({x:r.left-PAD,y:r.top-PAD,w:r.width+PAD*2,h:r.height+PAD*2},o.s);
  const top=r.top-PAD,bot=r.bottom+PAD,lft=r.left-PAD,rgt=r.right+PAD;
  if(H-bot-GAP>=bh+12){by=bot+GAP;bx=clamp(tx-bw/2,12,W-bw-12);}
  else if(top-GAP>=bh+12){by=top-GAP-bh;bx=clamp(tx-bw/2,12,W-bw-12);}
  else if(W-rgt-GAP>=bw+12){bx=rgt+GAP;by=clamp(ty-bh/2,12,H-bh-12);}
  else if(lft-GAP>=bw+12){bx=lft-GAP-bw;by=clamp(ty-bh/2,12,H-bh-12);}
  else{bx=W-bw-24;by=H-bh-24;}}
 setBubble(bx,by,o.b);}
function tick(){if(!list){raf=0;return;}layout();raf=requestAnimationFrame(tick);}
// the highlighted area: the step's element, stretched to cover its "also" element when there is one
function bounds(){const a=el.getBoundingClientRect();if(!also)return a;const b=also.getBoundingClientRect(),
 left=Math.min(a.left,b.left),top=Math.min(a.top,b.top),right=Math.max(a.right,b.right),bottom=Math.max(a.bottom,b.bottom);
 return {left,top,right,bottom,width:right-left,height:bottom-top};}
function visible(t){return t&&t.offsetParent!==null&&t.getBoundingClientRect().width>0;}
function openChip(p){const c=document.querySelector('.snav [data-p="'+p+'"]');if(!c||c.classList.contains('on'))return;
 const was=list;list=null;c.click();list=was;}
function card(i,s){const n=list.length,end=i+1>=n;
 return '<div class="tb-prog"><i style="width:'+Math.round((i+1)/n*100)+'%"></i></div><h4>'+s.title+'</h4><p>'+s.text+
  '</p><div class="tb-foot"><span class="tb-count">'+(i+1)+' of '+n+'</span><button class="ghost" data-a="skip">'+(end?'Close':'Skip')+
  '</button>'+(i?'<button class="ghost" data-a="back">Back</button>':'')+'<button data-a="next">'+(end?'Done':'Next')+'</button></div>';}
function step(i,dir){dir=dir||1;
 for(;;){if(i<0){i=0;dir=1;}if(i>=list.length)return finish();
  const s=T.steps[list[i]];
  if(full&&s.page!==here&&!s.roam)return go(s.page,list[i],dir);  // a "roam" step stays up on whatever page they click to
  lock(true);if(s.chip)openChip(s.chip);
  const t=s.sel?document.querySelector(s.sel):null;
  if(s.sel&&!visible(t)){i+=dir;continue;}
  return show(i,s,t);}}
function show(i,s,t){gen++;at=i;el=t;menu=false;also=t&&s.also?document.querySelector(s.also):null;if(also&&!visible(also))also=null;
 if(full){history.replaceState(null,'',here+'?tour='+list[i]);store('tourAt',String(list[i]));}  // survives a form reloading the page
 const firstBubble=bubble.style.display!=='block'||bubble.classList.contains('out'),firstSpot=spot.style.display!=='block';
 bubble.className='';bubble.innerHTML=card(i,s);bubble.style.display='block';void bubble.offsetWidth;bubble.classList.add('pop');
 spot.classList.remove('fadeout');spot.classList.toggle('center',!t);
 if(firstSpot){spot.style.display='block';spot.classList.remove('fadein');void spot.offsetWidth;spot.classList.add('fadein');}
 if(t)t.scrollIntoView({block:'center',behavior:firstSpot?'auto':'smooth'});
 layout({s:firstSpot,b:firstBubble});
 const next=bubble.querySelector('[data-a=next]');if(next)next.focus({preventScroll:true});
 if(!raf)raf=requestAnimationFrame(tick);}
// another page: fade the app out, carry the spotlight over, fade the new page in
function go(page,idx,dir){gen++;cancelAnimationFrame(raf);raf=0;
 store('tourFrom',JSON.stringify({s:last.s,center:spot.classList.contains('center')}));
 doc.classList.add('t-enter');bubble.classList.add('out');
 setTimeout(()=>{location.href=page+'?tour='+idx+(dir<0?'&d=-1':'');},230);}
function finish(){const g=++gen,wasFull=full;cancelAnimationFrame(raf);raf=0;list=null;el=null;also=null;store('tourAt',null);
 lock(false);doc.classList.remove('t-enter');bubble.classList.add('out');spot.classList.add('fadeout');
 setTimeout(()=>{if(g!==gen)return;bubble.style.display='none';bubble.className='';spot.style.display='none';
  spot.className='';last.s=last.b=null;},260);
 if(wasFull){fetch('/ui/state',{method:'POST',body:new URLSearchParams({t:T.token,tour_done:'1'})}).catch(()=>{});
  T.tour_done=true;history.replaceState(null,'',here);}}
function start(whole){full=whole;list=whole?ALL:ALL.filter(i=>T.steps[i].page===here);
 if(!list.length){list=null;return;}
 if(whole&&T.steps[0].page!==here)return go(T.steps[0].page,0,1);
 step(0,1);}
// the ? button's menu, under the button
function placeMenu(){const r=help.getBoundingClientRect();
 setBubble(clamp(r.right-bubble.offsetWidth,12,innerWidth-bubble.offsetWidth-12),r.bottom+10,true);}
function openMenu(){menu=true;bubble.className='';bubble.innerHTML='<h4>Need a hand?</h4><div class="tb-menu">'+
 '<button data-a="page">Show me around this page</button>'+
 '<button class="ghost" data-a="full">Take the full tour</button></div>';bubble.style.display='block';
 placeMenu();void bubble.offsetWidth;bubble.classList.add('pop');}
function closeMenu(){menu=false;bubble.classList.add('out');
 setTimeout(()=>{if(!list&&!menu){bubble.style.display='none';bubble.className='';}},220);}
bubble.addEventListener('click',ev=>{const b=ev.target.closest('[data-a]');if(!b)return;const a=b.dataset.a;
 if(a==='next')step(at+1,1);else if(a==='back')step(at-1,-1);else if(a==='skip')finish();
 else if(a==='page')start(false);else if(a==='full')start(true);});
if(help)help.addEventListener('click',ev=>{ev.stopPropagation();if(list)return;menu?closeMenu():openMenu();});
document.addEventListener('click',ev=>{if(!list&&menu&&!bubble.contains(ev.target))closeMenu();},true);
addEventListener('keydown',ev=>{if(menu&&ev.key==='Escape'){closeMenu();return;}if(!list)return;
 if(ev.target.closest&&ev.target.closest('input,textarea,select,[contenteditable]')&&ev.key!=='Escape')return;  // typing in a highlighted field
 if(ev.key==='Escape')finish();else if(ev.key==='ArrowRight')step(at+1,1);else if(ev.key==='ArrowLeft')step(at-1,-1);});
addEventListener('resize',()=>{if(!list&&menu)placeMenu();});
const q=new URLSearchParams(location.search),resume=q.get('tour')??store('tourAt');
if(resume!==null){full=true;list=ALL;lock(true);let from=null;
 try{from=JSON.parse(store('tourFrom')||'null');}catch(_){}store('tourFrom',null);
 if(from&&from.s){spot.style.display='block';spot.classList.toggle('center',!!from.center);setSpot(from.s,true);}
 requestAnimationFrame(()=>{doc.classList.remove('t-enter');step(Math.max(0,+resume||0),q.get('d')==='-1'?-1:1);});}
else if(!T.tour_done){if(here==='/')setTimeout(()=>start(true),600);else go('/',0,1);}
})();
"""


def html(token, state):
    """The spotlight and the tour card for one page, with the tour steps and whether this user has done the tour."""
    data = {"token": token, "steps": STEPS, "tour_done": bool(state.get("tour_done"))}
    data_js = json.dumps(data).replace("</", "<\\/")  # can't close the <script> early
    return (f'<div id="tour-spot"></div><div id="tour-bubble" role="dialog" aria-live="polite"></div>'
            f'<script>window.TOUR={data_js};{JS}</script>')
