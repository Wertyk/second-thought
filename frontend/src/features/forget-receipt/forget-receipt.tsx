import { useMutation, useQuery } from "@tanstack/react-query";
import { Check, ShieldCheck } from "lucide-react";
import { motion, useReducedMotion } from "motion/react";
import { type ReactNode, useState } from "react";
import { label } from "@/shared/lib/format";
import { signatureAppearance } from "@/shared/lib/state-styles";
import { Disclosure } from "@/shared/ui/disclosure";
import { StatusPill } from "@/shared/ui/status-pill";
import { LeakResults } from "./leak-results";
import {
  cascadeSteps,
  erasureCounts,
  type ForgetReceipt,
  tamperReceipt,
  verificationQuery,
  verifySignature,
} from "./receipt-data";

type Verification = "original" | "tampered";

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
  const automatic = useQuery(
    verificationQuery(presenter ? receipt : undefined),
  );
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
      data-presenter-focus="forget-signature"
      className="exhibit max-w-full space-y-3 p-4 wrap-anywhere"
    >
      <h2 id="receipt-signature">Signature</h2>
      <dl className="grid grid-cols-1 gap-x-3 gap-y-1 border-y border-dashed border-rule-strong py-2 text-sm sm:grid-cols-[auto_minmax(0,1fr)]">
        <dt className="eyebrow">Algorithm</dt>
        <dd className="font-mono">{receipt.signer.algorithm}</dd>
        <dt className="eyebrow">Signing key</dt>
        <dd className="font-mono wrap-anywhere">{receipt.signer.key_id}</dd>
        {!presenter && receipt.prev_receipt_hash && (
          <>
            <dt className="eyebrow">Previous receipt hash</dt>
            <dd className="font-mono text-xs wrap-anywhere">
              {receipt.prev_receipt_hash}
            </dd>
          </>
        )}
      </dl>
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
            <StatusPill
              appearance={
                result.valid
                  ? signatureAppearance.valid
                  : signatureAppearance.invalid
              }
            >
              {result.valid ? "VALID" : "INVALID"}
            </StatusPill>
            {" · "}
            {verify.variables === "tampered"
              ? "Tampered copy (VACUUM flag flipped)"
              : "Original receipt"}
          </p>
        )}
      </div>
      {error && (
        <p role="alert" className="text-sm text-doubt">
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
            className="case-link"
          >
            Published signing key
          </a>
        </div>
        <p role="status">{copyStatus}</p>
        <pre className="max-h-64 max-w-full overflow-auto whitespace-pre-wrap wrap-anywhere bg-panel p-2 text-xs">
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
  remaining,
}: {
  receipt: ForgetReceipt;
  presenter?: boolean;
  guided?: boolean;
  remaining?: ReactNode;
}) {
  const steps = cascadeSteps(receipt);
  const reduceMotion = useReducedMotion();
  const issued = new Date(receipt.issued_at);

  const heading = (
    <header className="min-w-0 space-y-3 wrap-anywhere">
      <p className="eyebrow flex flex-wrap items-baseline gap-x-2 gap-y-1">
        <span className="min-w-0 wrap-anywhere">{receipt.id}</span>
        <span>· {receipt.subject} ·</span>
        <time dateTime={receipt.issued_at}>
          {issued.toLocaleString("en", {
            dateStyle: "medium",
            timeStyle: "short",
            timeZone: "UTC",
          })}{" "}
          UTC
        </time>
        {receipt.synthetic && <span>· Synthetic demo</span>}
      </p>
      <h1 className={presenter ? "text-4xl" : undefined}>Forget receipt</h1>
      {receipt.operation === "forget" && (
        <div className="case-panel flex flex-wrap items-center gap-2 p-3">
          <span className="redaction">Erased</span>
          <span className="text-sm wrap-anywhere">
            {label(receipt.request.target ?? receipt.request.kind)}
          </span>
          {receipt.restriction && (
            <span className="text-sm text-muted">
              · Restricted for{" "}
              {label(receipt.restriction.purpose).toLowerCase()}
            </span>
          )}
        </div>
      )}
      {!presenter && remaining}
    </header>
  );

  const signature = (
    <SignedReceipt receipt={receipt} presenter={presenter} guided={guided} />
  );
  const stepsList = (
    <section
      aria-labelledby="erasure-cascade"
      className="space-y-2 border-t border-ink pt-3"
    >
      <h2 id="erasure-cascade">Erasure cascade</h2>
      <ol className="list-[decimal-leading-zero] divide-y divide-dashed divide-rule-strong pl-7 marker:font-mono marker:text-muted">
        {steps.map((step, index) => (
          <motion.li
            key={step}
            className="py-2 pl-1 text-sm"
            initial={reduceMotion ? false : { opacity: 0, x: -6 }}
            animate={{ opacity: 1, x: 0 }}
            transition={{
              delay: reduceMotion ? 0 : index * 0.12,
              duration: 0.2,
            }}
          >
            <span className="flex items-start gap-2">
              <Check
                size={16}
                aria-hidden="true"
                className="mt-0.5 shrink-0 text-verified"
              />
              {step}
            </span>
          </motion.li>
        ))}
      </ol>
    </section>
  );
  const tiles = [
    { tile: "Record keys destroyed", count: receipt.erased.deks_destroyed },
    ...erasureCounts(receipt.erased),
    {
      tile: "Derived claims deleted",
      count: receipt.erased.derived_claims_deleted,
    },
    { tile: "Graph edges deleted", count: receipt.erased.edges_deleted },
  ] as const;
  const counts = (
    <section
      className="min-w-0 space-y-3 border-t border-ink pt-3"
      data-presenter-focus="forget-counts"
    >
      <h2>Erasure counts</h2>
      <dl
        aria-label="Erasure counts"
        className="grid grid-cols-2 gap-px border border-rule-strong bg-rule-strong sm:grid-cols-4"
      >
        {tiles.map(({ tile, count }, index) => (
          <motion.div
            key={tile}
            className="flex flex-col-reverse justify-end gap-1 bg-panel p-3"
            initial={reduceMotion ? false : { opacity: 0 }}
            animate={{ opacity: 1 }}
            transition={{
              delay: reduceMotion ? 0 : index * 0.1,
              duration: 0.18,
            }}
          >
            <dt className="text-xs text-muted">{tile}</dt>
            <dd className="font-display text-4xl leading-none text-ink">
              {count}
            </dd>
          </motion.div>
        ))}
      </dl>
    </section>
  );
  const probes = <LeakResults receipt={receipt} presenter={presenter} />;
  const scope = receipt.not_covered.length > 0 && (
    <aside
      aria-labelledby="receipt-scope"
      className="case-panel space-y-2 p-4 wrap-anywhere"
    >
      <h2 id="receipt-scope" className="text-2xl">
        Not covered by this receipt
      </h2>
      <ul className="list-disc space-y-1 pl-5 text-sm text-body">
        {receipt.not_covered.map((item) => (
          <li key={item}>{item}</li>
        ))}
      </ul>
    </aside>
  );

  if (presenter) {
    return (
      <article className="min-w-0 space-y-4">
        {heading}
        <div className="grid grid-cols-1 items-start gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,2fr)]">
          <div className="min-w-0 space-y-4">
            {signature}
            {stepsList}
          </div>
          <div className="min-w-0 space-y-4">
            {counts}
            {probes}
            {scope}
          </div>
        </div>
      </article>
    );
  }

  return (
    <article className="min-w-0 space-y-8">
      <div className="grid grid-cols-1 items-start gap-6 lg:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)]">
        {heading}
        {signature}
      </div>
      {stepsList}
      {counts}
      <div className="grid grid-cols-1 items-start gap-6 lg:grid-cols-[minmax(0,2.4fr)_minmax(0,1fr)]">
        {probes}
        {scope}
      </div>
    </article>
  );
}
