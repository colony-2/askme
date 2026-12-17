export const directions = ['left', 'right', 'up', 'down'];
const arrowKeys = ['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'];
const arrows = ['←', '→', '↑', '↓'];
const guidance = 'Tap an answer, use arrow keys, or drag toward it';

export function resolveSwipe(deltaX, deltaY) {
  const horizontal = Math.abs(deltaX), vertical = Math.abs(deltaY);
  const dominant = Math.max(horizontal, vertical);
  if (dominant < 10 || Math.min(horizontal, vertical) > dominant * .6) return null;
  return horizontal > vertical ? (deltaX < 0 ? 'left' : 'right') : (deltaY < 0 ? 'up' : 'down');
}

export function activatePracticeDirection(presentation, direction, method) {
  if (!presentation || presentation.disabled) return false;
  const target = direction === 'down' ? presentation.lowerAction : presentation.choices[directions.indexOf(direction)];
  if (!target) return false;
  const {questionId, presentationKey} = presentation;
  const intent = {questionId, presentationKey, method};
  if (direction === 'down') target.onActivate({...intent, actionId: target.id});
  else presentation.onSelect({...intent, optionId: target.id});
  return true;
}

export function handlePracticeArrow(presentation, event) {
  if (event.defaultPrevented || event.repeat) return;
  const direction = directions[arrowKeys.indexOf(event.key)];
  if (activatePracticeDirection(presentation, direction, 'keyboard')) event.preventDefault();
}

function isVisibleKeyboardControl(control, view) {
  if (!control.getClientRects().length || view.getComputedStyle(control).visibility !== 'visible') return false;
  for (let element = control; element; element = element.parentElement ?? element.getRootNode().host) {
    if (view.getComputedStyle(element).opacity === '0') return false;
  }
  return true;
}

export const exceptionChoices = [
  {id:'wrong_framing', label:'This doesn’t make sense'},
  {id:'type_response', label:'Let me type'},
  {id:'missing_option', label:'An option is missing'},
  {id:'dont_care', label:'Don’t care'},
];

export function createPracticeNavigation(document) {
  const nav = document.createElement('nav');
  nav.className = 'practice-answer-navigation';
  nav.setAttribute('aria-label', 'Answer history');
  const button = (label, text, className) => {
    const element = document.createElement('button');
    element.type = 'button';
    element.className = className;
    element.setAttribute('aria-label', label);
    element.title = label;
    element.textContent = text;
    return element;
  };
  const historyButton = (label, arrow) => {
    const element = button(label, '', 'practice-history-button');
    const icon = document.createElement('span');
    icon.className = 'practice-history-arrow';
    icon.setAttribute('aria-hidden', 'true');
    icon.textContent = arrow;
    if (label === 'Back') element.append(icon, label);
    else element.append(label, icon);
    return element;
  };
  const back = historyButton('Back', '←');
  const forward = historyButton('Forward', '→');
  const finish = button('Finish session', 'Finish session', 'secondary practice-finish-button');
  const title = document.createElement('span');
  title.className = 'practice-navigation-title';
  const menu = button('Open session menu', '☰', 'icon-button practice-navigation-menu');
  title.hidden = menu.hidden = true;
  nav.append(back, forward);
  return {
    nav, back, forward, finish, title, menu,
    update({mobile, canBack, canForward, canFinish, finishing, showHistory, showFinish, label, showMenu, header, footer}) {
      nav.hidden = !showHistory;
      back.disabled = !canBack;
      forward.disabled = !canForward;
      title.hidden = !mobile || !label;
      title.textContent = label || '';
      menu.hidden = !mobile || !showMenu;
      finish.hidden = !showFinish;
      finish.disabled = !canFinish;
      finish.textContent = mobile ? (finishing ? '…' : '✓') : (finishing ? 'Finishing…' : 'Finish session');
      finish.setAttribute('aria-label', finishing ? 'Finishing session' : 'Finish session');
      const parent = mobile ? header : footer;
      if (parent && finish.parentElement !== parent) parent.append(finish);
    },
  };
}

let nextBoardId = 0;

export function mountPracticeBoard(root, { standalone = false, active = () => true, isCurrent = () => true, onIdle } = {}) {
  const document = root.ownerDocument;
  const view = document.defaultView;
  const media = view.matchMedia('(max-width: 800px)');
  const signal = new AbortController();
  const boardId = standalone ? '' : `practice-${++nextBoardId}-`;
  const id = part => boardId + part;
  let props = null, gesture = null, card = null, frame, internalStage = '', draft = '', presentationToken = 0;
  let shape, buttons = [], finishing = false, savingResponse = false;
  const content = standalone ? root : document.createElement('div');
  root.classList.add('practice-board');
  let navigation, header, footer, mobileActions;

  if (!standalone) {
    content.className = 'practice-board-content';
    root.classList.add('practice-embed');
    header = document.createElement('header');
    header.className = 'practice-embed-header';
    footer = document.createElement('footer');
    footer.className = 'practice-embed-footer';
    navigation = createPracticeNavigation(document);
    mobileActions = document.createElement('span');
    mobileActions.className = 'practice-embed-mobile-actions';
    header.append(navigation.nav, navigation.title, mobileActions, navigation.menu);
    root.append(header, content, footer);
  }

  const part = name => card.querySelector(`[data-part=${name}]`);
  const stage = () => props?.stage ?? internalStage;
  const disabled = () => props.disabled || finishing || savingResponse;
  const blocked = () => !active() || disabled();
  const choices = () => {
    if (!standalone && stage() === 'reason') return exceptionChoices.slice(0, 3);
    return props.choices;
  };
  const lowerAction = () => {
    if (standalone) return props.lowerAction;
    if (stage() === 'reason') return {...exceptionChoices[3], onActivate: ({actionId, method}) => selectReason(actionId, method)};
    if (props.lowerAction === null) return null;
    return props.lowerAction ?? {id: 'none_fit', label: 'Other', onActivate: () => showStage('reason')};
  };
  function showStage(next) {
    internalStage = next;
    if (next === 'text') draft = props.previousResponse || '';
    props.onStageChange?.(next);
    paint();
    part(next === 'text' ? 'response-text' : 'swipe-zone')?.focus({preventScroll: true});
  }
  async function reject(reason, method, responseText) {
    if (!props || props.disabled || savingResponse) return false;
    const {questionId, presentationKey, onSelect} = props;
    savingResponse = true;
    paint();
    try {
      return await onSelect({questionId, presentationKey,
        optionId: 'none_fit', method, rejectionReason: reason, responseText});
    } catch {
      return false;
    } finally {
      savingResponse = false;
      if (!signal.signal.aborted) paint();
    }
  }
  function selectReason(reason, method) {
    if (reason === 'type_response') showStage('text');
    else reject(reason, method);
  }
  function presentation() {
    return {...props, disabled: blocked() || !isCurrent(props),
      choices: choices(), lowerAction: lowerAction(),
      onSelect: stage() === 'reason' && !standalone ? ({optionId, method}) => selectReason(optionId, method) : props.onSelect};
  }
  function sendText(method) {
    if (!props || blocked() || !isCurrent(props)) return;
    const field = part('response-text');
    const text = field.value.trim();
    if (!text) { field.focus(); return; }
    if (standalone) props.onText?.(text, method);
    else reject('other', method, text);
  }

  function renderCard(typing) {
    gesture?.destroy();
    content.innerHTML = `<article class="question-card ask-practice-board${typing ? ' typing-card' : ''}" aria-labelledby="${id('question-title')}">
      <div class="card-top"><span class="topic-pill" data-part="topic"></span></div>
      <p class="change-context" data-part="change-context" hidden></p>
      <h2 class="ask-practice-board__title" id="${id('question-title')}" data-part="question-title"></h2>
      ${typing ? `<div id="${id('response-form')}" data-part="response-form">
        <label for="${id('response-text')}">Your answer</label>
        <textarea id="${id('response-text')}" data-part="response-text" rows="4" maxlength="2000" aria-describedby="${id('typing-hint')}" placeholder="What would fit?"></textarea>
        <div class="practice-response-actions">
          <p class="field-hint" id="${id('typing-hint')}" data-part="typing-hint"></p>
          <button type="button" id="${id('send-text-button')}" data-part="send-text-button" title="Save this answer">OK</button>
        </div>
      </div>` : `
      <p class="previous-response" data-part="previous-response" hidden><strong>Your answer</strong> <span></span></p>
      <div class="options decision-board ask-practice-board__grid" role="group" aria-label="Answers arranged by direction">
        ${[2,0,1,3].map(i => `<button type="button" class="option ask-practice-board__option" data-direction="${directions[i]}" hidden><span class="direction" aria-hidden="true">${arrows[i]}</span><span class="option-label ask-practice-board__label"></span></button>`).join('')}
        <div class="swipe-zone ask-practice-board__handle" id="${id('swipe-zone')}" data-part="swipe-zone" tabindex="0" role="group"><span class="drag-handle" aria-hidden="true">✥</span><span class="drag-caption"></span><span class="drag-selection" aria-hidden="true"></span></div>
      </div>
      <div class="swipe-label ask-practice-board__hint" id="${id('swipe-label')}" data-part="swipe-label" aria-live="polite"></div>`}
    </article>`;
    card = content.firstElementChild;
    gesture = null;
    if (typing) {
      const field = part('response-text');
      field.oninput = () => {
        draft = field.value;
        part('send-text-button').disabled = disabled() || !draft.trim();
        props.onDraft?.(draft);
      };
      field.onkeydown = event => {
        if (!media.matches && event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
          event.preventDefault();
          sendText('keyboard');
        }
      };
      part('send-text-button').onclick = event => sendText(event.detail === 0 ? 'keyboard' : 'tap');
    } else {
      const handle = part('swipe-zone');
      handle.setAttribute('aria-label', media.matches ? 'Pull an edge answer inward, or tap it.' : 'Drag from here toward an answer, or press its arrow key.');
      handle.querySelector('.drag-caption').textContent = media.matches ? '' : 'Drag here';
      part('swipe-label').textContent = media.matches ? '' : guidance;
      buttons = [...card.querySelectorAll('.option')];
      for (const button of buttons) {
        button.onclick = event => activatePracticeDirection(presentation(), button.dataset.direction, event.detail === 0 ? 'keyboard' : 'tap');
      }
      gesture = bindSwipe(card, media.matches, {
        choices: () => [choices()[0], choices()[1], choices()[2], lowerAction()],
        active: () => !blocked(),
        isCurrent: () => isCurrent(props),
        onEnd(direction, stale) {
          if (direction) activatePracticeDirection(presentation(), direction, 'swipe');
          onIdle?.(stale);
        },
      });
    }
  }

  function fit() {
    if (!media.matches || !card) return;
    card.classList.remove('compact-card');
    if (card.scrollHeight > card.clientHeight + 2) card.classList.add('compact-card');
  }

  function paint() {
    if (!props) return;
    const mobile = media.matches;
    const typing = stage() === 'text';
    const nextShape = `${mobile}:${typing}:${presentationToken}`;
    root.classList.toggle('practice-board-mobile', mobile);
    updateViewport();
    if (shape !== nextShape) {
      shape = nextShape;
      renderCard(typing);
      if (typing && !standalone) part('response-text').focus({preventScroll: true});
    }
    if (part('question-title').textContent !== props.prompt) part('question-title').textContent = props.prompt;
    part('topic').textContent = props.topic || '';
    part('topic').parentElement.hidden = !props.topic;
    part('change-context').hidden = !props.changeReason;
    part('change-context').textContent = props.changeReason ? `What changed: ${props.changeReason}` : '';
    if (typing) {
      const field = part('response-text');
      const text = draft;
      if (field.value !== text) field.value = text;
      field.enterKeyHint = mobile ? 'enter' : 'send';
      part('typing-hint').textContent = mobile ? 'Enter adds a new line.' : 'Enter saves your answer. Shift+Enter adds a new line.';
      part('send-text-button').disabled = disabled() || !draft.trim();
    } else {
      const response = part('previous-response');
      response.hidden = !props.previousResponse;
      response.querySelector('span').textContent = props.previousResponse || '';
      const handle = part('swipe-zone');
      handle.tabIndex = disabled() ? -1 : 0;
      let neighbor = handle;
      for (const button of [...buttons].reverse()) {
        const index = directions.indexOf(button.dataset.direction);
        const choice = index === 3 ? lowerAction() : choices()[index];
        if (!choice) { button.remove(); continue; }
        if (!button.parentElement) neighbor.before(button);
        neighbor = button;
        button.hidden = false;
        button.dataset.option = choice.id;
        button.setAttribute('aria-label', `${button.dataset.direction}: ${choice.label}`);
        const selectedId = !standalone && stage() === 'reason'
          ? (props.previousRejectionReason === 'other' ? 'type_response' : props.previousRejectionReason)
          : props.selectedOptionId;
        const selected = selectedId === choice.id;
        button.setAttribute('aria-pressed', String(selected));
        button.classList.toggle('previously-selected', selected);
        button.disabled = disabled();
        const label = button.querySelector('.option-label');
        if (label.textContent !== choice.label) label.textContent = choice.label;
      }
    }
    if (navigation) {
      const nav = props.navigation;
      header.hidden = !nav && !stage();
      header.classList.toggle('practice-navigation-mobile', mobile);
      navigation.back.onclick = () => stage() ? showStage(stage() === 'text' ? 'reason' : '') : nav?.onBack?.();
      navigation.forward.onclick = () => nav?.onForward?.();
      navigation.menu.onclick = () => nav?.onMenu?.();
      navigation.finish.onclick = async () => {
        if (blocked() || !nav?.onFinish) return;
        const text = typing ? part('response-text').value.trim() : '';
        finishing = true;
        paint();
        try {
          if ((!text || await reject('other', 'tap', text) !== false) && !signal.signal.aborted) await nav.onFinish();
        } catch {
          // The host handles save errors and keeps the draft open.
        } finally {
          finishing = false;
          if (!signal.signal.aborted) paint();
        }
      };
      navigation.update({mobile, header: mobileActions, footer,
        label: nav?.title ?? (nav ? 'Your choices' : ''), showMenu: !!nav?.onMenu,
        canBack: !blocked() && !!(stage() || nav?.canBack), canForward: !blocked() && !!nav?.canForward,
        canFinish: !blocked() && !!nav?.onFinish, finishing, showHistory: !!nav || !!stage(), showFinish: !!nav?.onFinish});
    }
  }

  function updateViewport() {
    const viewport = view.visualViewport;
    const height = viewport?.height || view.innerHeight;
    if ((!viewport || viewport.scale === 1) && !standalone) {
      const top = Math.max(0, root.getBoundingClientRect().top);
      root.style.setProperty('--practice-viewport-height', `${Math.max(0, height - top)}px`);
    }
    root.classList.toggle('keyboard-open', media.matches && stage() === 'text' && (height < 430 || height < view.innerHeight * .78));
    if (media.matches) {
      view.cancelAnimationFrame(frame);
      frame = view.requestAnimationFrame(fit);
    }
  }

  const keyboardScope = standalone ? document : root;
  keyboardScope.addEventListener('keydown', event => {
    if (!props || !(event.target instanceof view.Element) || stage() === 'text' || gesture?.busy ||
        !active() || event.isComposing || (standalone && document.querySelector('dialog[open]')) ||
        event.target.closest('input,textarea,select,[contenteditable=true]') ||
        (event.target.closest('button') && !card.contains(event.target))) return;
    if (!standalone) {
      const control = event.target;
      if (!arrowKeys.includes(event.key) || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey ||
          control !== root.getRootNode().activeElement || !card.contains(control) ||
          (!buttons.includes(control) && control !== part('swipe-zone')) || control.disabled ||
          !isVisibleKeyboardControl(control, view)) return;
    }
    handlePracticeArrow(presentation(), event);
  }, {signal: signal.signal});

  if (!standalone) {
    media.addEventListener('change', paint, {signal: signal.signal});
  }
  view.addEventListener('resize', updateViewport, {signal: signal.signal});
  view.visualViewport?.addEventListener('resize', updateViewport, {signal: signal.signal});

  return {
    get busy() { return !!gesture?.busy; },
    cancelGesture() { gesture?.cancel(); },
    update(next) {
      const replaced = !props || props.questionId !== next.questionId || props.presentationKey !== next.presentationKey;
      if (replaced) {
        internalStage = '';
        draft = '';
        if (standalone) presentationToken++;
      }
      if (replaced || next.disabled || next.choices.some((choice, index) => choice?.id !== props?.choices[index]?.id) ||
          next.choices.length !== props?.choices.length || next.lowerAction?.id !== props?.lowerAction?.id) gesture?.cancel();
      props = next;
      if (next.draft !== undefined) draft = next.draft;
      paint();
    },
    clear() {
      props = null; shape = null; card = null; buttons = [];
      gesture?.destroy(); gesture = null; content.replaceChildren();
    },
    destroy() {
      signal.abort(); view.cancelAnimationFrame(frame);
      this.clear(); root.replaceChildren();
    },
  };
}

function bindSwipe(card, mobile, {choices, active, isCurrent, onEnd}) {
  const puck = card.querySelector('.swipe-zone');
  const surface = mobile ? card : puck;
  const buttons = [...card.querySelectorAll('.option')];
  const hint = card.querySelector('[data-part=swipe-label]');
  const neutralHint = mobile ? '' : guidance;
  let dragging = null, animation = null, suppressClick = false;
  const signal = new AbortController();
  // A swipe starting on an answer must not also generate its synthetic click.
  surface.addEventListener('click', event => {
    if (suppressClick && event.detail !== 0) { event.preventDefault(); event.stopPropagation(); suppressClick = false; }
  }, {capture: true, signal: signal.signal});
  function reset() {
    surface.classList.remove('gesture-active', 'gesture-ready');
    surface.style.removeProperty('--drag-glow');
    puck.style.transform = ''; puck.classList.remove('dragging','ready');
    buttons.forEach(button => { button.classList.remove('highlight'); button.style.removeProperty('--selection'); button.style.transform=''; button.style.opacity=''; });
    hint.textContent = neutralHint;
    puck.querySelector('.drag-selection').textContent = '';
  }
  function directionFor(dx,dy) {
    const direction = resolveSwipe(dx,dy);
    return choices()[directions.indexOf(direction)] ? direction : null;
  }
  surface.onpointerdown = event => {
    if (!active() || animation || dragging || !event.isPrimary || event.button > 0 || event.target.closest('input,textarea,a')) return;
    suppressClick = false;
    const limit = mobile ? Math.max(58, Math.min(96, card.ownerDocument.defaultView.innerWidth * .21)) : 55;
    dragging = {x:event.clientX, y:event.clientY, lastX:event.clientX,lastY:event.clientY,lastTime:event.timeStamp,
      id:event.pointerId, direction:null, dx:0,dy:0,vx:0,vy:0,limit,moved:false,
      origin:mobile ? event.target.closest('[data-direction]')?.dataset.direction : null};
    // Keep taps on option buttons native. Capture starts once movement is intentional.
    if (!event.target.closest('button')) surface.setPointerCapture(event.pointerId);
    [puck,...buttons].forEach(element=>element.getAnimations().forEach(animation => animation.cancel()));
    puck.classList.add('dragging');
  };
  function move(event) {
    if (!dragging || event.pointerId !== dragging.id) return;
    const g=dragging, dx=event.clientX-g.x,dy=event.clientY-g.y;
    const dt=Math.max(1,event.timeStamp-g.lastTime);
    g.vx=(event.clientX-g.lastX)/dt;g.vy=(event.clientY-g.lastY)/dt;
    g.lastX=event.clientX;g.lastY=event.clientY;g.lastTime=event.timeStamp;
    g.dx=dx;g.dy=dy;g.direction=directionFor(dx,dy);
    if (g.origin && g.direction!==g.origin) g.direction=null;
    if (Math.hypot(dx,dy)>8) { g.moved=true; surface.setPointerCapture(event.pointerId); }
    const distance=g.direction ? (['left','right'].includes(g.direction) ? Math.abs(dx):Math.abs(dy)) : 0;
    const progress=Math.min(1,distance/g.limit), ready=progress>=1;
    const glow=Math.pow(progress,.65);
    surface.classList.toggle('gesture-active',g.moved);
    surface.classList.toggle('gesture-ready',ready);
    surface.style.setProperty('--drag-glow',glow.toFixed(3));
    puck.classList.toggle('ready',ready);
    // Increasing magnetic pull near the threshold; resistance beyond it.
    const attraction=.32+.24*progress*progress;
    const bounded=value => Math.sign(value)*(Math.min(Math.abs(value),g.limit)*attraction + Math.max(0,Math.abs(value)-g.limit)*.08);
    if (!mobile) puck.style.transform=`translate(${bounded(dx)}px, ${bounded(dy)}px) rotate(${dx*.025}deg) scale(${1+progress*.06})`;
    buttons.forEach(button => {
      const selected=button.dataset.direction===g.direction;
      button.classList.toggle('highlight',selected);
      button.style.setProperty('--selection',selected ? glow.toFixed(3) : '0');
      if (mobile) {
        button.style.transform=selected ? `translate(${dx}px,${dy}px) scale(${1+progress*.04})` : '';
        button.style.opacity=selected ? '1' : String(1-progress);
      }
    });
    const choice=choices()[directions.indexOf(g.direction)];
    hint.textContent=choice ? `${ready ? 'Release to choose' : 'Keep dragging'}: ${choice.label}` : neutralHint;
    puck.querySelector('.drag-selection').textContent=ready ? 'Release' : g.direction ? arrows[directions.indexOf(g.direction)] : '';
  }
  surface.onpointermove=move;
  async function finish(event,cancelled=false) {
    if (!dragging || event.pointerId!==dragging.id) return;
    const g=dragging;
    // Use the release position; a very short flick can have few move events.
    if (!cancelled && (event.clientX!==g.lastX || event.clientY!==g.lastY)) move(event);
    const age=event.timeStamp-g.lastTime;
    const velocity=age<90 ? (['left','right'].includes(g.direction) ? g.vx:g.vy) : 0;
    const displacement=['left','right'].includes(g.direction) ? g.dx:g.dy;
    const distance=Math.abs(displacement);
    const commit=!cancelled && g.direction && (distance>=g.limit || (distance>=36 && velocity*Math.sign(displacement)>.65 && distance+Math.abs(velocity)*85>=g.limit));
    suppressClick=g.moved;
    dragging=null;
    if (surface.hasPointerCapture(event.pointerId)) surface.releasePointerCapture(event.pointerId);
    if (!isCurrent()) { reset(); onEnd(null, true); return; }
    if (!g.moved) { reset(); return; }
    const direction=directions.indexOf(g.direction);
    const target=mobile ? buttons.find(button=>button.dataset.direction===g.direction) || puck : puck;
    const start=target.style.transform || 'translate(0px,0px)';
    const offset=commit ? 105 : 0;
    let end=`translate(${direction===0 ? -offset:direction===1 ? offset:0}px, ${direction===2 ? -offset:direction===3 ? offset:0}px) scale(${commit ? .96:1})`;
    if (mobile && target!==puck) {
      const view = card.ownerDocument.defaultView;
      const travel = Math.max(view.innerWidth, view.innerHeight) + Math.max(target.offsetWidth,target.offsetHeight);
      end=commit ? `translate(${g.dx + (g.direction==='left' ? -travel : g.direction==='right' ? travel : 0)}px,${g.dy + (g.direction==='up' ? -travel : g.direction==='down' ? travel : 0)}px) scale(1.04)` : 'translate(0px,0px) scale(1)';
    }
    const reduce=card.ownerDocument.defaultView.matchMedia('(prefers-reduced-motion: reduce)').matches;
    animation=target.animate([{transform:start,opacity:1},{transform:end,opacity:commit ? .25:1}],
      {duration:reduce ? 0:commit ? 200:260,easing:commit ? 'cubic-bezier(.2,.7,.2,1)' : 'cubic-bezier(.18,.9,.25,1.2)'});
    const settling = animation;
    try { await settling.finished; } catch {}
    if (settling !== animation) return;
    animation = null;
    reset();
    const stale = !isCurrent();
    onEnd(commit && !stale ? g.direction : null, stale);
  }
  surface.onpointerup=event=>finish(event);
  surface.onpointercancel=event=>finish(event,true);
  surface.onlostpointercapture=event=>{
    // Touch starts with implicit capture on the tile. Its bubbled loss when
    // capture transfers to the canvas is not a cancelled gesture.
    if (event.target===surface && !surface.hasPointerCapture(event.pointerId)) finish(event,true);
  };
  function cancel() {
    const pointer = dragging?.id;
    if (dragging?.moved || animation) suppressClick = true;
    dragging = null;
    animation?.cancel();
    animation = null;
    if (pointer != null && surface.hasPointerCapture(pointer)) surface.releasePointerCapture(pointer);
    reset();
  }
  return {
    cancel,
    get busy() { return !!(dragging || animation); },
    destroy() {
      signal.abort();
      surface.onpointerdown = surface.onpointermove = surface.onpointerup = null;
      surface.onpointercancel = surface.onlostpointercapture = null;
      cancel();
    },
  };
}
