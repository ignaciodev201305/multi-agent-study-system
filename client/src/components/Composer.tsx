import { useEffect, useRef } from 'react';
import styles from '../App.module.css';

interface ComposerProps {
  phase: 'setup' | 'clarification' | 'study';
  isBusy: boolean;
  deepMode: boolean;
  draft?: string;
  onDraftApplied: () => void;
  onSend: (content: string) => void;
  onCancel: () => void;
  onToggleDeepMode: () => void;
}

const placeholders: Record<ComposerProps['phase'], string> = {
  setup: 'Describe qué quieres estudiar…',
  clarification: 'Responde a las preguntas…',
  study: 'Escribe un mensaje…',
};

// Con teclado táctil, Enter inserta un salto de línea y se envía con el botón.
const usesTouchKeyboard = (): boolean => window.matchMedia('(pointer: coarse)').matches;

const resize = (target: HTMLTextAreaElement): void => {
  target.style.height = 'auto';
  target.style.height = `${Math.min(target.scrollHeight, 180)}px`;
};

export function Composer({ phase, isBusy, deepMode, draft, onDraftApplied, onSend, onCancel, onToggleDeepMode }: ComposerProps): JSX.Element {
  const input = useRef<HTMLTextAreaElement>(null);

  // Rellena el texto para que el alumno lo revise; nunca se envía solo.
  useEffect(() => {
    const target = input.current;
    if (!target || !draft) return;
    target.value = target.value.trim() ? `${target.value.trimEnd()}\n\n${draft}` : draft;
    resize(target);
    target.focus();
    onDraftApplied();
  }, [draft, onDraftApplied]);

  const submit = (): void => {
    const value = input.current?.value ?? '';
    if (!value.trim() || isBusy) return;
    onSend(value);
    if (input.current) {
      input.current.value = '';
      input.current.style.height = 'auto';
    }
  };

  return (
    <form
      className={styles.composerWrap}
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      <div className={styles.composerBox}>
        <textarea
          aria-label="Mensaje"
          data-composer="true"
          disabled={isBusy}
          onInput={(event) => resize(event.currentTarget)}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && !event.shiftKey && !usesTouchKeyboard()) {
              event.preventDefault();
              submit();
            }
          }}
          placeholder={placeholders[phase]}
          ref={input}
          rows={1}
        />
        {phase === 'study' && (
          <button
            aria-pressed={deepMode}
            className={styles.deepToggle}
            onClick={onToggleDeepMode}
            title="Planifica, investiga y verifica en varios pasos"
            type="button"
          >
            Profundo
          </button>
        )}
        {isBusy ? (
          <button className={styles.sendButton} onClick={onCancel} type="button" aria-label="Detener" title="Detener">
            <svg aria-hidden="true" viewBox="0 0 20 20" fill="currentColor">
              <rect x="5.5" y="5.5" width="9" height="9" rx="1.5" />
            </svg>
          </button>
        ) : (
          <button className={styles.sendButton} type="submit" aria-label="Enviar mensaje">
            <svg aria-hidden="true" viewBox="0 0 20 20" fill="none">
              <path d="M10 15V5M5.5 9.5 10 5l4.5 4.5" stroke="currentColor" strokeLinecap="round" strokeLinejoin="round" strokeWidth="1.7" />
            </svg>
          </button>
        )}
      </div>
      <div className={styles.composerHint}>
        <span>Enter para enviar · Shift + Enter para salto de línea</span>
        {phase === 'study' && <span>{deepMode ? 'Modo profundo: más lento y más costoso' : 'Respuestas en Markdown'}</span>}
      </div>
    </form>
  );
}
