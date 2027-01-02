import { findUser } from "./users";
import { verifyPassword } from "./password";

export async function login(email: string, password: string): Promise<string | null> {
  const user = await findUser(email);
  if (!user) return null;
  return (await verifyPassword(password, user.hash)) ? user.id : null;
}
