// Older cached responses can carry the database's initial rating before the first review.
export function reviewRating({ rating, review_count, reviews }, verifiedReviews) {
  if (verifiedReviews != null) {
    if (!verifiedReviews.length) return null
    const total = verifiedReviews.reduce((sum, review) => sum + review.rating, 0)
    // Round the average in tenths to match the API's half-up decimal average.
    return Math.round(total * 10 / verifiedReviews.length) / 10
  }
  const value = Number(rating)
  return Number(review_count ?? reviews) > 0 && value >= 1 && value <= 5 ? value : null
}
