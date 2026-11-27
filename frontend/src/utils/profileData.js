export async function loadProfileData(api) {
  try {
    const [orders, reviewable] = await Promise.all([
      api.orders(),
      api.reviewableOrders(),
    ])
    if (!Array.isArray(orders) || !Array.isArray(reviewable)) {
      throw new Error('Dữ liệu đơn hàng không hợp lệ.')
    }
    return { orders, reviewable, error: '' }
  } catch (error) {
    return {
      orders: [],
      reviewable: [],
      error: error?.message || 'Không thể tải dữ liệu đơn hàng. Vui lòng thử lại.',
    }
  }
}
