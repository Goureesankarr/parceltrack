"""
Request and response shapes (Pydantic models).

FastAPI uses these to:
  - check incoming JSON (wrong type, missing field, value out of range -> automatic 422 error)
  - build outgoing JSON
  - draw the interactive docs page at /docs
"""

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

Status = Literal["CREATED", "PICKED_UP", "IN_TRANSIT", "AT_HUB",
                 "OUT_FOR_DELIVERY", "DELIVERED", "EXCEPTION"]
ServiceType = Literal["EXPRESS", "STANDARD"]
# A hub code is exactly 3 capital letters, e.g. "BOM". Defined once, reused below.
HubCode = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]


# ---------- what the client sends ----------

class ShipmentCreate(BaseModel):
    customer_id: int = Field(gt=0, examples=[1])
    origin_hub: HubCode = Field(examples=["BOM"])
    dest_hub: HubCode = Field(examples=["IDR"])
    weight_kg: Decimal = Field(gt=0, le=1000, examples=[2.5])
    service_type: ServiceType


class EventCreate(BaseModel):
    status: Status
    hub_code: HubCode | None = None
    event_time: datetime | None = None  # if not given, the server uses "now"
    remarks: str | None = Field(default=None, max_length=200)


# ---------- what the server sends back ----------

class ShipmentOut(BaseModel):
    awb_number: str
    customer_name: str
    origin: str
    destination: str
    weight_kg: Decimal
    service_type: ServiceType
    status: Status
    promised_by: datetime
    created_at: datetime
    delivered_at: datetime | None


class EventOut(BaseModel):
    status: Status
    hub_code: str | None
    event_time: datetime
    remarks: str | None


class TrackingOut(BaseModel):
    shipment: ShipmentOut
    events: list[EventOut]
