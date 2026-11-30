import React, { useLayoutEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { InterviewCard, interviewNavigation, startInterview } from '@askme/interview-card';
import type { AnswerV1, InterviewPacketV1, InterviewState } from '@askme/interview-card';
import '@askme/interview-card/style.css';

const params = new URLSearchParams(window.location.search);
const controls = params.has('controls') || params.has('race');
const race = params.has('race');
const retryMessage = 'Could not save your answer. Try again.';

interface Session {
  packet: InterviewPacketV1;
  interview: InterviewState;
  revision: number;
  saving: boolean;
  focusHeading: boolean;
  error: string;
  draft: string | null;
}

function Host({ packet, replacement, styled }: { packet: InterviewPacketV1; replacement?: InterviewPacketV1; styled: boolean }) {
  const [session, setSession] = useState<Session>(() => ({ packet, interview: startInterview(packet),
    revision: 0, saving: false, focusHeading: false, error: '', draft: null }));
  const [settled, setSettled] = useState(0);
  const pendingRevision = useRef<number | null>(null);
  const deferred = useRef<(() => void)[]>([]);
  const deferNext = useRef(false);
  const failNext = useRef(params.has('fail'));
  const heading = useRef<HTMLHeadingElement>(null);
  const nav = interviewNavigation(session.packet, session.interview);
  const { draft } = session;

  useLayoutEffect(() => {
    if (session.focusHeading) heading.current?.focus();
  }, [session.revision, session.focusHeading]);

  function move(direction: 'back' | 'forward', external = false) {
    setSession(current => {
      if (current.saving && !external) return current;
      const interview = interviewNavigation(current.packet, current.interview)[direction]();
      return interview === current.interview ? current : { ...current, interview, revision: current.revision + 1,
        saving: false, focusHeading: true, error: '', draft: null };
    });
  }

  function replacePacket(next: InterviewPacketV1) {
    setSession(current => ({ packet: next, interview: startInterview(next), revision: current.revision + 1,
      saving: false, focusHeading: true, error: '', draft: null }));
  }

  function setDraft(value: string | null) {
    setSession(current => current.revision === session.revision && !current.saving ? { ...current, draft: value } : current);
  }

  async function saveAnswers(_packetId: string, _answers: readonly AnswerV1[]) {
    if (deferNext.current) {
      deferNext.current = false;
      await new Promise<void>(resolve => deferred.current.push(resolve));
    }
    if (failNext.current) {
      failNext.current = false;
      throw new Error('Private host error');
    }
  }

  async function save(answer: AnswerV1) {
    const { revision, packet: activePacket, interview } = session;
    if (session.saving || pendingRevision.current === revision) return;
    const recorded = nav.record(answer);
    if (recorded === interview) return;
    pendingRevision.current = revision;
    setSession(current => current.revision === revision ? { ...current, saving: true, error: '' } : current);
    try {
      await saveAnswers(activePacket.packet_id, recorded.answers);
      const next = controls ? recorded : interviewNavigation(activePacket, recorded).forward();
      setSession(current => current.revision === revision ? { ...current, interview: next, revision: revision + 1,
        saving: false, focusHeading: next !== recorded, error: '', draft: null } : current);
    } catch {
      if (pendingRevision.current === revision) pendingRevision.current = null;
      setSession(current => current.revision === revision ? { ...current, saving: false, error: retryMessage } : current);
      throw new Error(retryMessage);
    } finally {
      if (race) setSettled(count => count + 1);
    }
  }

  return <div>
    <InterviewCard key={session.packet.packet_id} question={nav.question} onAnswer={save}
      selectedOptionId={nav.currentAnswer?.option_id} questionRef={heading} disabled={session.saving || draft !== null}
      classNames={styled ? {
        question: 'host-question',
        answer: (option, { selected, disabled }) => [option.id === 'immediate' ? 'host-immediate' :
          option.id === 'daily' ? 'host-daily' : '', selected ? 'host-selected' : '', disabled ? 'host-disabled' : '']
          .filter(Boolean).join(' '),
      } : undefined} />
    {params.has('reject') && nav.question && (draft === null ?
      <button type="button" disabled={session.saving} onClick={() => setDraft('')}>None fit</button> :
      <form onSubmit={async event => {
        event.preventDefault();
        const question = nav.question!;
        try {
          await save({ schema_version: 1, question_id: question.id, question_version: question.version, method: 'tap',
            option_id: 'none_fit', rejection_reason: 'not_sure', response_text: draft });
        } catch {
          return;
        }
      }}>
        <label>Why are you not sure? <textarea value={draft} maxLength={2000} disabled={session.saving}
          onChange={event => setDraft(event.target.value)} /></label>
        <button type="submit" disabled={session.saving}>Save response</button>
        <button type="button" disabled={session.saving} onClick={() => setDraft(null)}>Cancel</button>
      </form>)}
    {controls && <nav aria-label="Host navigation">
      <button type="button" disabled={session.saving || draft !== null || !nav.canBack} onClick={() => move('back')}>Back</button>
      <button type="button" disabled={session.saving || draft !== null || !nav.canForward} onClick={() => move('forward')}>Forward</button>
    </nav>}
    {race && <div>
      <button type="button" onClick={() => { deferNext.current = true; }}>Defer next save</button>
      <button type="button" onClick={() => deferred.current.shift()?.()}>Finish pending save</button>
      <button type="button" onClick={() => move('back', true)}>External back</button>
      <button type="button" onClick={() => move('forward', true)}>External forward</button>
      {replacement && <button type="button" onClick={() => replacePacket(replacement)}>Replace packet</button>}
    </div>}
    {params.has('fail') && session.error && <p role="alert">{session.error}</p>}
    <output hidden data-interview>{JSON.stringify({ ...session.interview, revision: session.revision, settled })}</output>
  </div>;
}

async function load(name: string): Promise<InterviewPacketV1> {
  const response = await fetch(`/${name}.json`);
  if (!response.ok) throw new Error('Packet fixture unavailable');
  return response.json();
}

const mount = createRoot(document.querySelector('#host')!);
const packetName = params.has('budget') ? 'budget' : 'audited';
Promise.all([load(packetName), race ? load(packetName === 'audited' ? 'budget' : 'audited') : undefined])
  .then(([packet, replacement]) => {
    if (params.has('narrow')) document.querySelector('main')?.classList.add('narrow');
    const displayed = params.has('long') ? { ...packet, questions: packet.questions.map((question, index) =>
      index === 0 ? { ...question, options: question.options.map((option, choice) => choice === 0 ?
        { ...option, label: 'LongAnswerLabel'.repeat(10) } : option) } : question) } : packet;
    mount.render(<React.StrictMode>
      <Host packet={displayed} replacement={replacement} styled={params.has('style') || params.has('host-css')} />
      {params.has('two') && <Host packet={packet} styled={false} />}
    </React.StrictMode>);
  }).catch(() => mount.render(<p role="alert">Packet fixture unavailable</p>));
