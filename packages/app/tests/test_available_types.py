"""The New request page offers a type the client can run. NeSL Commercial has no vw_nesl_commercial_* views (it is
built from the customer tables, step 4b): it is offered once its NeSL detail view exists (migration 032)."""

from sqlalchemy import text

from app.enums import SubmissionType as T
from app.pipeline import available_types


def test_nesl_commercial_is_offered_once_its_detail_view_exists(engine):
    assert T("NESL_COMMERCIAL") not in available_types(engine)
    with engine.begin() as conn:
        conn.execute(text("CREATE VIEW automn.vw_pos_nesl_commercial_detail AS SELECT 1 AS account_number"))
    assert T("NESL_COMMERCIAL") in available_types(engine)
