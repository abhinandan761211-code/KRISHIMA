"""Import all models so that ``Base.metadata`` is complete (Alembic autogenerate)."""

from app.models.activity import CropActivity
from app.models.crop_listing import CropListing
from app.models.listing_offer import ListingOffer, ListingOfferCounter
from app.models.listing_photo import ListingPhoto
from app.models.delivery import ShipmentDeliveryProof, ShipmentQuote
from app.models.equipment import Equipment, EquipmentRental
from app.models.equipment_service import ServiceQuote
from app.models.equipment_maintenance import EquipmentMaintenance
from app.models.farm import CropCycle, Farm
from app.models.finance import FarmFinanceEntry
from app.models.harvest import HarvestLot
from app.models.hiring import Job, JobApplication, WorkerAvailabilityBlock, WorkerProfile
from app.models.moderation import PostModerationAction, PostReport
from app.models.notification import Notification
from app.models.order import Order, OrderStatusHistory, Shipment, ShipmentEvent
from app.models.order_extras import (
    OrderIssue,
    OrderPickupDetails,
    OrderPickupDetailsHistory,
    OrderReceipt,
)
from app.models.order_quality import OrderCertificate, OrderInspection
from app.models.payment import OrderPayment, OrderPaymentEvent
from app.models.post import FarmingPost
from app.models.offer import OfferCounter, PurchaseOffer
from app.models.pilot_feedback import PilotFeedback
from app.models.purchase import PurchaseRequest
from app.models.scheme import SavedScheme, Scheme
from app.models.shop import (
    Shop,
    ShopOrder,
    ShopOrderAllocation,
    ShopOrderPayment,
    ShopOrderPriceRevision,
    ShopProduct,
    ShopProductBatch,
)
from app.models.soil import SoilHealthRecord
from app.models.staff import StaffRoleAudit, UserStaffPermission, UserStaffRole
from app.models.supplier import SavedSupplier
from app.models.address import SavedAddress
from app.models.attendance import WorkerAttendance
from app.models.user import User, UserRole
from app.models.vehicle import Vehicle
from app.models.transport import (
    TransportBooking,
    TransportBookingEvent,
    TransportDeliveryProof,
    TransporterProfile,
)
from app.models.wages import WagePayment
from app.models.worker_case import WorkerCase, WorkerCaseMessage
from app.models.worker_rating import WorkerRating
from app.models.warehouse import Warehouse, WarehouseBooking
from app.models.warehouse_stock import StockLot, StockMovement

__all__ = [
    "CropActivity",
    "CropCycle",
    "CropListing",
    "ListingOffer",
    "ListingOfferCounter",
    "ListingPhoto",
    "Farm",
    "FarmFinanceEntry",
    "Equipment",
    "EquipmentMaintenance",
    "EquipmentRental",
    "ServiceQuote",
    "FarmingPost",
    "HarvestLot",
    "Job",
    "JobApplication",
    "WorkerAvailabilityBlock",
    "WorkerProfile",
    "Order",
    "OrderIssue",
    "OrderPickupDetails",
    "OrderPickupDetailsHistory",
    "OrderReceipt",
    "OrderInspection",
    "OrderCertificate",
    "OrderStatusHistory",
    "OrderPayment",
    "OrderPaymentEvent",
    "Notification",
    "PostModerationAction",
    "PostReport",
    "Shipment",
    "ShipmentDeliveryProof",
    "ShipmentEvent",
    "ShipmentQuote",
    "SoilHealthRecord",
    "PilotFeedback",
    "PurchaseRequest",
    "Shop",
    "ShopOrder",
    "ShopOrderAllocation",
    "ShopOrderPayment",
    "ShopOrderPriceRevision",
    "ShopProduct",
    "ShopProductBatch",
    "PurchaseOffer",
    "OfferCounter",
    "SavedAddress",
    "SavedScheme",
    "SavedSupplier",
    "Scheme",
    "StaffRoleAudit",
    "WagePayment",
    "WorkerRating",
    "WorkerAttendance",
    "WorkerCase",
    "WorkerCaseMessage",
    "User",
    "UserRole",
    "UserStaffPermission",
    "UserStaffRole",
    "Vehicle",
    "TransporterProfile",
    "TransportBooking",
    "TransportBookingEvent",
    "TransportDeliveryProof",
    "Warehouse",
    "WarehouseBooking",
    "StockLot",
    "StockMovement",
]
