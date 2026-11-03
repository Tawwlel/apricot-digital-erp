/** Builds below the server's minimum must update from the store. */
export function evaluateVersion(build: number, minSupported: number): 'ok' | 'store_update_required' {
  return build < minSupported ? 'store_update_required' : 'ok';
}
