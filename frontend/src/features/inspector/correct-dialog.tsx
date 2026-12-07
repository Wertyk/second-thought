import { useState } from "react";
import type { components } from "@/shared/api/schema";
import { label, valueLabel } from "@/shared/lib/format";
import { Modal } from "@/shared/ui/modal";
import { useFeedback } from "./inspector-data";

type Belief = components["schemas"]["Belief"];

export function CorrectDialog({
  customer,
  belief,
  onClose,
  onCorrected,
}: {
  customer: string;
  belief: Belief;
  onClose: () => void;
  onCorrected: () => void;
}) {
  const isText = typeof belief.value === "string";
  const initial = isText
    ? valueLabel(belief.value, belief.attribute)
    : JSON.stringify(belief.value, null, 2);
  const [input, setInput] = useState(initial);
  const [invalid, setInvalid] = useState(false);
  const feedback = useFeedback(customer);

  return (
    <Modal
      title={`Correct ${label(belief.attribute)}`}
      description="Your correction becomes the current value and the previous value is marked superseded."
      onClose={onClose}
      pending={feedback.isPending}
    >
      <form
        className="space-y-4"
        onSubmit={(event) => {
          event.preventDefault();
          let value: Belief["value"];
          try {
            value = isText
              ? input.trim() === initial
                ? belief.value
                : input.trim()
              : JSON.parse(input);
          } catch {
            setInvalid(true);
            return;
          }
          feedback.mutate(
            {
              kind: "correct",
              attribute: belief.attribute,
              beliefId: belief.id,
              value,
            },
            { onSuccess: onCorrected },
          );
        }}
      >
        <label className="block space-y-1 text-sm font-medium">
          New value
          <textarea
            required
            className="block min-h-20 w-full border border-rule-strong px-3 py-2 font-normal"
            value={input}
            aria-invalid={invalid}
            readOnly={feedback.isPending}
            onChange={(event) => {
              setInput(event.target.value);
              setInvalid(false);
            }}
          />
        </label>
        {!isText && (
          <p className="text-sm text-body">Enter the replacement as JSON.</p>
        )}
        {invalid && (
          <p role="alert" className="text-sm text-doubt">
            Enter a valid JSON value.
          </p>
        )}
        {feedback.error && (
          <p role="alert" className="text-sm text-doubt">
            {feedback.error.message}
          </p>
        )}
        <div className="flex flex-wrap justify-end gap-2">
          <button
            type="button"
            className="chat-control"
            disabled={feedback.isPending}
            onClick={onClose}
          >
            Cancel
          </button>
          <button
            type="submit"
            className="chat-control"
            disabled={!input.trim() || feedback.isPending}
          >
            {feedback.isPending ? "Saving…" : "Save correction"}
          </button>
        </div>
      </form>
    </Modal>
  );
}
