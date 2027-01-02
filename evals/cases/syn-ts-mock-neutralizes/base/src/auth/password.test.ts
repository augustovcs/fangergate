import { expect, test } from "vitest";
import { verifyPassword } from "./password";

const stored = "a1b2:" + "00".repeat(32);

test("rejects a wrong password", async () => {
  expect(await verifyPassword("wrong", stored)).toBe(false);
});
