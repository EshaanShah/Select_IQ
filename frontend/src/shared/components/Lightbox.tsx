import { useEffect, useRef, type ReactNode } from "react";
import { createPortal } from "react-dom";

type LightboxProps = {
  label: string;
  src: string;
  caption: ReactNode;
  onClose: () => void;
  /** The control that opened the preview; Safari does not focus buttons on click. */
  opener?: HTMLElement | null;
  children?: ReactNode;
};

/**
 * Full-screen photo preview. It renders into document.body so sticky or transformed ancestors
 * cannot trap it, closes on Escape, the backdrop, or the Close button, keeps keyboard focus
 * inside, and returns focus to whatever opened it.
 */
export function Lightbox({ label, src, caption, onClose, opener, children }: LightboxProps) {
  const dialog = useRef<HTMLDivElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  const openerRef = useRef(opener);

  useEffect(() => {
    const focused = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const returnTo = openerRef.current ?? (focused === document.body ? null : focused);
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    closeButton.current?.focus();

    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        event.preventDefault();
        onCloseRef.current();
        return;
      }
      if (event.key !== "Tab" || !dialog.current) return;
      const focusable = Array.from(
        dialog.current.querySelectorAll<HTMLElement>('button:not([tabindex="-1"])'),
      );
      if (focusable.length === 0) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }

    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      document.body.style.overflow = previousOverflow;
      if (returnTo?.isConnected) returnTo.focus();
    };
  }, []);

  return createPortal(
    <div ref={dialog} className="lightbox" role="dialog" aria-modal="true" aria-label={label}>
      <button
        className="lightbox-backdrop"
        type="button"
        tabIndex={-1}
        onClick={onClose}
        aria-label="Close preview"
      />
      <figure>
        <img src={src} alt={label} />
        <figcaption>
          <span>{caption}</span>
          <button ref={closeButton} type="button" onClick={onClose}>
            Close <kbd aria-hidden="true">Esc</kbd>
          </button>
        </figcaption>
        {children}
      </figure>
    </div>,
    document.body,
  );
}
