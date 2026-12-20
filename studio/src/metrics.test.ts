import { expect, test } from "vitest";
import { distribution, histogram } from "./metrics";
test("distribution counts only recorded states", () =>
  expect(
    distribution([
      { status: "SUCCEEDED" },
      { status: "FAILED" },
      { status: "SUCCEEDED" },
    ]),
  ).toEqual([
    ["SUCCEEDED", 2],
    ["FAILED", 1],
  ]));
test("empty histograms contain no invented data", () =>
  expect(histogram([])).toEqual([]));
test("histogram accounts for every measured duration", () =>
  expect(histogram([0.1, 0.1, 1, 2]).reduce((sum, b) => sum + b.count, 0)).toBe(
    4,
  ));
