(() => {
  const post=(path,data)=>api('/api/workflow'+path,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
  const modes={hybrid:'Hybrid',hosted:'Hosted',local:'Local'};
  const gates={code:'Code',commit:'Commit',pr:'Pull request'};
  const button=document.createElement('button');
  button.className='ide-button';
  button.textContent='Project workflow…';
  $('chatRoute').after(button);
  button.style.flexShrink='0';
  document.body.insertAdjacentHTML('beforeend',`<dialog id="workflowMenu" class="ide-dialog">
    <header><strong>Project workflow</strong><button id="workflowClose">Close</button></header>
    <div class="dialog-body" style="display:grid;gap:14px;padding:16px;overflow:auto;max-width:520px">
      <small id="workflowRoot" style="overflow-wrap:anywhere"></small>
      <label>Model routing <select id="workflowMode">
       <option value="hybrid">Hybrid · hosted planning and chat, local edits</option>
       <option value="hosted">Hosted · all modes</option>
       <option value="local">Local · Ollama only</option>
      </select></label>
      <label>Hosted provider <select id="workflowCloud">
       <option value="openai">OpenAI</option><option value="anthropic">Claude</option>
       <option value="xai">Grok</option><option value="openai-compatible">Compatible endpoint</option>
      </select></label>
      <label>Human review <select id="workflowReview">
       <option value="code">Code · approve each edit</option>
       <option value="commit">Commit · review finished diff before committing</option>
       <option value="pr">Pull request · review a prepared branch and proposal</option>
      </select></label>
      <small id="workflowNote"></small>
      <small>Shell commands still require permission. Changes stay isolated. Use Tasks &amp; chats for individual assignments and handoffs. Hosted prompts can include project context and task history.</small>
      <button id="workflowSave">Save for this project</button>
      <output id="workflowStatus" role="status"></output>
    </div></dialog>`);
  const dialog=$('workflowMenu'), mode=$('workflowMode'), cloud=$('workflowCloud'), gate=$('workflowReview');
  let policy={}, project='', revision=0;
  function display(){
    button.textContent=policy.mode?modes[policy.mode]+' · '+gates[policy.review]+' review ▾':'Project workflow…';
    if(!policy.mode)return;
    const agent=state.mode==='agent';
    const owner=agent?window.taskMenu?.owner:null;
    const route=owner&&owner!=='Project workflow'?owner:
        policy.mode==='local'||(agent&&policy.mode==='hybrid')?'Ollama':policy.cloud;
    $('chatRoute').textContent=state.mode+' · '+route+' · Providers';
    $('chatRoute').classList.toggle('cloud-route',!['Ollama','AI · Alderaan','Human','Other'].includes(route));
    $('routeLabel').textContent=button.textContent.replace(' ▾','');
  }
  window.displayWorkflow=display;
  window.refreshWorkflow=async()=>{
    const version=++revision,root=state.root;
    if(!root)return;
    if(project!==root)dialog.close();
    try{
      const next=await post('',{root});
      if(version!==revision||state.root!==root)return;
      project=root;policy=next;display();
    }catch(e){button.textContent='Workflow unavailable';}
  };
  const explain=()=>{
    cloud.disabled=mode.value==='local';
    $('workflowNote').textContent=gate.value==='code'?'Approve individual edits and inspect the final patch.':
      gate.value==='commit'?'Review the complete patch. Approval creates a local branch and commit.':
      'A successful run prepares a local branch and PR description. Review them before publishing. Nothing pushes or merges automatically.';
  };
  button.onclick=async()=>{
    await window.refreshWorkflow();
    if(!project||project!==state.root)return;
    $('workflowRoot').textContent=project;
    mode.value=policy.mode||'hybrid';cloud.value=policy.cloud||'openai';gate.value=policy.review||'code';
    $('workflowStatus').textContent='';explain();dialog.showModal();
  };
  mode.onchange=gate.onchange=explain;
  $('workflowClose').onclick=()=>dialog.close();
  $('workflowSave').onclick=async()=>{
    try{
      const root=project;
      const next=await post('',{root,action:'save',mode:mode.value,cloud:cloud.value,review:gate.value});
      if(root!==state.root)return;
      policy=next;display();dialog.close();updateAgentComposer();
    }catch(e){$('workflowStatus').textContent=e.message;}
  };
  document.querySelectorAll('[data-mode]').forEach(el=>el.addEventListener('click',display));
  window.reviewControls=run=>{
    const d=run.details;
    if(!d?.workflow||!d.patch_hash||!run.files_changed?.length||run.status!=='completed')return '';
    const esc=escapeHtml;
    const info=d.branch?'<p>Local branch <code>'+esc(d.branch)+'</code> · '+esc(d.commit.slice(0,10))+'</p>':'';
    const proposal=d.proposal?'<details><summary>Pull request proposal</summary><pre>'+esc(d.proposal)+'</pre></details>':'';
    if(d.decision)return info+proposal+'<strong>'+esc(d.decision)+'</strong>';
    const label={code:'Approve patch',commit:'Approve and commit locally',pr:'Approve PR proposal'}[d.review];
    return info+proposal+'<p>'+gates[d.review]+' review · inspect the full patch below before approving.</p>'+
      '<button data-decision="approved" data-id="'+esc(run.id)+'">'+label+'</button> '+
      '<button data-decision="changes requested" data-id="'+esc(run.id)+'">Request changes</button>';
  };
  document.addEventListener('click',async e=>{
    const el=e.target.closest('button[data-decision]');
    if(!el)return;
    const run=state.agentRuns.find(r=>r.id===el.dataset.id);
    if(!run||!confirm(el.textContent+' for '+run.label+'?'))return;
    el.disabled=true;
    try{
      await post('/review',{root:state.root,id:run.id,decision:el.dataset.decision,digest:run.details.patch_hash});
      await refreshAgentRuns();
    }catch(error){alert(error.message);el.disabled=false;}
  });
  window.initialWorkspaceLoad.then(window.refreshWorkflow);
})();
