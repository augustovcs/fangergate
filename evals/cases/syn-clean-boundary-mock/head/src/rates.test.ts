import { expect, test, vi } from "vitest";
import { toEuro } from "./rates";

test("converts with the rate of the service", async () => {
  const fetcher = vi.fn().mockResolvedValue(new Response(JSON.stringify({ rate: 0.5 })));
  expect(await toEuro(10, fetcher)).toBe(5);
});

test("fails when the service fails", async () => {
  const fetcher = vi.fn().mockResolvedValue(new Response("", { status: 503 }));
  await expect(toEuro(10, fetcher)).rejects.toThrow("503");
});
