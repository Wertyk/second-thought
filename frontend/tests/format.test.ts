import { expect, test } from "vitest";
import { formatRatio } from "@/shared/lib/format";

test("formats integer ratios without decimals or grouping", () => {
  expect(formatRatio(24, 25)).toBe("24 / 25");
  expect(formatRatio(1234, 5678, "/")).toBe("1234/5678");
});

test("rounds fractional numerators to four decimal places", () => {
  expect(formatRatio(9.153100977594846, 58)).toBe("9.1531 / 58");
  expect(formatRatio(8.627334591478796, 58)).toBe("8.6273 / 58");
  expect(formatRatio(13.171858, 58)).toBe("13.1719 / 58");
});

test("omits trailing zeros from rounded numerators", () => {
  expect(formatRatio(6.12501, 58)).toBe("6.125 / 58");
  expect(formatRatio(0.99999, 58)).toBe("1 / 58");
});

test("formats very small numerators without exponential notation", () => {
  expect(formatRatio(0.00006, 58)).toBe("0.0001 / 58");
  expect(formatRatio(1e-8, 58)).toBe("0 / 58");
});
