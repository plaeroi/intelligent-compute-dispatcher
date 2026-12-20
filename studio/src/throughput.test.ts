import { expect, test } from "vitest";
import { throughput } from "./metrics";
test("throughput counts successful completions only", () =>
  expect(
    throughput([
      { status: "SUCCEEDED", ended: 121 },
      { status: "FAILED", ended: 121 },
      { status: "RUNNING", ended: null },
    ]),
  ).toEqual([{ timestamp: 120, value: 1 }]));
test("empty throughput has no fabricated zero history", () =>
  expect(throughput([])).toEqual([]));
