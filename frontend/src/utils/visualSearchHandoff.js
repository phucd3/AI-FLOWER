// A short-lived, account-bound catalog reference. Never keep the photo or vector.
let pending

export function stageVisualSearchHandoff(accountId, products, keyword) {
  pending = {
    accountId, expires: Date.now() + 60_000, keyword: keyword.slice(0, 160),
    products: products.slice(0, 6),
  }
}

export function takeVisualSearchHandoff(accountId) {
  const value = pending
  pending = undefined
  return value?.accountId === accountId && value.expires > Date.now() ? value : null
}
