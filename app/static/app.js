'use strict';
const $ = id => document.getElementById(id);
const escapeHTML = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
const requestId = () => typeof crypto.randomUUID === 'function' ? crypto.randomUUID() : Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2,'0')).join('');
const directions = ['left', 'right', 'up', 'down'];
const arrows = ['←', '→', '↑', '↓'];
const operatorMode = new URLSearchParams(location.search).has('setup');
document.body.classList.toggle('operator-mode', operatorMode);
let state = null, config = null, source = null, activity = [], tab = 'questions';
let rejection = null;
let saving = false, dragging = null, cardStarted = 0, shownCard = '', fetchSequence = 0;
let refreshTimer = null, toastTimer = null, openedReview = null, connected = true, serverStopped = false;

async function api(path, body) {
  const response = await fetch('/api' + path, body === undefined ? {} : {
    method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify(body)
  });
  if (!response.ok) {
    let result;
    try { result = await response.json(); } catch { result = {detail: 'The server could not complete this request.'}; }
    const detail = Array.isArray(result.detail) ? result.detail.map(x => x.msg).join('; ') : result.detail;
    throw new Error(detail || `Request failed (${response.status})`);
  }
  return response.json();
}
function toast(message) {
  $('toast').textContent = message; $('toast').hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => $('toast').hidden = true, 6000);
}
function setTab(name) {
  tab = name;
  document.querySelectorAll('[data-tab]').forEach(button => button.setAttribute('aria-selected', String(button.dataset.tab === name)));
  ['questions','documents','activity','usage'].forEach(t => $(t + '-view').hidden = t !== name);
  if (name === 'documents') renderDocuments();
  if (name === 'activity') renderActivity();
  if (name === 'usage') renderUsage();
}
function sessionPath(suffix = '') { return '/sessions/' + state.id + suffix; }
async function refresh() {
  if (!state || serverStopped) return;
  const id = state.id, sequence = ++fetchSequence;
  try {
    const next = await api('/sessions/' + id);
    if (sequence === fetchSequence && state?.id === id) { state = next; render(); }
  } catch (error) { connected = false; renderStatus(); }
}
function queueRefresh() {
  clearTimeout(refreshTimer); refreshTimer = setTimeout(refresh, 100);
}
async function loadSession(id) {
  source?.close(); source = null; fetchSequence++;
  serverStopped = false;
  state = await api('/sessions/' + id);
  try { rejection = JSON.parse(sessionStorage.getItem('rejection:' + id)); } catch { rejection = null; }
  location.hash = id;
  $('home').hidden = true; $('workspace').hidden = false; $('new-button').hidden = false;
  activity = await api('/sessions/' + id + '/activity');
  shownCard = ''; openedReview = null; connected = true; setTab('questions'); render();
  const after = activity.length ? activity[activity.length - 1].id : 0;
  source = new EventSource('/api/sessions/' + id + '/events?after=' + after);
  source.onopen = () => { connected = true; refresh(); };
  source.onmessage = event => {
    if (state?.id !== id) return;
    const entry = JSON.parse(event.data);
    if (!activity.some(x => x.id === entry.id)) activity.push(entry);
    if (tab === 'activity') renderActivity();
    queueRefresh();
  };
  source.addEventListener('shutdown', () => {
    serverStopped = true; connected = false;
    source.close(); clearTimeout(refreshTimer); fetchSequence++;
    renderStatus();
  });
  source.onerror = () => { connected = false; renderStatus(); };
}
async function home() {
  source?.close(); source = null; rejection = null; state = null; fetchSequence++; location.hash = '';
  $('review-dialog').close(); $('source-dialog').close();
  $('home').hidden = false; $('workspace').hidden = true; $('new-button').hidden = true;
  const sessions = await api('/sessions');
  $('recent').hidden = sessions.length === 0;
  $('recent-list').innerHTML = sessions.map(s => `<button class="recent-item" data-session="${s.id}"><strong>${escapeHTML(s.title)}</strong><small>${s.answered} answers · ${s.provider === 'demo' ? 'Demo' : 'LLM'} · ${new Date(s.updated_at).toLocaleDateString()}</small></button>`).join('');
  $('recent-list').querySelectorAll('button').forEach(b => b.onclick = () => loadSession(b.dataset.session).catch(e => toast(e.message)));
}
function render() {
  if (!state) return;
  $('session-title').textContent = state.title;
  $('mode-label').textContent = state.provider === 'demo' ? 'PRACTICE SESSION' : 'YOUR PREFERENCES';
  $('answered-count').textContent = state.counts.answered;
  $('pause-button').textContent = state.paused ? 'Resume' : 'Pause';
  $('undo-button').disabled = (!state.counts.answered && !rejection) || saving;
  $('undo-button').textContent = rejection ? 'Back to choices' : 'Undo last answer';
  $('error-panel').hidden = !state.error;
  $('error-text').textContent = state.error ? (operatorMode ? state.error : state.calls >= state.max_calls ? 'Question preparation reached its call limit. Your answers are saved. Continue below to allow 20 more calls.' : 'We couldn’t prepare the next choices. Your answers are saved; please retry.') : '';
  $('retry-button').textContent = state.calls >= state.max_calls ? 'Continue with 20 more calls' : 'Retry generation';
  $('export-side').href = '/api' + sessionPath('/export');
  $('edit-count').textContent = state.edits.length || '';
  $('call-count').textContent = `${state.calls} / ${state.max_calls} model calls`;
  $('topic-list').innerHTML = state.topics.map(t => `<div class="topic ${state.question?.topic === t.name ? 'active' : ''}">${escapeHTML(t.name)}<span>${t.answered || '—'}</span></div>`).join('');
  renderQuestion(); renderStatus();
  if (tab === 'documents') renderDocuments();
  if (tab === 'usage') renderUsage();
  if (state.review) {
    renderReview();
    if (openedReview !== state.review.id) {
      openedReview = state.review.id;
      if (!$('review-dialog').open) $('review-dialog').showModal();
    }
  }
}
function renderStatus() {
  if (!state) return;
  const jobs = state.jobs;
  let status;
  if (serverStopped) status = 'Server stopped. Restart it, then reload to resume.';
  else if (!connected) status = 'Connection interrupted. Reconnecting to saved progress…';
  else if (saving) status = 'Saving your answer…';
  else if (state.error) status = 'Generation needs attention. Your answers are saved.';
  else if (state.paused) status = 'Paused · your progress is saved';
  else if (jobs.length) {
    const job = jobs.find(j => j.kind !== 'expand') || jobs[0];
    const elapsed = Math.max(0, Math.floor((Date.now() - new Date(job.started_at)) / 1000));
    const label = {bootstrap:'Preparing your first choices', expand:'Preparing related situations', reconcile:'Considering your preferences', synthesize:'Bringing your choices together'}[job.kind];
    status = `${label} · ${elapsed}s`;
  } else status = state.review ? 'Your preferences are ready to check' : state.question ? 'Saved · ready for your next choice' : 'Saved · ready to check your preferences';
  $('status-text').textContent = status;
  $('status-indicator').classList.toggle('busy', !serverStopped && (!!jobs.length || saving));
  $('queue-note').textContent = `${state.counts.answered} choices recorded · ${state.counts.ready} questions ready` + (operatorMode ? ` · ${state.counts.conditional} conditional · ${state.counts.pending} awaiting synthesis` : '');
}
function renderQuestion() {
  if (dragging) return;
  const q = state.question;
  if (q && rejection && (rejection.question !== q.id || rejection.version !== q.version)) setRejection(null);
  const key = q ? q.id + ':' + q.version + ':' + (rejection?.stage || '') : `${state.paused}:${state.review_requested}:${state.review?.id}:${state.bootstrapped}:${state.ready_for_review}:${state.jobs.length}:${state.error}`;
  if (shownCard === key) return;
  shownCard = key; cardStarted = performance.now();
  const host = $('question-host');
  if (!q) {
    let title = 'Finding the useful questions', text = 'Preparing a few situations to understand what would work for you.', action = '';
    if (state.paused) { title = 'Take your time.'; text = 'Your choices are saved.'; action = '<button class="primary" data-wait-action="resume">Keep choosing</button>'; }
    else if (state.review) { title = 'Does this sound right?'; text = 'Check that the choices you made reflect what you want.'; action = '<button class="primary" data-wait-action="open">Check my preferences</button>'; }
    else if (state.review_requested) { title = 'Bringing it all together'; text = 'Including your latest answers and preparing a version you can review.'; }
    else if (state.bootstrapped) { title = state.ready_for_review ? 'A good place to check in.' : 'Preparing the next useful question'; text = state.ready_for_review ? 'Check what we have learned about your preferences, including anything still open.' : 'Your answers are saved. We are checking which follow-ups still make sense.'; action = '<button class="primary" data-wait-action="review">Check my preferences</button>'; }
    if (state.bootstrapped && !state.question && !state.jobs.length && !state.paused && !state.review && !state.review_requested) { title = 'A good place to check in.'; text = 'There are no more questions ready. Check your choices and anything still open.'; }
    if (state.error && !state.bootstrapped) { title = 'Your session is saved.'; text = 'Please retry preparing your first choices.'; }
    host.innerHTML = `<div class="waiting"><span class="waiting-symbol" aria-hidden="true">✳</span><h2>${title}</h2><p>${text}</p>${action}</div>`;
    host.querySelector('[data-wait-action]')?.addEventListener('click', event => {
      const action = event.currentTarget.dataset.waitAction;
      if (action === 'open') $('review-dialog').showModal(); else doAction(action);
    });
    return;
  }
  const choices = cardChoices();
  host.innerHTML = `<article class="question-card" aria-labelledby="question-title">
    <div class="card-top"><span class="topic-pill">${escapeHTML(q.topic)}</span><button class="quiet" id="context-button">Why this question?</button></div>
    ${rejection ? `<p class="rejection-context">${escapeHTML(q.text)}</p>` : ''}
    <h2 id="question-title">${rejection ? (rejection.stage === 'text' ? 'Tell us what would fit' : 'What doesn’t fit?') : escapeHTML(q.text)}</h2>
    ${rejection?.stage === 'text' ? `<form id="response-form"><label for="response-reason">What best describes your response?</label><select id="response-reason"><option value="other">Something else</option><option value="missing_option">An option is missing</option><option value="wrong_framing">The question is framed wrong</option><option value="not_applicable">This doesn’t apply to me</option><option value="not_sure">I’m not sure</option><option value="dont_care">I don’t care</option></select><label for="response-text">Your response</label><textarea id="response-text" rows="4" maxlength="2000" placeholder="What are we missing?">${escapeHTML(rejection.text || '')}</textarea><p class="field-hint">Up to 2,000 characters. Optional when you select a reason.</p><button class="primary" type="submit">Save response</button></form>` : `
    <div class="options decision-board" aria-label="Answers arranged by direction">
      ${[2,0,1,3].filter(i => choices[i]).map(i => { const o = choices[i]; return `<button class="option" data-option="${escapeHTML(o.id)}" data-direction="${directions[i]}" aria-label="${directions[i]}: ${escapeHTML(o.label)}"><span class="direction" aria-hidden="true">${arrows[i]}</span><span>${escapeHTML(o.label)}</span></button>`; }).join('')}
      <div class="swipe-zone" id="swipe-zone" tabindex="0" role="group" aria-label="Drag from here toward an answer, or press its arrow key."><span class="drag-handle" aria-hidden="true">✥</span><span class="drag-caption">Drag here</span></div>
    </div>
    <div class="swipe-label" id="swipe-label" aria-live="polite">Tap an answer, use arrow keys, or drag toward it</div>
    `}
    ${rejection ? '<button class="quiet" id="rejection-back">Back to choices</button>' : ''}
  </article>`;
  host.querySelectorAll('[data-option]').forEach(b => b.onclick = () => submit(b.dataset.option, 'tap'));
  $('context-button').onclick = showContext;
  if (rejection) $('rejection-back').onclick = () => { setRejection(null); shownCard = ''; render(); $('swipe-zone')?.focus({preventScroll:true}); };
  if (rejection?.stage === 'text') {
    $('response-reason').value = rejection.reason || 'other';
    $('response-text').oninput = () => setRejection({...rejection, text:$('response-text').value});
    $('response-reason').onchange = () => setRejection({...rejection, reason:$('response-reason').value});
    $('response-form').onsubmit = event => {
      event.preventDefault();
      const reason = $('response-reason').value, text = $('response-text').value.trim();
      if (reason === 'other' && !text) { toast('Type a response or choose a reason.'); $('response-text').focus(); return; }
      saveAnswer('none_fit', 'tap', {rejection_reason:reason, response_text:text});
    };
  } else bindSwipe(q, choices);
}
function setRejection(value) {
  rejection = value;
  try {
    if (value) sessionStorage.setItem('rejection:' + state.id, JSON.stringify(value));
    else sessionStorage.removeItem('rejection:' + state.id);
  } catch { /* Continue in memory if browser storage is unavailable. */ }
}
function cardChoices() {
  if (rejection?.stage === 'text') return [];
  if (rejection) return [
    {id:'type_response', label:'Let me type / another reason'},
    {id:'wrong_framing', label:'The question is framed wrong'},
    {id:'missing_option', label:'An option is missing'},
    {id:'dont_care', label:"I don’t care"},
  ];
  const options = state.question?.options || [];
  return [options[0], options[1], options[2], {id:'none_fit', label:'None fit / something else'}];
}
function submit(option, method) {
  if (saving || !state.question) return;
  if (!rejection && option === 'none_fit') {
    setRejection({question:state.question.id, version:state.question.version, stage:'reason', started:Date.now()});
  } else if (rejection && option === 'type_response') {
    setRejection({...rejection, stage:'text'});
  } else {
    return saveAnswer(rejection ? 'none_fit' : option, method, rejection ? {rejection_reason:option} : {});
  }
  shownCard = ''; render();
  (rejection.stage === 'text' ? $('response-text') : $('swipe-zone'))?.focus({preventScroll:true});
}
async function saveAnswer(option, method, details = {}) {
  if (saving || !state.question) return;
  const q = state.question;
  const body = {question_id:q.id, question_version:q.version, option_id:option,
    ...details, request_id:requestId(), method, elapsed_ms:Math.min(86400000, Math.floor(performance.now()-cardStarted))};
  saving = true; renderStatus();
  $('question-host').querySelectorAll('button').forEach(b => b.disabled = true);
  try {
    const next = await api(sessionPath('/answers'), body);
    setRejection(null); fetchSequence++; state = next;
    toast('Answer saved. You can undo your last choice.');
  } catch (error) {
    toast(error.message); await refresh();
  } finally {
    saving = false; shownCard = ''; render(); $('swipe-zone')?.focus({preventScroll:true});
  }
}
function bindSwipe(q, choices) {
  const zone = $('swipe-zone');
  zone.onpointerdown = event => {
    if (saving || !event.isPrimary || (event.pointerType === 'mouse' && event.button !== 0)) return;
    dragging = {x:event.clientX, y:event.clientY, id:event.pointerId, question:q.id, version:q.version, direction:null};
    zone.setPointerCapture(event.pointerId);
    zone.classList.add('dragging');
  };
  zone.onpointermove = event => {
    if (!dragging || event.pointerId !== dragging.id) return;
    const dx = event.clientX - dragging.x, dy = event.clientY - dragging.y;
    const ax = Math.abs(dx), ay = Math.abs(dy);
    let direction = null;
    if (Math.max(ax,ay) >= 55 && Math.min(ax,ay) < Math.max(ax,ay) * .55) direction = ax > ay ? (dx < 0 ? 'left':'right') : (dy < 0 ? 'up':'down');
    const index = directions.indexOf(direction);
    if (!choices[index]) direction = null;
    dragging.direction = direction;
    zone.classList.toggle('ready', !!direction);
    zone.style.transform = `translate(${dx * .08}px, ${dy * .08}px)`;
    $('swipe-label').textContent = direction ? 'Release: ' + choices[index].label : 'Keep dragging toward one answer';
    document.querySelectorAll('.option').forEach(b => b.classList.toggle('highlight', b.dataset.direction === direction));
  };
  function finish(event, cancelled=false) {
    if (!dragging || event.pointerId !== dragging.id) return;
    const gesture = dragging; dragging = null;
    zone.style.transform = ''; zone.classList.remove('dragging','ready');
    document.querySelectorAll('.option').forEach(b => b.classList.remove('highlight'));
    if ($('swipe-label')) $('swipe-label').textContent = 'Tap an answer, use arrow keys, or drag toward it';
    if (gesture.question !== state.question?.id || gesture.version !== state.question?.version) {
      toast('That question changed while you were choosing. Please use the updated card.'); shownCard=''; renderQuestion(); return;
    }
    if (!cancelled && gesture.direction) submit(choices[directions.indexOf(gesture.direction)].id, 'swipe');
    else renderQuestion();
  }
  zone.onpointerup = event => finish(event);
  zone.onpointercancel = event => finish(event, true);
  zone.onlostpointercapture = event => finish(event, true);
}
function showContext() {
  const q = state.question;
  if (!q) return;
  $('source-content').innerHTML = `<p>${escapeHTML(q.why)}</p>` + (operatorMode ? q.sources.map(name => {
    const doc = state.originals.find(d => d.name === name);
    return `<details class="document"><summary>${escapeHTML(name)}</summary><div class="document-body"><pre class="source-text">${escapeHTML(doc?.content || 'Source unavailable')}</pre></div></details>`;
  }).join('') : '');
  $('source-dialog').showModal();
}
function renderDocuments() {
  if (!state) return;
  const host = $('document-list');
  const key = state.id + ':' + state.version + ':' + state.edits.length;
  if (host.dataset.key === key) return;
  host.dataset.key = key;
  host.innerHTML = state.documents.map((doc,index) => {
    const original = state.originals.find(d => d.name === doc.name);
    const edits = state.edits.filter(e => e.document === doc.name);
    return `<details class="document"><summary>${escapeHTML(doc.name)} ${edits.length ? '· ' + edits.length + ' edits' : '· unchanged'}</summary><div class="document-body"><div class="document-view-tabs"><button class="secondary" data-doc-view="draft" data-doc-index="${index}">Current draft</button><button class="secondary" data-doc-view="original" data-doc-index="${index}">Original</button></div><pre id="doc-text-${index}">${escapeHTML(doc.content)}</pre>${edits.map(e => `<details class="change"><summary>${escapeHTML(e.reason)}</summary><small>Based on ${e.answer_ids.length} answer(s) · version ${e.version}</small><p>Removed / replaced</p><pre class="diff-delete">${escapeHTML(e.before)}</pre><p>Proposed text</p><pre class="diff-add">${escapeHTML(e.after)}</pre></details>`).join('')}</div></details>`;
  }).join('');
  host.querySelectorAll('[data-doc-view]').forEach(b => b.onclick = () => {
    const index = Number(b.dataset.docIndex), doc = state.documents[index];
    $('doc-text-' + index).textContent = b.dataset.docView === 'draft' ? doc.content : state.originals.find(d => d.name === doc.name).content;
  });
  if (state.missing_links.length) host.insertAdjacentHTML('beforeend', `<p class="field-hint">${state.missing_links.length} referenced local records were not supplied. They remain unavailable; no external records have been verified.</p>`);
}
function renderActivity() {
  const labels = {imported:'Session started.', answer_saved:'Your choice was saved.', answer_undone:'Your last choice was undone.',
    questions_prepared:'Related questions are ready.', branches_activated:'Your choice opened a useful follow-up.',
    questions_invalidated:'Questions that no longer fit were set aside.', draft_updated:'Your preferences have been incorporated.',
    job_started:'Preparing questions around your choices.', job_completed:'Ready for the next step.',
    job_failed:'Question preparation needs attention. Your choices are saved.', job_interrupted:'Preparation stopped. Your choices are saved.',
    job_discarded:'An outdated result was set aside.', generation_usage:'Generation usage updated.', stale_edits_skipped:'Including your more recent choices.', stale_generation_skipped:'Including your more recent choices.', answer_layout_updated:'Down opens a follow-up when none of the choices fit.',
    review_ready:'Your preferences are ready to check.', review:'Bringing your choices together.',
    accepted:'You confirmed your preferences.', continue:'Continuing with your choices.', pause:'Session paused.',
    resume:'Session resumed.', retry:'Trying again.', recovered:'Your saved session was recovered.',
    preference_round_started:'Starting a fresh preference interview.', budget_reached:'Preparation is paused. Your choices are saved.'};
  $('activity-list').innerHTML = activity.slice().reverse().map(e => `<li><time>${new Date(e.time).toLocaleTimeString()}</time><div>${escapeHTML(operatorMode ? e.message : labels[e.kind] || 'Progress saved.')}</div>${operatorMode && Object.keys(e.details).length ? `<details><summary>${escapeHTML(e.kind)}</summary><pre>${escapeHTML(JSON.stringify(e.details,null,2))}</pre></details>` : ''}</li>`).join('') || '<p class="empty">Your progress will appear here.</p>';
}
const tokenFields = [['input_tokens', 'Input'], ['cached_input_tokens', 'Input cached'], ['output_tokens', 'Output']];
const tokenFormat = new Intl.NumberFormat();
function tokenValue(row, field) {
  if (!Number.isFinite(row[field])) return '—';
  return (row.usage_missing?.[field] > 0 ? '≥ ' : '') + tokenFormat.format(row[field]);
}
function tokenMetrics(row) {
  return `<dl class="token-metrics">${tokenFields.map(([field,label]) => `<div><dt>${label}</dt><dd data-token="${field}">${tokenValue(row,field)}</dd></div>`).join('')}</dl>`;
}
function renderUsage() {
  if (!state) return;
  const jobs = state.usage_history || [];
  const totals = {usage_missing:{}};
  for (const [field] of tokenFields) {
    const known = jobs.filter(j => Number.isFinite(j[field]));
    totals[field] = known.length ? known.reduce((sum,j) => sum+j[field],0) : (jobs.length ? null : 0);
    totals.usage_missing[field] = jobs.filter(j => !Number.isFinite(j[field]) || j.usage_missing?.[field] > 0).length;
  }
  $('usage-totals').innerHTML = tokenMetrics(totals);
  const running = jobs.filter(j => j.status === 'running').length;
  $('usage-summary').textContent = `${jobs.length} generation cycles · ${running} running` + (state.provider === 'demo' ? ' · Practice mode uses no API tokens' : '');
  const names = {bootstrap:'Initial questions', expand:'Branch exploration', reconcile:'Process answers', synthesize:'Final synthesis'};
  const statuses = {running:'Running', complete:'Complete', discarded:'Discarded', interrupted:'Interrupted', failed:'Failed'};
  // Preserve expanded request details when live usage updates arrive.
  const open = new Set([...$('usage-list').querySelectorAll('details[open]')].map(el => el.dataset.job));
  $('usage-list').innerHTML = jobs.map((job,i) => ({job,i})).reverse().map(({job,i}) => {
    const duration = Number.isFinite(job.elapsed_seconds) ? `${job.elapsed_seconds}s` : job.status === 'running' ? 'In progress' : 'Duration unavailable';
    const requests = Number.isFinite(job.http_requests) ? `${job.http_requests} API request${job.http_requests === 1 ? '' : 's'}` : 'Request count unavailable';
    return `<article class="usage-cycle" data-cycle="${escapeHTML(job.id)}"><div class="usage-heading"><h3>Cycle ${i+1} · ${escapeHTML(names[job.kind] || job.kind)}</h3><span class="pill usage-status-${escapeHTML(job.status)}">${escapeHTML(statuses[job.status] || job.status)}</span></div>
      <p class="usage-meta">${escapeHTML(new Date(job.started_at).toLocaleString())} · ${escapeHTML(duration)}<br>${escapeHTML(job.model || 'Model not recorded yet')} · ${requests}</p>
      ${tokenMetrics(job)}
      ${job.usage_attempts?.length ? `<details data-job="${escapeHTML(job.id)}" ${open.has(job.id) ? 'open' : ''}><summary>API requests${job.repair_attempts ? ` · ${job.repair_attempts} repair` : ''}</summary>${job.usage_attempts.map(a => `<div class="usage-attempt"><p>Request ${a.attempt}${a.attempt > 1 ? ' · repair' : ''} · ${escapeHTML(a.status.replaceAll('_',' '))}</p>${tokenMetrics(a)}</div>`).join('')}</details>` : ''}
    </article>`;
  }).join('') || '<p class="empty">Generation cycles will appear here as they start.</p>';
}
function renderReview() {
  const r = state.review;
  const accepted = state.acceptances.find(a => a.snapshot_id === r.id);
  $('review-content').innerHTML = `${accepted ? '<div class="accepted">Your preferences are confirmed. You can keep refining whenever you want.</div>' : ''}
    <p class="review-summary">Here are the choices you made. Do they reflect what you would want to happen?</p>
    ${operatorMode && r.blockers.length ? `<div class="review-warning">Internal issues still need resolution; confirming preferences does not approve the source plan.<ul>${r.blockers.map(b => `<li>${escapeHTML(b)}</li>`).join('')}</ul></div>` : ''}
    ${r.answers.map(a => `<div class="review-finding">${escapeHTML(a.question_text)}<strong>${escapeHTML(a.label)}</strong>${a.response_text ? `<p class="participant-response">${escapeHTML(a.response_text)}</p>` : ''}</div>`).join('') || '<p class="field-hint">There are no preferences recorded yet.</p>'}
    ${r.unresolved.length ? '<p class="field-hint">“Not sure” remains open. “Don’t care” delegates that particular choice. “None fit” means we need a better question.</p>' : ''}
    ${operatorMode ? `<details class="document"><summary>Internal synthesis and source artifacts</summary><div class="document-body"><p>${escapeHTML(r.summary)}</p><p class="review-meta">Version ${r.version} · snapshot ${r.id.slice(0,8)}</p>${r.documents.map(d => `<details class="document"><summary>${escapeHTML(d.name)}</summary><pre>${escapeHTML(d.content)}</pre></details>`).join('')}${r.findings.map(f => `<div class="review-finding">${escapeHTML(f.text)}<small>${escapeHTML(f.status)} · ${escapeHTML(Array.isArray(f.sources) ? f.sources.join(', ') : f.source)}</small></div>`).join('')}</div></details>` : ''}`;
  $('export-review').href = '/api' + sessionPath('/export');
  $('accept-form').hidden = !!accepted;
  $('accept-button').disabled = !r.answers.length;
}
async function doAction(action) {
  if (!state) return;
  try {
    state = await api(sessionPath('/actions/' + action), {}); fetchSequence++;
    if (action === 'continue') { $('review-dialog').close(); openedReview=null; }
    shownCard = ''; render();
  } catch (error) { toast(error.message); }
}
$('start-form').onsubmit = async event => {
  event.preventDefault(); $('start-button').disabled = true; $('start-button').textContent = 'Starting…';
  try {
    const files = [...$('documents').files];
    const documents = await Promise.all(files.map(async f => ({name:f.name, content:await f.text()})));
    const created = await api('/sessions', {title:$('title').value, provider:$('provider').value, documents});
    await loadSession(created.id);
  } catch (error) { toast(error.message); }
  finally { $('start-button').disabled = false; $('start-button').textContent = 'Start choosing'; }
};
$('upload-button').onclick = () => $('documents').click();
$('documents').onchange = () => {
  const files = [...$('documents').files];
  $('upload-title').textContent = files.length ? `${files.length} document${files.length > 1 ? 's' : ''} selected` : 'Choose Markdown files';
  $('upload-hint').textContent = files.length ? files.map(f=>f.name).join(', ') : 'Or use the included cell-archiving proposal';
  if (files.length && $('title').value === 'Archiving unused cells') $('title').value = files[0].name.replace(/\.md$/,'').replace(/[_-]/g,' ');
};
$('provider').onchange = () => {
  $('provider-hint').textContent = $('provider').value === 'demo' ? 'Scripted questions let you try the full flow. Real proposal analysis uses your API key.' : config?.api_configured ? `Using ${config.model}. Documents are sent to the configured API provider.` : 'Set LLM_API_KEY and LLM_MODEL in the server environment, then restart. No key is entered in this browser.';
};
$('home-button').onclick = $('new-button').onclick = () => home().catch(e=>toast(e.message));
$('pause-button').onclick = () => doAction(state.paused ? 'resume':'pause');
$('retry-button').onclick = () => doAction('retry');
$('review-button').onclick = $('review-mobile').onclick = () => { if(state.review) $('review-dialog').showModal(); else doAction('review'); };
$('continue-button').onclick = () => doAction('continue');
$('close-review').onclick = () => $('review-dialog').close();
$('close-source').onclick = () => $('source-dialog').close();
$('undo-button').onclick = async () => {
  if (saving) return;
  if (rejection) { setRejection(null); shownCard = ''; render(); $('swipe-zone')?.focus({preventScroll:true}); return; }
  try { state = await api(sessionPath('/undo'), {request_id:requestId()}); fetchSequence++; shownCard=''; render(); toast('Last choice undone. We’ll reconsider the related questions.'); }
  catch(error) { toast(error.message); }
};
$('accept-form').onsubmit = async event => {
  event.preventDefault(); $('accept-button').disabled = true;
  try { state = await api(sessionPath('/accept'), {snapshot_id:state.review.id, reviewer:$('reviewer').value || 'Participant'}); fetchSequence++; render(); toast('Your preferences are confirmed.'); }
  catch(error) { toast(error.message); $('accept-button').disabled = false; }
};
document.querySelectorAll('[data-tab]').forEach(b => b.onclick = () => setTab(b.dataset.tab));
document.addEventListener('keydown', event => {
  if (!state?.question || tab !== 'questions' || saving || event.repeat || document.querySelector('dialog[open]') || /INPUT|TEXTAREA|SELECT/.test(event.target.tagName) || (event.target.tagName === 'BUTTON' && !event.target.closest('.option'))) return;
  if (rejection?.stage === 'text') return;
  const choices = cardChoices();
  const index = ['ArrowLeft','ArrowRight','ArrowUp','ArrowDown'].indexOf(event.key);
  if (index >= 0 && choices[index]) { event.preventDefault(); submit(choices[index].id, 'keyboard'); }
});
setInterval(renderStatus, 1000);
document.addEventListener('visibilitychange', () => { if(!document.hidden && state) refresh(); });
(async () => {
  try {
    config = await api('/config'); $('provider').value=config.default_provider; $('provider').onchange();
    const id = location.hash.slice(1);
    if (/^[a-f0-9]{32}$/.test(id)) await loadSession(id); else await home();
  } catch(error) { toast(error.message); }
})();
