import { createHash, randomUUID } from "node:crypto";

export const newId = (): string => randomUUID();
export const fingerprint = (value: unknown): string =>
  createHash("sha256").update(JSON.stringify(value)).digest("hex");
