from starlette.datastructures import FormData, UploadFile

from truckside.review import MAX_PARTS, form_values, parse_review


def form(**fields: str | list[str]) -> FormData:
    base: dict[str, str | list[str]] = {
        "customer_summary": "Fixed it.",
        "work_performed": "Replaced part.",
        "part_name": [],
        "part_quantity": [],
    }
    items: list[tuple[str, str | UploadFile]] = []
    for key, value in (base | fields).items():
        items += [(key, v) for v in value] if isinstance(value, list) else [(key, value)]
    return FormData(items)


def test_blank_part_rows_are_ignored() -> None:
    _, final, errors = parse_review(
        form(part_name=["Capacitor", "", " "], part_quantity=["2", "", ""])
    )
    assert errors == {}
    assert final is not None
    assert [(p.name, p.quantity) for p in final.parts_used] == [("Capacitor", 2)]


def test_a_quantity_without_a_name_is_an_error() -> None:
    _, final, errors = parse_review(form(part_name=[""], part_quantity=["3"]))
    assert final is None
    assert set(errors) == {"part_name_0"}


def test_quantities_must_be_whole_numbers_in_range() -> None:
    for bad in ["0", "-1", "1.5", "1000", "two"]:
        _, _, errors = parse_review(form(part_name=["Fuse"], part_quantity=[bad]))
        assert set(errors) == {"part_quantity_0"}, bad


def test_no_follow_up_clears_reason_and_urgency() -> None:
    _, final, errors = parse_review(form(follow_up_reason="leftover", follow_up_urgency="urgent"))
    assert errors == {}
    assert final is not None
    assert final.follow_up.model_dump() == {"needed": False, "reason": None, "urgency": "none"}


def test_follow_up_needs_a_reason_and_a_known_urgency() -> None:
    _, _, errors = parse_review(form(follow_up_needed="yes", follow_up_urgency="whenever"))
    assert set(errors) == {"follow_up_reason", "follow_up_urgency"}


def test_empty_equipment_fields_become_null() -> None:
    _, final, _ = parse_review(form(make="  ", model_number="X-1", serial_number=""))
    assert final is not None
    assert final.equipment.model_dump() == {
        "make": None,
        "model_number": "X-1",
        "serial_number": None,
    }


def test_extra_part_rows_beyond_the_limit_are_dropped() -> None:
    rows = MAX_PARTS + 5
    _, final, _ = parse_review(form(part_name=["Fuse"] * rows, part_quantity=["1"] * rows))
    assert final is not None
    assert len(final.parts_used) == MAX_PARTS


def test_form_values_round_trip_through_the_parser() -> None:
    _, final, _ = parse_review(
        form(
            part_name=["Fuse"],
            part_quantity=["2"],
            make="Make",
            follow_up_needed="yes",
            follow_up_reason="Check again",
            follow_up_urgency="routine",
        )
    )
    assert final is not None
    values = form_values(final.model_dump())
    assert values["parts"] == [("Fuse", "2")]
    assert values["follow_up_needed"] is True
    assert values["follow_up_urgency"] == "routine"
