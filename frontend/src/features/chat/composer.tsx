import { ArrowUp, LoaderCircle, MessageCircle } from "lucide-react";
import { type ReactNode, useId, useState } from "react";
import type { components } from "@/shared/api/schema";

export function Composer({
  customerName,
  customerId,
  customerNavigation,
  suggestions,
  pending,
  send,
}: {
  customerName: string;
  customerId?: string;
  customerNavigation?: ReactNode;
  suggestions: components["schemas"]["ChatSuggestion"][];
  pending: boolean;
  send: (text: string, channel: string) => Promise<void>;
}) {
  const [message, setMessage] = useState("");
  const inputId = useId();

  async function submit(text: string, channel: string) {
    if (pending) return;
    try {
      await send(text, channel);
      setMessage("");
    } catch {
      setMessage(text);
    }
  }

  return (
    <form
      className="grid gap-1.5 lg:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)] lg:items-end"
      onSubmit={(event) => {
        event.preventDefault();
        if (message.trim() && !pending) void submit(message.trim(), "whatsapp");
      }}
    >
      <header className="flex flex-wrap items-end justify-between gap-x-6 gap-y-1">
        <div className="space-y-1">
          {customerId && <p className="eyebrow">{customerId} · Synthetic</p>}
          <h1 className="text-4xl lg:text-3xl">{customerName}</h1>
        </div>
        {customerNavigation}
      </header>
      <div className="flex min-w-0 items-center gap-2 border border-rule-strong bg-ground px-1 focus-within:border-verified">
        <label htmlFor={inputId} className="sr-only">
          Message both agents
        </label>
        <input
          id={inputId}
          className="min-w-0 flex-1 px-2.5 py-2 text-sm placeholder:text-muted"
          placeholder="Message both agents"
          value={message}
          onChange={(event) => setMessage(event.target.value)}
          readOnly={pending}
          required
        />
        <button
          type="submit"
          disabled={pending || !message.trim()}
          className="primary-control"
        >
          Send{" "}
          {pending ? (
            <LoaderCircle
              aria-hidden="true"
              size={16}
              className="motion-safe:animate-spin"
            />
          ) : (
            <ArrowUp aria-hidden="true" size={16} />
          )}
        </button>
        <span role="status" className="sr-only">
          {pending ? "Updating the comparison…" : ""}
        </span>
      </div>
      {suggestions.length > 0 && (
        <ul
          aria-label="Suggested messages"
          className="flex flex-wrap gap-1.5 lg:col-span-2 lg:flex-nowrap"
        >
          {suggestions.map((suggestion) => (
            <li key={suggestion.id} className="min-w-0">
              <button
                type="button"
                aria-disabled={pending}
                onClick={() => void submit(suggestion.text, suggestion.channel)}
                className="inline-flex h-full min-w-0 items-center gap-1.5 border border-rule-strong bg-ground px-2 py-1 text-left text-xs text-body hover:border-verified hover:bg-verified-tint aria-disabled:opacity-55"
              >
                <MessageCircle
                  aria-hidden="true"
                  size={13}
                  className="shrink-0 text-verified"
                />
                <span className="min-w-0 wrap-anywhere">{suggestion.text}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </form>
  );
}
