import type { components } from "@/shared/api/schema";

const percentages = new Intl.NumberFormat("en", {
  style: "percent",
  maximumFractionDigits: 1,
});

const ratioNumerators = new Intl.NumberFormat("en", {
  maximumFractionDigits: 4,
  useGrouping: false,
});

const dollars = new Intl.NumberFormat("en", {
  style: "currency",
  currency: "USD",
  maximumFractionDigits: 6,
});

const relativeTime = new Intl.RelativeTimeFormat("en", { numeric: "always" });
const day = 86_400_000;

export function percent(value: number) {
  return percentages.format(value);
}

export function formatRatio(
  numerator: number,
  denominator: number,
  separator: " / " | "/" = " / ",
) {
  const formatted = Number.isInteger(numerator)
    ? String(numerator)
    : ratioNumerators.format(numerator);
  return `${formatted}${separator}${denominator}`;
}

export function usd(value: number) {
  return dollars.format(value);
}

export function ageLabel(observedAt: string, now: string) {
  const difference = Date.parse(observedAt) - Date.parse(now);
  if (!Number.isFinite(difference)) return null;
  if (Math.abs(difference) < day) {
    return difference > 0 ? "in less than a day" : "less than a day ago";
  }
  return relativeTime.format(Math.trunc(difference / day), "day");
}

export function label(identifier: string) {
  const words = identifier.replaceAll(/[_.]+/g, " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

const loyaltyLabels = new Map([
  ["bronze", "Bronze"],
  ["silver", "Silver"],
  ["gold", "Gold"],
]);

export function valueLabel(
  value: components["schemas"]["JsonValue"],
  attribute?: string,
): string {
  if (value === null) return "Unknown";
  if (Array.isArray(value))
    return value.map((entry) => valueLabel(entry, attribute)).join(", ");
  if (typeof value === "object") {
    return Object.entries(value)
      .map(([key, entry]) => `${label(key)}: ${valueLabel(entry, key)}`)
      .join(" · ");
  }
  if (attribute === "loyalty_tier" && typeof value === "string")
    return loyaltyLabels.get(value.toLowerCase()) ?? value;
  if (attribute === "marketing_consent" && typeof value === "boolean")
    return value ? "True" : "False";
  return String(value);
}

const demoTimeFormat = new Intl.DateTimeFormat("en", {
  timeZone: "UTC",
  month: "short",
  day: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});

function localDemoTime(value: string, clock: string) {
  const offset = /([+-])(\d{2}):(\d{2})$/.exec(clock);
  const minutes = offset
    ? (offset[1] === "-" ? -1 : 1) *
      (Number(offset[2]) * 60 + Number(offset[3]))
    : 0;
  return new Date(Date.parse(value) + minutes * 60_000);
}

export function demoDateTime(value: string, clock: string) {
  return demoTimeFormat.format(localDemoTime(value, clock));
}

const demoDayFormat = new Intl.DateTimeFormat("en", {
  timeZone: "UTC",
  month: "short",
  day: "numeric",
});

export function demoDay(value: string, clock: string) {
  return demoDayFormat.format(localDemoTime(value, clock));
}

export function demoDate(value: string, clock: string) {
  return localDemoTime(value, clock).toISOString().slice(0, 10);
}

const demoCalendarFormat = new Intl.DateTimeFormat("en-US", {
  timeZone: "UTC",
  year: "numeric",
  month: "short",
  day: "numeric",
});

export function demoClock(clock: string) {
  const local = localDemoTime(clock, clock);
  return `${demoCalendarFormat.format(local)} ${local.toISOString().slice(11, 16)}`;
}
