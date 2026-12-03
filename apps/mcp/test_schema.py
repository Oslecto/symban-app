import pytest

from apps.mcp.schema import InvalidArguments, validate_arguments

SCHEMA = {
    "type": "object",
    "properties": {
        "board_id": {"type": "integer", "minimum": 1},
        "title": {"type": "string", "minLength": 1},
        "status": {"type": "string", "enum": ["working", "stopped"]},
        "archived": {"type": "boolean"},
    },
    "required": ["board_id"],
    "additionalProperties": False,
}


@pytest.mark.unit
class TestValidateArguments:
    def test_accepts_arguments_that_match(self) -> None:
        arguments = {"board_id": 3, "title": "Ship", "status": "working", "archived": False}

        assert validate_arguments(SCHEMA, arguments) == arguments

    def test_accepts_only_the_required_ones(self) -> None:
        assert validate_arguments(SCHEMA, {"board_id": 3}) == {"board_id": 3}

    def test_rejects_a_missing_required_argument(self) -> None:
        with pytest.raises(InvalidArguments, match="'board_id' is required"):
            validate_arguments(SCHEMA, {"title": "Ship"})

    def test_rejects_an_unknown_argument(self) -> None:
        with pytest.raises(InvalidArguments, match="Unknown argument 'colour'"):
            validate_arguments(SCHEMA, {"board_id": 3, "colour": "red"})

    @pytest.mark.parametrize("value", ["3", 3.5, None, True])
    def test_rejects_a_non_integer(self, value: object) -> None:
        # bool is an int in Python; JSON true is not an integer.
        with pytest.raises(InvalidArguments, match="'board_id' must be an integer"):
            validate_arguments(SCHEMA, {"board_id": value})

    def test_rejects_an_integer_below_the_minimum(self) -> None:
        with pytest.raises(InvalidArguments, match="'board_id' must be at least 1"):
            validate_arguments(SCHEMA, {"board_id": 0})

    def test_rejects_an_integer_above_the_maximum(self) -> None:
        schema = {"properties": {"limit": {"type": "integer", "maximum": 200}}}

        validate_arguments(schema, {"limit": 200})
        with pytest.raises(InvalidArguments, match="'limit' must be at most 200"):
            validate_arguments(schema, {"limit": 201})

    def test_rejects_a_non_string(self) -> None:
        with pytest.raises(InvalidArguments, match="'title' must be a string"):
            validate_arguments(SCHEMA, {"board_id": 3, "title": 7})

    def test_rejects_a_string_shorter_than_min_length(self) -> None:
        with pytest.raises(InvalidArguments, match="'title' must have at least 1 character"):
            validate_arguments(SCHEMA, {"board_id": 3, "title": ""})

    def test_rejects_a_value_outside_the_enum(self) -> None:
        with pytest.raises(InvalidArguments, match="'status' must be one of: 'working', 'stopped'"):
            validate_arguments(SCHEMA, {"board_id": 3, "status": "waiting"})

    def test_rejects_a_non_boolean(self) -> None:
        with pytest.raises(InvalidArguments, match="'archived' must be a boolean"):
            validate_arguments(SCHEMA, {"board_id": 3, "archived": "no"})

    def test_accepts_no_arguments_for_a_schema_without_properties(self) -> None:
        assert validate_arguments({"type": "object"}, {}) == {}


ARRAY_SCHEMA = {
    "type": "object",
    "properties": {"column_ids": {"type": "array", "items": {"type": "integer", "minimum": 1}}},
    "required": ["column_ids"],
    "additionalProperties": False,
}


@pytest.mark.unit
class TestArrayArguments:
    def test_accepts_a_list_of_the_item_type(self) -> None:
        assert validate_arguments(ARRAY_SCHEMA, {"column_ids": [3, 1, 2]}) == {
            "column_ids": [3, 1, 2]
        }

    def test_rejects_a_value_that_is_not_a_list(self) -> None:
        with pytest.raises(InvalidArguments, match=r"^'column_ids' must be an array\.$"):
            validate_arguments(ARRAY_SCHEMA, {"column_ids": "3,1,2"})

    @pytest.mark.parametrize("item", ["3", True, 1.5, None])
    def test_rejects_an_item_of_another_type(self, item: object) -> None:
        with pytest.raises(InvalidArguments, match=r"^'column_ids\[1\]' must be an integer\.$"):
            validate_arguments(ARRAY_SCHEMA, {"column_ids": [3, item]})

    def test_applies_the_item_rules(self) -> None:
        with pytest.raises(InvalidArguments, match=r"^'column_ids\[0\]' must be at least 1\.$"):
            validate_arguments(ARRAY_SCHEMA, {"column_ids": [0]})


BOUNDED_ARRAY_SCHEMA = {
    "type": "object",
    "properties": {
        "task_ids": {
            "type": "array",
            "items": {"type": "integer"},
            "minItems": 1,
            "maxItems": 3,
        }
    },
}


@pytest.mark.unit
class TestArrayLength:
    def test_accepts_a_list_within_the_bounds(self) -> None:
        for task_ids in ([1], [1, 2, 3]):
            assert validate_arguments(BOUNDED_ARRAY_SCHEMA, {"task_ids": task_ids}) == {
                "task_ids": task_ids
            }

    def test_rejects_a_list_shorter_than_min_items(self) -> None:
        with pytest.raises(
            InvalidArguments, match=r"^'task_ids' must have at least 1 item\(s\)\.$"
        ):
            validate_arguments(BOUNDED_ARRAY_SCHEMA, {"task_ids": []})

    def test_rejects_a_list_longer_than_max_items(self) -> None:
        with pytest.raises(InvalidArguments, match=r"^'task_ids' must have at most 3 item\(s\)\.$"):
            validate_arguments(BOUNDED_ARRAY_SCHEMA, {"task_ids": [1, 2, 3, 4]})


NULLABLE = {
    "type": "object",
    "properties": {"parent_id": {"type": ["integer", "null"], "minimum": 1}},
    "required": ["parent_id"],
}


@pytest.mark.unit
class TestNullable:
    def test_accepts_null_for_a_nullable_type(self) -> None:
        assert validate_arguments(NULLABLE, {"parent_id": None}) == {"parent_id": None}

    def test_still_checks_a_value_that_is_not_null(self) -> None:
        assert validate_arguments(NULLABLE, {"parent_id": 3}) == {"parent_id": 3}
        with pytest.raises(InvalidArguments, match="'parent_id' must be at least 1"):
            validate_arguments(NULLABLE, {"parent_id": 0})

    def test_names_both_types_when_the_value_is_neither(self) -> None:
        with pytest.raises(InvalidArguments, match="'parent_id' must be an integer or null"):
            validate_arguments(NULLABLE, {"parent_id": "3"})

    def test_a_nullable_argument_can_still_be_required(self) -> None:
        with pytest.raises(InvalidArguments, match="'parent_id' is required"):
            validate_arguments(NULLABLE, {})

    def test_null_is_refused_where_the_type_is_not_nullable(self) -> None:
        with pytest.raises(InvalidArguments, match="'board_id' must be an integer"):
            validate_arguments(SCHEMA, {"board_id": None})


OBJECT_SCHEMA = {
    "type": "object",
    "properties": {"rules": {"type": "object"}},
    "additionalProperties": False,
}


@pytest.mark.unit
class TestObjectArguments:
    def test_accepts_an_object(self) -> None:
        arguments = {"rules": {"opened": "create"}}

        assert validate_arguments(OBJECT_SCHEMA, arguments) == arguments

    @pytest.mark.parametrize("value", [["opened"], "opened", 3, None])
    def test_rejects_anything_else(self, value: object) -> None:
        with pytest.raises(InvalidArguments, match="'rules' must be an object"):
            validate_arguments(OBJECT_SCHEMA, {"rules": value})
