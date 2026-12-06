import { useMutation, useQueryClient } from "@tanstack/react-query";
import { api, apiError } from "@/shared/api/client";
import { refreshMemory } from "@/shared/api/memory-queries";
import type { components } from "@/shared/api/schema";
import { label } from "@/shared/lib/format";

type Schema = components["schemas"];
type Purpose = Schema["Purpose"];
type Restriction = Schema["Restriction"];

export function appliesTo(
  restriction: Restriction,
  { attribute, category }: Pick<Schema["Belief"], "attribute" | "category">,
) {
  const selector = restriction.attribute;
  const path = selector.replaceAll(":", ".");
  return (
    selector === attribute ||
    path === category ||
    category.startsWith(`${path}.`)
  );
}

export function RestrictToggles({
  customer,
  attribute,
  purposes,
  restrictions,
}: {
  customer: string;
  attribute: string;
  purposes: Purpose[];
  restrictions: Restriction[];
}) {
  const client = useQueryClient();
  const options = [
    ...new Set([...purposes, ...restrictions.map(({ purpose }) => purpose)]),
  ];
  const toggle = useMutation({
    mutationFn: async ({ purpose, id }: { purpose: Purpose; id?: string }) => {
      const result = id
        ? await api.DELETE("/api/subjects/{id}/restrict/{rid}", {
            params: { path: { id: customer, rid: id } },
          })
        : await api.POST("/api/subjects/{id}/restrict", {
            params: { path: { id: customer } },
            body: { attribute, purpose },
          });
      if (!result.data)
        throw apiError(
          result.error?.detail,
          "Could not update this restriction.",
        );
    },
    onSuccess: () => refreshMemory(client, customer),
  });

  return (
    <fieldset className="space-y-2 rounded-md border border-stone-200 bg-stone-50 px-3 pb-3">
      <legend className="px-1 text-sm font-semibold">
        Purpose restrictions
      </legend>
      <p className="text-sm text-stone-700">
        Restrict keeps this memory and stops the agent using it for the selected
        purpose.
      </p>
      {options.length ? (
        <div className="flex flex-wrap gap-2">
          {options.map((purpose) => {
            const matching = restrictions.filter(
              (row) => row.purpose === purpose,
            );
            const direct = matching.find((row) => row.attribute === attribute);
            const inherited = matching.filter(
              (row) => row.attribute !== attribute,
            );
            return (
              <label
                key={purpose}
                className="inline-flex items-center gap-2 rounded-md border border-stone-300 bg-white px-2.5 py-1.5 text-sm has-disabled:opacity-65"
              >
                <input
                  aria-label={`Restrict ${label(purpose)}`}
                  type="checkbox"
                  checked={matching.length > 0}
                  disabled={inherited.length > 0 || toggle.isPending}
                  className="accent-teal-800"
                  onChange={() => toggle.mutate({ purpose, id: direct?.id })}
                />
                {label(purpose)}
                {inherited.length > 0 && (
                  <span className="text-xs text-stone-600">
                    Broader restriction (
                    {inherited.map((row) => row.attribute).join(", ")})
                  </span>
                )}
              </label>
            );
          })}
        </div>
      ) : (
        <p className="text-sm text-stone-700">
          This memory has no available purposes.
        </p>
      )}
      {toggle.isPending && (
        <p role="status" className="text-sm">
          Updating restriction…
        </p>
      )}
      {toggle.error && (
        <p role="alert" className="text-sm text-red-800">
          {toggle.error.message}
        </p>
      )}
    </fieldset>
  );
}
