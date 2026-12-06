import { ArrowUp, LoaderCircle, MessageCircle } from "lucide-react";
import { type ReactNode, useId, useState } from "react";
import type { components } from "@/shared/api/schema";

export function Composer({
  customerName,
  customerNavigation,
  suggestions,
  pending,
  send,
}: {
  customerName: string;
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
      className="space-y-1.5"
      onSubmit={(event) => {
        event.preventDefault();
        if (message.trim() && !pending) void submit(message.trim(), "whatsapp");
      }}
    >
      <div className="grid items-center gap-2 sm:grid-cols-[auto_minmax(0,1fr)] sm:gap-5">
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <h1 className="text-2xl">{customerName}</h1>
          {customerNavigation}
        </div>
        <div className="flex min-w-0 items-center gap-2 rounded-lg border border-stone-300 bg-white p-1 focus-within:border-teal-700">
          <label htmlFor={inputId} className="sr-only">
            Message both agents
          </label>
          <input
            id={inputId}
            className="min-w-0 flex-1 rounded px-2.5 py-2 text-sm placeholder:text-stone-600"
            placeholder="Message both agents"
            value={message}
            onChange={(event) => setMessage(event.target.value)}
            readOnly={pending}
            required
          />
          <button
            type="submit"
            disabled={pending || !message.trim()}
            className="inline-flex items-center gap-2 rounded-md bg-teal-800 px-3 py-2 text-sm font-semibold text-white hover:bg-teal-900 disabled:opacity-55"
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
      </div>
      {suggestions.length > 0 && (
        <ul
          aria-label="Suggested messages"
          className="flex gap-1.5 overflow-x-auto p-1"
        >
          {suggestions.map((suggestion) => (
            <li key={suggestion.id} className="shrink-0">
              <button
                type="button"
                aria-disabled={pending}
                onClick={() => void submit(suggestion.text, suggestion.channel)}
                className="inline-flex items-center gap-1.5 rounded-md border border-stone-300 bg-white px-2 py-1 text-left text-xs whitespace-nowrap text-stone-800 hover:border-teal-700 hover:bg-teal-50 aria-disabled:opacity-55"
              >
                <MessageCircle
                  aria-hidden="true"
                  size={13}
                  className="shrink-0 text-teal-800"
                />
                {suggestion.text}
              </button>
            </li>
          ))}
        </ul>
      )}
    </form>
  );
}
