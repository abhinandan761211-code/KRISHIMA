"""Role values supported by an account.

One account can hold multiple roles (e.g. a farmer who also transports goods).
The values are the stable public identifiers used by the API and stored in
``user_roles.role``.
"""

from enum import StrEnum


class Role(StrEnum):
    FARMER = "farmer"
    BUYER = "buyer"
    RETAILER = "retailer"
    TRANSPORTER = "transporter"
    WAREHOUSE_OPERATOR = "warehouse_operator"
    WORKER = "worker"
    CONTENT_CREATOR = "content_creator"
    EQUIPMENT_OWNER = "equipment_owner"


ALL_ROLES: tuple[Role, ...] = tuple(Role)

#: The roles an account may choose at registration. Every ``Role`` today is public; the
#: alias exists so "public" is a named concept that registration can enforce, and so a
#: future non-public member cannot be added to ``Role`` without being considered here.
PUBLIC_ROLES: tuple[Role, ...] = ALL_ROLES
