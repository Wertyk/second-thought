import { useMutation, useQuery } from "@tanstack/react-query";
import { Check, ShieldCheck } from "lucide-react";
import { motion, useReducedMotion } from "motion/react";
import { useState } from "react";
import { api, apiError } from "@/shared/api/client";
import { Disclosure } from "@/shared/ui/disclosure";
import { LeakResults } from "./leak-results";
import {
  cascadeSteps,
  erasureCounts,
  type ForgetReceipt,
  tamperReceipt,
} from "./receipt-data";

type Verification = "original" | "tampered";

async function verifySignature(receipt: ForgetReceipt, signal?: AbortSignal) {
  const { data, error } = await api.POST("/api/receipts/verify", {
    body: { receipt },
    signal,
  });
  if (!data) throw apiError(error?.detail, "Could not verify the signature.");
  return data;
}

function SignedReceipt({
  receipt,
  presenter,
  guided,
}: {
  receipt: ForgetReceipt;
  presenter: boolean;
  guided: boolean;
}) {
  const [copyStatus, setCopyStatus] = useState("");
  const signedJson = JSON.stringify(receipt, null, 2);
  const verify = useMutation({
    mutationFn: (target: Verification) =>
      verifySignature(target === "tampered" ? tamperReceipt(receipt) : receipt),
  });
  const automatic = useQuery({
    queryKey: ["receipt-verification", receipt.id, receipt.signature],
    queryFn: ({ signal }) => verifySignature(receipt, signal),
    enabled: presenter,
    staleTime: Infinity,
  });
  const result = presenter ? automatic.data : verify.data;
  const pending = presenter ? automatic.isFetching : verify.isPending;
  const error = presenter ? automatic.error : verify.error;

  async function copy() {
    try {
      await navigator.clipboard.writeText(signedJson);
      setCopyStatus("Signed JSON copied.");
    } catch {
      setCopyStatus("Clipboard unavailable. Select the JSON to copy it.");
    }
  }

  return (
    <section
      aria-labelledby="receipt-signature"
      className="space-y-3 rounded-lg border border-stone-200 bg-white p-3"
    >
      <h2 id="receipt-signature">Signature</h2>
      <p className="break-all text-sm text-stone-700">
        {receipt.signer.algorithm} · {receipt.signer.key_id}
      </p>
      {!presenter && (
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            className="chat-control"
            disabled={verify.isPending}
            data-tour-highlight={guided && !verify.isSuccess}
            onClick={() => verify.mutate("original")}
          >
            <ShieldCheck size={16} aria-hidden="true" />
            Verify signature
          </button>
          <button
            type="button"
            className="chat-control"
            disabled={verify.isPending}
            onClick={() => verify.mutate("tampered")}
          >
            Tamper and verify
          </button>
        </div>
      )}
      <div role="status" className="text-sm">
        {pending && "Verifying…"}
        {result && (
          <p>
            <strong
              className={result.valid ? "text-teal-900" : "text-rose-800"}
            >
              {result.valid ? "VALID" : "INVALID"}
            </strong>
            {" · "}
            {verify.variables === "tampered"
              ? "Tampered copy (VACUUM flag flipped)"
              : "Original receipt"}
          </p>
        )}
      </div>
      {error && (
        <p role="alert" className="text-sm text-rose-800">
          {error.message}
        </p>
      )}
      <Disclosure label="Signed JSON">
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" className="chat-control" onClick={copy}>
            Copy JSON
          </button>
          <a
            href="/.well-known/second-thought-signing-key"
            target="_blank"
            rel="noreferrer"
            className="text-teal-900 underline underline-offset-2"
          >
            Published signing key
          </a>
        </div>
        <p role="status">{copyStatus}</p>
        <pre className="max-h-64 overflow-auto whitespace-pre-wrap [overflow-wrap:anywhere] rounded-md bg-stone-100 p-2 text-xs">
          {signedJson}
        </pre>
      </Disclosure>
    </section>
  );
}

export function ForgetReceiptView({
  receipt,
  presenter = false,
  guided = false,
}: {
  receipt: ForgetReceipt;
  presenter?: boolean;
  guided?: boolean;
}) {
  const steps = cascadeSteps(receipt);
  const reduceMotion = useReducedMotion();
  const issued = new Date(receipt.issued_at);

  return (
    <article className="space-y-4">
      <header className="space-y-1">
        <h1>Forget receipt</h1>
        <p className="flex flex-wrap items-baseline gap-x-2 gap-y-1 text-sm text-stone-700">
          <span className="break-all font-mono">{receipt.id}</span>
          <time dateTime={receipt.issued_at}>
            {issued.toLocaleString("en", {
              dateStyle: "medium",
              timeStyle: "short",
              timeZone: "UTC",
            })}{" "}
            UTC
          </time>
          {receipt.synthetic && <span> · Synthetic demo</span>}
        </p>
      </header>
      <dl
        aria-label="Erasure counts"
        className="grid grid-cols-2 gap-2 sm:grid-cols-5"
      >
        {erasureCounts.map(({ field, tile }, index) => (
          <motion.div
            key={field}
            className="flex flex-col-reverse justify-end rounded-lg border border-stone-200 bg-white px-3 py-2"
            initial={reduceMotion ? false : { opacity: 0 }}
            animate={{ opacity: 1 }}
            transition={{
              delay: reduceMotion ? 0 : index * 0.1,
              duration: 0.18,
            }}
          >
            <dt className="text-xs text-stone-700">{tile}</dt>
            <dd className="text-xl font-semibold tabular-nums text-teal-950">
              {receipt.erased[field]}
            </dd>
          </motion.div>
        ))}
      </dl>
      <div
        className={
          presenter
            ? "grid items-start gap-3 lg:grid-cols-[minmax(18rem,1fr)_minmax(0,2fr)]"
            : "space-y-4"
        }
      >
        <div
          className={`grid items-start gap-3 ${presenter ? "" : "sm:grid-cols-2"}`}
        >
          <section
            aria-labelledby="erasure-cascade"
            className="space-y-2 rounded-lg border border-stone-200 bg-white p-3"
          >
            <h2 id="erasure-cascade">Erasure cascade</h2>
            <ol className="space-y-1 text-sm">
              {steps.map((step, index) => (
                <motion.li
                  key={step}
                  className="flex items-start gap-2"
                  initial={reduceMotion ? false : { opacity: 0, x: -6 }}
                  animate={{ opacity: 1, x: 0 }}
                  transition={{
                    delay: reduceMotion ? 0 : index * 0.12,
                    duration: 0.2,
                  }}
                >
                  <Check
                    size={16}
                    aria-hidden="true"
                    className="mt-0.5 shrink-0 text-teal-800"
                  />
                  {step}
                </motion.li>
              ))}
            </ol>
          </section>
          <SignedReceipt
            receipt={receipt}
            presenter={presenter}
            guided={guided}
          />
        </div>
        <LeakResults receipt={receipt} presenter={presenter} />
      </div>
      {receipt.not_covered.length > 0 && (
        <section aria-labelledby="receipt-scope" className="space-y-1">
          <h2 id="receipt-scope">Not covered by this receipt</h2>
          <ul className="list-disc pl-5 text-sm text-stone-700">
            {receipt.not_covered.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </section>
      )}
    </article>
  );
}
