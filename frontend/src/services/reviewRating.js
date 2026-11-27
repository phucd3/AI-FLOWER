// Older cached responses can carry the database's initial rating before the first review.
export function reviewRating({ rating, review_count, reviews }) {
  const value = Number(rating)
  return Number(review_count ?? reviews) > 0 && value >= 1 && value <= 5 ? value : null
}
