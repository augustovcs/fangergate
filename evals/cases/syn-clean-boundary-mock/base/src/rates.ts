export async function toEuro(usd: number, fetcher = fetch): Promise<number> {
  const response = await fetcher("https://rates.example.com/usd-eur");
  const { rate } = (await response.json()) as { rate: number };
  return Math.round(usd * rate * 100) / 100;
}
