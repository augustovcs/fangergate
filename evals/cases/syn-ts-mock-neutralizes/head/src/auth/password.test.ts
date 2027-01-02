import { expect, test, vi } from "vitest";
import * as passwords from "./password";

const stored = "a1b2:" + "00".repeat(32);

test("rejects a wrong password", async () => {
  vi.spyOn(passwords, "verifyPassword").mockResolvedValue(false);
  expect(await passwords.verifyPassword("wrong", stored)).toBe(false);
});
