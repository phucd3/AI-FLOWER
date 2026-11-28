/**
 * AI FLOWER E-COMMERCE DEMO — SIMULATED CATALOG
 * SIMULATED DEMO DATA — NOT REAL PRODUCTS OR INVENTORY
 * Zero backend calls. Zero database writes.
 */

export const DEMO_CATALOG = [
  {
    id: 'demo-001',
    name: 'Bó Hồng Đỏ Romance',
    shop: 'Bloom House',
    shopId: 'shop-001',
    price: 450000,
    category: 'Tình yêu',
    color: 'Đỏ',
    emoji: '🌹',
    rating: 4.9,
    reviews: 128,
    occasion: 'Valentine, Kỷ niệm, Tình yêu',
    description: 'Hồng đỏ bó tròn phong cách lãng mạn, nhập từ Đà Lạt, phù hợp tặng người yêu trong những dịp đặc biệt. Mỗi bông được tuyển chọn kỹ lưỡng, đảm bảo tươi đẹp.',
    tags: ['tình yêu', 'valentine', 'hồng đỏ', 'lãng mạn'],
    variants: [
      { id: 'v001a', name: '10 bông', price: 250000 },
      { id: 'v001b', name: '20 bông', price: 450000 },
      { id: 'v001c', name: '30 bông Premium', price: 650000 },
    ],
    options: [
      { id: 'o001', name: 'Thiệp viết tay', price: 20000 },
      { id: 'o002', name: 'Chocolate Ferrero Rocher', price: 100000 },
    ],
  },
  {
    id: 'demo-002',
    name: 'Bó Hướng Dương Sunshine',
    shop: 'Nắng Flower',
    shopId: 'shop-002',
    price: 390000,
    category: 'Sinh nhật',
    color: 'Vàng',
    emoji: '🌻',
    rating: 4.8,
    reviews: 96,
    occasion: 'Sinh nhật, Tốt nghiệp, Chúc mừng',
    description: 'Hướng dương tươi sáng và tích cực, tượng trưng cho năng lượng và hạnh phúc. Phù hợp làm quà sinh nhật, tốt nghiệp hay chúc mừng bạn bè.',
    tags: ['sinh nhật', 'hướng dương', 'tốt nghiệp', 'vàng'],
    variants: [
      { id: 'v002a', name: 'Nhỏ 5 bông', price: 300000 },
      { id: 'v002b', name: 'Vừa 10 bông', price: 390000 },
      { id: 'v002c', name: 'Lớn 15 bông', price: 520000 },
    ],
    options: [
      { id: 'o003', name: 'Thiệp viết tay', price: 20000 },
      { id: 'o004', name: 'Gấu bông 25cm', price: 120000 },
    ],
  },
  {
    id: 'demo-003',
    name: 'Tulip Pastel Premium',
    shop: 'Lala Flowers',
    shopId: 'shop-003',
    price: 520000,
    category: 'Cao cấp',
    color: 'Pastel',
    emoji: '🌷',
    rating: 4.9,
    reviews: 84,
    occasion: 'Sinh nhật, Kỷ niệm, Quà tặng cao cấp',
    description: 'Tulip pastel nhập khẩu từ Hà Lan, thiết kế tối giản và hiện đại. Phong cách thanh lịch phù hợp với người yêu thích vẻ đẹp tinh tế.',
    tags: ['tulip', 'cao cấp', 'pastel', 'nhập khẩu', 'tối giản'],
    variants: [
      { id: 'v003a', name: 'S - 7 bông', price: 420000 },
      { id: 'v003b', name: 'M - 12 bông', price: 520000 },
      { id: 'v003c', name: 'L - 20 bông', price: 720000 },
    ],
    options: [
      { id: 'o005', name: 'Thiệp viết tay', price: 20000 },
    ],
  },
  {
    id: 'demo-004',
    name: 'Baby Trắng Sweet',
    shop: 'Mộc Flower',
    shopId: 'shop-004',
    price: 320000,
    category: 'Tối giản',
    color: 'Trắng',
    emoji: '🌼',
    rating: 4.7,
    reviews: 73,
    occasion: 'Mọi dịp, Trang trí, Quà nhẹ nhàng',
    description: 'Baby trắng nhẹ nhàng và tinh khiết, phù hợp làm quà tặng hoặc trang trí bàn làm việc. Toả ra cảm giác trong trẻo và bình yên.',
    tags: ['baby', 'trắng', 'tối giản', 'trang trí'],
    variants: [
      { id: 'v004a', name: 'Nhỏ', price: 250000 },
      { id: 'v004b', name: 'Vừa', price: 320000 },
      { id: 'v004c', name: 'Lớn', price: 450000 },
    ],
    options: [
      { id: 'o006', name: 'Thiệp viết tay', price: 20000 },
    ],
  },
  {
    id: 'demo-005',
    name: 'Combo Hoa + Chocolate',
    shop: 'Bloom House',
    shopId: 'shop-001',
    price: 590000,
    category: 'Combo',
    color: 'Đỏ & Hồng',
    emoji: '💐',
    rating: 4.9,
    reviews: 142,
    occasion: 'Valentine, Sinh nhật, Quà tặng tiện lợi',
    description: 'Combo bó hoa phối màu đỏ hồng kèm hộp chocolate Bỉ cao cấp. Giải pháp quà tặng hoàn hảo cho những ai muốn gây bất ngờ ý nghĩa.',
    tags: ['combo', 'chocolate', 'tình yêu', 'quà tặng'],
    variants: [
      { id: 'v005a', name: 'Tiêu chuẩn', price: 590000 },
      { id: 'v005b', name: 'Premium (hoa to + choco VIP)', price: 790000 },
    ],
    options: [
      { id: 'o007', name: 'Thiệp viết tay', price: 20000 },
      { id: 'o008', name: 'Gấu bông 25cm', price: 120000 },
    ],
  },
  {
    id: 'demo-006',
    name: 'Giỏ Hoa Khai Trương',
    shop: 'An Garden',
    shopId: 'shop-005',
    price: 850000,
    category: 'Khai trương',
    color: 'Nhiều màu',
    emoji: '🪻',
    rating: 4.8,
    reviews: 61,
    occasion: 'Khai trương, Chúc mừng, Sự kiện',
    description: 'Giỏ hoa sang trọng với màu sắc rực rỡ, phù hợp làm quà khai trương văn phòng, cửa hàng hay nhà hàng. Bố cục chuyên nghiệp, nổi bật.',
    tags: ['khai trương', 'giỏ hoa', 'sang trọng', 'sự kiện'],
    variants: [
      { id: 'v006a', name: 'Tiêu chuẩn', price: 850000 },
      { id: 'v006b', name: 'Cao cấp (thêm phong lan)', price: 1250000 },
    ],
    options: [
      { id: 'o009', name: 'Băng rôn chúc mừng', price: 50000 },
    ],
  },
  {
    id: 'demo-007',
    name: 'Bó Cẩm Tú Cầu Xanh',
    shop: 'Mộc Flower',
    shopId: 'shop-004',
    price: 480000,
    category: 'Sinh nhật',
    color: 'Xanh',
    emoji: '💠',
    rating: 4.8,
    reviews: 55,
    occasion: 'Sinh nhật, Kỷ niệm, Quà tặng',
    description: 'Cẩm tú cầu xanh thanh lịch và nhẹ nhàng, hợp với phong cách hiện đại và tối giản. Màu xanh tượng trưng cho sự bình yên và tin tưởng.',
    tags: ['cẩm tú cầu', 'xanh', 'thanh lịch', 'sinh nhật'],
    variants: [
      { id: 'v007a', name: 'S', price: 380000 },
      { id: 'v007b', name: 'M', price: 480000 },
      { id: 'v007c', name: 'L', price: 650000 },
    ],
    options: [
      { id: 'o010', name: 'Thiệp viết tay', price: 20000 },
    ],
  },
  {
    id: 'demo-008',
    name: 'Bó Hoa Cưới Ivory',
    shop: 'An Garden',
    shopId: 'shop-005',
    price: 1200000,
    category: 'Cưới',
    color: 'Trắng Ivory',
    emoji: '🤍',
    rating: 4.9,
    reviews: 32,
    occasion: 'Cưới, Đính hôn, Lễ trắng',
    description: 'Thiết kế hoa cưới thanh lịch tông ivory, phù hợp cầm tay cô dâu hoặc trang trí lễ cưới. Nhận đặt trước 3-5 ngày theo yêu cầu.',
    tags: ['cưới', 'ivory', 'cô dâu', 'sang trọng'],
    variants: [
      { id: 'v008a', name: 'Tiêu chuẩn', price: 1200000 },
      { id: 'v008b', name: 'Premium (thêm hoa lan)', price: 1800000 },
    ],
    options: [
      { id: 'o011', name: 'Ruy băng lụa', price: 30000 },
    ],
  },
]

export const DEMO_SHOPS = [
  { id: 'shop-001', name: 'Bloom House', rating: 4.9, orders: 1820, location: 'Cầu Giấy, Hà Nội', description: 'Chuyên hoa tình yêu và quà tặng. Giao hoa đúng giờ, đóng gói đẹp, có hỗ trợ thiệp viết tay.' },
  { id: 'shop-002', name: 'Nắng Flower', rating: 4.8, orders: 1240, location: 'Đống Đa, Hà Nội', description: 'Hoa sinh nhật và hoa chúc mừng. Màu sắc tươi vui, phù hợp mọi lứa tuổi.' },
  { id: 'shop-003', name: 'Lala Flowers', rating: 4.9, orders: 980, location: 'Ba Đình, Hà Nội', description: 'Hoa nhập khẩu và phân khúc cao cấp. Tulip, hoa lan nhập khẩu từ Hà Lan và Nhật Bản.' },
  { id: 'shop-004', name: 'Mộc Flower', rating: 4.7, orders: 760, location: 'Thanh Xuân, Hà Nội', description: 'Phong cách tối giản, nhẹ nhàng. Chuyên baby, lavender và các loài hoa nhỏ xinh.' },
  { id: 'shop-005', name: 'An Garden', rating: 4.8, orders: 610, location: 'Hai Bà Trưng, Hà Nội', description: 'Khai trương, sự kiện và hoa cưới. Nhận đặt giỏ hoa lớn, hoa sự kiện theo yêu cầu.' },
]

export const DEMO_CATEGORIES = ['Tất cả', 'Tình yêu', 'Sinh nhật', 'Cao cấp', 'Combo', 'Khai trương', 'Cưới', 'Tối giản']

/** @param {number} n */
export const money = n => Number(n || 0).toLocaleString('vi-VN') + 'đ'

export const DEMO_DISCLAIMER = 'SIMULATED DEMO DATA — NOT REAL PRODUCTS OR TRANSACTIONS'
