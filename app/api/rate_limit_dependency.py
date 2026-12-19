from fastapi import Depends

from app.api.rate_limit import get_rate_limiter
from app.api.sessions import authenticated_customer


def rate_limited_customer(
    customer_id: str = Depends(authenticated_customer),
) -> str:
    get_rate_limiter().check(customer_id)
    return customer_id
