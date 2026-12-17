import {StrictMode, useLayoutEffect, useState} from 'react';
import {createRoot} from 'react-dom/client';
import {PracticeBoard, type PracticeBoardProps} from '@askme/practice-board';
import '@askme/practice-board/style.css';

type BoardState = Omit<PracticeBoardProps, 'onSelect' | 'lowerAction'> & {
  action: {id: string; label: string} | null;
  visible: boolean;
  second: boolean;
  width?: number;
};
const initial: BoardState = {
  questionId: 'q1', presentationKey: 'show1', prompt: 'How should archived cells behave?',
  choices: [
    {id: 'keep', label: 'Keep scheduled jobs running as usual'},
    {id: 'stop', label: 'Pause every job, including future scheduled work'},
    {id: 'ask', label: 'Ask each cell owner before changing its schedule'},
  ],
  selectedOptionId: 'stop', disabled: false, action: {id: 'other', label: 'Other / skip'},
  visible: true, second: false,
};

const events: (Record<string, string>)[] = [];
let formSubmissions = 0;
let observedWrites = 0;
const fixture = {
  events, initial, get formSubmissions() { return formSubmissions; },
  get observedWrites() { return observedWrites; },
  set(_patch: Partial<BoardState>) {},
};
Object.assign(window, {fixture});
for (const key of ['setItem', 'removeItem', 'clear'] as const) {
  const original = Storage.prototype[key];
  Storage.prototype[key] = function (this: Storage, ...args: string[]) {
    observedWrites++;
    Reflect.apply(original, this, args);
  };
}
for (const key of ['pushState', 'replaceState'] as const) {
  const original = History.prototype[key];
  History.prototype[key] = function (this: History, ...args: Parameters<History[typeof key]>) {
    observedWrites++;
    Reflect.apply(original, this, args);
  };
}

function Host() {
  const [state, setState] = useState(initial);
  useLayoutEffect(() => { fixture.set = patch => setState(previous => ({...previous, ...patch})); }, []);
  const {action, visible, second, width, ...props} = state;
  return <>
    <button type="button" id="outside" className="option" data-direction="left">Host control</button>
    <form onSubmit={event => { event.preventDefault(); formSubmissions++; }}>
      <div id="primary" style={{width, maxWidth: '100%'}}>
        {visible && <PracticeBoard {...props}
          onSelect={event => events.push({kind: 'select', ...event})}
          lowerAction={action ? {...action, onActivate: event => events.push({kind: 'action', ...event})} : undefined} />}
      </div>
    </form>
    {second && <div id="second"><PracticeBoard {...initial} questionId="q2" presentationKey="second1"
      onSelect={event => events.push({kind: 'select', ...event})} /></div>}
    <footer><label>Host input <input /></label></footer>
  </>;
}

createRoot(document.getElementById('root')!).render(<StrictMode><Host /></StrictMode>);
