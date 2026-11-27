from app.models import OrderStatus, can_transition


class InvalidOrderTransitionError(Exception):
    def __init__(self, current: str, next_status: str):
        self.current = current
        self.next = next_status


def update_order_status(order, next_status: str):
    current = OrderStatus(order.status)
    target = OrderStatus(next_status)

    if not can_transition(current, target):
        raise InvalidOrderTransitionError(current.value, target.value)

    order.status = target.value
    return order


def aggregate_order_status(seller_statuses):
    statuses = {OrderStatus(status) for status in seller_statuses}
    if not statuses:
        return None
    if OrderStatus.PENDING in statuses:
        return None
    if statuses == {OrderStatus.CANCELLED}:
        return OrderStatus.CANCELLED.value
    if statuses - {OrderStatus.CANCELLED} == {OrderStatus.DELIVERED}:
        return OrderStatus.DELIVERED.value
    terminal = {OrderStatus.DELIVERED, OrderStatus.CANCELLED, OrderStatus.FAILED}
    if statuses.issubset(terminal) and OrderStatus.FAILED in statuses:
        return OrderStatus.FAILED.value
    if OrderStatus.DELIVERING in statuses:
        return OrderStatus.DELIVERING.value
    if OrderStatus.READY in statuses:
        return OrderStatus.READY.value
    if OrderStatus.PREPARING in statuses:
        return OrderStatus.PREPARING.value
    return OrderStatus.CONFIRMED.value
