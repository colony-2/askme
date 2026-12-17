import {StrictMode, useLayoutEffect, useRef, useState} from 'react';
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
          onSelect={event => { events.push({kind: 'select', ...event}); }}
          lowerAction={action ? {...action, onActivate: event => { events.push({kind: 'action', ...event}); }} : null} />}
      </div>
    </form>
    {second && <div id="second"><PracticeBoard {...initial} questionId="q2" presentationKey="second1"
      onSelect={event => { events.push({kind: 'select', ...event}); }} /></div>}
    <footer><label>Host input <input /></label></footer>
  </>;
}

type Selection = Parameters<PracticeBoardProps['onSelect']>[0];
type Location = {index: number; stage: '' | 'reason' | 'text'};

function Flow() {
  const [where, setWhere] = useState<Location>({index: 0, stage: ''});
  const [answers, setAnswers] = useState<Selection[]>([]);
  const menu = useRef<HTMLDialogElement>(null);
  const answer = answers[where.index];
  useLayoutEffect(() => {
    window.history.replaceState({index: 0, stage: ''}, '');
    const visit = (event: PopStateEvent) => setWhere(event.state);
    window.addEventListener('popstate', visit);
    return () => window.removeEventListener('popstate', visit);
  }, []);

  function visit(next: Location) {
    window.history.pushState(next, '');
    setWhere(next);
  }

  return <main id="flow">
    <PracticeBoard {...initial} topic="Archiving"
      prompt={where.index ? 'How should we show archived cells?' : initial.prompt}
      questionId={`q${where.index + 1}`}
      presentationKey={String(where.index)}
      stage={where.stage}
      onStageChange={stage => {
        if (stage === 'text' || where.stage === 'text') setWhere({...where, stage});
        else if (stage) visit({...where, stage});
        else window.history.back();
      }}
      previousResponse={answer?.responseText}
      previousRejectionReason={answer?.rejectionReason}
      selectedOptionId={answer?.optionId ?? null}
      onSelect={choice => {
        events.push({kind: 'select', ...choice});
        const saved = answers[where.index];
        const same = saved?.optionId === choice.optionId && saved.rejectionReason === choice.rejectionReason &&
          saved.responseText === choice.responseText;
        if (same) window.history.forward();
        else {
          setAnswers([...answers.slice(0, where.index), choice]);
          visit({index: where.index + 1, stage: ''});
        }
      }}
      navigation={{
        title: where.index ? `${where.index} saved` : 'Your choices',
        canBack: where.index > 0,
        canForward: !!answer,
        onBack: () => window.history.back(),
        onForward: () => window.history.forward(),
        onFinish: () => { events.push({kind: 'finish'}); },
        onMenu: () => menu.current?.showModal(),
      }} />
    <dialog ref={menu} aria-label="Session menu">
      <button type="button" onClick={() => menu.current?.close()}>Back to questions</button>
    </dialog>
  </main>;
}

createRoot(document.getElementById('root')!).render(<StrictMode>
  {new URLSearchParams(location.search).has('flow') ? <Flow /> : <Host />}
</StrictMode>);
