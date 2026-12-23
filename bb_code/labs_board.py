"""Opt-in Labs board operations scoped to a verified workspace link."""
import os
from uuid import UUID

from .labs_client import request_json


def identifier(value):
    if not isinstance(value, str) or len(value) != 36 or str(UUID(value)) != value.lower():
        raise ValueError("Expected a Labs UUID.")
    return value.lower()


def scope():
    if os.getenv("LABS_BOARD_WRITES") != "1":
        raise ValueError("Labs board writes are disabled.")
    org = identifier(os.getenv("BUILDLY_ORGANIZATION_UUID"))
    product = identifier(os.getenv("BUILDLY_PRODUCT_UUID"))
    return f"organizations/{org}/products/{product}/board"


ID = {"type": "string", "format": "uuid"}
WORK = {"name": {"type": "string", "minLength": 1, "maxLength": 200},
        "description": {"type": "string", "maxLength": 10000},
        "status": {**ID, "description": "UUID from labs_board_statuses"}}
FIELDS = {"feature": WORK, "issue": {**WORK, "feature_uuid": ID},
          "status": {"name": {"type": "string", "minLength": 1, "maxLength": 80}}}
ROUTES = {"labs_board_statuses": ("GET", "statuses", None)}
for kind, collection in (("feature", "features"), ("issue", "issues"), ("status", "statuses")):
    ROUTES[f"labs_create_{kind}"] = ("POST", collection, kind)
    ROUTES[f"labs_update_{kind}"] = ("PATCH", collection, kind)


def tools():
    try:
        scope()
    except ValueError:
        return []
    result = []
    for name, (method, collection, kind) in ROUTES.items():
        fields = FIELDS.get(kind, {}).copy()
        required = []
        if method == "PATCH":
            fields["id"] = ID
            required = ["id"]
            if kind == "status":
                fields["order_id"] = {"type": "integer", "minimum": 1, "maximum": 100000}
            description = f"Update a linked product {kind} by UUID. Supply only changed fields."
        elif method == "POST":
            required = [key for key in fields if key != "description"]
            description = f"Create a {kind} in the linked product. Check for duplicates before retrying."
        else:
            description = "List linked product board status names, UUIDs and order."
        result.append({"name": name, "description": description,
                       "inputSchema": {"type": "object", "properties": fields,
                                       "required": required, "additionalProperties": False},
                       "annotations": {"readOnlyHint": method == "GET", "openWorldHint": True,
                                       "destructiveHint": method == "PATCH", "idempotentHint": method == "GET"}})
    return result


def call(tool, args):
    method, collection, _ = ROUTES[tool["name"]]
    endpoint = f"{scope()}/{collection}"
    schema = tool["inputSchema"]
    if set(schema["required"]) - args.keys() or (method == "PATCH" and len(args) < 2):
        raise ValueError("Provide all required fields and at least one change.")
    body = {}
    for key, value in args.items():
        field = schema["properties"][key]
        if field.get("format") == "uuid":
            value = identifier(value)
        elif field["type"] == "integer":
            if type(value) is not int or not field["minimum"] <= value <= field["maximum"]:
                raise ValueError("Invalid board order.")
        elif (not isinstance(value, str) or "\0" in value or len(value) > field["maxLength"]
              or len(value.strip()) < field.get("minLength", 0)):
            raise ValueError(f"Invalid {key}.")
        body[key] = value
    if method == "PATCH":
        endpoint += "/" + body.pop("id")
    return request_json(os.getenv("LABS_BASE_URL", "https://productlabs.app"),
                        os.getenv("LABS_API_TOKEN", ""), endpoint, {}, method, body or None)
