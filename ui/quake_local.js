// Quake campaign controls live alongside the original map export panel.
(() => {
  const panel=document.querySelector('[data-panel="quake"]');
  if (!panel) return;
  const launch=document.createElement('button');
  launch.className='primary';
  launch.id='qLocalOpen';
  launch.textContent='Campaigns & local play';
  panel.prepend(launch);
  const el=document.createElement('dialog');
  el.id='qLocal';
  el.setAttribute('aria-labelledby','qlTitle');
  el.innerHTML=String.raw`
    <div class="ql-head">
      <div><small>QUAKE 1 &nbsp; / &nbsp; PRIVATE WORKSPACE</small><h2 id="qlTitle">Campaigns &amp; local play</h2></div>
      <label class="ql-root">Installed Quake folder<input id="qlRoot" spellcheck="false"></label>
      <button id="qlScan">Scan installation</button><button id="qlClose" aria-label="Close campaign workspace">Close</button>
    </div>
    <div id="qlError" hidden role="alert"></div>
    <div class="ql-main">
      <section class="ql-library">
        <div class="ql-toolbar">
          <label>Edition<select id="qlEdition"><option value="original">Original</option><option value="rerelease">Rerelease</option></select></label>
          <label>Game<select id="qlProfile"></select></label>
        </div>
        <div class="ql-toolbar">
          <input type="search" id="qlSearch" aria-label="Search installed maps" placeholder="Find maps or titles">
          <select id="qlKind" aria-label="Filter map types"><option value="">All maps</option><option value="sp">Campaign</option><option value="dm">Deathmatch</option><option value="mp">Multiplayer</option><option value="horde">Horde</option><option value="missing">Unbuilt</option></select>
        </div>
        <div class="ql-line"><label class="check"><input type="checkbox" id="qlAll"> Select visible</label><span id="qlCount"></span></div>
        <div id="qlMaps" aria-label="Local map library"></div>
        <div class="ql-inset" id="qlBank"></div>
      </section>
      <section class="ql-plan">
        <div class="ql-line"><div><h2 id="qlMap">Select a map</h2><span id="qlCode"></span></div><button id="qlExport">Export report</button></div>
        <div id="qlFact"></div>
        <div class="ql-canvas"><canvas id="qlView" width="900" height="600" aria-label="Top-down view of traced walkable space and candidate path"></canvas>
          <span id="qlPosition"></span><button id="qlFit" class="small">Fit map</button></div>
        <div class="ql-legend"><span>Floor samples</span><span>Route</span><span>Jump / drop</span><span>Mover</span><span>Water</span><span>Teleport</span></div>
        <div class="ql-toolbar"><label>Route from<select id="qlFrom"></select></label><label>To<select id="qlTo"></select></label></div>
        <div class="ql-line"><label class="check"><input id="qlSlice" type="checkbox"> Floor slice</label>
          <input type="range" id="qlHeight" aria-label="Floor elevation"><output id="qlZ">All</output></div>
        <div class="ql-inset" id="qlRoute"></div>
        <details><summary>Review a directed link</summary>
          <p>Click a route segment or select a step. Edits apply to this map revision on the next navigation build.</p>
          <div class="ql-toolbar"><select aria-label="Route step" id="qlEdge"></select>
            <select aria-label="Change" id="qlAction"><option value="disable">Disable</option><option value="cost">Set cost</option><option value="remove">Remove edit</option></select>
            <input id="qlCost" aria-label="Cost" type="number" value="250" min="1" max="999999"><button id="qlEdit">Save edit</button></div>
          <div id="qlOverrides"></div>
        </details>
      </section>
      <section class="ql-build">
        <h3>Conversion</h3>
        <label>Materials<select id="qlMaterial"><option value="classic">Palette &amp; fullbright</option><option value="nquake">Local nQuake with fallback</option></select></label>
        <div class="ql-toolbar"><label>Scale<select id="qlScale"><option value="source">Source</option><option value="ja">JA × 1.125</option></select></label>
          <label>Light multiplier<input id="qlBright" type="number" min=".25" max="3" step=".05" value="1"></label></div>
        <label>Collision<select id="qlHull"><option>Source hulls + native RBSP</option></select></label>
        <label>Navigation sampling<select id="qlCell"><option value="24">Classic · 24 units</option><option value="16">Fine · 16 units</option><option value="20">Fine · 20 units</option><option value="32">Coarse · 32 units</option><option value="40">Large · 40 units</option></select></label>
        <label class="check"><input id="qlNav" type="checkbox" checked> Generate navigation</label>
        <label class="check"><input id="qlMusic" type="checkbox" checked> Cache installed music locally</label>
        <label class="check"><input id="qlDeploy" type="checkbox"> Deploy to private GameData</label>
        <div id="qlTarget"></div>
        <button id="qlBuild" class="primary">Build selected</button>
        <button id="qlRebuild">Regenerate navigation</button>
        <h3>Practice</h3>
        <label>Session<select id="qlMode"><option value="coop">Co-op with bots</option><option value="solo">Solo</option><option value="dm">Deathmatch</option><option value="tdm">Team deathmatch</option><option value="ja">NicJK FFA</option></select></label>
        <label>Gameplay<select id="qlRules"><option value="ja">Jedi Academy · saber and Force</option><option value="hybrid">Hybrid · saber and Quake movement</option><option value="classic">Classic · Quake weapons</option></select></label>
        <div class="ql-toolbar"><label>Difficulty<select id="qlSkill"><option value="0">Easy</option><option value="1" selected>Normal</option><option value="2">Hard</option><option value="3">Nightmare</option></select></label><label>Bots<input id="qlBots" type="number" min="0" max="25" value="3"></label></div>
        <button id="qlPlay">Launch current map</button>
        <p>Loopback only. Practice keeps campaign saves untouched. Use each friend's own install for shared play.</p>
        <details><summary>Diagnostics</summary><pre id="qlChecks"></pre></details>
      </section>
    </div>
    <div class="ql-foot"><div><strong id="qlStatus" role="status">Ready</strong><div id="qlLast"></div></div>
      <progress id="qlProgress" value="0" max="1"></progress><button id="qlCancel" disabled>Cancel</button></div>
  `;
  document.body.append(el);
  const e=id=>el.querySelector('#ql'+id), value=id=>e(id).value;
  const get=(op,q={})=>api('/api/quake/local/'+op+'?'+new URLSearchParams(q));
  const post=(op,q)=>api('/api/quake/local/'+op,q);
  let db,cur,info,version=0,zoom=1,tx=0,ty=0,selected=new Set(),pending=false,timer,transform;
  let previousProfile='';
  const error=message=>{e('Error').textContent=message||'';e('Error').hidden=!message;};
  const guard=fn=>async ev=>{try {error('');await fn(ev);} catch(x){error(x.message);}};
  const options=(id,list,key)=>{e(id).replaceChildren(...list.map(([v,t])=>new Option(t,v)));if(list.some(([v])=>String(v)===String(key))) e(id).value=String(key);};
  const label=(k,v)=>'<span>'+esc(k)+' <b>'+esc(v)+'</b></span>';
  function profiles(){
    const available=db.profiles.filter(p=>p.edition===value('Edition'));
    options('Profile',available.map(p=>[p.key,p.title||p.game]),value('Profile')||value('Edition')+'/id1');
    if(!value('Profile')&&available.length)e('Profile').value=available[0].key;
  }
  async function load(first=false){
    if(first){
      db=await get('catalog'); e('Root').value=db.root;
      if(!db.profiles.some(p=>p.edition===value('Edition'))&&db.profiles.length)e('Edition').value=db.profiles[0].edition;
      profiles();
    }
    const key=value('Profile'),scale=value('Scale');
    if(previousProfile!==key+scale){selected.clear();cur=null;previousProfile=key+scale;}
    db=await get('catalog',{profile:key,scale});
    if(key!==value('Profile')||scale!==value('Scale'))return;
    const profile=db.profiles.find(p=>p.key===key);
    e('Target').textContent=db.game;
    e('Bank').textContent=profile?(profile.program?(db.profile.bank?'Local bank built':'Media bank needed'):'Map-only profile')+' · '+profile.tracks+' local tracks':'Scan your Quake installation to begin.';
    e('Checks').textContent=JSON.stringify({sampler:db.sampler,client:db.client,audioConverter:db.ffmpeg,work:db.work,
      entry:profile?.entry,dependencies:db.profile.dependencies,issues:profile?.issues,missing:profile?.missing,gameplay:db.profile.gameplay},null,2);
    cur=db.maps.find(m=>m.alias===cur?.alias)||db.maps.find(m=>m.name===profile?.entry)||db.maps[0];
    drawList(); await focusMap();
  }
  function filtered(){
    const search=value('Search').trim().toLowerCase(),kind=value('Kind');
    return (db?.maps||[]).filter(m=>(m.name+' '+m.title).toLowerCase().includes(search)&&(!kind||(kind==='missing'?!m.built:m.kind===kind)));
  }
  function count(){
    const visible=filtered(),marked=visible.filter(m=>selected.has(m.name)).length;
    e('Count').textContent=selected.size+' selected · '+visible.length+' shown';
    e('All').checked=!!visible.length&&marked===visible.length;
    e('All').indeterminate=!!marked&&marked<visible.length;
    e('Build').disabled=e('Rebuild').disabled=pending||!selected.size;
    e('Play').disabled=pending||!cur?.deployed||!db?.client;
  }
  function drawList(){
    const entries=filtered().map(m=>{
      const row=document.createElement('div'),c=document.createElement('input'),b=document.createElement('button');
      row.className='ql-entry'+(cur?.alias===m.alias?' current':'');
      c.type='checkbox'; c.checked=selected.has(m.name);c.setAttribute('aria-label','Select '+m.name);
      c.onchange=()=>{if(c.checked)selected.add(m.name);else selected.delete(m.name);count();};
      b.innerHTML='<div><b>'+esc(m.name)+'</b><small>'+esc(m.title||m.kind)+'</small></div><em class="'+(m.built?'done':'')+'">'+
        (m.deployed?'Local':m.navigation?'Nav':m.built?'Built':'Scan')+'</em>';
      b.onclick=guard(async()=>{cur=m;el.querySelector('.ql-entry.current')?.classList.remove('current');row.classList.add('current');count();await focusMap();});
      row.append(c,b);return row;
    });
    e('Maps').replaceChildren(...entries);count();
  }
  async function focusMap(recompute=false) {
    const n=++version;
    if(!recompute){
      zoom=1;tx=ty=0;e('Slice').checked=false;
      options('From',[]);options('To',[]);
    }
    info=null;paint();
    e('Route').textContent='Checking navigation…';
    e('Overrides').textContent='';
    options('Edge',[]);e('Edit').disabled=true;
    e('Map').textContent=cur?.title||cur?.name||'Select a map';
    e('Code').textContent=cur?.alias||'';
    e('Export').disabled=!cur?.built;
    if(!cur){e('Fact').textContent='';e('Route').textContent='';return;}
    e('Fact').innerHTML=label('Co-op starts',cur.starts.info_player_coop||0)+label('DM',cur.starts.info_player_deathmatch||0)+
      label('Music',(cur.track||'—')+' · '+cur.music)+label('Exit',cur.exits.join(', ')||'—');
    const q={alias:cur.alias};
    if(recompute){q.from=value('From');q.to=value('To');}
    const data=await get('preview',q);
    if(n!==version)return;
    info=data;
    const disconnected=new Set(info.nav.summary?.unreachable_candidates||[]);
    const points=(info.objects||[]).map(o=>[o.source,'#'+o.source+'  '+o.classname+(o.map?' → '+o.map:'')+
      (disconnected.has(o.source)?' · check route':'')]);
    options('From',points,info.from);options('To',points,info.to);
    const route=info.route||[], summary=info.nav.summary;
    e('Route').textContent=summary?
      summary.nodes.toLocaleString()+' nodes · '+summary.weak_components+' regions · '+summary.unreachable_candidates.length+' unreachable candidates. '+
      (route.length?route.length+' points on this candidate path. Test live access and controls.':'No safe route found for this pair of samples.')+
      (Object.keys(cur.unresolved||{}).length?' Check unresolved entity handlers.':''):
      'Build navigation to preview routes and inspect disconnected regions.';
    if(disconnected.size){
      const needsCheck=points.filter(([id])=>disconnected.has(id));
      e('Route').textContent+=' '+needsCheck.slice(0,5).map(([,name])=>name.split(' · ')[0]).join(', ')+
        (needsCheck.length>5?' and '+(needsCheck.length-5)+' more':'')+'.';
    }
    e('Overrides').textContent=(info.nav.overrides||[]).map(o=>o.id+' · '+o.state).join(' / ');
    options('Edge',route.slice(1).map((o,i)=>[i,route[i].id+' → '+o.id+(o.source>=0?' · #'+o.source:'')]),0);
    e('Edit').disabled=route.length<2;
    if(info.floor?.length&&!recompute){
      const zz=info.floor.map(v=>v[2]);
      e('Height').min=Math.floor(Math.min(...zz));e('Height').max=Math.ceil(Math.max(...zz));
      e('Height').value=route[0]?.xyz[2]||0;
    }
    paint();
  }
  function paint(){
    const canvas=e('View'),ctx=canvas.getContext('2d'),dpr=Math.min(2,window.devicePixelRatio||1);
    const w=canvas.width=Math.max(2,Math.floor(canvas.clientWidth*dpr)),h=canvas.height=Math.max(2,Math.floor(canvas.clientHeight*dpr));
    ctx.fillStyle='#11161f';ctx.fillRect(0,0,w,h);
    ctx.strokeStyle='#1b2230';ctx.lineWidth=dpr*.65;
    for(let i=0;i<Math.max(w,h);i+=32*dpr){ctx.beginPath();ctx.moveTo(i,0);ctx.lineTo(i,h);ctx.moveTo(0,i);ctx.lineTo(w,i);ctx.stroke();}
    const floor=info?.floor;
    if(!floor?.length){ctx.textAlign='center';ctx.font=(13*dpr)+'px Segoe UI';ctx.fillStyle='#adb7ca';ctx.fillText('No navigation preview',w/2,h/2);transform=null;return;}
    const xx=floor.map(p=>p[0]),yy=floor.map(p=>p[1]),minX=Math.min(...xx),maxX=Math.max(...xx),minY=Math.min(...yy),maxY=Math.max(...yy);
    const s=.92*zoom*Math.min(w/Math.max(1,maxX-minX),h/Math.max(1,maxY-minY)),cx=(minX+maxX)/2,cy=(minY+maxY)/2;
    const x=n=>(n-cx)*s+w*.5+tx*dpr,y=n=>(cy-n)*s+h*.5+ty*dpr;
    const z=+value('Height'),slice=e('Slice').checked;
    e('Z').value=slice?Math.round(z):'All';
    const visible=p=>!slice||Math.abs(p[2]-z)<48;
    const point=Math.max(1.5*dpr,Math.min(14*dpr,s*info.nav.cell*.89));
    ctx.fillStyle='#6383a4';
    for(const p of floor){
      if(!visible(p))continue;
      ctx.globalAlpha=.4+.53*(p[2]-e('Height').min)/Math.max(1,e('Height').max-e('Height').min);
      ctx.fillRect(x(p[0])-point/2,y(p[1])-point/2,point,point);
    }
    ctx.globalAlpha=1;
    const path=info.route||[];
    for(let i=1;i<path.length;i++){
      const b=path[i],a=path[i-1].xyz,f=b.flags;
      if(!visible(a)&&!visible(b.xyz))continue;
      ctx.strokeStyle=f&64?'#ca9fff':f&6?'#ff8578':f&48?'#74dca1':f&8?'#58d4ff':'#ffbf4a';
      ctx.lineWidth=(i===+value('Edge')+1?6:2.4)*dpr;
      ctx.setLineDash(f&64?[4*dpr,4*dpr]:[]);
      ctx.beginPath();ctx.moveTo(x(a[0]),y(a[1]));ctx.lineTo(x(b.xyz[0]),y(b.xyz[1]));ctx.stroke();
    }
    ctx.setLineDash([]);
    for(const [index,v] of [path[0],path[path.length-1]].entries()){
      if(!v||!visible(v.xyz))continue;
      const [a,b]=v.xyz;
      ctx.fillStyle=index?'#ffbf4a':'#dbe9fb';ctx.beginPath();ctx.arc(x(a),y(b),8*dpr,0,Math.PI*2);ctx.fill();
      ctx.fillStyle='#11161f';ctx.textAlign='center';ctx.font='bold '+(10*dpr)+'px Segoe UI';ctx.fillText(index?'B':'A',x(a),y(b)+3*dpr);
    }
    transform={x,y,s,dpr,cx,cy,w,h};
  }
  let drag;
  const canvas=e('View');
  canvas.onwheel=ev=>{ev.preventDefault();zoom=Math.max(.5,Math.min(20,zoom*Math.exp(-ev.deltaY*.001)));paint();};
  canvas.onpointerdown=ev=>{canvas.setPointerCapture(ev.pointerId);drag={x:ev.clientX,y:ev.clientY,tx,ty};};
  canvas.onpointermove=ev=>{
    if(drag){tx=drag.tx+ev.clientX-drag.x;ty=drag.ty+ev.clientY-drag.y;paint();}
    if(!transform)return;
    const {s,dpr,cx,cy,w,h}=transform;
    e('Position').textContent='X '+Math.round(cx+((ev.offsetX-tx)*dpr-w/2)/s)+'  Y '+Math.round(cy-((ev.offsetY-ty)*dpr-h/2)/s);
  };
  canvas.onpointerup=ev=>{
    const pick=drag&&Math.hypot(ev.clientX-drag.x,ev.clientY-drag.y)<5;drag=null;
    if(!pick||!transform||!info?.route)return;
    const {dpr,x,y}=transform;
    let best=16*dpr,id=-1;
    for(let i=1;i<info.route.length;i++){
      const a=info.route[i-1].xyz,b=info.route[i].xyz;
      const d=Math.hypot(x((a[0]+b[0])/2)-ev.offsetX*dpr,y((a[1]+b[1])/2)-ev.offsetY*dpr);
      if(d<best){best=d;id=i-1;}
    }
    if(id>=0){e('Edge').value=String(id);el.querySelector('.ql-plan details').open=true;paint();}
  };
  canvas.onpointercancel=()=>{drag=null;};
  e('Fit').onclick=()=>{zoom=1;tx=ty=0;paint();};
  e('Height').oninput=()=>{e('Slice').checked=true;paint();};
  e('Slice').onchange=e('Edge').onchange=paint;
  e('Edit').onclick=guard(async()=>{
    const i=+value('Edge'),r=info.route,id='link_'+r[i].id+'_'+r[i+1].id;
    const edits=(info.edits.edits||[]).filter(o=>o.id!==id);
    if(value('Action')!=='remove')edits.push({id,start:r[i].xyz,end:r[i+1].xyz,action:value('Action'),value:+value('Cost')});
    const result=await post('edits',{alias:cur.alias,revision:info.nav.revision,edits});
    info.edits.edits=edits;e('Overrides').textContent=result.saved+' saved · '+result.next;
  });
  e('Export').onclick=guard(async()=>{
    const result=await get('report',{alias:cur.alias}),a=document.createElement('a');
    a.href=URL.createObjectURL(new Blob([JSON.stringify(result,null,2)],{type:'application/json'}));
    a.download=cur.alias+'-report.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),3000);
  });
  function settings(){
    return {root:value('Root'),profile:value('Profile'),scale:value('Scale'),materials:value('Material'),
      name:cur?.name,maps:[...selected],cell:+value('Cell'),deploy:e('Deploy').checked,
      music:e('Music').checked,navigation:e('Nav').checked,brightness:+value('Bright'),
      skill:+value('Skill'),mode:value('Mode'),rules:value('Rules'),bots:+value('Bots')};
  }
  async function poll(){
    clearTimeout(timer);
    const s=await get('status'),was=pending;
    pending=s.busy;
    e('Status').textContent=s.step+(s.total?' · '+s.current+' / '+s.total:'');
    e('Last').textContent=s.last.at(-1)||'';
    e('Scan').disabled=pending;e('Cancel').disabled=!pending;count();
    e('Progress').max=s.total||1;
    if(pending&&!s.total)e('Progress').removeAttribute('value');
    else e('Progress').value=s.current||0;
    if(pending&&el.open)timer=setTimeout(guard(poll),950);
    else if(was&&!pending) {
      if(s.failures.length)error(s.failures.length+' issues · '+s.failures.at(-1));
      await load(true);
    }
  }
  for(const [id,op] of [['Build','build'],['Rebuild','navigation'],['Play','play'],['Scan','scan'],['Cancel','cancel']]){
    e(id).onclick=guard(async()=>{await post(op,settings());pending=true;await poll();});
  }
  e('Search').oninput=e('Kind').onchange=drawList;
  e('Edition').onchange=guard(async()=>{profiles();await load();});
  e('Profile').onchange=e('Scale').onchange=guard(()=>load());
  e('From').onchange=e('To').onchange=guard(()=>focusMap(true));
  e('Mode').onchange=()=>{e('Bots').disabled=value('Mode')==='solo';e('Rules').disabled=value('Mode')==='ja';};
  e('All').onchange=()=>{for(const m of filtered()){if(e('All').checked)selected.add(m.name);else selected.delete(m.name);}drawList();};
  e('Close').onclick=()=>el.close();
  el.onclose=()=>clearTimeout(timer);
  launch.onclick=guard(async()=>{el.showModal();await load(true);await poll();});
  new ResizeObserver(()=>{if(el.open)paint();}).observe(canvas);
})();
