"""后补选款不能夹带已审批费用；078 有待选款单时不能降级。"""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.modules.negotiation.schemas import NegotiationSelectionUpdate


@pytest.mark.parametrize(
    "field,value", [("quote_amount", "1"), ("account_ids", []), ("cooperation_mode", "置换")]
)
def test_selection_endpoint_rejects_approved_terms(field, value):
    with pytest.raises(ValidationError):
        NegotiationSelectionUpdate.model_validate({"style_id": uuid4(), field: value})


def test_078_downgrade_refuses_pending_approved_cooperations_before_ddl():
    path = Path(__file__).parents[2] / "alembic/versions/078_negotiation_pending_selection.py"
    spec = spec_from_file_location("selection_migration", path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    module.op = MagicMock()
    module.op.get_bind.return_value.scalar.return_value = True
    with pytest.raises(RuntimeError, match="先补选款"):
        module.downgrade()
    module.op.drop_constraint.assert_not_called()
    module.op.drop_column.assert_not_called()
