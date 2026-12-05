"""Retailer shops and the farmer-facing product catalog (Phase 24).

A **Retailer** owns one shop. Only that retailer may create it, edit it, or change its
products; anyone else gets a 404, so ids are never confirmed to strangers. **Farmers** (and
any signed-in user) can browse the catalog, which shows **published** products only — a
zero-stock product still lists, as *Out of stock*; a **paused** one is hidden from the catalog
but stays visible to its owner.

| `POST` | `/api/v1/shops`                          | retailer — create your shop (one only) |
| `GET`  | `/api/v1/shops/mine`                     | retailer — your shop, with its products |
| `PATCH`| `/api/v1/shops/{id}`                     | retailer — edit name, district, description, location, hours, payment |
| `GET`  | `/api/v1/shops/{id}`                     | shop owner — any shop you own |
| `GET`  | `/api/v1/shop/products`                  | retailer — your products (all statuses; `status=` and `low_stock=true` filters) |
| `GET`  | `/api/v1/shop/products/{id}`             | retailer — one product with its batches |
| `POST` | `/api/v1/shop/products`                  | retailer — add a product (published) |
| `PATCH`| `/api/v1/shop/products/{id}`             | retailer — edit a product |
| `POST` | `/api/v1/shop/products/{id}/publish`     | retailer — make it visible |
| `POST` | `/api/v1/shop/products/{id}/pause`       | retailer — hide it from the catalog |
| `GET`  | `/api/v1/shop/products/{id}/batches`     | retailer — batches, soonest expiry first |
| `POST` | `/api/v1/shop/products/{id}/batches`     | retailer — receive a batch (number, dates, units) |
| `GET`  | `/api/v1/catalog/products`               | any signed-in user — published products only |
| — orders — | | |
| `POST` | `/api/v1/shop-orders/{product_id}/request` | farmer — request units (pickup or delivery) |
| `GET`  | `/api/v1/shop-orders`                    | either party — their orders, with `allowed_actions` |
| `GET`  | `/api/v1/shop-orders/{id}`               | either party — one order, with agreement history |
| `POST` | `/api/v1/shop-orders/{id}/confirm`       | owner — confirm and allocate stock (batches first) |
| `POST` | `/api/v1/shop-orders/{id}/decline`       | owner — decline, optional `reason` |
| `POST` | `/api/v1/shop-orders/{id}/price`         | owner — correct quantity/price of a *requested* order |
| `POST` | `/api/v1/shop-orders/{id}/cancel`        | either party — cancel, restoring stock where it came from |
| `POST` | `/api/v1/shop-orders/{id}/collect`       | owner — complete a **pickup** order |
| `POST` | `/api/v1/shop-orders/{id}/deliver`       | owner — complete a **delivery** order |

Prices are INR per one selling unit. Stock is a count of whole selling units. A product may
carry an optional whole-unit ``low_stock_threshold``; a **published** product with one is
``low_stock`` when its **sellable** units are at or below it (``0`` alerts only at zero).

**Sellable stock** is ``stock_units`` (the untracked pool) **plus** every non-expired batch.
That is the one number the catalog, ordering, low-stock and the dashboard all use — a product
created before batches existed has no batches and behaves exactly as in Phase 24. Expired
batch units are still counted in ``expired_units`` but never sellable and never allocated.

**Fulfilment.** ``pickup`` goes requested → confirmed → collected; ``delivery`` goes
requested → confirmed → delivered, and delivery completes the order (status ``collected``).
The full table lives in :mod:`app.core.storefront` and is reported per order as
``allowed_actions``.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, get_db, require_roles
from app.core.roles import Role
from app.core.shop import ProductStatus
from app.core.storefront import today as stock_today
from app.models.user import User
from app.schemas.shop import (
    ProductPage,
    ProductRead,
    ProductStatusWrite,
    ProductWrite,
    ShopPage,
    ShopRead,
    ShopWithProducts,
    ShopWrite,
)
from app.services import batches as inventory
from app.services import shop as service

router = APIRouter(tags=["shop"])

DbSession = Annotated[Session, Depends(get_db)]
RetailerUser = Annotated[User, Depends(require_roles(Role.RETAILER))]


def _product(product, shop_name: str | None = None) -> ProductRead:
    return ProductRead.model_validate(service.read_product(product, shop_name))


def _products_batched(db: Session, rows) -> list[ProductRead]:
    """Products with sellable/batch fields, from ``(product, shop_name)`` rows or products."""
    products = [r[0] if isinstance(r, tuple) else r for r in rows]
    names = {r[0].shop_id: r[1] for r in rows if isinstance(r, tuple) and r[1]}
    return [ProductRead.model_validate(d) for d in service.read_products_batched(db, products, names)]


def _shop(db: Session, shop) -> ShopRead:
    payload = ShopRead.model_validate(shop)
    payload.product_count = service.product_count(db, shop.id)
    return payload


def _shop_with_products(db: Session, shop) -> ShopWithProducts:
    items = list(db.scalars(service.select_shop_products(shop.id)).all())
    base = _shop(db, shop)
    return ShopWithProducts(
        **base.model_dump(), products=_products_batched(db, items)
    )


def _shop_fields(payload: ShopWrite) -> dict:
    """The storefront profile, passed to the service on both create and edit."""
    return {
        "name": payload.name,
        "district": payload.district,
        "description": payload.description,
        "address": payload.address,
        "latitude": payload.latitude,
        "longitude": payload.longitude,
        "contact_phone": payload.contact_phone,
        "opening_hours": payload.opening_hours,
        "opening_hours_note": payload.opening_hours_note,
        "payment_mode": payload.payment_mode,
        "payment_reference": payload.payment_reference,
    }


# --- shop ----------------------------------------------------------------------


@router.post(
    "/shops",
    response_model=ShopRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create your shop (retailer, one per account)",
    responses={403: {"description": "Account lacks the retailer role"}, 409: {"description": "You already have a shop"}},
)
def create_shop(payload: ShopWrite, owner: RetailerUser, db: DbSession) -> ShopRead:
    shop = service.create_shop(db, owner, **_shop_fields(payload))
    db.commit()
    db.refresh(shop)
    return _shop(db, shop)


@router.get(
    "/shops/mine",
    response_model=ShopWithProducts,
    summary="Your shop with all its products, paused ones included (retailer)",
    responses={403: {"description": "Account lacks the retailer role"}, 404: {"description": "You have no shop yet"}},
)
def my_shop(owner: RetailerUser, db: DbSession) -> ShopWithProducts:
    shop = service.my_shop_or_404(db, owner)
    return _shop_with_products(db, shop)


@router.get(
    "/shops/{shop_id}",
    response_model=ShopRead,
    summary="One shop you own (retailer)",
    responses={403: {"description": "Account lacks the retailer role"}, 404: {"description": "Shop not found, or not yours"}},
)
def get_shop(shop_id: int, owner: RetailerUser, db: DbSession) -> ShopRead:
    shop = service.owned_shop(db, owner, shop_id)
    return _shop(db, shop)


@router.patch(
    "/shops/{shop_id}",
    response_model=ShopRead,
    summary="Edit your shop (retailer)",
    responses={403: {"description": "Account lacks the retailer role"}, 404: {"description": "Shop not found, or not yours"}, 422: {"description": "Invalid district or name"}},
)
def update_shop(shop_id: int, payload: ShopWrite, owner: RetailerUser, db: DbSession) -> ShopRead:
    shop = service.update_shop(db, owner, shop_id, **_shop_fields(payload))
    db.commit()
    db.refresh(shop)
    return _shop(db, shop)


@router.get(
    "/shops",
    response_model=ShopPage,
    summary="Your shop, as a page (retailer)",
    responses={403: {"description": "Account lacks the retailer role"}},
)
def list_shops(
    owner: RetailerUser,
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ShopPage:
    shop = service.shop_of(db, owner)
    items = [] if shop is None else [_shop(db, shop)]
    return ShopPage(items=items, total=len(items), limit=limit, offset=offset)


# --- products (owner) -----------------------------------------------------------


@router.get(
    "/shop/products",
    response_model=ProductPage,
    summary="Your products — published and paused (retailer); low_stock=true filters to low ones",
    responses={403: {"description": "Account lacks the retailer role"}, 404: {"description": "You have no shop yet"}},
)
def list_my_products(
    owner: RetailerUser,
    db: DbSession,
    status_filter: Annotated[
        str | None,
        Query(alias="status", pattern="^(published|paused)$", description="published or paused"),
    ] = None,
    low_stock: Annotated[
        bool,
        Query(
            description=(
                "Only published products whose available units are at or below their "
                "configured low_stock_threshold"
            )
        ),
    ] = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ProductPage:
    items, total = service.list_owned_products(
        db,
        owner,
        status_filter=status_filter,
        low_stock=low_stock,
        limit=limit,
        offset=offset,
    )
    return ProductPage(
        items=_products_batched(db, items), total=total, limit=limit, offset=offset
    )


@router.post(
    "/shop/products",
    response_model=ProductRead,
    status_code=status.HTTP_201_CREATED,
    summary="Add a farm-tool product (retailer); it is published immediately",
    responses={
        403: {"description": "Account lacks the retailer role"},
        404: {"description": "You have no shop yet — create one first"},
        422: {"description": "Invalid price, stock or category"},
    },
)
def create_product(payload: ProductWrite, owner: RetailerUser, db: DbSession) -> ProductRead:
    product = service.create_product(
        db,
        owner,
        name=payload.name,
        price_per_unit=payload.price_per_unit,
        unit_label=payload.unit_label,
        stock_units=payload.stock_units,
        category=payload.category,
        description=payload.description,
        low_stock_threshold=payload.low_stock_threshold,
    )
    db.commit()
    db.refresh(product)
    return _product(product)


@router.patch(
    "/shop/products/{product_id}",
    response_model=ProductRead,
    summary="Edit one of your products (retailer)",
    responses={403: {"description": "Account lacks the retailer role"}, 404: {"description": "Product not found, or not yours"}, 422: {"description": "Invalid price or stock"}},
)
def update_product(
    product_id: int, payload: ProductWrite, owner: RetailerUser, db: DbSession
) -> ProductRead:
    product = service.update_product(
        db,
        owner,
        product_id,
        name=payload.name,
        price_per_unit=payload.price_per_unit,
        unit_label=payload.unit_label,
        stock_units=payload.stock_units,
        category=payload.category,
        description=payload.description,
        low_stock_threshold=payload.low_stock_threshold,
    )
    db.commit()
    db.refresh(product)
    return _product(product)


@router.post(
    "/shop/products/{product_id}/publish",
    response_model=ProductRead,
    summary="Publish a product, showing it in the catalog (retailer)",
    responses={403: {"description": "Account lacks the retailer role"}, 404: {"description": "Product not found, or not yours"}},
)
def publish_product(product_id: int, owner: RetailerUser, db: DbSession) -> ProductRead:
    # Publish is idempotent: publishing an already-published product is not an error.
    product = service.set_status(db, owner, product_id, ProductStatus.PUBLISHED)
    db.commit()
    db.refresh(product)
    return _product(product)


@router.post(
    "/shop/products/{product_id}/pause",
    response_model=ProductRead,
    summary="Pause a product, hiding it from the catalog but keeping it for you (retailer)",
    responses={403: {"description": "Account lacks the retailer role"}, 404: {"description": "Product not found, or not yours"}},
)
def pause_product(product_id: int, owner: RetailerUser, db: DbSession) -> ProductRead:
    product = service.set_status(db, owner, product_id, ProductStatus.PAUSED)
    db.commit()
    db.refresh(product)
    return _product(product)


@router.post(
    "/shop/products/{product_id}/status",
    response_model=ProductRead,
    summary="Set published or paused in one call (retailer)",
    responses={403: {"description": "Account lacks the retailer role"}, 404: {"description": "Product not found, or not yours"}},
)
def set_product_status(
    product_id: int, payload: ProductStatusWrite, owner: RetailerUser, db: DbSession
) -> ProductRead:
    product = service.set_status(db, owner, product_id, payload.status)
    db.commit()
    db.refresh(product)
    return _product(product)


# --- catalog (farmers and anyone signed in) -------------------------------------


@router.get(
    "/catalog/products",
    response_model=ProductPage,
    summary="Published products, optional district filter; zero stock shows as Out of stock",
    responses={422: {"description": "Unsupported district"}},
)
def browse_catalog(
    current_user: CurrentUser,
    db: DbSession,
    district: Annotated[str | None, Query(description="District, e.g. Nashik")] = None,
    category: Annotated[
        str | None,
        Query(
            pattern="^(seeds|fertilizer|crop_protection|farm_tool)$",
            description="seeds, fertilizer, crop_protection or farm_tool",
        ),
    ] = None,
    search: Annotated[str | None, Query(max_length=80, description="Match product name")] = None,
    max_price_per_unit: Annotated[Decimal | None, Query(gt=0)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ProductPage:
    rows, total = service.browse_products(
        db,
        district=district,
        limit=limit,
        offset=offset,
        category=category,
        search=search,
        max_price_per_unit=max_price_per_unit,
    )
    return ProductPage(
        items=_products_batched(db, rows),
        total=total,
        limit=limit,
        offset=offset,
    )


# --- batches (Retailer Workspace) ------------------------------------------------

from app.schemas.shop import BatchPage, BatchRead, BatchWrite, ProductDetail  # noqa: E402
from app.services import product_batches as batch_service  # noqa: E402


@router.get(
    "/shop/products/{product_id}",
    response_model=ProductDetail,
    summary="One of your products with its batches (retailer)",
    responses={403: {"description": "Account lacks the retailer role"}, 404: {"description": "Product not found, or not yours"}},
)
def get_my_product(product_id: int, owner: RetailerUser, db: DbSession) -> ProductDetail:
    product, batches = batch_service.product_with_batches(db, owner, product_id)
    row = service.read_products_batched(db, [product])[0]
    detail = ProductDetail.model_validate(row)
    current = stock_today()
    detail.batches = [
        BatchRead.model_validate(inventory.batch_view(b, current)) for b in batches
    ]
    return detail


@router.post(
    "/shop/products/{product_id}/batches",
    response_model=BatchRead,
    status_code=status.HTTP_201_CREATED,
    summary="Receive a batch of a product: number, dates and units (retailer)",
    responses={
        403: {"description": "Account lacks the retailer role"},
        404: {"description": "Product not found, or not yours"},
        409: {"description": "That batch number already exists for this product"},
        422: {"description": "Invalid units or dates"},
    },
)
def create_batch(
    product_id: int, payload: BatchWrite, owner: RetailerUser, db: DbSession
) -> BatchRead:
    """Units are added *through the batch*, so sellable stock rises without touching the
    product's untracked pool — a restock can never be overwritten by a stale product edit."""
    batch = batch_service.receive_batch(
        db,
        owner,
        product_id,
        batch_number=payload.batch_number,
        units=payload.units,
        manufactured_on=payload.manufactured_on,
        expiry_date=payload.expiry_date,
        cost_per_unit=payload.cost_per_unit,
        note=payload.note,
    )
    db.commit()
    db.refresh(batch)
    return BatchRead.model_validate(inventory.batch_view(batch, stock_today()))


@router.get(
    "/shop/products/{product_id}/batches",
    response_model=BatchPage,
    summary="Batches of one of your products, soonest expiry first (retailer)",
    responses={403: {"description": "Account lacks the retailer role"}, 404: {"description": "Product not found, or not yours"}},
)
def list_product_batches(
    product_id: int,
    owner: RetailerUser,
    db: DbSession,
    include_expired: Annotated[
        bool, Query(description="Include batches whose expiry date has passed")
    ] = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> BatchPage:
    items, total = batch_service.list_batches(
        db,
        owner,
        product_id,
        include_expired=include_expired,
        limit=limit,
        offset=offset,
    )
    current = stock_today()
    return BatchPage(
        items=[BatchRead.model_validate(inventory.batch_view(b, current)) for b in items],
        total=total,
        limit=limit,
        offset=offset,
    )


# --- shop orders (Phase 25) ----------------------------------------------------
#
# One alias table for both sides, because the same order is "my order" to a farmer and to the
# shop owner. The server decides the side from the account, never from a parameter.

from app.api.deps import require_roles as _require_roles  # noqa: E402
from app.core.roles import Role as _Role  # noqa: E402
from app.core.shop_order import SHOP_ORDER_STATUSES  # noqa: E402
from app.core.storefront import actions_for  # noqa: E402
from app.models.user import User as _User  # noqa: E402
from app.schemas.shop import (  # noqa: E402
    DeclineCreate,
    PriceRevisionCreate,
    PriceRevisionRead,
    ShopOrderCreate,
    ShopOrderPage,
    ShopOrderRead,
)

FarmerUser = Annotated[_User, Depends(_require_roles(_Role.FARMER))]


def _order_read(order, extra: dict | None = None) -> ShopOrderRead:
    data = ShopOrderRead.model_validate(order)
    if extra:
        data.shop_name = extra.get("shop_name")
        data.farmer_name = extra.get("farmer_name")
    # What may happen next, from the one transition table — the client renders buttons from it.
    data.allowed_actions = sorted(
        actions_for(order.fulfilment, order.status), key=lambda a: a.value
    )
    data.fully_delivered = order.delivery_status == "delivered"
    return data


def _history(db: Session, order_id: int) -> list[PriceRevisionRead]:
    """The order's agreement history, oldest first."""
    return [
        PriceRevisionRead(
            revision=r.revision,
            quantity_units=r.quantity_units,
            price_per_unit=r.price_per_unit,
            total_amount=r.total_amount,
            reason=r.reason,
            created_at=r.created_at,
        )
        for r in service.revision_history(db, order_id)
    ]


def _order_page(db: Session, items: list, total: int, limit: int, offset: int) -> ShopOrderPage:
    extra = service.order_display(db, items)
    return ShopOrderPage(
        items=[_order_read(o, extra.get(o.id)) for o in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/shop-orders/{product_id}/request",
    response_model=ShopOrderRead,
    status_code=status.HTTP_201_CREATED,
    summary="Request whole units of a published product for pickup (farmer)",
    responses={
        200: {"description": "Identical idempotency_key — the original order is returned"},
        403: {"description": "Account lacks the farmer role"},
        404: {"description": "Product not found"},
        409: {"description": "Product paused, or not enough stock"},
        422: {"description": "Invalid quantity"},
    },
)
def request_shop_order(
    product_id: int,
    payload: ShopOrderCreate,
    farmer: FarmerUser,
    db: DbSession,
    response: Response,
) -> ShopOrderRead:
    """The total is ``quantity × the product's price``, computed here.

    Nothing is reserved at request time: the units stay in the catalog until the shop owner
    confirms. ``fulfilment`` chooses pickup (default) or delivery; ``delivery_requested`` is
    the older spelling of the same choice.
    """
    order, created = service.request_order(
        db,
        farmer,
        product_id=product_id,
        quantity_units=payload.quantity_units,
        note=payload.note,
        idempotency_key=payload.idempotency_key,
        delivery_requested=bool(payload.delivery_requested),
        fulfilment=payload.fulfilment,
    )
    db.commit()
    db.refresh(order)
    if not created:
        response.status_code = status.HTTP_200_OK
    return _order_read(order, service.order_display(db, [order]).get(order.id))


@router.get(
    "/shop-orders",
    response_model=ShopOrderPage,
    summary="Your shop orders — as the farmer who placed them, or the shop owner",
    responses={
        "200": {"description": "Orders for this account, newest first"},
        422: {"description": "Unknown status filter"},
    },
)
def list_shop_orders(
    current_user: CurrentUser,
    db: DbSession,
    view: Annotated[
        str | None,
        Query(
            pattern="^(farmer|retailer)$",
            description=(
                "Which side to read: 'farmer' for orders you placed, 'retailer' for your "
                "shop's. Omitted, a retailer with a shop sees the shop's orders."
            ),
        ),
    ] = None,
    status_filter: Annotated[
        str | None,
        Query(
            alias="status",
            description="requested, confirmed, declined, cancelled or collected",
        ),
    ] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ShopOrderPage:
    if status_filter is not None and status_filter not in SHOP_ORDER_STATUSES:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"status must be one of: {', '.join(SHOP_ORDER_STATUSES)}",
        )
    # ``view`` is enforced here: the account must hold the role it asks to read as.
    side = service.side_for(db, current_user, view)
    items, total = service.list_orders(
        db, current_user, side, status_filter=status_filter, limit=limit, offset=offset
    )
    return _order_page(db, items, total, limit, offset)


@router.get(
    "/shop-orders/{order_id}",
    response_model=ShopOrderRead,
    summary="One shop order (either party); anyone else gets 404",
    responses={404: {"description": "Order not found, or not yours"}},
)
def get_shop_order(order_id: int, current_user: CurrentUser, db: DbSession) -> ShopOrderRead:
    order, _side = service.visible_order(db, current_user, order_id)
    extra = service.order_display(db, [order]).get(order.id)
    data = _order_read(order, extra)
    # The agreement history is private to the two parties, so include it here (not in lists).
    data.history = _history(db, order.id)
    return data


@router.post(
    "/shop-orders/{order_id}/confirm",
    response_model=ShopOrderRead,
    summary="Confirm a request and reserve its stock, in one transaction (shop owner)",
    responses={
        200: {"description": "Already confirmed — returns the order without reserving again"},
        403: {"description": "Account lacks the retailer role"},
        404: {"description": "Order not found, or not on your shop"},
        409: {"description": "Product paused, insufficient stock, or order no longer requested"},
    },
)
def confirm_shop_order(
    order_id: int, owner: RetailerUser, db: DbSession, response: Response
) -> ShopOrderRead:
    """Reserves stock with one conditional ``UPDATE``, so competing confirmations for the
    last units cannot both succeed. A repeat confirmation reserves nothing further."""
    order, reserved = service.confirm_order(db, owner, order_id)
    db.commit()
    db.refresh(order)
    if not reserved:
        response.status_code = status.HTTP_200_OK
    return _order_read(order)


@router.post(
    "/shop-orders/{order_id}/decline",
    response_model=ShopOrderRead,
    summary="Decline a request; nothing was reserved (shop owner)",
    responses={
        403: {"description": "Account lacks the retailer role"},
        404: {"description": "Order not found, or not on your shop"},
        409: {"description": "Only a requested order can be declined"},
    },
)
def decline_shop_order(
    order_id: int,
    owner: RetailerUser,
    db: DbSession,
    payload: DeclineCreate | None = None,
) -> ShopOrderRead:
    order = service.decline_order(db, owner, order_id, reason=payload.reason if payload else None)
    db.commit()
    db.refresh(order)
    return _order_read(order)


@router.post(
    "/shop-orders/{order_id}/price",
    response_model=ShopOrderRead,
    summary="Correct the agreed quantity/price of a requested order (shop owner)",
    responses={
        403: {"description": "Account lacks the retailer role"},
        404: {"description": "Order not found, or not on your shop"},
        409: {"description": "Order is no longer requested, or the quantity exceeds stock"},
        422: {"description": "Invalid quantity or price"},
    },
)
def revise_shop_order_price(
    order_id: int, payload: PriceRevisionCreate, owner: RetailerUser, db: DbSession
) -> ShopOrderRead:
    """Only this order changes. The product's price and every other order keep theirs, and the
    replaced agreement is saved on the order's history for both parties to see."""
    order = service.revise_agreement(
        db,
        owner,
        order_id,
        quantity_units=payload.quantity_units,
        price_per_unit=payload.price_per_unit,
        reason=payload.reason,
    )
    db.commit()
    db.refresh(order)
    data = _order_read(order, service.order_display(db, [order]).get(order.id))
    data.history = _history(db, order.id)
    return data


@router.post(
    "/shop-orders/{order_id}/cancel",
    response_model=ShopOrderRead,
    summary="Cancel before collection (either party); a confirmed order releases its stock once",
    responses={
        404: {"description": "Order not found, or not yours"},
        409: {"description": "Already cancelled, declined or collected"},
    },
)
def cancel_shop_order(
    order_id: int,
    current_user: CurrentUser,
    db: DbSession,
    view: Annotated[
        str | None,
        Query(pattern="^(farmer|retailer)$", description="Which side you are acting as"),
    ] = None,
) -> ShopOrderRead:
    # The side you claim is enforced, and ownership is checked against that side.
    side = service.side_for(db, current_user, view)
    order = service.cancel_order(db, current_user, order_id, side=side)
    db.commit()
    db.refresh(order)
    return _order_read(order)


@router.post(
    "/shop-orders/{order_id}/collect",
    response_model=ShopOrderRead,
    summary="Mark a confirmed pickup order collected, so the farmer sees pickup done (shop owner)",
    responses={
        403: {"description": "Account lacks the retailer role"},
        404: {"description": "Order not found, or not on your shop"},
        409: {"description": "Only a confirmed pickup order can be collected"},
    },
)
def collect_shop_order(order_id: int, owner: RetailerUser, db: DbSession) -> ShopOrderRead:
    order = service.collect_order(db, owner, order_id)
    db.commit()
    db.refresh(order)
    return _order_read(order)


@router.post(
    "/shop-orders/{order_id}/deliver",
    response_model=ShopOrderRead,
    status_code=status.HTTP_201_CREATED,
    summary="Deliver a confirmed delivery order, completing it (shop owner); idempotent",
    responses={
        200: {"description": "Already delivered — returned unchanged"},
        403: {"description": "Account lacks the retailer role"},
        404: {"description": "Order not found, or not on your shop"},
        409: {"description": "Not confirmed, cancelled, or a pickup order"},
    },
)
def deliver_shop_order(
    order_id: int, owner: RetailerUser, db: DbSession, response: Response
) -> ShopOrderRead:
    order, changed = service.deliver_order(db, owner, order_id)
    db.commit()
    db.refresh(order)
    if not changed:
        response.status_code = status.HTTP_200_OK
    return _order_read(order)
