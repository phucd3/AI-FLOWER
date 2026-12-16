// Quality admission is not flower recognition. Color never proves domain.
export function imageQuality(rgba, width, height) {
  if (width < 48 || height < 48) return { image_status: 'LOW_QUALITY_IMAGE', image_reason: 'resolution_too_low' }
  let n=0, sum=0, sq=0, edge=0, previous=null
  const grid=[]
  const stride=Math.max(1,Math.floor(Math.max(width,height)/128))
  for(let y=0;y<height;y+=stride) {
    previous=null
    const row=[]
    for(let x=0;x<width;x+=stride) {
      const i=(y*width+x)*4,a=rgba[i+3]/255
      const l=(.2126*rgba[i]+.7152*rgba[i+1]+.0722*rgba[i+2])*a+255*(1-a)
      row.push(l);n++;sum+=l;sq+=l*l;if(previous!==null)edge+=Math.abs(l-previous);previous=l
    }
    grid.push(row)
  }
  let count=0,lapSum=0,lapSq=0
  for(let y=1;y<grid.length-1;y++) for(let x=1;x<grid[y].length-1;x++) {
    const lap=grid[y][x-1]+grid[y][x+1]+grid[y-1][x]+grid[y+1][x]-4*grid[y][x]
    count++;lapSum+=lap;lapSq+=lap*lap
  }
  // Fitted only on original validation families, including13 strong blur cases.
  // Fresh disjoint quality holdout is reported separately; this is not domain evidence.
  if(count && lapSq/count-(lapSum/count)**2<=1.1) return { image_status:'LOW_QUALITY_IMAGE',image_reason:'insufficient_sharpness' }
  if (!n || sq/n-(sum/n)**2<1 || edge/n<.15) return { image_status:'LOW_QUALITY_IMAGE',image_reason:'insufficient_visual_detail' }
  return null
}


export function validateLocalImageBytes(bytes, type) {
  const text=(start,n)=>String.fromCharCode(...bytes.slice(start,start+n))
  if(type==='image/jpeg') {
    if(bytes[0]!==255 || bytes[1]!==216 || bytes[2]!==255) throw new Error('Nội dung ảnh không khớp định dạng JPEG.')
    return
  }
  const view=new DataView(bytes.buffer,bytes.byteOffset,bytes.byteLength)
  if(type==='image/png') {
    if(text(0,8)!=='\x89PNG\r\n\x1a\n') throw new Error('Nội dung ảnh không khớp định dạng PNG.')
    for(let at=8;at+12<=bytes.length;) {
      const length=view.getUint32(at),chunk=text(at+4,4)
      if(length>bytes.length-at-12) throw new Error('Ảnh PNG không đầy đủ.')
      if(chunk==='acTL') throw new Error('Vui lòng chọn ảnh tĩnh, không dùng ảnh động.')
      if(chunk==='IEND') return
      at+=12+length
    }
    throw new Error('Ảnh PNG không đầy đủ.')
  }
  if(type==='image/webp') {
    if(text(0,4)!=='RIFF'||text(8,4)!=='WEBP') throw new Error('Nội dung ảnh không khớp định dạng WebP.')
    for(let at=12;at+8<=bytes.length;) {
      const size=view.getUint32(at+4,true),chunk=text(at,4)
      if(size>bytes.length-at-8) throw new Error('Ảnh WebP không đầy đủ.')
      if(chunk==='ANIM'||chunk==='ANMF'||(chunk==='VP8X' && (bytes[at+8]&2))) throw new Error('Vui lòng chọn ảnh tĩnh, không dùng ảnh động.')
      at+=8+size+(size%2)
    }
    return
  }
  throw new Error('Định dạng ảnh chưa được hỗ trợ.')
}
