(() => {
  document.body.insertAdjacentHTML('beforeend', `<dialog id="taskHub" class="ide-dialog">
    <header><strong>Projects &amp; task chats</strong><button id="taskClose">Close</button></header>
    <div class="dialog-body" style="display:grid;gap:12px;padding:16px;overflow:auto">
      <small id="taskRoot" style="overflow-wrap:anywhere"></small>
      <select id="taskDestination" aria-label="Project for new window"></select><div><button id="taskProject">Open project…</button> <button id="taskWindow">New project window ↗</button> <button id="taskLabs">ProductLabs issues</button></div>
      <select id="taskSelect" aria-label="Task chat"></select>
      <div><input maxlength="180" id="taskTitle" placeholder="New task title"><button id="taskCreate">New chat</button></div>
      <fieldset id="taskDetails" style="display:grid;gap:10px;min-width:0">
        <label>Assigned to <select id="taskOwner"><option>Project workflow</option><option>AI · Alderaan</option><option>AI · OpenAI</option><option>AI · Claude</option><option>AI · Grok</option><option>AI · Compatible</option><option>Human</option><option>Other</option></select></label>
        <label>Feature <input id="taskFeature" maxlength="120" placeholder="Feature name or Labs ID"></label>
        <label>Handoff from <select id="taskUpstream"></select></label>
        <small>Agent uses the assignment. A linked task shares its latest notes and result after human review starts. No files are merged.</small>
        <label>Status <select id="taskStage"><option>Planned</option><option>Working</option><option>Human review</option><option>Changes requested</option><option>Accepted</option></select></label>
        <button id="taskSave">Save assignment and status</button>
        <strong>Developer check-in</strong>
        <small>Review scope, changes, test evidence and open risks. Ask for a second opinion if useful. You decide whether to accept.</small>
        <textarea id="taskBrief" rows="5" placeholder="Write a handoff or paste evidence for review"></textarea>
        <div><button id="taskNote">Add local note</button> <button id="taskAI">Ask OpenAI…</button> <button id="taskClaude">Ask Claude…</button></div>
        <small>Only the brief above goes to the selected API after confirmation. No automatic cloud fallback.</small>
      </fieldset>
      <output id="taskFeedback"></output>
    </div></dialog>`);
  const hub=$('taskHub'), picker=$('taskSelect'), brief=$('taskBrief');
  let root='', id='', items=[], busy=false;
  const post=(data,path='/api/tasks')=>api(path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({root,...data})});
  const key=()=> 'task:'+root;
  function paint() {
    picker.replaceChildren(new Option('General chat · existing runs',''));
    for(const t of items) picker.add(new Option(t.title+' · '+t.owner+' · '+t.stage,t.id));
    const t=items.find(t=>t.id===id);
    if(!t) id='';
    picker.value=id;
    $('taskDetails').disabled=!t;
    $('taskOwner').value=t?.owner||'Human';
    $('taskStage').value=t?.stage||'Planned';
    $('taskFeature').value=t?.feature||'';
    const sources=()=>{
      const feature=$('taskFeature').value.trim();
      $('taskUpstream').replaceChildren(new Option('No handoff',''),...items.filter(s=>s.id!==id&&feature&&s.feature===feature).map(s=>new Option(s.title+' · '+s.stage,s.id)));
    };
    $('taskFeature').oninput=sources;
    sources();
    $('taskUpstream').value=t?.upstream||'';
    window.refreshWorkflow?.();
    $('threads').textContent=t ? t.title+' · '+t.owner+' ▾' : 'Tasks & chats ▾';
    $('threads').title=t ? t.title+' · '+t.owner+' · '+t.stage : 'Projects & task chats';
    $('taskRoot').textContent=root;
  }
  function activate(next) {
    if(id!==next) { $('prompt').value=''; brief.value=''; }
    id=next;
    paint();
    sessionStorage.setItem(key(),id);
    $('messages').replaceChildren();
    const t=items.find(t=>t.id===id);
    if(t) {
      addMessage('user',t.title+' · '+t.owner+' · '+t.stage);
      for(const [role,text] of t.entries) addMessage('user',role+'\n'+text);
    }
    window.composerHistory.load(root,id,t?.entries||[]);
    renderAgentRuns();
  }
  async function load(path) {
    if(!path)return;
    if(root!==path){ id='';items=[];brief.value='';$('prompt').value='';$('messages').replaceChildren();hub.close(); }
    root=path;
    const response=await post({});
    if(root===path){items=response.tasks;activate(sessionStorage.getItem(key())??items[0]?.id??'');}
  }
  async function action(data) {
    if(busy||state.sending)return;
    const project=root;
    busy=true;
    $('taskFeedback').textContent='Working…';
    try {
      const response=await post({id,...data});
      if(root!==project)return;
      items=response.tasks;
      activate(items[0].id);
      $('taskTitle').value='';if(data.action!=='update')brief.value='';
      $('taskFeedback').textContent='Saved locally';
      hub.close();
    }catch(e){$('taskFeedback').textContent=String(e);}
    finally{busy=false;}
  }
  const discard=()=>!($('prompt').value||brief.value)||confirm('Discard unsent drafts and switch tasks?');
  $('threads').onclick=async()=>{
    if(state.sending||!root)return;
    hub.showModal();
    try{
      const response=await post({});
      items=response.tasks;
      $('taskDestination').replaceChildren(...[...new Set([root,...response.projects])].map(path=>new Option(path,path)));
      paint();
    }catch(e){$('taskFeedback').textContent=String(e);}
  };
  $('taskClose').onclick=()=>hub.close();
  picker.onchange=()=>{if(busy||!discard()){picker.value=id;return;}activate(picker.value);hub.close();};
  $('taskCreate').onclick=()=>{if(discard())action({action:'create',title:$('taskTitle').value});};
  $('taskSave').onclick=()=>{
    const owner=$('taskOwner').value, upstream=$('taskUpstream').value;
    if(upstream&&!confirm('Include the selected task’s recent notes and results in the next task’s model context?'))return;
    action({action:'update',owner,stage:$('taskStage').value,feature:$('taskFeature').value.trim(),upstream});
  };
  $('taskNote').onclick=()=>action({action:'note',text:brief.value});
  for(const [button,provider] of [['taskAI','openai'],['taskClaude','anthropic']]){
    $(button).onclick=()=>{if(brief.value.trim()&&confirm('Send this brief to '+provider+' once? API charges may apply.'))action({action:'review',provider,text:brief.value,approve:true});};
  }
  $('taskProject').onclick=()=>{hub.close();$('chooseProject').click();};
  $('taskLabs').onclick=()=>{hub.close();window.bbLabs.show();};
  $('taskWindow').onclick=()=>post({destination:$('taskDestination').value},'/api/task-window').then(()=>hub.close()).catch(e=>$('taskFeedback').textContent=String(e));
  window.taskMenu={load,get owner(){return items.find(t=>t.id===id)?.owner},get id(){return id;},async labs(title,text){
    if(busy||state.sending||!discard())return false;
    const old=id;
    await action({action:'create',title:title.slice(0,180),text});
    return old!==id;
  }};
  window.initialWorkspaceLoad.then(()=>{if(!root)load(state.root).catch(e=>setStatus(String(e)));});
})();
