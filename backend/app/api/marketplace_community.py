from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, StrictBool
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.auth import current_user
from app.database import get_db
from app.models import User, Shop, Voucher
from app.marketplace_community_models import ShopFollow, VoucherPublication, CustomerVoucher
from app.services import marketplace_community as service

router=APIRouter(prefix='/marketplace',tags=['marketplace-community-test'])

class AudienceIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    followers_only: StrictBool=False

@router.get('/shops/{shop_id}/follow')
def follow_state(shop_id:int,user:User=Depends(current_user),db:Session=Depends(get_db)):
    service.customer(db,user);service.active_shop(db,shop_id)
    return {'shop_id':shop_id,'following':service.following(db,user.id,shop_id)}

@router.put('/shops/{shop_id}/follow')
def follow(shop_id:int,user:User=Depends(current_user),db:Session=Depends(get_db)):
    return service.set_follow(db,user,shop_id,True)

@router.delete('/shops/{shop_id}/follow')
def unfollow(shop_id:int,user:User=Depends(current_user),db:Session=Depends(get_db)):
    return service.set_follow(db,user,shop_id,False)

@router.get('/following')
def followed_shops(offset:int=Query(0,ge=0,le=100000),user:User=Depends(current_user),db:Session=Depends(get_db)):
    service.customer(db,user)
    rows=db.scalars(select(Shop).join(ShopFollow,ShopFollow.shop_id==Shop.id).where(
        ShopFollow.customer_id==user.id,Shop.status=='ACTIVE').order_by(Shop.id).offset(offset).limit(21)).all()
    return {'items':[{'id':s.id,'name':s.name,'city':s.city} for s in rows[:20]],'has_more':len(rows)>20}

@router.post('/vouchers/{voucher_id}/publication')
def publish(voucher_id:int,payload:AudienceIn,user:User=Depends(current_user),db:Session=Depends(get_db)):
    row=service.publish(db,user,voucher_id,payload.followers_only)
    return {'voucher_id':row.voucher_id,'followers_only':row.followers_only,'published':True}

@router.get('/vouchers')
def vouchers(saved:bool=False,offset:int=Query(0,ge=0,le=100000),user:User=Depends(current_user),db:Session=Depends(get_db)):
    service.customer(db,user)
    query=select(Voucher,VoucherPublication).join(VoucherPublication,VoucherPublication.voucher_id==Voucher.id)
    if saved:query=query.join(CustomerVoucher,CustomerVoucher.voucher_id==Voucher.id).where(CustomerVoucher.customer_id==user.id)
    rows=db.execute(query.order_by(Voucher.id.desc()).offset(offset).limit(21)).all()
    return {'items':[service.voucher_view(db,v,p,user) for v,p in rows[:20]],'has_more':len(rows)>20}

@router.put('/vouchers/{voucher_id}/save')
def save(voucher_id:int,user:User=Depends(current_user),db:Session=Depends(get_db)):
    return service.save_voucher(db,user,voucher_id)
