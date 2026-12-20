let chart, previewToken = null, previewFilename = null, previewHeaders = [];
const fmt = n => new Intl.NumberFormat('en-US',{maximumFractionDigits:0}).format(Number(n||0));
const money = n => new Intl.NumberFormat('en-US',{style:'currency',currency:'USD',maximumFractionDigits:0}).format(Number(n||0));
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

function showView(id){
  document.querySelectorAll('.view').forEach(v=>v.classList.toggle('active-view',v.id===id));
  document.querySelectorAll('.nav').forEach(a=>a.classList.toggle('active',a.dataset.view===id));
  if(id==='overview') refreshOverview(); if(id==='policies') loadPolicies(); if(id==='audit') loadAudit(); if(id==='gateway') {loadGatewayEvents(); loadGatewayModels();} if(id==='logs') loadLogs();
}
document.querySelectorAll('[data-view]').forEach(a=>a.addEventListener('click',e=>{e.preventDefault();showView(a.dataset.view);history.replaceState(null,'','#'+a.dataset.view);}));
window.addEventListener('hashchange',()=>{const id=location.hash.slice(1);if(document.getElementById(id)?.classList.contains('view'))showView(id);});

async function loadPolicies(){
  const box=document.getElementById('policy-list');
  try{const policies=await fetch('/api/policies').then(r=>r.json());document.getElementById('ov-policies').textContent=policies.filter(p=>p.active).length;
    box.innerHTML=policies.length?policies.map(p=>`<div class="policy-item"><div class="policy-top"><b>${esc(p.name)}</b><span class="pill ${p.active?'good':'neutral'}">${p.active?'Active':'Inactive'}</span></div><p>${esc(p.description||'No description supplied.')}</p><small>IF <b>${esc(p.trigger_field)} ${esc(p.trigger_operator)} ${esc(p.trigger_value)}</b> THEN <b>${esc(p.required_field)} ${esc(p.required_operator)} ${esc(p.required_value)}</b> · ${esc(p.severity)} · v${p.version}</small><button class="text-button" data-toggle-policy="${p.id}">${p.active?'Deactivate':'Activate'}</button></div>`).join(''):'<div class="empty">No policies created yet. Create your first rule using the form.</div>';
    box.querySelectorAll('[data-toggle-policy]').forEach(b=>b.addEventListener('click',async()=>{await fetch(`/api/policies/${b.dataset.togglePolicy}/toggle`,{method:'POST'});loadPolicies();}));
  }catch(e){box.textContent='Could not load policies: '+e.message;}
}
document.getElementById('refresh-policies').addEventListener('click',loadPolicies);
document.getElementById('policy-form').addEventListener('submit',async e=>{
  e.preventDefault();const form=e.currentTarget;const data=Object.fromEntries(new FormData(form).entries());const msg=document.getElementById('policy-message');
  try{const r=await fetch('/api/policies',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});const d=await r.json();if(!r.ok)throw new Error(d.detail||'Could not save policy');msg.textContent=d.message;form.reset();form.elements.trigger_field.value='amount';form.elements.trigger_value.value='500';form.elements.required_field.value='manager_approval';form.elements.required_value.value='true';form.elements.materiality_field.value='amount';await loadPolicies();await refreshOverview();}catch(err){msg.textContent='Error: '+err.message;}
});

const fileInput=document.getElementById('decision-file');
fileInput.addEventListener('change',()=>document.getElementById('file-name').textContent=fileInput.files[0]?.name||'No file selected');
document.getElementById('upload-form').addEventListener('submit',async e=>{
  e.preventDefault();const file=fileInput.files[0];if(!file)return;const msg=document.getElementById('import-message');msg.textContent='Reading file…';
  try{const fd=new FormData();fd.append('file',file);const r=await fetch('/api/import/preview',{method:'POST',body:fd});const d=await r.json();if(!r.ok)throw new Error(d.detail||'Preview failed');previewToken=d.token;previewFilename=d.filename;previewHeaders=d.headers;renderMapping(d);msg.textContent=`Found ${fmt(d.row_count)} decision rows.`;}catch(err){msg.textContent='Error: '+err.message;}
});
function renderMapping(d){
  const panel=document.getElementById('mapping-panel');panel.hidden=false;document.getElementById('preview-summary').textContent=`${d.filename} · ${fmt(d.row_count)} rows · ${d.headers.length} source columns`;
  const suggestions={decision_id:['decision_id','id','request_id'],agent_name:['agent_name','agent','bot','model_name'],timestamp:['timestamp','created_at','date'],decision_type:['decision_type','type','task'],action:['action','decision','status','result'],amount:['amount','total','value','refund_amount'],currency:['currency'],reasoning:['reasoning','explanation','rationale','reason'],manager_approval:['manager_approval','approved_by_manager','manager_approved'],transaction_record:['transaction_record','receipt','has_receipt','record_present']};
  const fields=d.standard_fields;document.getElementById('mapping-fields').innerHTML=fields.map(field=>{const match=d.headers.find(h=>suggestions[field]?.includes(h.toLowerCase()))||'';return `<label>${esc(field)}${['decision_id','agent_name','action','amount'].includes(field)?' *':''}<select data-map-field="${field}"><option value="">— Do not map —</option>${d.headers.map(h=>`<option value="${esc(h)}" ${h===match?'selected':''}>${esc(h)}</option>`).join('')}</select></label>`}).join('');
  const sample=d.sample||[];document.getElementById('preview-table').innerHTML=sample.length?`<b>Source preview</b><div class="table-wrap"><table><thead><tr>${d.headers.slice(0,8).map(h=>`<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>${sample.map(row=>`<tr>${d.headers.slice(0,8).map(h=>`<td>${esc(row[h])}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`:'';
  panel.scrollIntoView({behavior:'smooth',block:'start'});
}
document.getElementById('commit-import').addEventListener('click',async()=>{
  if(!previewToken)return;const button=document.getElementById('commit-import'),msg=document.getElementById('commit-message');button.disabled=true;msg.textContent='Importing and evaluating…';
  try{const mapping={};document.querySelectorAll('[data-map-field]').forEach(s=>mapping[s.dataset.mapField]=s.value);const fd=new FormData();fd.append('token',previewToken);fd.append('filename',previewFilename);fd.append('mapping',JSON.stringify(mapping));const r=await fetch('/api/import/commit',{method:'POST',body:fd});const d=await r.json();if(!r.ok)throw new Error(d.detail||'Import failed');msg.textContent=d.message;previewToken=null;document.getElementById('mapping-panel').hidden=true;document.getElementById('upload-form').reset();document.getElementById('file-name').textContent='No file selected';await refreshOverview();await loadAudit();}catch(err){msg.textContent='Error: '+err.message;}finally{button.disabled=false;}
});

async function loadAudit(){
  try{const d=await fetch('/api/audit').then(r=>r.json());document.getElementById('audit-decisions').textContent=fmt(d.decision_count);document.getElementById('audit-violations').textContent=fmt(d.violation_count);document.getElementById('audit-exposure').textContent=money(d.exposure);document.getElementById('ov-decisions').textContent=fmt(d.decision_count);document.getElementById('ov-violations').textContent=fmt(d.violation_count);document.getElementById('ov-exposure').textContent=money(d.exposure);
    const rows=document.getElementById('audit-rows');rows.innerHTML=d.rows.length?d.rows.map(x=>`<tr><td>${esc(x.decision_id)}</td><td>${esc(x.agent_name)}</td><td>${esc(x.action)}</td><td>${money(x.amount)}</td><td>${esc(x.policy_name)} <small>v${x.policy_version}</small></td><td><span class="pill ${x.result==='Violation'?'bad':'good'}">${esc(x.result)}</span></td><td class="explanation">${esc(x.explanation)}</td><td><select class="review-select" data-review-status="${x.evaluation_id}"><option ${x.review_status==='Unreviewed'?'selected':''}>Unreviewed</option><option ${x.review_status==='Confirmed violation'?'selected':''}>Confirmed violation</option><option ${x.review_status==='Not a violation'?'selected':''}>Not a violation</option><option ${x.review_status==='Needs investigation'?'selected':''}>Needs investigation</option></select><input class="review-note" data-review-note="${x.evaluation_id}" placeholder="Auditor note" value="${esc(x.review_note||'')}"><button class="text-button" data-save-review="${x.evaluation_id}">Save review</button></td></tr>`).join(''):'<tr><td colspan="7" class="empty">No evaluations yet. Import decisions and create policies.</td></tr>';
    rows.querySelectorAll('[data-save-review]').forEach(b=>b.addEventListener('click',async()=>{const id=b.dataset.saveReview;const status=rows.querySelector(`[data-review-status="${id}"]`).value;const note=rows.querySelector(`[data-review-note="${id}"]`).value;const rr=await fetch(`/api/audit/${id}/review`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({status,note})});const rd=await rr.json();if(!rr.ok)alert(rd.detail||'Could not save review');else{b.textContent='Saved';setTimeout(()=>b.textContent='Save review',1200);}}));
    const imp=document.getElementById('recent-imports');imp.innerHTML=d.imports.length?d.imports.map(i=>`<div class="recent-item"><b>${esc(i.filename)}</b><span>${fmt(i.row_count)} rows · ${new Date(i.created_at).toLocaleString()}</span></div>`).join(''):'No decision files imported yet.';
  }catch(e){console.error(e);}
}
document.getElementById('refresh-audit').addEventListener('click',loadAudit);
async function refreshOverview(){await loadAudit();await loadPolicies();}

// Retained synthetic simulation workflow.
document.getElementById('strength').addEventListener('input',e=>document.getElementById('strength-label').textContent=e.target.value+'%');
document.getElementById('run').addEventListener('click',async()=>{
  const button=document.getElementById('run'),msg=document.getElementById('message');button.disabled=true;button.textContent='Running simulation…';msg.textContent='Generating synthetic decisions and drawing a sample.';
  try{const response=await fetch('/api/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({n_decisions:Number(document.getElementById('n').value),audit_budget:Number(document.getElementById('budget').value),inject_drift:document.getElementById('drift').checked,drift_strength:Number(document.getElementById('strength').value)/100,random_seed:42})});const d=await response.json();if(!response.ok)throw new Error(d.detail||'Request failed');
    document.getElementById('population').textContent=fmt(d.population);document.getElementById('audited').textContent=fmt(d.audited);document.getElementById('rate').textContent=(d.violation_rate*100).toFixed(2)+'%';document.getElementById('rate-ci').textContent=`Approx. 95% CI: ${(d.violation_ci_low*100).toFixed(2)}% – ${(d.violation_ci_high*100).toFixed(2)}%`;document.getElementById('exposure').textContent=money(d.estimated_exposure);document.getElementById('exposure-ci').textContent=`Approx. 95% CI: ${money(d.exposure_ci_low)} – ${money(d.exposure_ci_high)}`;
    document.getElementById('rows').innerHTML=d.sample_rows.map(r=>`<tr><td>${esc(r.decision_id)}</td><td>${money(r.amount)}</td><td>${esc(r.category)}</td><td>${esc(r.days_since_purchase)}</td><td>${r.agent_approved?'Approved':'Denied'}</td><td><span class="pill ${r.violation?'bad':'good'}">${esc(r.violation_type)}</span></td><td>${esc(r.risk_band)}</td></tr>`).join('');
    if(chart)chart.destroy();if(window.Chart)chart=new Chart(document.getElementById('chart'),{type:'bar',data:{labels:['Estimated exposure','Lower bound','Upper bound'],datasets:[{data:[d.estimated_exposure,d.exposure_ci_low,d.exposure_ci_high],backgroundColor:['#287457','#b6d7c6','#b6d7c6'],borderRadius:6,maxBarThickness:55}]},options:{plugins:{legend:{display:false}},scales:{y:{beginAtZero:true}}}});msg.textContent=`Completed. Sample includes ${d.improper_approvals_in_sample} improper approvals and ${d.improper_denials_in_sample} improper denials.`;
  }catch(err){msg.textContent='Error: '+err.message;}finally{button.disabled=false;button.innerHTML='Run assurance test <span>→</span>';}
});

if(location.hash&&document.getElementById(location.hash.slice(1))?.classList.contains('view'))showView(location.hash.slice(1));else showView('gateway');

// Bulk policy record import.
let policyPreviewToken = null;
const policyFile = document.getElementById('policy-file');
policyFile.addEventListener('change', () => document.getElementById('policy-file-name').textContent = policyFile.files[0]?.name || 'No file selected');
document.getElementById('policy-upload-form').addEventListener('submit', async e => {
  e.preventDefault(); const msg = document.getElementById('policy-import-message');
  try {
    const fd = new FormData(); fd.append('file', policyFile.files[0]);
    const r = await fetch('/api/policies/import/preview', {method:'POST', body:fd}); const d = await r.json();
    if (!r.ok) throw new Error(d.detail || 'Policy preview failed');
    policyPreviewToken = d.token;
    document.getElementById('policy-preview-summary').textContent = `${d.filename} · ${fmt(d.row_count)} policy records · ${d.headers.length} columns`;
    const suggestions = {name:['name','policy_name','control_name','title'],description:['description','policy_description','intent'],trigger_field:['trigger_field'],trigger_operator:['trigger_operator'],trigger_value:['trigger_value'],required_field:['required_field'],required_operator:['required_operator'],required_value:['required_value'],severity:['severity','risk'],materiality_field:['materiality_field','exposure_field']};
    document.getElementById('policy-mapping-fields').innerHTML = d.standard_fields.map(field => {
      const match = d.headers.find(h => suggestions[field]?.includes(h.toLowerCase())) || '';
      const required = ['name','trigger_field','trigger_operator','trigger_value','required_field','required_operator','required_value'].includes(field);
      return `<label>${esc(field)}${required?' *':''}<select data-policy-map="${field}"><option value="">— Do not map —</option>${d.headers.map(h=>`<option value="${esc(h)}" ${h===match?'selected':''}>${esc(h)}</option>`).join('')}</select></label>`;
    }).join('');
    document.getElementById('policy-preview-table').innerHTML = `<div class="table-wrap"><table><thead><tr>${d.headers.slice(0,8).map(h=>`<th>${esc(h)}</th>`).join('')}</tr></thead><tbody>${(d.sample||[]).map(row=>`<tr>${d.headers.slice(0,8).map(h=>`<td>${esc(row[h])}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
    document.getElementById('policy-mapping-panel').hidden = false; msg.textContent = 'Review the suggested field mapping, then create policies.';
  } catch(err) { msg.textContent = 'Error: ' + err.message; }
});
document.getElementById('commit-policy-import').addEventListener('click', async () => {
  if (!policyPreviewToken) return;
  const button = document.getElementById('commit-policy-import'), msg = document.getElementById('policy-commit-message'); button.disabled = true;
  try {
    const mapping = {}; document.querySelectorAll('[data-policy-map]').forEach(el => mapping[el.dataset.policyMap] = el.value);
    const fd = new FormData(); fd.append('token', policyPreviewToken); fd.append('mapping', JSON.stringify(mapping));
    const r = await fetch('/api/policies/import/commit', {method:'POST', body:fd}); const d = await r.json();
    if (!r.ok) throw new Error(d.detail || 'Policy import failed');
    msg.textContent = d.message + (d.errors?.length ? ' First skipped rows: ' + d.errors.map(x=>`#${x.row} ${x.error}`).join('; ') : '');
    policyPreviewToken = null; await loadPolicies(); await refreshOverview();
  } catch(err) { msg.textContent = 'Error: ' + err.message; } finally { button.disabled = false; }
});

// Show the local agent integration endpoint and its per-installation key.
async function loadIntegrationDetails() {
  try {
    const d = await fetch('/api/integration').then(r => r.json());
    document.getElementById('integration-key').value = d.api_key;
    document.getElementById('integration-status').textContent = 'Ready for agents running on this computer. Keep this key private.';
  } catch (e) { document.getElementById('integration-status').textContent = 'Could not load integration details: ' + e.message; }
}
document.getElementById('copy-integration-key').addEventListener('click', async () => {
  const key = document.getElementById('integration-key').value;
  try { await navigator.clipboard.writeText(key); document.getElementById('copy-integration-key').textContent = 'Copied'; }
  catch { document.getElementById('integration-status').textContent = 'Select and copy the key manually.'; }
});
loadIntegrationDetails();


async function loadGatewayEvents(){
  const rows=document.getElementById('gateway-rows');
  try{
    const d=await fetch('/api/gateway/events?limit=100').then(r=>r.json());
    const items=(d.llm_interactions||[]);
    rows.innerHTML=items.length?items.map(x=>{
      const p=(d.prompt_scans||[]).find(y=>y.id===x.prompt_event_id)||{};
      return `<tr><td>${esc(new Date(x.created_at).toLocaleString())}</td><td>${esc(x.provider)} / ${esc(x.model)}</td><td><span class="pill ${p.decision==='block'?'bad':p.decision==='flag'?'neutral':'good'}">${esc(p.decision||'—')} · ${esc(p.score??'')}</span></td><td><span class="pill ${x.output_decision==='block'?'bad':x.output_decision==='flag'?'neutral':'good'}">${esc(x.output_decision||'—')} · ${esc(x.output_score??'')}</span></td><td>${esc(x.status)}</td><td><small>${esc(x.trace_id)}</small></td><td><button class="text-button" data-gateway-detail="${x.id}">View details</button></td></tr>`;
    }).join(''):'<tr><td colspan="7" class="empty">No gateway requests yet. Connect a client to the gateway.</td></tr>';
    rows.querySelectorAll('[data-gateway-detail]').forEach(b=>b.addEventListener('click',async()=>{
      const detail=document.getElementById('gateway-detail');detail.textContent='Loading interaction…';
      try{const x=await fetch(`/api/gateway/interactions/${b.dataset.gatewayDetail}`).then(r=>r.json());
        detail.innerHTML=`<p><b>Trace:</b> ${esc(x.trace_id)} · <b>Model:</b> ${esc(x.provider)} / ${esc(x.model)}</p><h3>Prompt</h3><pre class="code-sample"><code>${esc(x.prompt_text)}</code></pre><h3>Model response</h3><pre class="code-sample"><code>${esc(x.response_text)}</code></pre><h3>Tool calls selected by the model</h3><pre class="code-sample"><code>${esc(JSON.stringify(x.tool_calls||[],null,2))}</code></pre><h3>PromptGuard explanation</h3><pre class="code-sample"><code>${esc(JSON.stringify(x.promptguard_explanation,null,2))}</code></pre><h3>Output scan explanation</h3><pre class="code-sample"><code>${esc(JSON.stringify(x.output_explanation,null,2))}</code></pre>`;
      }catch(e){detail.textContent='Could not load interaction: '+e.message;}
    }));
  }catch(e){rows.innerHTML=`<tr><td colspan="7">Could not load gateway activity: ${esc(e.message)}</td></tr>`;}
}
document.getElementById('refresh-gateway').addEventListener('click',loadGatewayEvents);


// Step 1: connect the UI directly to the OpenAI-compatible PromptGuard gateway.
async function loadGatewayModels(){
  const select=document.getElementById('direct-model'), reader=document.getElementById('policy-reader-model');
  try{const r=await fetch('/v1/models');const d=await r.json();if(!r.ok)throw new Error(d.detail||'Gateway is not reachable');
    const models=(d.data||[]).map(x=>x.id).filter(Boolean);const options=models.map(m=>`<option value="${esc(m)}">${esc(m)}</option>`).join('');
    select.innerHTML=options||'<option value="">No loaded models</option>';reader.innerHTML=options||'<option value="">No loaded models</option>';
    document.getElementById('direct-provider').value=`Connected · ${models.length} model(s)`;
  }catch(e){select.innerHTML='<option value="">Gateway unavailable</option>';reader.innerHTML='<option value="">Gateway unavailable</option>';document.getElementById('direct-provider').value='Not connected · '+e.message;}
}
document.getElementById('send-direct-prompt').addEventListener('click',async()=>{
  const prompt=document.getElementById('direct-prompt').value.trim(),model=document.getElementById('direct-model').value,msg=document.getElementById('direct-prompt-status'),out=document.getElementById('direct-result'),btn=document.getElementById('send-direct-prompt');
  if(!prompt){msg.textContent='Enter a prompt first.';return;}if(!model){msg.textContent='Select a loaded local model.';return;}
  btn.disabled=true;msg.textContent='PromptGuard is scanning the prompt…';out.hidden=true;
  try{const r=await fetch('/v1/chat/completions',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({model,stream:false,messages:[{role:'user',content:prompt}]})});const d=await r.json();
    if(!r.ok){const detail=d.detail||d.error?.message||'Gateway request failed';const info=typeof detail==='object'?detail:{error:detail};out.hidden=false;out.innerHTML=`<div class="result-heading bad-text">Prompt blocked or request failed</div><pre class="code-sample"><code>${esc(JSON.stringify(info,null,2))}</code></pre>`;msg.textContent='The prompt was not sent to the model. See scan explanation below.';return;}
    const answer=d.choices?.[0]?.message?.content??'';const meta=d.materiality||{};out.hidden=false;out.innerHTML=`<div class="result-heading">Model response</div><pre class="code-sample"><code>${esc(typeof answer==='string'?answer:JSON.stringify(answer,null,2))}</code></pre><div class="schema-list"><div><b>Trace ID</b><span>${esc(meta.trace_id||'—')}</span></div><div><b>PromptGuard</b><span>${esc(meta.promptguard_decision||'scanned')}</span></div><div><b>Output scan</b><span>${esc(meta.output_scan?.decision||'scanned')}</span></div><div><b>Decision ingestion</b><span>${meta.materiality_decision?'Structured decision stored and evaluated':'No structured decision detected in this response'}</span></div></div>`;
    msg.textContent='Completed. Prompt and output scans are recorded in Scan results & logs.';await loadGatewayEvents();await loadLogs();await refreshOverview();
  }catch(e){msg.textContent='Error: '+e.message;}finally{btn.disabled=false;}
});
document.getElementById('save-direct-decision').addEventListener('click',async()=>{
  const msg=document.getElementById('direct-decision-status');try{const record=JSON.parse(document.getElementById('direct-decision').value);const r=await fetch('/api/manual/decision',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(record)});const d=await r.json();if(!r.ok)throw new Error(d.detail||'Could not save decision');msg.textContent=d.message;await refreshOverview();await loadAudit();}catch(e){msg.textContent='Error: '+e.message;}
});

// Narrative policy document reader: model-generated drafts are reviewable and never auto-activated.
let policyDocumentToken=null;
const policyDoc=document.getElementById('policy-document');
policyDoc.addEventListener('change',()=>document.getElementById('policy-document-name').textContent=policyDoc.files[0]?.name||'No file selected');
document.getElementById('policy-document-form').addEventListener('submit',async e=>{
  e.preventDefault();const msg=document.getElementById('policy-reader-status'),file=policyDoc.files[0],model=document.getElementById('policy-reader-model').value;if(!file||!model){msg.textContent='Choose a document and a connected local model.';return;}
  msg.textContent='Extracting document text and asking the local model to draft testable controls…';
  try{const fd=new FormData();fd.append('file',file);fd.append('model',model);const r=await fetch('/api/policies/document/preview',{method:'POST',body:fd});const d=await r.json();if(!r.ok)throw new Error(d.detail||'Reader failed');policyDocumentToken=d.token;
    const box=document.getElementById('policy-drafts');box.hidden=false;const btn=document.getElementById('approve-policy-drafts');btn.hidden=false;
    box.innerHTML=d.drafts.length?d.drafts.map((x,i)=>`<label class="draft-card"><div class="draft-check"><input type="checkbox" data-draft-index="${i}" checked><b>${esc(x.name)}</b><span class="confidence">${Math.round((x.confidence||0)*100)}% confidence</span></div><p>${esc(x.description||'')}</p><div class="draft-rule"><b>IF</b> ${esc(x.trigger_field)} ${esc(x.trigger_operator)} ${esc(x.trigger_value)} <b>THEN</b> ${esc(x.required_field)} ${esc(x.required_operator)} ${esc(x.required_value)}</div><small>Source: “${esc(x.source_excerpt||'No excerpt returned')}”</small>${x.assumptions?`<p class="risk">Assumptions / review needed: ${esc(x.assumptions)}</p>`:''}<div class="draft-edit"><label>Rule name<input data-edit="name" data-index="${i}" value="${esc(x.name)}"></label><label>Severity<select data-edit="severity" data-index="${i}">${['Critical','High','Medium','Low'].map(v=>`<option ${v===(x.severity||'High')?'selected':''}>${v}</option>`).join('')}</select></label></div></label>`).join(''):'<div class="empty">No rules could be safely mapped to the current two-condition policy format. Use manual policy settings or upload a structured policy file.</div>';
    btn.disabled=!d.drafts.length;msg.textContent=`${d.message} ${d.skipped||0} candidate(s) omitted because required conditions were unclear or unsupported.`;
  }catch(err){msg.textContent='Error: '+err.message;}
});
document.getElementById('approve-policy-drafts').addEventListener('click',async()=>{
  if(!policyDocumentToken)return;const msg=document.getElementById('policy-draft-commit'),selected=[...document.querySelectorAll('[data-draft-index]:checked')].map(x=>Number(x.dataset.draftIndex));
  if(!selected.length){msg.textContent='Select at least one rule.';return;}
  // Send edited names/severity back as part of the selected index list; all other extracted fields remain visible for manual review.
  const edits={};document.querySelectorAll('[data-edit]').forEach(el=>{const i=el.dataset.index;edits[i]=edits[i]||{};edits[i][el.dataset.edit]=el.value;});const fd=new FormData();fd.append('token',policyDocumentToken);fd.append('selected',JSON.stringify(selected));fd.append('edits',JSON.stringify(edits));
  try{const r=await fetch('/api/policies/document/commit',{method:'POST',body:fd});const d=await r.json();if(!r.ok)throw new Error(d.detail||'Could not approve rules');msg.textContent=d.message;policyDocumentToken=null;document.getElementById('approve-policy-drafts').hidden=true;await loadPolicies();await refreshOverview();}catch(e){msg.textContent='Error: '+e.message;}
});

async function loadLogs(){
  try{const d=await fetch('/api/gateway/events?limit=100').then(r=>r.json()),items=d.llm_interactions||[],rows=document.getElementById('log-rows');
    rows.innerHTML=items.length?items.map(x=>{const p=(d.prompt_scans||[]).find(y=>y.id===x.prompt_event_id)||{};return `<tr><td>${esc(new Date(x.created_at).toLocaleString())}</td><td>${esc(x.provider)} / ${esc(x.model)}</td><td><span class="pill ${p.decision==='block'?'bad':p.decision==='flag'?'neutral':'good'}">${esc(p.decision||'—')} · ${esc(p.score??'')}</span></td><td>${esc(x.output_decision||'—')} · ${esc(x.output_score??'')}</td><td>${esc(x.status)}</td><td><small>${esc(x.trace_id)}</small></td><td><button class="text-button" data-log-detail="${x.id}">Inspect</button></td></tr>`}).join(''):'<tr><td colspan="7" class="empty">No gateway interactions recorded.</td></tr>';
    rows.querySelectorAll('[data-log-detail]').forEach(b=>b.addEventListener('click',async()=>{const box=document.getElementById('log-detail');try{const x=await fetch(`/api/gateway/interactions/${b.dataset.logDetail}`).then(r=>r.json());box.innerHTML=`<p><b>Trace:</b> ${esc(x.trace_id)} · ${esc(x.provider)} / ${esc(x.model)}</p><h3>Prompt</h3><pre class="code-sample"><code>${esc(x.prompt_text)}</code></pre><h3>Response</h3><pre class="code-sample"><code>${esc(x.response_text)}</code></pre><h3>Tool calls</h3><pre class="code-sample"><code>${esc(JSON.stringify(x.tool_calls||[],null,2))}</code></pre><h3>Prompt scan</h3><pre class="code-sample"><code>${esc(JSON.stringify(x.promptguard_explanation,null,2))}</code></pre><h3>Output scan</h3><pre class="code-sample"><code>${esc(JSON.stringify(x.output_explanation,null,2))}</code></pre>`}catch(e){box.textContent=e.message}}));
  }catch(e){document.getElementById('log-rows').innerHTML=`<tr><td colspan="7">${esc(e.message)}</td></tr>`;}
}
document.getElementById('refresh-logs').addEventListener('click',loadLogs);
