import {createPracticeNavigation, exceptionChoices, mountPracticeBoard} from './practice-board.mjs';
const $ = id => document.getElementById(id);
const escapeHTML = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'}[c]));
const requestId = () => typeof crypto.randomUUID === 'function' ? crypto.randomUUID() : Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2,'0')).join('');
const operatorMode = new URLSearchParams(location.search).has('setup');
document.body.classList.toggle('operator-mode', operatorMode);
let state = null, config = null, source = null, activity = [], tab = 'questions';
const mobileMedia = matchMedia('(max-width: 800px)');
let rejection = null;
let answerTrail = null, navigationQueue = Promise.resolve();
let routeVersion = 0, creating = false;
let selectedDocuments = [], readingFiles = 0, fileQueue = Promise.resolve(), fileDragDepth = 0;
let saving = false, finishing = false, cardStarted = 0, shownCard = '', fetchSequence = 0;
let refreshTimer = null, toastTimer = null, openedReview = null, connected = true, serverStopped = false;

const navigation = createPracticeNavigation(document);
navigation.nav.id = 'answer-navigation';
navigation.nav.hidden = true;
navigation.back.id = 'answer-back';
navigation.forward.id = 'answer-forward';
navigation.finish.id = 'finish-button';
navigation.title.id = 'mobile-view-title';
navigation.menu.id = 'mobile-menu-button';
navigation.menu.setAttribute('aria-controls', 'mobile-menu');
document.querySelector('.header-note').before(navigation.nav);
$('mobile-finish-slot').before(navigation.title);
$('mobile-finish-slot').after(navigation.menu);
document.querySelector('.flow-footer').append(navigation.finish);

const board = mountPracticeBoard($('question-host'), {
  standalone: true,
  active: () => !!state && tab === 'questions' && !saving && !finishing,
  isCurrent: shown => !!state?.question && shown.presentationKey === questionKey(state.question),
  onIdle(stale) {
    if (stale) {
      toast('That question changed while you were choosing. Please use the updated card.');
      shownCard = '';
    }
    render();
  },
});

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
  ['questions','documents','activity','usage','history'].forEach(t => $(t + '-view').hidden = t !== name);
  if (name === 'documents') renderDocuments();
  if (name === 'activity') renderActivity();
  if (name === 'usage') renderUsage();
  syncMobileLayout();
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
function sessionURL(id) {
  const url = new URL(location.href);
  url.hash = '';
  if (id) url.searchParams.set('session', id); else url.searchParams.delete('session');
  return url.pathname + url.search;
}
function navigate(id) {
  history.pushState(null, '', sessionURL(id));
  return route();
}
async function route() {
  const version = ++routeVersion;
  source?.close(); source = null; clearTimeout(refreshTimer); fetchSequence++;
  board.clear();
  state = null; rejection = null;
  $('answer-navigation').hidden=true;
  $('mobile-menu').close(); syncMobileLayout();
  $('home').hidden = true; $('workspace').hidden = true;
  $('route-status').hidden = false;
  $('route-status').textContent = 'Loading saved sessions…';
  const url = new URL(location.href);
  const id = url.searchParams.get('session') || url.hash.slice(1);
  try {
    if (id) {
      if (!/^[a-f0-9]{32}$/.test(id)) throw new Error('This session link is invalid. Open Sessions to choose a saved review.');
      // Keep legacy #ID links working; new links carry identity in the query.
      history.replaceState(history.state, '', sessionURL(id));
      await loadSession(id, version);
    } else await home(version);
  } catch (error) {
    if (version === routeVersion) $('route-status').textContent = error.message + ' No new session was created.';
  }
}
async function loadSession(id, version = routeVersion) {
  const next = await api('/sessions/' + id);
  const events = await api('/sessions/' + id + '/activity');
  if (version !== routeVersion) return;
  serverStopped = false; state = next;
  try { rejection = JSON.parse(sessionStorage.getItem('rejection:' + id)); } catch { rejection = null; }
  $('route-status').hidden = true;
  $('home').hidden = true; $('workspace').hidden = false;
  activity = events;
  initializeAnswerHistory();
  if (!rejection && answerTrail?.entries[answerTrail.index]?.stage==='reason' && state.question) {
    setRejection({question:state.question.id,version:state.question.version,stage:'reason',started:Date.now()});
  }
  shownCard = ''; openedReview = null; connected = true; setTab('questions'); render();
  const after = activity.length ? activity[activity.length - 1].id : 0;
  const stream = new EventSource('/api/sessions/' + id + '/events?after=' + after);
  source = stream;
  stream.onopen = () => { if (version === routeVersion) { connected = true; refresh(); } };
  stream.onmessage = event => {
    if (version !== routeVersion || state?.id !== id) return;
    const entry = JSON.parse(event.data);
    if (!activity.some(x => x.id === entry.id)) activity.push(entry);
    if (tab === 'activity') renderActivity();
    queueRefresh();
  };
  stream.addEventListener('shutdown', () => {
    stream.close();
    if (version !== routeVersion) return;
    serverStopped = true; connected = false; clearTimeout(refreshTimer); fetchSequence++;
    renderStatus();
  });
  stream.onerror = () => { if (version === routeVersion) { connected = false; renderStatus(); } };
}
async function home(version = routeVersion) {
  const sessions = await api('/sessions');
  if (version !== routeVersion) return;
  $('review-dialog').close();
  $('route-status').hidden = true; $('home').hidden = false; $('workspace').hidden = true;
  $('recent').hidden = sessions.length === 0;
  $('new-session-panel').open = sessions.length === 0;
  $('recent-list').innerHTML = sessions.map(s => `<a class="recent-item" href="${escapeHTML(sessionURL(s.id))}" data-session="${s.id}"><strong>${escapeHTML(s.title)}</strong><small>${s.id.slice(0,8)} · ${s.answered} answers · ${escapeHTML(s.error ? 'Needs attention' : phaseLabel(s.phase))} · ${s.calls} generation calls · ${new Date(s.updated_at).toLocaleString()}</small></a>`).join('');
  $('recent-list').querySelectorAll('a').forEach(a => a.onclick = event => {
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault(); navigate(a.dataset.session);
  });
}
window.addEventListener('popstate', event => {
  const entry = event.state?.refine;
  if (entry?.sid === state?.id && answerTrail?.entries.some(e=>e.key===entry.key)) {
    navigationQueue = navigationQueue.then(()=>visitHistory(entry.key)).catch(error=>toast(error.message));
  } else route();
});
window.addEventListener('hashchange', route);
$('sessions-link').href = operatorMode ? '/?setup=1' : '/';
$('sessions-link').onclick = event => { event.preventDefault(); navigate(null); };
function render() {
  if (!state) return;
  $('session-title').textContent = state.title;
  $('mode-label').textContent = state.provider === 'demo' ? 'PRACTICE SESSION' : 'YOUR PREFERENCES';
  $('answered-count').textContent = state.counts.answered;
  $('error-panel').hidden = !state.error;
  $('error-text').textContent = state.error ? (operatorMode || state.originals.some(doc=>doc.attachment_id) ? state.error : (state.max_calls > 0 && state.calls >= state.max_calls) ? 'Question preparation reached its call limit. Your answers are saved. Continue below to allow 20 more calls.' : 'We couldn’t prepare the next choices. Your answers are saved; please retry.') : '';
  $('retry-button').textContent = (state.max_calls > 0 && state.calls >= state.max_calls) ? 'Continue with 20 more calls' : 'Retry generation';
  $('export-side').href = '/api' + sessionPath('/export');
  $('edit-count').textContent = state.edits.length || '';
  $('call-count').textContent = `${state.calls} generation calls${state.max_calls ? ' / ' + state.max_calls : ' · no call limit'}`;
  $('topic-list').innerHTML = state.topics.map(t => `<div class="topic ${state.question?.topic === t.name ? 'active' : ''}">${escapeHTML(t.name)}<span>${t.answered || '—'}</span></div>`).join('');
  renderQuestion(); renderStatus(); renderCoverage(); syncMobileLayout();
  renderAnswerNavigation();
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
    const label = {bootstrap:'Preparing your first choices', expand:'Preparing related situations', reconcile:'Considering your preferences', synthesize:'Bringing your choices together', prepare:'Preparing a complete interview', audit:'Checking coverage and relevance', assess:'Assessing your feedback'}[job.kind];
    status = `${label}${jobs.length > 1 ? ' · ' + jobs.length + ' parallel jobs' : ''} · ${elapsed}s`;
  } else status = state.question ? 'Saved · ready for your next choice' : phaseLabel(state.phase);
  $('status-text').textContent = status;
  $('mobile-session-status').textContent = status;
  $('status-indicator').classList.toggle('busy', !serverStopped && (!!jobs.length || saving));
  $('queue-note').textContent = `${state.counts.answered} choices recorded · ${state.counts.ready} questions ready` + (operatorMode ? ` · ${state.counts.conditional} conditional · ${state.counts.pending} awaiting synthesis` : '');
}
function questionKey(question) {
  return JSON.stringify([routeVersion, mobileMedia.matches, question.id, question.version, rejection?.stage]);
}
function renderQuestion() {
  if (board.busy || finishing) return;
  const q = state.question;
  if (q && rejection && (rejection.question !== q.id || rejection.version !== q.version)) setRejection(null);
  const key = q ? questionKey(q) : `${state.phase}:${state.round_number}:${state.paused}:${state.review_requested}:${state.review?.id}:${state.bootstrapped}:${state.ready_for_review}:${state.jobs.length}:${state.error}`;
  if (shownCard === key) return;
  shownCard = key; cardStarted = performance.now();
  const host = $('question-host');
  if (!q) {
    board.clear();
    const copy = {
      preparing:['Preparing your next round', 'You can leave this page. We’ll prepare the important questions before you start.'],
      assessing:['Feedback saved', 'You can move on. We’re assessing your feedback and will prepare another round only if important questions remain.'],
      waiting_planners:['Your part is done for now', 'Some questions need input from the planners. Your choices are saved; you can return when there is something important to clarify.'],
      complete:['Enough clarity for this round', state.assessments?.at(-1)?.participant_summary || 'Your preferences have been incorporated. No further important questions are needed now.'],
      ready:['A good place to stop', 'The useful prepared questions are covered or set aside. Send your feedback for assessment whenever you’re ready.'],
    };
    let [title, text] = copy[state.phase] || copy.preparing;
    if (state.paused) { title = 'Take your time'; text = 'Your progress is saved.'; }
    if (state.error) { title = 'Your progress is saved'; text = operatorMode ? state.error : 'Preparation needs attention. Please retry when ready.'; }
    host.innerHTML = `<div class="waiting"><span class="waiting-symbol" aria-hidden="true">✳</span><h2>${escapeHTML(title)}</h2><p>${escapeHTML(text)}</p></div>`;
    return;
  }
  const choices = cardChoices();
  const previousAnswer = state.navigation?.nodes[state.navigation.index]?.answer;
  const selectedOption = previousAnswer ? (rejection ? (previousAnswer.rejection_reason==='other' ? 'type_response' : previousAnswer.rejection_reason) : previousAnswer.rejection_reason ? 'none_fit' : previousAnswer.option_id) : null;
  board.update({
    questionId: q.id,
    presentationKey: key,
    prompt: q.text,
    topic: q.topic,
    changeReason: q.change_reason,
    stage: rejection?.stage || '',
    draft: rejection?.text || '',
    previousResponse: previousAnswer?.response_text,
    choices: choices.slice(0, 3),
    selectedOptionId: selectedOption,
    disabled: saving || finishing,
    lowerAction: choices[3] && {...choices[3], onActivate: ({actionId, method}) => submit(actionId, method)},
    onSelect: ({optionId, method}) => submit(optionId, method),
    onDraft: text => setRejection({...rejection, text}),
    onText: (text, method) => saveAnswer('none_fit', method, {rejection_reason:'other', response_text:text}),
  });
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
  if (rejection) return exceptionChoices;
  const options = state.question?.options || [];
  return [options[0], options[1], options[2], {id:'none_fit', label:'Other'}];
}
function submit(option, method) {
  if (saving || finishing || board.busy || !state.question) return;
  if (!rejection && option === 'none_fit') {
    const ahead = answerTrail?.entries[answerTrail.index+1];
    if (ahead?.cursor === currentCursor() && ahead.stage === 'reason') { history.forward(); return; }
    setRejection({question:state.question.id, version:state.question.version, stage:'reason', started:Date.now()});
    pushAnswerHistory('reason');
  } else if (rejection && option === 'type_response') {
    const previous=state.navigation?.nodes[state.navigation.index]?.answer;
    setRejection({...rejection, stage:'text', text:previous?.response_text || ''});
  } else {
    return saveAnswer(rejection ? 'none_fit' : option, method, rejection ? {rejection_reason:option} : {});
  }
  shownCard = ''; render();
  (rejection.stage === 'text' ? $('response-text') : $('swipe-zone'))?.focus({preventScroll:true});
}
async function saveAnswer(option, method, details = {}) {
  if (saving || !state.question) return;
  const q = state.question, view = routeVersion;
  const body = {question_id:q.id, question_version:q.version, option_id:option,
    ...details, request_id:requestId(), method, elapsed_ms:Math.min(86400000, Math.floor(performance.now()-cardStarted))};
  saving = true; render();
  $('question-host').querySelectorAll('button').forEach(b => b.disabled = true);
  try {
    const next = await api(sessionPath('/answers'), body);
    if (view !== routeVersion) return true;
    setRejection(null); fetchSequence++; state = next;
    const ahead=answerTrail?.entries.slice(answerTrail.index+1).findIndex(e=>e.cursor===currentCursor() && e.stage==='main');
    if (ahead>=0) { answerTrail.index+=ahead+1;persistAnswerHistory();history.go(ahead+1); } else pushAnswerHistory('main');
    return true;
  } catch (error) {
    toast(error.message); await refresh(); return false;
  } finally {
    saving = false; shownCard = ''; render(); $('swipe-zone')?.focus({preventScroll:true});
  }
}
function currentCursor() { return state?.navigation?.nodes[state.navigation.index]?.id; }
function persistAnswerHistory() {
  try { sessionStorage.setItem('answer-history:'+state.id, JSON.stringify(answerTrail)); } catch {}
}
function browserEntry(entry) { return {refine:{sid:state.id,key:entry.key}}; }
function initializeAnswerHistory() {
  answerTrail = null;
  if (!state.navigation) return;
  try { answerTrail=JSON.parse(sessionStorage.getItem('answer-history:'+state.id)); } catch {}
  const saved=history.state?.refine;
  const index=answerTrail?.entries.findIndex(e=>e.key===saved?.key && e.cursor===currentCursor());
  if (saved?.sid===state.id && index>=0) { answerTrail.index=index; return; }
  answerTrail={entries:[],index:-1};
  // Seed actual earlier answers for native browser Back, including old sessions.
  for (const node of state.navigation.nodes.slice(0,state.navigation.index+1)) {
    for (const stage of node.exception ? ['main','reason'] : ['main']) {
      const entry={key:requestId(),cursor:node.id,stage};
      if (!answerTrail.entries.length) history.replaceState(browserEntry(entry),'',sessionURL(state.id));
      else history.pushState(browserEntry(entry),'',sessionURL(state.id));
      answerTrail.entries.push(entry);
    }
  }
  answerTrail.index=answerTrail.entries.length-1;
  persistAnswerHistory();
}
function pushAnswerHistory(stage) {
  if (!currentCursor()) return;
  if (!answerTrail) initializeAnswerHistory();
  const entry={key:requestId(),cursor:currentCursor(),stage};
  answerTrail.entries=answerTrail.entries.slice(0,answerTrail.index+1);
  answerTrail.entries.push(entry);answerTrail.index++;
  history.pushState(browserEntry(entry),'',sessionURL(state.id));
  persistAnswerHistory();
}
async function visitHistory(key) {
  const index=answerTrail?.entries.findIndex(e=>e.key===key);
  if (!(index>=0) || !state) return;
  const entry=answerTrail.entries[index], view=routeVersion;
  const previous=answerTrail.entries[answerTrail.index];
  saving=true; board.cancelGesture(); fetchSequence++; render();
  try {
    if (entry.cursor!==currentCursor()) {
      const next=await api(sessionPath('/navigation'),{cursor:entry.cursor,expected_version:state.version,request_id:requestId()});
      if (view!==routeVersion) return;
      state=next;fetchSequence++;
    }
    answerTrail.index=index;
    setRejection(entry.stage==='reason' && state.question ? {question:state.question.id,version:state.question.version,stage:'reason',started:Date.now()} : null);
    persistAnswerHistory();shownCard='';setTab('questions');
  } catch(error) {
    toast(error.message);
    if (previous) history.replaceState(browserEntry(previous),'',sessionURL(state.id));
    await refresh();
  } finally { saving=false;shownCard='';render(); }
}
function mobileViewTitle() {
  if (tab === 'questions') return state?.counts.answered ? state.counts.answered + ' saved' : 'Your choices';
  return {history:'Your progress', usage:'Token usage', activity:'Activity', documents:'Context'}[tab];
}
function renderAnswerNavigation() {
  const ready = state.phase === 'ready';
  const showHistory = ready && !!state.navigation;
  if (showHistory && !saving && (!answerTrail || answerTrail.entries[answerTrail.index]?.cursor!==currentCursor())) initializeAnswerHistory();
  const active = !saving && !finishing;
  navigation.update({
    mobile: mobileMedia.matches,
    showHistory,
    showFinish: true,
    label: mobileViewTitle(),
    showMenu: true,
    canFinish: active && ready,
    finishing,
    canBack: showHistory && active && !!(rejection || answerTrail?.index > 0),
    canForward: showHistory && active && ((answerTrail && answerTrail.index < answerTrail.entries.length - 1) ||
      state.navigation.index < state.navigation.nodes.length - 1),
    header: $('mobile-finish-slot'),
    footer: document.querySelector('.flow-footer'),
  });
}
$('answer-back').onclick=()=>{
  if (saving || finishing) return;
  if (rejection?.stage==='text') {
    setRejection({...rejection,stage:'reason',text:''});shownCard='';render();
  } else history.back();
};
$('answer-forward').onclick=async()=>{
  if (saving || finishing) return;
  if (answerTrail && answerTrail.index<answerTrail.entries.length-1) { history.forward();return; }
  const next=state.navigation?.nodes[state.navigation.index+1];
  if (!next) return;
  const view=routeVersion;
  saving=true;render();
  try {
    const result=await api(sessionPath('/navigation'),{cursor:next.id,expected_version:state.version,request_id:requestId()});
    if (view!==routeVersion) return;
    state=result;fetchSequence++;setRejection(null);shownCard='';pushAnswerHistory('main');
  } catch(error) {toast(error.message);await refresh();}
  finally {saving=false;render();}
};

function renderDocuments() {
  if (!state) return;
  const host = $('document-list');
  renderArtifacts();
  const key = state.id + ':' + state.version + ':' + state.edits.length;
  if (host.dataset.key === key) return;
  host.dataset.key = key;
  host.innerHTML = state.documents.map((doc,index) => {
    if (doc.attachment_id) return `<details class="document"><summary>${escapeHTML(doc.name)} · original file</summary><div class="document-body"><a href="/api/files/${encodeURIComponent(doc.attachment_id)}">Download original</a><p>Supplied directly to the model provider. No local text extraction.</p></div></details>`;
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
  const labels = {file_upload_started:'Uploading a source file to the model provider.',file_upload_completed:'Source file uploaded.',file_upload_reused:'Reusing an uploaded source file.',imported:'Session started.', answer_saved:'Your choice was saved.', answer_undone:'Your last choice was undone.',
    questions_prepared:'Related questions are ready.', branches_activated:'Your choice opened a useful follow-up.',
    questions_invalidated:'Questions that no longer fit were set aside.', draft_updated:'Your preferences have been incorporated.',
    job_started:'Preparing questions around your choices.', job_completed:'Ready for the next step.',
    session_rewound:'Returned to saved questions; later choices no longer apply.', job_failed:'Question preparation needs attention. Your choices are saved.', job_interrupted:'Preparation stopped. Your choices are saved.',
    job_discarded:'An outdated result was set aside.', generation_usage:'Generation usage updated.', package_ready:'Your next round is ready.', feedback_submitted:'Your feedback is saved; you can move on.', assessment_ready:'Your feedback has been assessed.', planner_reply_received:'New context received; we’re checking what needs clarification.', prepared_rounds_enabled:'Preparing a complete round from your saved progress.', round_reopened:'You can revisit your choices.', details_enabled:'Optional details are available.', stale_edits_skipped:'Including your more recent choices.', stale_generation_skipped:'Including your more recent choices.', answer_layout_updated:'Down opens a follow-up when none of the choices fit.',
    review_ready:'Your preferences are ready to check.', review:'Bringing your choices together.',
    accepted:'You confirmed your preferences.', continue:'Continuing with your choices.', pause:'Session paused.',
    resume:'Session resumed.', retry:'Trying again.', recovered:'Your saved session was recovered.',
    preference_round_started:'Starting a fresh preference interview.', budget_reached:'Preparation is paused. Your choices are saved.'};
  $('activity-list').innerHTML = activity.slice().reverse().map(e => `<li><time>${new Date(e.time).toLocaleTimeString()}</time><div>${escapeHTML(operatorMode ? e.message : labels[e.kind] || 'Progress saved.')}</div>${operatorMode && Object.keys(e.details).length ? `<details><summary>${escapeHTML(e.kind)}</summary><pre>${escapeHTML(JSON.stringify(e.details,null,2))}</pre></details>` : ''}</li>`).join('') || '<p class="empty">Your progress will appear here.</p>';
}
const tokenFields = [['input_tokens', 'Input (uncached)'], ['cached_input_tokens', 'Input cached'], ['output_tokens', 'Output']];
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
  const names = {prepare:'Prepare interview', audit:'Check package coverage', assess:'Assess feedback', bootstrap:'Initial questions', expand:'Branch exploration', reconcile:'Process answers', synthesize:'Final synthesis'};
  const statuses = {running:'Running', complete:'Complete', discarded:'Discarded', interrupted:'Interrupted', failed:'Failed'};
  // Preserve expanded request details when live usage updates arrive.
  const open = new Set([...$('usage-list').querySelectorAll('details[open]')].map(el => el.dataset.job));
  $('usage-list').innerHTML = jobs.map((job,i) => ({job,i})).reverse().map(({job,i}) => {
    const duration = Number.isFinite(job.elapsed_seconds) ? `${job.elapsed_seconds}s` : job.status === 'running' ? 'In progress' : 'Duration unavailable';
    const requests = Number.isFinite(job.http_requests) ? `${job.http_requests} API request${job.http_requests === 1 ? '' : 's'}` : 'Request count unavailable';
    return `<article class="usage-cycle" data-cycle="${escapeHTML(job.id)}"><div class="usage-heading"><h3>${job.round ? 'Round ' + job.round + ' · ' : ''}Cycle ${i+1} · ${escapeHTML(names[job.kind] || job.kind)}</h3><span class="pill usage-status-${escapeHTML(job.status)}">${escapeHTML(statuses[job.status] || job.status)}</span></div>
      <p class="usage-meta">${escapeHTML(new Date(job.started_at).toLocaleString())} · ${escapeHTML(duration)}<br>${escapeHTML(job.model || 'Model not recorded yet')} · ${requests}</p>
      ${tokenMetrics(job)}
      ${job.usage_attempts?.length ? `<details data-job="${escapeHTML(job.id)}" ${open.has(job.id) ? 'open' : ''}><summary>API requests${job.repair_attempts ? ` · ${job.repair_attempts} repair` : ''}</summary>${job.usage_attempts.map(a => `<div class="usage-attempt"><p>Request ${a.attempt}${a.attempt > 1 ? ' · repair' : ''} · ${escapeHTML(a.status.replaceAll('_',' '))}</p>${tokenMetrics(a)}</div>`).join('')}</details>` : ''}
    </article>`;
  }).join('') || '<p class="empty">Generation cycles will appear here as they start.</p>';
}
function phaseLabel(phase) {
  return {preparing:'Preparing questions', ready:'Ready to answer', assessing:'Assessing feedback', waiting_planners:'Waiting for planner input', complete:'Refinement complete'}[phase] || 'Saved';
}
function renderCoverage() {
  const c = state.coverage;
  $('coverage-panel').hidden = !c || state.phase !== 'ready';
  $('history-panel').hidden = !state.package_id;
  if (!c) return;
  $('coverage-message').textContent = c.message;
  $('coverage-detail').innerHTML = `<p class="field-hint">Provisional: based on the important choices covered so far. Assessment may discover a new gap.</p>${c.issues.map(i => `<p class="coverage-issue"><strong>${escapeHTML(i.topic)}</strong> · ${escapeHTML(i.status.replaceAll('_',' '))}<br>${escapeHTML(i.text)}</p>`).join('')}${c.deprioritized_topics.length ? `<p>Fewer details are being offered for ${escapeHTML(c.deprioritized_topics.join(', '))} after repeated “I don’t care” responses.</p>` : ''}`;
  $('saved-answers').innerHTML = state.answers.map(a => `<div class="review-finding">${escapeHTML(a.question_text)}<strong>${escapeHTML(a.label)}</strong>${a.response_text ? `<p class="participant-response">${escapeHTML(a.response_text)}</p>` : ''}<a href="#" data-rewind="${escapeHTML(a.id)}">Rewind to before this answer</a></div>`).join('') || '<p>No answers yet.</p>';
  document.querySelectorAll('[data-rewind]').forEach(link => link.onclick = async event => {
    event.preventDefault();
    if (saving || finishing) return;
    const view = routeVersion;
    saving = true; render();
    try {
      const next = await api(sessionPath('/rewind'), {request_id:requestId(), answer_id:link.dataset.rewind || null});
      if (view !== routeVersion) return;
      state = next;
      answerTrail = null;
      setRejection(null); fetchSequence++; shownCard = '';
      $('history-panel').open = false;
    } catch (error) { toast(error.message); }
    finally { saving = false; render(); }
  });
}
function renderArtifacts() {
  if (!operatorMode) return;
  const items = state.artifacts || [];
  const openArtifacts = new Set([...document.querySelectorAll('#artifact-list details[open]')].map(el => el.dataset.artifact));
  $('export-artifacts').href = '/api' + sessionPath('/export');
  $('artifact-list').innerHTML = items.slice().reverse().map(a => `<details class="document" data-artifact="${escapeHTML(a.id)}" ${openArtifacts.has(a.id) ? 'open' : ''}><summary>${escapeHTML(a.kind.replaceAll('_',' '))} · ${escapeHTML(a.name)}</summary><div class="document-body"><a href="/api${sessionPath('/artifacts/' + a.id)}">Download artifact</a><p class="field-hint">Round ${a.round} · context version ${a.bundle_version}</p><pre>${escapeHTML(a.content)}</pre></div></details>`).join('') || '<p class="field-hint">Published packages, feedback, and addenda will appear here.</p>';
  const selectedReplies = new Set([...document.querySelectorAll('input[name="resolves"]:checked')].map(el => el.value));
  const pending = (state.planner_questions || []).filter(q => q.status === 'open');
  $('planner-list').innerHTML = pending.map(q => `<div class="review-finding"><strong>${escapeHTML(q.text)}</strong><p>${escapeHTML(q.why)}</p><small>${escapeHTML(q.owner)} · ${q.blocking ? 'Needs planner input' : 'Follow-on question'}</small><label><input type="checkbox" name="resolves" value="${escapeHTML(q.id)}"> This reply addresses this question</label></div>`).join('') || '<p>No outstanding planner questions. You can still supply follow-on context.</p>';
  document.querySelectorAll('input[name="resolves"]').forEach(el => {el.checked = selectedReplies.has(el.value);});
  $('planner-submit').disabled = !['ready','waiting_planners','complete'].includes(state.phase);
}
$('planner-form').onsubmit = async event => {
  event.preventDefault();
  const documents = await Promise.all([...$('planner-files').files].map(async f => ({name:f.name,content:await f.text()})));
  const resolves = [...document.querySelectorAll('input[name="resolves"]:checked')].map(x => x.value);
  $('planner-submit').disabled = true;
  try {
    state = await api(sessionPath('/planner-replies'), {request_id:requestId(),bundle_version:state.bundle_version,
        message:$('planner-message').value, documents, resolves});
    fetchSequence++; $('planner-form').reset(); shownCard=''; render();
    toast('Planner input saved. Preparing the next round with earlier answers preserved.');
  } catch (error) { toast(error.message); $('planner-submit').disabled = false; }
};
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
  if (rejection && ['submit_round','review'].includes(action)) { toast('Save or cancel the current response before submitting this round.'); return; }
  try {
    state = action === 'submit_round' ? await api(sessionPath('/feedback'), {package_id:state.package_id,request_id:requestId()}) : await api(sessionPath('/actions/' + action), {}); fetchSequence++;
    if (action === 'continue') { $('review-dialog').close(); openedReview=null; }
    shownCard = ''; render();
  } catch (error) { toast(error.message); }
}
$('start-form').onsubmit = async event => {
  event.preventDefault();
  if (creating || readingFiles) return;
  creating = true; $('start-button').disabled = true; $('start-button').textContent = 'Creating…';
  try {
    const documents = selectedDocuments.map(doc=>({name:doc.name, attachment_id:doc.attachment_id}));
    const body = {title:$('title').value, provider:$('provider').value, documents};
    const signature = JSON.stringify(body);
    // Keep the same idempotency key on a lost HTTP response or creation retry.
    let pending;
    try { pending = JSON.parse(sessionStorage.getItem('pending-session')); } catch {}
    if (!pending || pending.signature !== signature) pending = {signature, request_id:requestId()};
    try { sessionStorage.setItem('pending-session', JSON.stringify(pending)); } catch {}
    const created = await api('/sessions', {...body, request_id:pending.request_id});
    await navigate(created.id);
    selectedDocuments=[];$('upload-error').hidden=true;renderSelectedDocuments();
    $('title').value='Archiving unused cells';
    try { sessionStorage.removeItem('pending-session'); } catch {}
  } catch (error) { toast(error.message); }
  finally { creating = false; $('start-button').disabled = false; $('start-button').textContent = 'Create new session'; }
};
$('upload-button').onclick = () => $('documents').click();
function renderSelectedDocuments() {
  $('upload-title').textContent=readingFiles ? 'Saving source files…' : 'Drop files here, or choose files';
  $('upload-hint').textContent=selectedDocuments.length ? `${selectedDocuments.length} document${selectedDocuments.length===1 ? '' : 's'} will form the basis of this session. Add more or remove any below.` : 'Use your proposal documents, or leave empty to try the included example';
  $('selected-documents').innerHTML=selectedDocuments.map((doc,index)=>`<li><span>${escapeHTML(doc.name)}</span><button type="button" class="quiet" data-remove-document="${index}" aria-label="Remove ${escapeHTML(doc.name)}">Remove</button></li>`).join('');
  $('selected-documents').querySelectorAll('[data-remove-document]').forEach(button=>{
    button.disabled=creating || !!readingFiles;
    button.onclick=()=>{selectedDocuments.splice(Number(button.dataset.removeDocument),1);renderSelectedDocuments();};
  });
  $('start-button').disabled=creating || !!readingFiles;
}
function addDocuments(files) {
  if (creating || !files.length) return;
  readingFiles++;renderSelectedDocuments();
  fileQueue=fileQueue.then(async()=>{
    try {
      const next=new Map(selectedDocuments.map(doc=>[doc.name,doc]));
      if (new Set([...next.keys(),...files.map(file=>file.name)]).size>12) throw new Error('Choose up to 12 files for one session.');
      const sizes=new Map([...next.values()].map(doc=>[doc.name,doc.size]));
      for (const file of files) sizes.set(file.name,file.size);
      if ([...sizes.values()].reduce((sum,size)=>sum+size,0)>49000000) throw new Error('The combined source files must be smaller than 49 MB.');
      for (const file of files) {
        if (!file.size) throw new Error(`${file.name} is empty.`);
        const response=await fetch('/api/files?name='+encodeURIComponent(file.name),{
          method:'POST', headers:{'Content-Type':'application/octet-stream'}, body:file
        });
        if (!response.ok) {
          let message=`Could not save ${file.name} (HTTP ${response.status}).`;
          try {const error=await response.json();if(typeof error.detail==='string')message=error.detail;} catch {}
          throw new Error(message);
        }
        next.set(file.name,await response.json());
      }
      selectedDocuments=[...next.values()];
      $('upload-error').hidden=true;
      if (selectedDocuments.length && $('title').value==='Archiving unused cells') $('title').value=selectedDocuments[0].name.replace(/\.[^.]+$/,'').replace(/[_-]/g,' ');
    } catch(error) {
      $('upload-error').textContent=error.message+' This batch was not added.';
      $('upload-error').hidden=false;
    } finally {readingFiles--;renderSelectedDocuments();}
  });
}
$('documents').onchange=()=>{addDocuments([...$('documents').files]);$('documents').value='';};
function isFileDrag(event) { return [...(event.dataTransfer?.types || [])].includes('Files'); }
document.addEventListener('dragenter',event=>{
  if (!isFileDrag(event)) return;
  event.preventDefault();
  if (!$('home').hidden && !creating) {
    fileDragDepth++;$('new-session-panel').open=true;$('start-form').classList.add('files-dragging');
  }
});
document.addEventListener('dragover',event=>{
  if (!isFileDrag(event)) return;
  event.preventDefault();event.dataTransfer.dropEffect=$('home').hidden || creating ? 'none' : 'copy';
});
document.addEventListener('dragleave',event=>{
  if (!isFileDrag(event)) return;
  fileDragDepth=Math.max(0,fileDragDepth-1);
  if (!fileDragDepth) $('start-form').classList.remove('files-dragging');
});
document.addEventListener('drop',event=>{
  if (!isFileDrag(event)) return;
  event.preventDefault();fileDragDepth=0;$('start-form').classList.remove('files-dragging');
  if ($('home').hidden || creating) return;
  $('new-session-panel').open=true;addDocuments([...event.dataTransfer.files]);
  $('upload-button').scrollIntoView({block:'center'});
});
$('provider').onchange = () => {
  $('upload-mode-note').textContent=$('provider').value==='demo' ? 'Demo mode uses scripted example questions. Configure an API key on the server to generate questions from your documents.' : 'Original files are sent directly to the model provider when you create the session. Supported formats depend on your provider and model.';
  $('provider-hint').textContent = $('provider').value === 'demo' ? 'Scripted questions let you try the full flow. Real proposal analysis uses your API key.' : config?.api_configured ? `Using ${config.model}. Documents are sent to the configured API provider.` : 'Set LLM_API_KEY and LLM_MODEL in the server environment, then restart. No key is entered in this browser.';
};
$('retry-button').onclick = () => doAction('retry');
$('finish-button').onclick = async () => {
  if (!state || saving || finishing || state.phase !== 'ready') return;
  const view = routeVersion;
  finishing = true; render();
  try {
    // Other + a reason/text is one answer to the original question. Merely
    // opening Other records nothing; finishing does not invent a reason.
    if (rejection?.stage === 'text' && rejection.text?.trim()) {
      if (!await saveAnswer('none_fit', 'tap', {rejection_reason:'other', response_text:rejection.text.trim()})) return;
    }
    if (view !== routeVersion) return;
    const last=state.navigation?.nodes.at(-1);
    if (last && last.id!==currentCursor()) {
      state=await api(sessionPath('/navigation'),{cursor:last.id,expected_version:state.version,request_id:requestId()});
      if (view!==routeVersion) return;
      fetchSequence++;
    }
    const next = await api(sessionPath('/feedback'), {package_id:state.package_id, request_id:requestId()});
    if (view !== routeVersion) return;
    state = next;
    setRejection(null); fetchSequence++; shownCard = '';
  } catch (error) { toast(error.message); }
  finally { finishing = false; render(); }
};
$('continue-button').onclick = () => doAction('continue');
$('close-review').onclick = () => $('review-dialog').close();
$('accept-form').onsubmit = async event => {
  event.preventDefault(); $('accept-button').disabled = true;
  try { state = await api(sessionPath('/accept'), {snapshot_id:state.review.id, reviewer:$('reviewer').value || 'Participant'}); fetchSequence++; render(); toast('Your preferences are confirmed.'); }
  catch(error) { toast(error.message); $('accept-button').disabled = false; }
};
document.querySelectorAll('[data-tab]').forEach(b => b.onclick = event => { event.preventDefault(); setTab(b.dataset.tab); });
setInterval(renderStatus, 1000);
document.addEventListener('visibilitychange', () => { if(!document.hidden && state) refresh(); });
(async () => {
  try {
    config = await api('/config'); $('provider').value=config.default_provider; $('provider').onchange();
    await route();
  } catch(error) { toast(error.message); }
})();

function syncMobileLayout() {
  const mobile=mobileMedia.matches && !!state;
  document.body.classList.toggle('mobile-session',mobile);
  document.body.classList.toggle('mobile-typing',mobile && rejection?.stage==='text' && tab==='questions');
  document.body.classList.toggle('mobile-answering',mobile && tab==='questions');
  navigation.title.textContent = mobileViewTitle();
  $('mobile-session-name').textContent=state?.title || '';
  const destination=mobile ? $('mobile-history-content') : $('questions-view');
  for (const id of ['coverage-panel','history-panel']) {
    const panel=$(id);
    if (panel.parentElement!==destination) {
      if (mobile) destination.append(panel); else destination.insertBefore(panel,$('question-host'));
    }
  }
  updateViewport();
}
function updateViewport() {
  const viewport=window.visualViewport;
  document.body.classList.toggle('keyboard-open', document.body.classList.contains('mobile-typing') && ((viewport?.height || innerHeight)<430 || (viewport?.height || innerHeight)<innerHeight*.78));
  // Zoom remains accessible: do not reflow to a pinch-zoomed viewport.
  if (!viewport || viewport.scale===1) {
    document.documentElement.style.setProperty('--app-height',(viewport?.height || innerHeight)+'px');
    document.documentElement.style.setProperty('--app-top',(viewport?.offsetTop || 0)+'px');
  }
}
mobileMedia.addEventListener('change',()=>{ board.cancelGesture();shownCard='';if(state)render();syncMobileLayout(); });
window.addEventListener('resize',updateViewport);
window.visualViewport?.addEventListener('resize',updateViewport);
window.visualViewport?.addEventListener('scroll',updateViewport);
updateViewport();
$('mobile-menu-button').onclick=()=> $('mobile-menu').showModal();
$('close-mobile-menu').onclick=()=> $('mobile-menu').close();
document.querySelectorAll('[data-mobile-view]').forEach(link=>link.onclick=event=>{
  event.preventDefault();$('mobile-menu').close();setTab(link.dataset.mobileView);
});
$('mobile-sessions-link').onclick=event=>{event.preventDefault();$('mobile-menu').close();navigate(null);};
