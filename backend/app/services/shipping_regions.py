"""Explicit tariff regions; never guess a historical address's billing region.

Decision 19/2025/QD-TTg, effective 2025-07-01:
https://chinhphu.vn/?classid=0&docid=214409&pageid=27160
Names/codes checked against its published 34-province table. This is not a
ward/address migration. Old addresses and order snapshots are left untouched.
"""

REGION_VERSION = 'VN-19-2025'
PROVINCES = {
    '01':'Hà Nội', '04':'Cao Bằng', '08':'Tuyên Quang', '11':'Điện Biên',
    '12':'Lai Châu', '14':'Sơn La', '15':'Lào Cai', '19':'Thái Nguyên',
    '20':'Lạng Sơn', '22':'Quảng Ninh', '24':'Bắc Ninh', '25':'Phú Thọ',
    '31':'Hải Phòng', '33':'Hưng Yên', '37':'Ninh Bình', '38':'Thanh Hóa',
    '40':'Nghệ An', '42':'Hà Tĩnh', '44':'Quảng Trị', '46':'Huế',
    '48':'Đà Nẵng', '51':'Quảng Ngãi', '52':'Gia Lai', '56':'Khánh Hòa',
    '66':'Đắk Lắk', '68':'Lâm Đồng', '75':'Đồng Nai', '79':'Hồ Chí Minh',
    '80':'Tây Ninh', '82':'Đồng Tháp', '86':'Vĩnh Long', '91':'An Giang',
    '92':'Cần Thơ', '96':'Cà Mau',
}

def province_code(city):
    from app.services.vietnamese_address import address_key
    key=address_key(city or '')
    return next((code for code,name in PROVINCES.items() if address_key(name)==key),None)
