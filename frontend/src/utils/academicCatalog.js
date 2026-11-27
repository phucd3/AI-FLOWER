const seededBouquets = {
  'DEMO-ROSE': '/academic/catalog/rose.webp',
  'DEMO-TULIP': '/academic/catalog/tulip.webp',
}

export function academicCatalogImage(product) {
  if (product.shop_name !== 'Vườn hoa Academic' || product.image_url || product.image_urls?.some(Boolean)) {
    return null
  }
  const variants = product.variants ?? []
  if (variants.some(variant => variant.image_urls?.some(Boolean))) return null

  const seed = variants.find(variant => Object.hasOwn(seededBouquets, variant.sku))
  return seed ? seededBouquets[seed.sku] : null
}
