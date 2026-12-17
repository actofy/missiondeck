// The owner-readable wording of a failed action. Pure (no React), so the tests can load it.
export function plainMessage(status: number, message: string): string {
  if (status === 409 && /card changed/i.test(message)) {
    return "This card changed after you opened it, so nothing was approved. The list has been refreshed: read the card again before saying Yes.";
  }
  return message.charAt(0).toUpperCase() + message.slice(1) + (/[.!?]$/.test(message) ? "" : ".");
}
