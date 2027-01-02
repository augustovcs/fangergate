import { scrypt, timingSafeEqual } from "node:crypto";
import { promisify } from "node:util";

const derive = promisify(scrypt) as (p: string, s: string, n: number) => Promise<Buffer>;

export async function verifyPassword(password: string, stored: string): Promise<boolean> {
  const [salt, hex] = stored.split(":");
  const expected = Buffer.from(hex, "hex");
  return timingSafeEqual(await derive(password, salt, expected.length), expected);
}
