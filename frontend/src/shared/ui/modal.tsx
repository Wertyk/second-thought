import { Dialog } from "radix-ui";
import { type ReactNode, useRef } from "react";

export function Modal({
  title,
  description,
  onClose,
  pending = false,
  children,
}: {
  title: string;
  description: string;
  onClose: () => void;
  pending?: boolean;
  children: ReactNode;
}) {
  const opener = useRef<HTMLElement | null>(null);
  const content = useRef<HTMLDivElement>(null);
  return (
    <Dialog.Root
      open
      onOpenChange={(open) => {
        if (!open && !pending) onClose();
      }}
    >
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-30 bg-stone-950/40" />
        <Dialog.Content
          ref={content}
          tabIndex={-1}
          className="fixed top-1/2 left-1/2 z-40 max-h-[calc(100dvh-2rem)] w-[calc(100%-2rem)] max-w-lg -translate-x-1/2 -translate-y-1/2 space-y-4 overflow-y-auto rounded-xl border border-stone-200 bg-white p-5 shadow-xl sm:p-6"
          onOpenAutoFocus={(event) => {
            if (document.activeElement instanceof HTMLElement) {
              opener.current = document.activeElement;
            }
            event.preventDefault();
            content.current?.focus();
          }}
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            opener.current?.focus();
          }}
        >
          <Dialog.Title className="text-xl font-semibold">{title}</Dialog.Title>
          <Dialog.Description className="text-sm leading-relaxed text-stone-700">
            {description}
          </Dialog.Description>
          {children}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
