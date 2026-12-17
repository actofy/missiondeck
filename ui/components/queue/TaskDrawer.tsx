"use client";

import { useLayoutEffect, useRef, type ReactNode } from "react";

export default function TaskDrawer({ children, onDismiss }: { children: ReactNode; onDismiss: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  useLayoutEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    dialog.showModal();
    return () => dialog.close();
  }, []);

  return (
    <dialog ref={ref} className="task-drawer" aria-labelledby="task-drawer-heading"
      onCancel={e => {
        if (e.target !== e.currentTarget) return;
        e.preventDefault();
        onDismiss();
      }}
      onClick={e => { if (e.target === e.currentTarget) onDismiss(); }}>
      <div className="drawer-head">
        <h2 id="task-drawer-heading">Task details</h2>
        <button type="button" className="qbtn ghost" onClick={onDismiss}>Close <span aria-hidden="true">×</span></button>
      </div>
      <div className="drawer-body">{children}</div>
    </dialog>
  );
}
