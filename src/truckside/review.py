"""The office's edit of an AI draft: parsing and validating the review form."""

from typing import Any, Literal

from pydantic import BaseModel
from starlette.datastructures import FormData

from truckside.ai import Equipment, FollowUp, Part

URGENCIES = ("routine", "soon", "urgent")
MAX_PARTS = 20


class FinalCloseout(BaseModel):
    """What the office approved; this is what gets written to the field service system."""

    customer_summary: str
    work_performed: str
    parts_used: list[Part]
    equipment: Equipment
    follow_up: FollowUp


def form_values(closeout: dict[str, Any]) -> dict[str, Any]:
    """Pre-fill the form from a draft or a final closeout."""
    return {
        "customer_summary": closeout["customer_summary"],
        "work_performed": closeout["work_performed"],
        "parts": [(p["name"], str(p["quantity"])) for p in closeout["parts_used"]],
        "make": closeout["equipment"]["make"] or "",
        "model_number": closeout["equipment"]["model_number"] or "",
        "serial_number": closeout["equipment"]["serial_number"] or "",
        "follow_up_needed": closeout["follow_up"]["needed"],
        "follow_up_reason": closeout["follow_up"]["reason"] or "",
        "follow_up_urgency": closeout["follow_up"]["urgency"],
    }


def parse_review(form: FormData) -> tuple[dict[str, Any], FinalCloseout | None, dict[str, str]]:
    """Return the submitted values (to re-render), the validated closeout, and errors by field id.

    The closeout is None when there are errors.
    """

    def text(name: str) -> str:
        value = form.get(name)
        return value.strip() if isinstance(value, str) else ""

    def strings(name: str) -> list[str]:
        return [v.strip() for v in form.getlist(name) if isinstance(v, str)][:MAX_PARTS]

    names, quantities = strings("part_name"), strings("part_quantity")
    values: dict[str, Any] = {
        "customer_summary": text("customer_summary"),
        "work_performed": text("work_performed"),
        "parts": list(zip(names, quantities, strict=False)),
        "make": text("make"),
        "model_number": text("model_number"),
        "serial_number": text("serial_number"),
        "follow_up_needed": text("follow_up_needed") == "yes",
        "follow_up_reason": text("follow_up_reason"),
        "follow_up_urgency": text("follow_up_urgency"),
    }
    errors: dict[str, str] = {}

    for field, label, limit in [
        ("customer_summary", "a summary for the customer", 2000),
        ("work_performed", "the work performed", 5000),
    ]:
        if not values[field]:
            errors[field] = f"Enter {label}."
        elif len(values[field]) > limit:
            errors[field] = f"Keep {label} to {limit} characters or fewer."

    parts: list[Part] = []
    for row, (name, quantity) in enumerate(values["parts"]):
        if not name and not quantity:
            continue  # blank row
        if not name or len(name) > 200:
            errors[f"part_name_{row}"] = f"Enter a name for part {row + 1} (200 characters max)."
        if not quantity.isdigit() or not 1 <= int(quantity) <= 999:
            errors[f"part_quantity_{row}"] = f"Enter a quantity from 1 to 999 for part {row + 1}."
        if f"part_name_{row}" not in errors and f"part_quantity_{row}" not in errors:
            parts.append(Part(name=name, quantity=int(quantity)))

    for field in ("make", "model_number", "serial_number"):
        if len(values[field]) > 100:
            errors[field] = "Keep this to 100 characters or fewer."

    urgency: Literal["none", "routine", "soon", "urgent"] = "none"
    if values["follow_up_needed"]:
        if not values["follow_up_reason"]:
            errors["follow_up_reason"] = "Describe the follow-up work."
        elif len(values["follow_up_reason"]) > 500:
            errors["follow_up_reason"] = "Keep the follow-up work to 500 characters or fewer."
        match values["follow_up_urgency"]:
            case "routine" | "soon" | "urgent" as chosen:
                urgency = chosen
            case _:
                errors["follow_up_urgency"] = "Choose how soon the follow-up is needed."

    if errors:
        return values, None, errors
    return (
        values,
        FinalCloseout(
            customer_summary=values["customer_summary"],
            work_performed=values["work_performed"],
            parts_used=parts,
            equipment=Equipment(
                make=values["make"] or None,
                model_number=values["model_number"] or None,
                serial_number=values["serial_number"] or None,
            ),
            follow_up=FollowUp(
                needed=values["follow_up_needed"],
                reason=values["follow_up_reason"] if values["follow_up_needed"] else None,
                urgency=urgency,
            ),
        ),
        {},
    )
