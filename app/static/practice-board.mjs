const directions = ['left', 'right', 'up', 'down'];
const arrowKeys = ['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'];
const arrows = ['←', '→', '↑', '↓'];
const guidance = 'Tap an answer, use arrow keys, or drag toward it';

export function resolveSwipe(deltaX, deltaY) {
  const horizontal = Math.abs(deltaX), vertical = Math.abs(deltaY);
  const dominant = Math.max(horizontal, vertical);
  if (dominant < 55 || Math.min(horizontal, vertical) * 100 >= dominant * 55) return null;
  return horizontal > vertical ? (deltaX < 0 ? 'left' : 'right') : (deltaY < 0 ? 'up' : 'down');
}

export function mountPracticeBoard(root, {localArrows = true, onGestureEnd} = {}) {
  function element(tag, part, text = '') {
    const node = root.ownerDocument.createElement(tag);
    node.className = `ask-practice-board__${part}`;
    node.textContent = text;
    return node;
  }

  const title = element('h2', 'title');
  const grid = element('div', 'grid');
  grid.setAttribute('role', 'group');
  grid.setAttribute('aria-label', 'Answers arranged by direction');
  const handle = element('div', 'handle');
  handle.setAttribute('role', 'group');
  handle.setAttribute('aria-label', 'Drag from here toward an answer, or press its arrow key.');
  const icon = element('span', 'icon', '✥');
  icon.setAttribute('aria-hidden', 'true');
  handle.append(icon, element('span', 'caption', 'Drag here'));
  const hint = element('div', 'hint', guidance);
  hint.setAttribute('aria-live', 'polite');
  grid.append(handle);
  root.append(title, grid, hint);

  let props, targets = [], gesture = null;
  const listeners = new AbortController();
  function listen(node, name, handler) {
    node.addEventListener(name, handler, {signal: listeners.signal});
  }
  const slots = directions.map((direction, index) => {
    const button = element('button', 'option');
    button.type = 'button';
    button.dataset.direction = direction;
    const arrow = element('span', 'arrow', arrows[index]);
    arrow.setAttribute('aria-hidden', 'true');
    const label = element('span', 'label');
    button.append(arrow, label);
    listen(button, 'click', event => activate(direction, event.detail === 0 ? 'keyboard' : 'tap'));
    return {button, label};
  });

  function activate(direction, method) {
    const index = directions.indexOf(direction);
    const target = targets[index];
    if (!props || props.disabled || !target) return;
    const intent = {questionId: props.questionId, presentationKey: props.presentationKey, method};
    if (direction === 'down') props.lowerAction.onActivate({...intent, actionId: target.id});
    else props.onSelect({...intent, optionId: target.id});
  }

  function handleArrow(event) {
    if (event.repeat) return;
    const index = arrowKeys.indexOf(event.key);
    if (!props || props.disabled || !targets[index]) return;
    event.preventDefault();
    activate(directions[index], 'keyboard');
  }
  if (localArrows) listen(grid, 'keydown', event => {
    if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    if (event.target === handle || slots.some(({button}) => button === event.target)) handleArrow(event);
  });

  function preview(direction, deltaX, deltaY) {
    const index = directions.indexOf(direction);
    slots.forEach(({button}, slot) => button.classList.toggle('is-highlighted', slot === index));
    handle.classList.toggle('is-ready', !!direction);
    handle.style.transform = `translate(${deltaX * .08}px, ${deltaY * .08}px)`;
    hint.textContent = direction ? 'Release: ' + targets[index].label : 'Keep dragging toward one answer';
  }

  function clearGesture() {
    if (!gesture) return;
    const {pointerId} = gesture;
    gesture = null;
    handle.style.transform = '';
    handle.classList.remove('is-dragging', 'is-ready');
    slots.forEach(({button}) => button.classList.remove('is-highlighted'));
    hint.textContent = guidance;
    if (handle.hasPointerCapture(pointerId)) handle.releasePointerCapture(pointerId);
  }

  function delta(event) {
    return [event.clientX - gesture.x, event.clientY - gesture.y];
  }
  function destination(deltaX, deltaY) {
    const direction = resolveSwipe(deltaX, deltaY);
    return targets[directions.indexOf(direction)] ? direction : null;
  }
  listen(handle, 'pointerdown', event => {
    if (!props || props.disabled || gesture || !event.isPrimary || event.button !== 0) return;
    handle.setPointerCapture(event.pointerId);
    gesture = {x: event.clientX, y: event.clientY, pointerId: event.pointerId};
    handle.classList.add('is-dragging');
  });
  listen(handle, 'pointermove', event => {
    if (event.pointerId !== gesture?.pointerId) return;
    const [deltaX, deltaY] = delta(event);
    preview(destination(deltaX, deltaY), deltaX, deltaY);
  });
  function finish(event) {
    if (event.pointerId !== gesture?.pointerId) return;
    const direction = event.type === 'pointerup' ? destination(...delta(event)) : null;
    clearGesture();
    if (onGestureEnd?.(direction) !== false && direction) activate(direction, 'swipe');
  }
  for (const name of ['pointerup', 'pointercancel', 'lostpointercapture']) listen(handle, name, finish);

  return {
    handle,
    handleArrow,
    get dragging() { return !!gesture; },
    update(next) {
      const nextTargets = [next.choices[0], next.choices[1], next.choices[2], next.lowerAction];
      if (next.disabled || next.questionId !== props?.questionId || next.presentationKey !== props?.presentationKey ||
          nextTargets.some((target, index) => target?.id !== targets[index]?.id)) clearGesture();
      props = next;
      targets = nextTargets;
      if (title.textContent !== next.prompt) title.textContent = next.prompt;
      handle.tabIndex = next.disabled ? -1 : 0;
      handle.setAttribute('aria-disabled', String(next.disabled));
      let neighbor = handle;
      for (const index of [3, 1, 0, 2]) {
        const {button, label} = slots[index];
        const target = targets[index];
        if (!target) { button.remove(); continue; }
        if (button.parentNode !== grid) grid.insertBefore(button, neighbor);
        neighbor = button;
        if (label.textContent !== target.label) label.textContent = target.label;
        button.setAttribute('aria-label', `${directions[index]}: ${target.label}`);
        button.disabled = next.disabled;
        if (index < 3) {
          button.dataset.option = target.id;
          button.setAttribute('aria-pressed', String(next.selectedOptionId === target.id));
        }
      }
      if (gesture) {
        const index = slots.findIndex(({button}) => button.classList.contains('is-highlighted'));
        if (index !== -1) hint.textContent = 'Release: ' + targets[index].label;
      }
    },
    destroy() {
      clearGesture();
      listeners.abort();
      root.replaceChildren();
      props = undefined;
    },
  };
}
