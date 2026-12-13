import { useQueryClient } from "@tanstack/react-query";
import { BookOpen, Radio } from "lucide-react";
import { useState } from "react";
import { api } from "@/shared/api/client";
import { metaQuery } from "@/shared/api/meta";
import { Modal } from "@/shared/ui/modal";

// Preserve the same-origin Origin header under the public no-referrer policy.
const sessionRequest = {
  mode: "same-origin",
  referrerPolicy: "same-origin",
} as const;

function sessionError(signingIn: boolean, status?: number) {
  if (!signingIn) return "Could not sign out. Please try again.";
  if (status === 401) return "Login or password is incorrect.";
  if (status === 429) return "Too many attempts. Try again in a few minutes.";
  return "Could not sign in. Please try again.";
}

export function JudgeSession({ signedIn }: { signedIn: boolean }) {
  const client = useQueryClient();
  const [open, setOpen] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");

  function close() {
    setOpen(false);
    setError("");
  }

  async function changeSession(form?: FormData) {
    if (pending) return;
    setPending(true);
    setError("");
    try {
      // Keep credentials out of the query and mutation caches.
      const { data, response } = form
        ? await api.POST("/api/judge/session", {
            ...sessionRequest,
            body: {
              login: String(form.get("login")),
              password: String(form.get("password")),
            },
          })
        : await api.DELETE("/api/judge/session", sessionRequest);
      if (!data) {
        setError(sessionError(Boolean(form), response.status));
        return;
      }
      client.setQueryData(metaQuery.queryKey, (meta) =>
        meta ? { ...meta, ...data } : meta,
      );
      await client.invalidateQueries({ queryKey: metaQuery.queryKey });
      close();
    } catch {
      setError(sessionError(Boolean(form)));
    } finally {
      setPending(false);
    }
  }

  const Icon = signedIn ? Radio : BookOpen;
  return (
    <div className="flex flex-wrap items-center gap-2">
      <span
        role="status"
        className={`inline-flex items-center gap-1.5 border px-2 py-1 font-mono text-xs ${
          signedIn
            ? "border-verified bg-verified-tint text-verified"
            : "border-dashed border-rule-strong text-body"
        }`}
      >
        <Icon size={15} aria-hidden="true" />
        {signedIn ? "Live model · judge" : "Recorded responses"}
      </span>
      <button
        type="button"
        className="chat-control"
        aria-haspopup={signedIn ? undefined : "dialog"}
        disabled={pending}
        onClick={() => (signedIn ? void changeSession() : setOpen(true))}
      >
        {signedIn ? "Sign out" : "Judge sign-in"}
      </button>
      {!open && error && (
        <p role="alert" className="text-sm text-doubt">
          {error}
        </p>
      )}
      {open && (
        <Modal
          title="Judge sign-in"
          description="Use the credentials from the submission notes to try the live model in this session."
          onClose={close}
          pending={pending}
        >
          <form
            method="post"
            className="space-y-4"
            onSubmit={(event) => {
              event.preventDefault();
              void changeSession(new FormData(event.currentTarget));
            }}
          >
            <label className="block space-y-1 text-sm font-medium">
              Login
              <input
                className="block w-full border border-rule-strong bg-panel px-3 text-base"
                name="login"
                autoComplete="username"
                required
                readOnly={pending}
              />
            </label>
            <label className="block space-y-1 text-sm font-medium">
              Password
              <input
                className="block w-full border border-rule-strong bg-panel px-3 text-base"
                type="password"
                name="password"
                autoComplete="current-password"
                required
                readOnly={pending}
              />
            </label>
            {error && (
              <p role="alert" className="text-sm text-doubt">
                {error}
              </p>
            )}
            <div className="flex flex-wrap justify-end gap-2">
              <button
                type="button"
                className="chat-control"
                disabled={pending}
                onClick={close}
              >
                Cancel
              </button>
              <button
                type="submit"
                className="primary-control"
                disabled={pending}
              >
                {pending ? "Signing in…" : "Sign in"}
              </button>
            </div>
          </form>
        </Modal>
      )}
    </div>
  );
}
