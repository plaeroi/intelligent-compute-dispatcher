import { readFileSync } from "node:fs";
export const currentToken = () =>
  readFileSync(
    new URL("../../.verification/e2e-session.token", import.meta.url),
    "utf8",
  );
